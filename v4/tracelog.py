"""可追溯紀錄：每則訊息一筆 runs，每個階段一筆 steps，永久保存在 dataset/trace.sqlite。

kind 分三種，審核時不可混用：
- execution     程式實際執行的事：檢索到的資料、比對到的規則、模式切換、檢查結果
- model_call    實際送給模型的內容與模型的原始輸出（逐字）
- model_summary 模型寫出的評估摘要，只供參考，不代表模型真實的內部推理過程

資料庫含患者原文，不會顯示在對話中。寫入失敗不影響回覆，改記到 dataset/trace_failed.jsonl。
"""
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from contextvars import ContextVar
from datetime import datetime
from functools import lru_cache, wraps
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
RUN = ContextVar("trace_run", default=None)  # 目前這則訊息的 run_id；沒有設定時 step() 不寫入
NOTICE = "模型寫出的評估摘要，不代表模型真實的內部推理過程"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  run_id TEXT PRIMARY KEY, session_id TEXT, user_id TEXT, source TEXT, agent TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, route TEXT, user_text TEXT, reply_text TEXT, versions TEXT);
CREATE TABLE IF NOT EXISTS steps(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, at TEXT, agent TEXT, stage TEXT,
  kind TEXT CHECK(kind IN ('execution', 'model_call', 'model_summary')), ms INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS texts(sha TEXT PRIMARY KEY, text TEXT);
CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id, id);
CREATE INDEX IF NOT EXISTS runs_session ON runs(session_id, started_at);
"""
_open = {}  # 每個服務只開一次連線；逐次開關每筆約慢 10 毫秒
_lock = threading.Lock()


def folder() -> Path:
    return Path(os.getenv("DATASET_DIR") or ROOT / "dataset")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _write(*statements) -> None:
    """依序執行多筆 (SQL, 參數)，全部成功才寫入。任何錯誤都不往外拋。"""
    try:
        path = folder() / "trace.sqlite"
        with _lock:
            if path not in _open:
                path.parent.mkdir(parents=True, exist_ok=True)
                db = sqlite3.connect(path, timeout=5, check_same_thread=False)  # 四個服務會同時寫入
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript(_SCHEMA)
                _open[path] = db
            with _open[path] as db:
                for sql, values in statements:
                    db.execute(sql, values)
    except Exception as e:
        print(f"[tracelog] 寫入失敗：{e!r}", file=sys.stderr)
        try:
            folder().mkdir(parents=True, exist_ok=True)
            with open(folder() / "trace_failed.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": _now(), "error": repr(e), "statements": statements}, ensure_ascii=False) + "\n")
        except Exception:
            pass


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _text(text: str) -> tuple[str, tuple]:
    """很長又常重複的文字（提示詞、設定檔）只存一次，紀錄裡放雜湊值。"""
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return sha, ("INSERT OR IGNORE INTO texts VALUES(?, ?)", (sha, text))


@lru_cache(maxsize=1)
def _versions() -> tuple[str, tuple]:
    """服務啟動後第一則訊息時的程式、設定與模型版本；檔案內容一併保存，日後可還原當時的規則。"""
    files, saves = {}, []
    for pattern in ("configs/*.yaml", "suds/*.py", "cache/*.py", "rag/*.py", "*_agent/agent.py", "slm.py", "common.py", "tracelog.py"):
        for f in sorted(ROOT.glob(pattern)):
            files[f.relative_to(ROOT).as_posix()], save = _text(f.read_text(encoding="utf-8"))
            saves.append(save)
    try:
        base = os.getenv("OLLAMA_API_BASE", "http://127.0.0.1:11434").rstrip("/")
        models = {m["name"]: m["digest"] for m in httpx.get(f"{base}/api/tags", timeout=2).json()["models"]}
    except Exception as e:
        models = {"error": repr(e)}
    return _json({"files": files, "models": models}), tuple(saves)


def begin(run_id: str, user_text: str, session_id: str = "", user_id: str = "", source: str = "", agent: str = "coordinator_agent") -> None:
    """收到一則訊息。"""
    RUN.set(run_id)
    try:
        versions, saves = _versions()
    except Exception as e:
        versions, saves = _json({"error": repr(e)}), ()
    _write(*saves, ("INSERT OR IGNORE INTO runs(run_id, session_id, user_id, source, agent, started_at, status, user_text, versions)"
                    " VALUES(?, ?, ?, ?, ?, ?, 'started', ?, ?)",
                    (run_id, session_id, user_id, source, agent, _now(), user_text, versions)))


def finish(reply: str, route: str, run_id: str | None = None) -> None:
    """記錄實際送出的回覆。status 停在 started 代表沒有正常完成。"""
    run_id = run_id or RUN.get()
    if run_id:
        _write(("UPDATE runs SET finished_at=?, status='completed', route=?, reply_text=? WHERE run_id=?",
                (_now(), route, reply, run_id)))


def step(stage: str, data: dict, kind: str = "execution", ms: float | None = None,
         run_id: str | None = None, agent: str = "coordinator_agent", system: str | None = None) -> None:
    run_id = run_id or RUN.get()
    if not run_id:
        return
    saves = ()
    if system is not None:
        sha, save = _text(system)
        data, saves = {**data, "system_sha": sha}, (save,)
    _write(*saves, ("INSERT INTO steps(run_id, at, agent, stage, kind, ms, data) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (run_id, _now(), agent, stage, kind, None if ms is None else round(ms), _json(data))))


def summary(stage: str, **data) -> None:
    step(stage, {**data, "notice": NOTICE}, "model_summary")


def safe(fn):
    """紀錄過程的任何錯誤都不影響回覆。"""
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            fn(*args, **kwargs)
        except Exception as e:
            print(f"[tracelog] {fn.__name__} 失敗：{e!r}", file=sys.stderr)
    return run


def metadata(ctx) -> dict:
    """呼叫端隨 A2A 請求附上的資料。"""
    config = getattr(ctx, "run_config", None)
    return ((getattr(config, "custom_metadata", None) or {}).get("a2a_metadata")) or {}


def llm_request(request) -> tuple[dict, str]:
    """ADK 送給模型的內容。回傳 (對話內容, 系統提示詞)。"""
    config = getattr(request, "config", None)
    return ({"model": getattr(request, "model", None),
             "contents": [c.model_dump(mode="json", exclude_none=True) for c in request.contents]},
            str(getattr(config, "system_instruction", "") or ""))


def llm_response(response) -> dict:
    content = response.content.model_dump(mode="json", exclude_none=True) if response.content else None
    return {"output": content, "error": response.error_message}


def timer() -> float:
    return time.perf_counter() * 1000
