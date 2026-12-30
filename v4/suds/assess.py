"""SUDS 推估與模式判定：檢索相似案例 → 模型評分與辨識訊號 → 程式依規則決定模式。

設定都在 configs/suds.yaml。與 ADK 無關，方便單獨測試與評測。
"""
import json
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import httpx
import yaml
from qdrant_client import QdrantClient

import tracelog
from rag.store import embed

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "configs" / "suds.yaml").read_text(encoding="utf-8"))
MODES = ["CBT", "CBT→DBT", "DBT"]  # 由低到高
_HTTP = httpx.Client(timeout=90)


@lru_cache(maxsize=1)
def _qdrant() -> QdrantClient:
    # 不使用 QDRANT_URL：那會讓三個法規知識庫也改連伺服器
    return QdrantClient(url=os.getenv("SUDS_QDRANT_URL", "http://127.0.0.1:6333"), timeout=5,
                        check_compatibility=False)  # 只用基本查詢；省去啟動時的版本檢查


def chat_json(system: str, user: str, schema: dict, temperature: float = 0, seed: int = 1, stage: str = "model") -> dict:
    base = os.getenv("OLLAMA_API_BASE", "http://127.0.0.1:11434").rstrip("/")
    body = {"model": os.getenv("SUDS_MODEL", CFG["model"]), "stream": False, "format": schema,
            "options": {"temperature": temperature, "seed": seed, "num_ctx": CFG["num_ctx"], "num_predict": 700},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if body["model"].startswith("gemma4"):
        body["think"] = False
    sent, start = {"model": body["model"], "options": body["options"], "user": user, "schema": schema}, tracelog.timer()
    try:
        r = _HTTP.post(f"{base}/api/chat", json=body)
        r.raise_for_status()
        output = r.json()["message"]["content"]
    except Exception as e:
        tracelog.step(stage, {**sent, "error": repr(e)}, "model_call", tracelog.timer() - start, system=system)
        raise
    tracelog.step(stage, {**sent, "output": output}, "model_call", tracelog.timer() - start, system=system)
    return json.loads(output)


def has_risk(text: str) -> str:
    """比對到的風險字詞；沒有則為空字串。"""
    m = re.search(CFG["risk_pattern"], re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)))
    return m.group() if m else ""


def search_cases(text: str, exclude: str | None = None) -> list[dict]:
    """從 Qdrant 取相似案例。exclude 供評測時排除題目本身。"""
    hits = _qdrant().query_points(CFG["collection"], query=embed([text])[0], limit=CFG["top_k"] + 1,
                                  score_threshold=CFG["min_score"], with_payload=True).points
    cases = [{"content": h.payload["content"], "score": round(h.score, 3), **h.payload["metadata"]} for h in hits]
    return [c for c in cases if c["case_id"] != exclude][:CFG["top_k"]]


def decide_mode(suds: int, signals: list[str]) -> str:
    rule = next(r for r in CFG["rules"] if suds <= r["max"])
    return rule["with" if signals else "without"]


def smooth(mode: str, previous: dict | None) -> tuple[str, int]:
    """升高立即切換；降低要連續兩輪才切回。回傳 (採用的模式, 連續較低的輪數)。"""
    if not previous or MODES.index(mode) >= MODES.index(previous["mode"]):
        return mode, 0
    low = previous.get("low", 0) + 1
    return (mode, 0) if low >= 2 else (previous["mode"], low)


def assess(text: str, history: list[str] = (), cases: list[dict] = ()) -> dict:
    """回傳 topic、self_harm、signals、suds、evidence 與規則判定的 mode。"""
    system = CFG["assess_prompt"].replace(
        "{signals}", "\n".join(f"- {k}：{v}" for k, v in CFG["signals"].items()))
    if cases:
        system += "\n參考案例（只供校準量尺，不可照抄；與量尺不合時以量尺為準）：\n" + "\n".join(
            f"- 「{c['content']}」→ suds {c['suds_level']}，signals [{c['signals']}]，理由：{c['rationale']}"
            for c in cases)
    user = ("前文：\n" + "\n".join(history) + "\n\n" if history else "") + f"最後一則訊息：\n{text}"
    schema = {"type": "object", "properties": {
        "evidence": {"type": "string"},
        "topic": {"type": "string", "enum": ["service", "support"]},
        "self_harm": {"type": "boolean"},
        "signals": {"type": "array", "items": {"type": "string", "enum": list(CFG["signals"])}},
        "suds": {"type": "integer", "minimum": 0, "maximum": 10}}}
    schema["required"] = list(schema["properties"])
    r = chat_json(system, user, schema, stage="assess")
    said, raw = r["topic"], r["suds"]
    r["suds"] = min(10, max(0, int(r["suds"])))
    r["signals"] = [s for s in CFG["signals"] if s in r["signals"]]
    noun, ask = re.search(CFG["service_noun"], text), re.search(CFG["service_ask"], text)
    if noun and ask:
        r["topic"] = "service"
    elif not noun and not ask and re.search(CFG["thought"]["rigid_pattern"], text):
        r["topic"] = "support"  # 「我必須…、一定不能…」是對自己的要求，模型偶爾會誤判成事務問題
    r["mode"] = decide_mode(r["suds"], r["signals"])
    tracelog.step("suds", {
        "suds": r["suds"], "model_suds": raw, "signals": r["signals"], "self_harm": r["self_harm"], "rule_mode": r["mode"],
        "rule": next(x for x in CFG["rules"] if r["suds"] <= x["max"]),
        "topic": r["topic"], "model_topic": said, "service_noun": noun and noun.group(), "service_ask": ask and ask.group()})
    tracelog.summary("suds", evidence=r.get("evidence", ""))
    return r
