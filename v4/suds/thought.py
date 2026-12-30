"""想法辨識與提問進度：傷害／哀傷防線 → 辨識想法 → 由程式決定停止、整理、確認信念、ABCDE 或蘇格拉底式提問。

設定在 configs/suds.yaml 的 thought。進度只存在該次對話的 state["suds"]，不寫入評估紀錄。
與 ADK 無關，方便單獨測試。
"""
import copy
import re
from difflib import SequenceMatcher

from suds import assess as a

CFG = a.CFG["thought"]
CELLS = ["A", "B", "C", "D", "E"]
DONE = 6  # 五個步驟都走完
_EMPTY = {"step": 0, "abcde": dict.fromkeys(CELLS, ""), "pattern": "", "rigid": False, "retry": 0, "asked": 0,
          "declined": 0, "question": ""}  # 換事件時清空；themes 等跨事件的欄位保留


def guard(text: str) -> str | None:
    """詞表防線：harm（受他人傷害）、grief（急性哀傷）或 None。"""
    return next((k for k in ("harm", "grief") if re.search(CFG[f"{k}_pattern"], text)), None)


def _quote(value: str, text: str) -> str:
    """引文必須逐字出現在患者訊息中。模型少抄幾個字時，改用原文中最接近的一句；都不像就捨棄。"""
    value = value.strip().strip("「」『』。，,. ")
    if not value or value in text:
        return value
    cut = lambda s: [c.strip() for c in re.split(r"[，,。！!？?；;\n]", s) if c.strip()]
    score, best = max(((SequenceMatcher(None, v, c).ratio(), c) for v in cut(value) for c in cut(text)), default=(0, ""))
    return best if score >= 0.45 else ""


def _ask(prompt: str, text: str, properties: dict, stage: str) -> dict:
    return a.chat_json(prompt, f"患者訊息：\n{text}",
                       {"type": "object", "properties": properties, "required": list(properties)}, stage=stage)


def _listing(items: dict) -> str:
    return "\n".join(f"- {k}：{v}" for k, v in items.items())


def identify(text: str) -> dict:
    """回傳 harm、event、feeling、thought、pattern、theme。沒有可談的想法時 pattern 為「無」。"""
    r = _ask(CFG["check_prompt"].replace("{themes}", _listing(CFG["themes"])), text, {
        "act": {"type": "string"}, "harm": {"type": "boolean"}, "theme": {"type": "string", "enum": ["無", *CFG["themes"]]}}, "harm_theme")
    feeling = re.search(CFG["feeling_pattern"], text)
    r["harm"] = r["harm"] and bool(r.pop("act").strip())  # 說不出是什麼行為就不算
    r.update(thought="", pattern="無", event="", feeling=feeling.group() if feeling else "")
    if not r["harm"]:  # 受傷害時不檢視想法，也就不必辨識
        r.update(_ask(CFG["prompt"].replace("{patterns}", _listing(CFG["patterns"])), text, {
            "thought": {"type": "string"}, "pattern": {"type": "string", "enum": ["無", *CFG["patterns"]]},
            "event": {"type": "string"}}, "thought"))
    r["thought"], r["event"] = _quote(r["thought"], text), _quote(r["event"], text)
    if r["pattern"] == "無" or not r["thought"]:
        r.update(thought="", pattern="無", theme="無")
    return r


def follow(text: str, state: dict, found: dict) -> dict:
    """判斷患者怎麼回應上一個問題（關鍵詞），以及是否換了事件（有提到事件或想法時才問模型）。"""
    kinds = {"不想談": "decline", "否認": "deny", "不清楚": "unclear"}
    answer = next((k for k, name in kinds.items() if (k != "否認" or state.get("confirm"))
                   and re.search(CFG[f"{name}_pattern"], text)), "回答了")
    event = "同一件事"
    if answer == "回答了" and (found["event"] or found["thought"]):
        user = f"（先前談：{state['abcde']['A'] or state['abcde']['B']}）\n「{text}」→"
        event = a.chat_json(CFG["event_prompt"], user, {"type": "object", "properties": {
            "event": {"type": "string", "enum": ["同一件事", "另一件事"]}}, "required": ["event"]}, stage="event")["event"]
    return {"event": event, "answer": answer}


def active(state: dict) -> bool:
    """已有一個談過的想法，需要判斷這則訊息是否接續。"""
    return bool(state.get("abcde", {}).get("B"))


def _answer(state: dict, answer: str, text: str) -> None:
    """依患者對上一個問題的反應，前進、停留或記錄拒絕。"""
    theme = state.pop("confirm", "")
    if answer == "不想談":
        state["declined"] += 1
    elif theme:  # 上一輪問的是信念主題，不影響提問步驟
        if answer == "否認":
            state["themes"].pop(theme, None)
            state["denied"].append(theme)
    elif answer == "不清楚" and not state["retry"]:
        state["retry"] = 1  # 換一種問法，最多一次
    elif state["rigid"]:
        cell = next((c for c in CELLS if not state["abcde"][c]), None)
        if cell:
            state["abcde"][cell] = "（說不清楚）" if answer == "不清楚" else text[:80]
        state["retry"], state["step"] = 0, _next_cell(state)
    else:
        state["retry"], state["step"] = 0, state["step"] + 1
    state["question"] = ""


def _next_cell(state: dict) -> int:
    return next((i for i, c in enumerate(CELLS, 1) if not state["abcde"][c]), DONE)


def update(previous: dict, text: str, found: dict | None, reply: dict | None) -> dict:
    """把這則訊息的辨識結果併入對話進度，回傳新的進度（不修改 previous）。"""
    s = {**copy.deepcopy(_EMPTY), "themes": {}, "denied": [], "used": [], "events": 1, **copy.deepcopy(previous)}
    if reply and reply["event"] == "另一件事":
        s.update(copy.deepcopy(_EMPTY), events=s["events"] + 1)
        s.pop("confirm", None)
    elif reply and (s["question"] or reply["answer"] == "不想談"):  # 沒有待答的問題時，說不想談也要算
        _answer(s, reply["answer"], text)
    if found and found["thought"]:
        if not s["abcde"]["B"]:
            s["abcde"].update(A=found["event"], B=found["thought"], C=found["feeling"])
            s["pattern"] = found["pattern"]
            s["rigid"] = found["pattern"] == "應該句" or bool(re.search(CFG["rigid_pattern"], found["thought"]))
            s["step"] = _next_cell(s) if s["rigid"] else (2 if found["event"] else 1)
        theme = found["theme"]
        if theme != "無" and theme not in s["denied"]:
            t = s["themes"].setdefault(theme, {"count": 0, "events": [], "asked": False})
            t["count"] += 1
            t["events"] = sorted({*t["events"], s["events"]})
    return s


def _question(s: dict, item: dict) -> dict:
    """選一句這段對話還沒問過的問句；都問過就用最後一句。"""
    left = [q for q in item["ask"] if q not in s["used"]]
    s["question"] = left[0] if left else item["ask"][-1]
    if left:
        s["used"].append(s["question"])
    return {"ask": s["question"]}


def route(s: dict, suds: int, previous: dict) -> tuple[str, dict]:
    """CBT 模式下決定這一輪做什麼。回傳 (路徑, 提問內容)；提問內容為空代表這一輪不推進提問。"""
    asked, rising = s["asked"], suds > previous.get("suds", suds)
    talking = active(s) and s["step"] < DONE and not s.get("protect")
    s["asked"], s["question"] = 0, ""
    refused = s["declined"] > previous.get("declined", 0)
    if (asked and rising) or (refused and s["declined"] >= 2):  # D9
        return "stop", {}
    if refused or s["declined"] >= 2:  # 第一次不想談：這一輪先不問；兩次以後：換到新的事件才再問
        return "support", {}
    if not talking:  # D10；剛走完五步則先整理
        return ("summary" if asked and s["step"] == DONE else "support"), {}
    if asked >= CFG["max_asked"]:  # D11
        return "summary", {}
    for name, t in s["themes"].items():  # D12
        if not t["asked"] and t["count"] >= CFG["theme_count"] and len(t["events"]) >= CFG["theme_events"]:
            t["asked"], s["confirm"], s["asked"] = True, name, asked + 1
            return "belief", _question(s, CFG["theme_question"][name])
    s["asked"] = asked + 1
    if s["rigid"]:  # D13
        return "abcde", _question(s, CFG["abcde"][CELLS[s["step"] - 1]])
    return "socratic", _question(s, CFG["socratic"][s["step"]])


def pause(s: dict) -> None:
    """不在 CBT 模式時暫停提問，保留進度，回穩後接續。"""
    s["asked"], s["question"] = 0, ""
    s.pop("confirm", None)
