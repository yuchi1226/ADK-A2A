"""意圖分析：把一則訊息拆成固定欄位，分開「患者明說」與「系統推測」，供回覆引用並存入可追溯紀錄。

明說的內容必須逐字出現在患者訊息中，否則捨棄。設定在 configs/suds.yaml 的 intent。
"""
import re

from suds import assess as a

CFG = a.CFG["intent"]


def analyse(text: str) -> dict:
    """回傳 {items, dropped, no_effect}。items 每項為 {id, type, quote 或 value, basis, by, who}。"""
    schema = {"type": "object", "properties": {**{k: {"type": "string"} for k in CFG["fields"]},
                                               "推測感受": {"type": "string", "enum": ["無", *CFG["feelings"]]}}}
    schema["required"] = list(schema["properties"])
    system = CFG["prompt"].replace("{fields}", "\n".join(f"- {k}：{v}" for k, v in CFG["fields"].items()))
    r = a.chat_json(system, f"患者訊息：\n{text}", schema, stage="intent")
    found, dropped = {}, []
    for kind in CFG["fields"]:
        quote = r[kind].strip().strip("「」『』。，,. ")
        if kind == "感受" and quote in text and not re.search(CFG["feeling_pattern"], quote):
            quote and dropped.append({"type": kind, "text": quote, "reason": "不是表示情緒的字詞"})
        elif quote and quote in text:
            found[kind] = {"quote": quote, "by": "model"}
        elif quote:
            dropped.append({"type": kind, "text": quote, "reason": "原文沒有這段文字"})
    for kind, pattern in CFG["patterns"].items():  # 模型漏掉時由詞表補上
        if kind not in found and (m := re.search(pattern, text)):
            found[kind] = {"quote": m.group(), "by": "rule"}
    who = "他人" if re.search(CFG["others_pattern"], text) else "本人"
    if "感受" in found:  # 「男友生氣時會…」說的是男友，不是患者
        before = re.split(r"[，,。！!？?；;\s]", text[:text.index(found["感受"]["quote"])])[-1]
        feels = "他人" if "我" not in before and re.search(CFG["person_pattern"], before) else "本人"
    items = [{"type": k, **found[k], "basis": "明說", "who": who if k in ("症狀", "用藥", "效果") else feels if k == "感受" else "本人"}
             for k in CFG["fields"] if k in found]
    treated = "用藥" in found and not re.search(CFG["no_medicine_pattern"], found["用藥"]["quote"])
    no_effect = treated and (m := re.search(CFG["no_effect_pattern"], text))
    if no_effect:
        for i in items:
            if i["type"] == "效果":
                break
        else:
            items.append({"type": "效果", "quote": m.group(), "by": "rule", "basis": "明說", "who": who})
    guess = None
    if no_effect and who == "本人":
        guess = {"value": "無助", "by": "rule", "from": m.group()}
    elif "感受" not in found and r["推測感受"] != "無":
        guess = {"value": r["推測感受"], "by": "model"}
    if guess:
        items.append({"type": "感受", **guess, "basis": "推測", "who": "本人"})
    return {"items": [{"id": str(n), **i} for n, i in enumerate(items, 1)], "dropped": dropped, "no_effect": bool(no_effect)}


def listing(intent: dict | None) -> str:
    """寫進回覆提示詞的條列。"""
    if not intent or not intent["items"]:
        return "無"
    lines = []
    for i in intent["items"]:
        owner = "（說的是別人）" if i["who"] == "他人" else ""
        lines.append(f"  {i['id']}. {i['type']}{owner}：" + (f"「{i['quote']}」" if "quote" in i else f"可能{i['value']}（推測，患者沒有說）"))
    if intent["no_effect"]:
        lines.append("  " + CFG["no_effect_guide"])
    return "\n".join(lines)


def missing(intent: dict | None, reply: str) -> bool:
    """患者說治療沒有改善，回覆卻沒有提到。"""
    return bool(intent and intent["no_effect"] and not re.search(CFG["cover_pattern"], reply))


def mentioned(intent: dict | None, reply: str) -> dict:
    """由程式比對回覆提到了哪些明說的內容：引文中任兩個相連的字出現在回覆裡就算。"""
    out = {}
    for i in (intent or {"items": []})["items"]:
        words = re.sub(r"[^\w]|[我你的了嗎很也是有在]", " ", i.get("quote") or i["value"]).split()
        out[i["id"]] = any(w[n:n + 2] in reply for w in words for n in range(max(1, len(w) - 1)))
    return out
