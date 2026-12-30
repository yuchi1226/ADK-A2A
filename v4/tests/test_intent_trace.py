"""意圖分析與可追溯紀錄。不需要 Ollama 或其他服務。"""
import json
import sqlite3

import pytest

import tracelog
from suds import assess as a
from suds import hook, intent

EMPTY = {**dict.fromkeys(intent.CFG["fields"], ""), "推測感受": "無"}


@pytest.fixture
def analyse(monkeypatch):
    def run(text, **model):
        monkeypatch.setattr(a, "chat_json", lambda *x, **k: {**EMPTY, **model})
        r = intent.analyse(text)
        return r, {(i["type"], i.get("quote") or i["value"], i["basis"]) for i in r["items"]}
    return run


def test_intent_example(analyse):
    r, items = analyse("最近常頭暈 吃藥也沒改善", 症狀="頭暈", 用藥="吃藥", 效果="沒改善")
    assert items == {("症狀", "頭暈", "明說"), ("用藥", "吃藥", "明說"), ("效果", "沒改善", "明說"), ("感受", "無助", "推測")}
    assert r["no_effect"] and "推測，患者沒有說" in intent.listing(r)
    assert intent.missing(r, "頭暈一定很不舒服。") and not intent.missing(r, "吃了藥還是沒有改善，真的很辛苦。")


def test_intent_drops_text_not_in_message(analyse):
    r, items = analyse("藥吃完有比較好睡了，謝謝你們", 症狀="身體不舒服或睡眠問題", 用藥="藥吃完", 效果="有比較好睡了")
    assert not any(t == "症狀" for t, *_ in items) and r["dropped"][0]["type"] == "症狀" and not r["no_effect"]


def test_intent_rules_fill_gaps(analyse):
    assert ("用藥", "沒有吃藥", "明說") in analyse("我沒有吃藥，只是最近壓力大頭很痛")[1]
    r, items = analyse("換了兩次藥還是睡不著")
    assert r["no_effect"] and ("感受", "無助", "推測") in items
    assert not analyse("我沒有吃藥，還是很不舒服")[0]["no_effect"]  # 沒有吃藥，就不是治療無效


def test_intent_feeling_belongs_to_the_right_person(analyse):
    r, _ = analyse("男友生氣時會推我、打我", 感受="生氣")
    assert r["items"][0]["who"] == "他人" and "說的是別人" in intent.listing(r)
    assert analyse("他沒回我，我很生氣", 感受="很生氣")[0]["items"][0]["who"] == "本人"
    assert analyse("我現在不想談這個", 感受="不想談這個")[0]["items"] == []


def test_intent_other_person(analyse):
    r, items = analyse("媽媽最近常頭暈，吃藥也沒改善，我很擔心", 症狀="頭暈", 用藥="吃藥", 效果="沒改善", 感受="很擔心")
    assert ("感受", "無助", "推測") not in items and r["items"][0]["who"] == "他人"


def rows(sql):
    return sqlite3.connect(tracelog.folder() / "trace.sqlite").execute(sql).fetchall()


def test_intent_reply_is_traceable(monkeypatch):
    """一則情緒對話：原文、案例、判定、分流、草稿與最後回覆都留下紀錄。"""
    answers = {"assess": {"evidence": "常頭暈", "topic": "support", "self_harm": False, "signals": [], "suds": 4},
               "intent": {**EMPTY, "症狀": "頭暈", "用藥": "吃藥", "效果": "沒改善"},
               "harm_theme": {"act": "", "harm": False, "theme": "無"}, "thought": {"thought": "", "pattern": "無", "event": ""}}
    drafts = iter(["你 ready 了再說，吃藥沒有改善很辛苦。", "頭暈真的很不舒服。", "吃了藥還是沒有改善，真的很辛苦。"])
    monkeypatch.setattr(a, "chat_json", lambda *x, stage, **k: answers.get(stage) or {
        "analysis": "需要被理解", "strategy": "傾聽與同理", "respond_to": ["1"], "reply": next(drafts)})
    monkeypatch.setattr(a, "search_cases", lambda q: [{"case_id": "A09", "score": 0.6, "suds_level": 4, "signals": "", "content": "案例", "rationale": ""}])
    monkeypatch.setattr(hook, "log", lambda **k: None)
    tracelog.begin("r1", "最近常頭暈 吃藥也沒改善", "s1")
    reply, _ = hook.respond("最近常頭暈 吃藥也沒改善", [], None)
    tracelog.finish(reply, "support")
    assert reply.startswith("吃了藥還是沒有改善") and "由醫師評估" in reply  # 第一稿混入英文、第二稿沒有回應「沒改善」，都重新生成
    assert rows("SELECT status, user_text, reply_text FROM runs") == [("completed", "最近常頭暈 吃藥也沒改善", reply)]
    steps = {s: json.loads(d) for s, k, d in rows("SELECT stage, kind, data FROM steps") if k == "execution"}
    assert {"risk_check", "case_search", "suds", "mode", "intent", "route", "reply_check", "reply", "footer"} <= set(steps)
    assert steps["case_search"]["cases"][0]["content"] == "案例" and steps["reply"]["intents_mentioned"]["3"]
    notes = rows("SELECT data FROM steps WHERE kind='model_summary'")
    assert len(notes) == 2 and all(tracelog.NOTICE in n for n, in notes)
    assert len(rows("SELECT * FROM texts")) > 10  # 當時的設定與程式一併保存


def test_intent_no_effect_adds_doctor_footer(monkeypatch):
    """「吃了藥反而更不舒服」沒有出現「吃藥」兩字，仍要提醒告訴醫師、不要自行停藥。"""
    monkeypatch.setattr(a, "search_cases", lambda q: [])
    monkeypatch.setattr(a, "assess", lambda *x: {"topic": "support", "self_harm": False, "signals": [], "suds": 4, "mode": "CBT"})
    monkeypatch.setattr(a, "chat_json", lambda *x, **k: dict(EMPTY))
    monkeypatch.setattr(hook, "_plan", lambda t, r, p: ({"route": "support", "pattern": "無", "step": 0, "thought_ms": 0}, {}))
    monkeypatch.setattr(hook, "generate", lambda t, h, r: {"strategy": "傾聽與同理", "reply": "辛苦了。"})
    monkeypatch.setattr(hook, "log", lambda **k: None)
    assert "不要自行停藥" in hook.respond("吃了藥反而更不舒服", [], None)[0]


def test_intent_write_failure_keeps_reply(monkeypatch, tmp_path):
    def broken(*x, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(tracelog.sqlite3, "connect", broken)
    tracelog.begin("r2", "你好")
    tracelog.finish("你好", "support")
    saved = (tracelog.folder() / "trace_failed.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(saved) == 2 and "r2" in saved[0]
