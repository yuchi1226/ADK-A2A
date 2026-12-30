"""掛在協調員最前面：情緒困擾由這裡評估並回覆，醫院服務問題評估後回傳 None，照原流程分派專家。"""
import asyncio
import contextvars
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from google.genai import types

import tracelog
from cache import settings
from suds import assess as a
from suds import intent, thought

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


def _sentences(text: str) -> list[str]:
    return re.findall(r"[^。！？!?\n]*[。！？!?\n]+[」』）]*|[^。！？!?\n]+$", text)


def _questions(text: str) -> list[str]:
    return [s for s in _sentences(text) if re.search("[？?]", s)]


def problems(reply: str, most: int) -> list[str]:
    """回覆不合格的原因；空清單代表合格。"""
    out = []
    if not _traditional(reply):
        out.append("混入了簡體字，每個字都必須是繁體中文")
    if re.search(CFG["banned_pattern"], reply, re.I):
        out.append("出現了不可向患者說的術語、診斷或評斷")
    if len(_questions(reply)) > most:
        out.append("問了太多問題，" + ("只能留一個問題" if most else "這一輪不可以有任何問句"))
    return out


def _drop_questions(reply: str, most: int, history: list[str]) -> str:
    """由程式刪去問句：助理前幾輪問過的（字面相近），以及重新生成後仍超過數量的，只留最後一個。"""
    asked = _questions(reply)
    past = [q for t in history if t.startswith("助理") for q in _questions(t)]
    again = [q for q in asked if any(SequenceMatcher(None, q, p).ratio() > 0.6 for p in past)]
    reply = "".join(s for s in _sentences(reply) if s not in again)
    asked = [q for q in asked if q not in again]
    keep = asked[-1:] if most else []
    return "".join(s for s in _sentences(reply) if s not in asked or s in keep).strip()


def generate(text: str, history: list[str], result: dict) -> dict:
    """依模式與路徑選一項策略並生成回覆，不合格就重新生成。"""
    options, question = result.get("options") or CFG["strategies"][result["mode"]], result.get("question") or {}
    most = 0 if question or result.get("route") in ("stop", "summary") else 1
    if question:  # 模型只寫同理，問句由程式接上，避免偏離方向或先替患者回答
        length, ask = "30 到 60 字", "不要寫任何問句，也不要提到接下來要一起看或討論什麼"
        shape = "只用一到兩句具體回應患者剛說的事與感受；不分析想法、不給建議、不替患者找理由"
    else:
        length, shape = "80 到 160 字", "先具體回應患者說的事與感受，再帶入所選策略，只給一個做得到的做法"
        ask = "最多問一個問題" if most else "這一輪不要問任何問題，不可出現問句"
    system = CFG["reply_prompt"]
    for key, value in (("suds", result["suds"]), ("signals", "、".join(result["signals"]) or "無"),
                       ("mode", result["mode"]), ("intents", intent.listing(result.get("intent"))), ("length", length), ("shape", shape), ("ask", ask),
                       ("strategies", "\n".join(f"- {k}：{v}" for k, v in options.items()))):
        system = system.replace("{" + key + "}", str(value))
    user = ("前文：\n" + "\n".join(history) + "\n\n" if history else "") + f"患者最新訊息：\n{text}"
    ids = [i["id"] for i in (result.get("intent") or {"items": []})["items"]]
    schema = {"type": "object", "properties": {
        "analysis": {"type": "string"}, "strategy": {"type": "string", "enum": list(options)},
        **({"respond_to": {"type": "array", "items": {"type": "string", "enum": ids}}} if ids else {}),
        "reply": {"type": "string"}}}
    schema["required"] = list(schema["properties"])
    for seed in (1, 2, 3):
        out = a.chat_json(system, user, schema, temperature=0.3, seed=seed, stage="reply")
        bad = problems(out["reply"], most)
        if intent.missing(result.get("intent"), out["reply"]):
            bad.append("沒有回應患者說的「治療後沒有改善」，要先承認這份辛苦")
        if any(w not in text for w in re.findall(r"[A-Za-z]{3,}", out["reply"])):
            bad.append("混入了英文單字，要改用中文")
        tracelog.step("reply_check", {"attempt": seed, "reply": out["reply"], "problems": bad})
        if not bad or (seed > 1 and len(bad) == 1 and "問題" in bad[0]):  # 只剩問題數不合，交給程式修正
            break
        system += f"\n上一次的回覆{'；'.join(bad)}。這次請改正。"
    if out["reply"].strip() and problems(out["reply"], 99):
        out["reply"] = CFG["fallback_reply"]
    draft = out["reply"]
    if out["reply"].strip():
        out["reply"] = (_drop_questions(out["reply"].strip(), most, history) or CFG["fallback_reply"]) + question.get("ask", "")
    tracelog.step("reply", {
        "strategy": out["strategy"], "strategy_options": options, "max_questions": most, "accepted_draft": draft,
        "fallback": draft == CFG["fallback_reply"], "question_from_config": question.get("ask", ""), "reply": out["reply"],
        "intents_mentioned": intent.mentioned(result.get("intent"), out["reply"])})
    tracelog.summary("reply", analysis=out.get("analysis", ""), respond_to=out.get("respond_to", []))
    return out


def evaluate(text: str, history: list[str]) -> tuple[dict, dict]:
    """每則訊息都評估。回傳 (評估結果, 要寫進紀錄的欄位)。"""
    start = time.perf_counter()
    try:
        last = next((h[3:] for h in reversed(history) if h.startswith("患者：")), "")
        query = f"{last} {text}" if last and len(text) < 10 else text  # 訊息過短時加上前一句再檢索
        cases = a.search_cases(query)
        tracelog.step("case_search", {"source": f"Qdrant {CFG['collection']}", "query": query, "top_k": CFG["top_k"],
                                      "min_score": CFG["min_score"], "cases": cases}, ms=(time.perf_counter() - start) * 1000)
    except Exception as e:  # 案例庫故障時只用量尺評估
        log(event="error", stage="search", error=repr(e))
        tracelog.step("case_search", {"error": repr(e)})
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
        tracelog.step("suds", {"error": repr(e), "fallback": "採用最相似案例的分數", "case": cases[0]["case_id"],
                               "suds": r["suds"], "signals": signals, "rule_mode": r["mode"]})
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
    tracelog.step("mode", {"mode": mode, "previous": previous.get("mode"), "reason": "風險語句，模式至少 CBT→DBT"})
    return {"suds": r["suds"], "mode": mode, "low": 0}


def _plan(text: str, r: dict, previous: dict) -> tuple[dict, dict]:
    """決定這一輪的路徑。回傳 (要併入評估結果的欄位, 新的對話進度)。不向患者顯示，也不記錄引文。"""
    cfg, start = CFG["thought"], time.perf_counter()
    kind, found, reply = thought.guard(text), None, None
    if r["suds"] <= cfg["max_suds"] and not kind:
        try:
            found = thought.identify(text)
            kind = "harm" if found["harm"] else None
            if not kind and not previous.get("protect") and thought.active(previous):
                reply = thought.follow(text, previous, found)
        except Exception as e:  # 辨識失敗視為「無」，不進入想法討論
            log(event="error", stage="thought", error=repr(e))
            found = None
    s = {k: v for k, v in previous.items() if k not in ("suds", "mode", "low", "risk")}
    if kind or s.get("protect"):  # 受傷害或哀傷：同一段對話之後也不再檢視想法
        s["protect"] = s.get("protect") or kind
        thought.pause(s)
    else:
        s = thought.update(s, text, found, reply)
    question = {}
    if kind:
        path = kind
    elif r["mode"] != "CBT":
        path = "stabilise"
        thought.pause(s)
    elif s.get("protect"):
        path = s["protect"]
    else:
        path, question = thought.route(s, r["suds"], previous)
    plan = {"route": path, "options": cfg["strategies"].get(path), "question": question,
            "pattern": found["pattern"] if found else "無",
            "new_harm": kind == "harm",
            "step": s.get("step", 0) if path in ("socratic", "abcde") else 0,
            "thought_ms": round((time.perf_counter() - start) * 1000)}
    tracelog.step("route", {
        **{k: plan[k] for k in ("route", "pattern", "step")}, "mode": r["mode"], "suds": r["suds"],
        "guard": kind, "guard_by": "詞表" if thought.guard(text) else "模型" if kind else None, "found": found, "answer": reply,
        "question": question.get("ask", ""), "previous": previous, "progress": s}, ms=plan["thought_ms"])
    return plan, s


def _intent(text: str) -> dict | None:
    """分析失敗時照原流程回覆。"""
    if not intent.CFG["enabled"]:
        return None
    start = time.perf_counter()
    try:
        found = intent.analyse(text)
    except Exception as e:
        log(event="error", stage="intent", error=repr(e))
        tracelog.step("intent", {"error": repr(e)})
        return None
    tracelog.step("intent", found, ms=(time.perf_counter() - start) * 1000)
    return found


def respond(text: str, history: list[str], previous: dict | None) -> tuple[str | None, dict | None]:
    """回傳 (回覆, 新狀態)。回覆為 None 代表交給原流程。"""
    previous = previous or {}
    risk = a.has_risk(text)
    tracelog.step("risk_check", {"matched": risk, "rule": "configs/suds.yaml risk_pattern"})
    if risk:  # 求助資訊不能等：評估超過時限就先回覆，評估在背景完成後仍會寫入紀錄
        try:
            state = _POOL.submit(contextvars.copy_context().run, _risk, text, history, previous).result(timeout=RISK_WAIT)
        except TimeoutError:
            state = {}
        return CFG["risk_reply"].strip(), {**previous, **state, "risk": True}
    r, info = evaluate(text, history)
    if r["self_harm"]:
        mode = _higher(r["mode"], previous.get("mode"), "CBT→DBT")
        log(event="risk", mode=mode, **info)
        tracelog.step("mode", {"mode": mode, "previous": previous.get("mode"), "reason": "模型判定有自傷念頭，模式至少 CBT→DBT"})
        return CFG["risk_reply"].strip(), {**previous, "suds": r["suds"], "mode": mode, "low": 0, "risk": True}
    if r["topic"] == "service":  # 問事務不代表情緒已平復：模式只升不降
        mode = _higher(r["mode"], previous.get("mode"))
        low = previous.get("low", 0) if mode == previous.get("mode") else 0
        log(event="service", mode=mode, **info)
        tracelog.step("mode", {"mode": mode, "rule_mode": r["mode"], "previous": previous.get("mode"), "reason": "服務問題，模式只升不降"})
        return None, {**previous, "suds": r["suds"], "mode": mode, "low": low}
    rule_mode = r["mode"]
    r["mode"], low = a.smooth(r["mode"], previous if previous.get("mode") else None)
    if previous.get("risk") and r["mode"] == "CBT":  # 同一段對話出現過風險語句，不因一句平靜的話就當成沒事
        r["mode"] = "CBT→DBT"
    tracelog.step("mode", {"mode": r["mode"], "rule_mode": rule_mode, "previous": previous.get("mode"), "lower_turns": low,
                           "had_risk": bool(previous.get("risk")), "reason": "升高立即切換；降低要連續兩輪；出現過風險語句則至少 CBT→DBT"})
    r["intent"] = _intent(text)
    extra = {}
    if CFG["thought"]["enabled"]:
        plan, talk = _plan(text, r, previous)
        r.update(plan)
        extra = {k: plan[k] for k in ("route", "pattern", "step", "thought_ms")}
        previous = {**{k: v for k, v in previous.items() if k in ("suds", "mode", "low", "risk")}, **talk}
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
    body = reply
    if r.get("new_harm"):  # 只在這則訊息提到受傷害時附上，之後的對話不重複
        reply += "\n\n" + CFG["harm_footer"]
    for kind in ("medical", "body"):
        if re.search(CFG[f"{kind}_pattern"], text) or (kind == "medical" and (r["intent"] or {}).get("no_effect")):
            reply += "\n\n" + CFG[f"{kind}_footer"]
    if previous.get("risk"):
        reply += "\n\n" + CFG["risk_footer"]
    if reply != body:
        tracelog.step("footer", {"added": reply[len(body):].strip(), "rule": "configs/suds.yaml 的 medical／body／harm／risk footer"})
    log(event="support", mode=r["mode"], strategy=out["strategy"], **extra,
        reply_ms=round((time.perf_counter() - start) * 1000), **info)
    return reply, state


async def before_agent(callback_context):
    ctx, text = callback_context, _text(callback_context.user_content)
    ctx.state["temp:run_id"] = ctx.invocation_id  # 隨 A2A 請求帶給專家，四個服務的紀錄用同一個識別碼
    tracelog.begin(ctx.invocation_id, text, ctx.session.id, ctx.user_id, tracelog.metadata(ctx).get("source", ""))
    if os.getenv("SUDS_MODE", "off").strip().lower() != "on" or not text:
        return None
    past = [(e.invocation_id, ("患者" if e.author == "user" else "助理") + "：" + t) for e in ctx.session.events
            if e.invocation_id != ctx.invocation_id and (t := _text(e.content))][-2 * CFG["history_turns"]:]
    tracelog.step("context", {"history": [{"run_id": i, "text": t} for i, t in past], "previous_state": ctx.state.get("suds")})
    try:
        reply, state = await asyncio.to_thread(respond, text, [t for _, t in past], ctx.state.get("suds"))
    except Exception as e:  # 任何錯誤都回到原流程
        log(event="error", stage="respond", error=repr(e))
        tracelog.step("respond", {"error": repr(e)})
        return None
    if state is not None:
        callback_context.state["suds"] = state
    if reply is None:
        return None
    tracelog.finish(reply, "risk" if reply == CFG["risk_reply"].strip() else "support")
    return types.Content(role="model", parts=[types.Part(text=reply)])
