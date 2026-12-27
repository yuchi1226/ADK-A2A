"""掛在協調員最前面：情緒困擾由這裡評估並回覆，醫院服務問題評估後回傳 None，照原流程分派專家。"""
import asyncio
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from google.genai import types

from cache import settings
from suds import assess as a

CFG = a.CFG
_CODE = re.compile(r"\b(?:INV|APT)-?\d+", re.I)  # 含收據或掛號編號一律交給專家回答
_POOL = ThreadPoolExecutor(4)
RISK_WAIT = 5  # 秒；風險語句最多等評估這麼久


def _text(content) -> str:
    return "".join(p.text or "" for p in (content.parts or [])).strip() if content else ""


def log(**info):
    """只記錄評估結果，不記錄對話原文。"""
    folder = settings.data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "suds_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **info}, ensure_ascii=False) + "\n")


def _traditional(text: str) -> bool:
    """繁體中文可用 cp950 編碼；混入簡體字會失敗。"""
    try:
        text.encode("cp950")
        return True
    except UnicodeEncodeError:
        return False


def generate(text: str, history: list[str], result: dict) -> dict:
    """依模式選一項策略並生成回覆。"""
    options = CFG["strategies"][result["mode"]]
    system = CFG["reply_prompt"]
    for key, value in (("suds", result["suds"]), ("signals", "、".join(result["signals"]) or "無"),
                       ("mode", result["mode"]), ("strategies", "\n".join(f"- {k}：{v}" for k, v in options.items()))):
        system = system.replace("{" + key + "}", str(value))
    user = ("前文：\n" + "\n".join(history) + "\n\n" if history else "") + f"患者最新訊息：\n{text}"
    schema = {"type": "object", "properties": {
        "analysis": {"type": "string"}, "strategy": {"type": "string", "enum": list(options)},
        "reply": {"type": "string"}}, "required": ["analysis", "strategy", "reply"]}
    for seed in (1, 2, 3):  # 混入簡體字就重新生成
        out = a.chat_json(system, user, schema, temperature=0.3, seed=seed)
        if _traditional(out["reply"]):
            break
        system += "\n上一次的回覆混入了簡體字。這次 reply 每個字都必須是繁體中文。"
    return out


def evaluate(text: str, history: list[str]) -> tuple[dict, dict]:
    """每則訊息都評估。回傳 (評估結果, 要寫進紀錄的欄位)。"""
    start = time.perf_counter()
    try:
        cases = a.search_cases(text)
    except Exception as e:  # 案例庫故障時只用量尺評估
        log(event="error", stage="search", error=repr(e))
        cases = []
    searched = time.perf_counter()
    try:
        r = a.assess(text, history, cases)
    except Exception as e:  # 模型故障時改用最相似案例的分數，並交給原流程回覆
        log(event="error", stage="assess", error=repr(e))
        if not cases:
            raise
        signals = [s for s in CFG["signals"] if s in cases[0]["signals"]]
        r = {"topic": "service", "self_harm": False, "signals": signals, "suds": cases[0]["suds_level"],
             "mode": a.decide_mode(cases[0]["suds_level"], signals), "by": "case"}
    if _CODE.search(text):
        r["topic"] = "service"
    return r, {"suds": r["suds"], "signals": r["signals"], "rule_mode": r["mode"], "by": r.get("by", "model"),
               "cases": [[c["case_id"], c["score"]] for c in cases],
               "search_ms": round((searched - start) * 1000),
               "assess_ms": round((time.perf_counter() - searched) * 1000)}


def _higher(*modes: str | None) -> str:
    return max((m for m in modes if m), key=a.MODES.index)


def _risk(text: str, history: list[str], previous: dict) -> dict:
    """風險語句的評估與紀錄；模式至少 CBT→DBT。"""
    try:
        r, info = evaluate(text, history)
    except Exception as e:
        log(event="risk", by="keyword", error=repr(e))
        return {}
    mode = _higher(r["mode"], previous.get("mode"), "CBT→DBT")
    log(event="risk", mode=mode, **info)
    return {"suds": r["suds"], "mode": mode, "low": 0}


def respond(text: str, history: list[str], previous: dict | None) -> tuple[str | None, dict | None]:
    """回傳 (回覆, 新狀態)。回覆為 None 代表交給原流程。"""
    previous = previous or {}
    if a.has_risk(text):  # 求助資訊不能等：評估超過時限就先回覆，評估在背景完成後仍會寫入紀錄
        try:
            state = _POOL.submit(_risk, text, history, previous).result(timeout=RISK_WAIT)
        except TimeoutError:
            state = {}
        return CFG["risk_reply"].strip(), {**previous, **state, "risk": True}
    r, info = evaluate(text, history)
    if r["self_harm"]:
        mode = _higher(r["mode"], previous.get("mode"), "CBT→DBT")
        log(event="risk", mode=mode, **info)
        return CFG["risk_reply"].strip(), {**previous, "suds": r["suds"], "mode": mode, "low": 0, "risk": True}
    if r["topic"] == "service":  # 問事務不代表情緒已平復：模式只升不降
        mode = _higher(r["mode"], previous.get("mode"))
        low = previous.get("low", 0) if mode == previous.get("mode") else 0
        log(event="service", mode=mode, **info)
        return None, {**previous, "suds": r["suds"], "mode": mode, "low": low}
    r["mode"], low = a.smooth(r["mode"], previous if previous.get("mode") else None)
    if previous.get("risk") and r["mode"] == "CBT":  # 同一段對話出現過風險語句，不因一句平靜的話就當成沒事
        r["mode"] = "CBT→DBT"
    state = {**previous, "suds": r["suds"], "mode": r["mode"], "low": low}
    start = time.perf_counter()
    try:
        out = generate(text, history, r)
        reply = out["reply"].strip()
        if not reply:
            raise ValueError("模型沒有產生回覆")
    except Exception as e:  # 評估已完成，只有回覆失敗：保留評估，交給原流程回覆
        log(event="service", mode=r["mode"], error=repr(e), **info)
        return None, state
    for kind in ("medical", "body"):
        if re.search(CFG[f"{kind}_pattern"], text):
            reply += "\n\n" + CFG[f"{kind}_footer"]
    if previous.get("risk"):
        reply += "\n\n" + CFG["risk_footer"]
    log(event="support", mode=r["mode"], strategy=out["strategy"],
        reply_ms=round((time.perf_counter() - start) * 1000), **info)
    return reply, state


async def before_agent(callback_context):
    if os.getenv("SUDS_MODE", "off").strip().lower() != "on":
        return None
    text = _text(callback_context.user_content)
    if not text:
        return None
    turns = [("患者" if e.author == "user" else "助理") + "：" + t for e in callback_context.session.events
             if e.invocation_id != callback_context.invocation_id and (t := _text(e.content))]
    try:
        reply, state = await asyncio.to_thread(
            respond, text, turns[-2 * CFG["history_turns"]:], callback_context.state.get("suds"))
    except Exception as e:  # 任何錯誤都回到原流程
        log(event="error", stage="respond", error=repr(e))
        return None
    if state is not None:
        callback_context.state["suds"] = state
    if reply is None:
        return None
    return types.Content(role="model", parts=[types.Part(text=reply)])
