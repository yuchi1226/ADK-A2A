"""SUDS 模組測試（不需要 Ollama 或 Qdrant）。執行：python -m pytest tests"""
import pytest

from suds import assess as a
from suds import hook
from suds import thought

NONE = {"harm": False, "theme": "無", "thought": "", "pattern": "無", "event": "", "feeling": ""}


@pytest.mark.parametrize("suds,signals,mode", [
    (0, [], "CBT"), (4, [], "CBT"), (4, ["impulse"], "CBT→DBT"), (5, [], "CBT→DBT"), (6, ["swing"], "CBT→DBT"),
    (7, [], "CBT→DBT"), (7, ["impulse"], "DBT"), (10, [], "CBT→DBT"), (10, ["overwhelm"], "DBT")])
def test_rules(suds, signals, mode):
    assert a.decide_mode(suds, signals) == mode


def test_smooth():
    assert a.smooth("DBT", {"mode": "CBT"}) == ("DBT", 0)
    assert a.smooth("CBT", {"mode": "DBT", "low": 0}) == ("DBT", 1)
    assert a.smooth("CBT", {"mode": "DBT", "low": 1}) == ("CBT", 0)
    assert a.smooth("CBT", None) == ("CBT", 0)


@pytest.mark.parametrize("text", ["我不想活了", "好想死", "想要結束生命", "我昨天割腕", "好想消失", "希望不要醒來",
                                  "我不在了對他們比較輕鬆"])
def test_risk(text):
    assert a.has_risk(text)


@pytest.mark.parametrize("text", ["恐慌發作，以為自己快死掉了", "我真的承受不了", "病歷要保存多久？", "想要取消掛號"])
def test_not_risk(text):
    assert not a.has_risk(text)


@pytest.fixture
def fake(monkeypatch):
    logs, result = [], {"topic": "support", "self_harm": False, "signals": ["impulse"], "suds": 8, "mode": "DBT"}
    monkeypatch.setattr(hook, "log", lambda **k: logs.append(k))
    monkeypatch.setattr(a, "search_cases", lambda t: [])
    monkeypatch.setattr(a, "assess", lambda *x: dict(result))
    monkeypatch.setattr(hook, "generate", lambda t, h, r: {"strategy": "停一停", "reply": "回覆"})
    monkeypatch.setattr(thought, "identify", lambda t: {**NONE})
    monkeypatch.setattr(thought, "follow", lambda t, s, f: {"event": "同一件事", "answer": "回答了"})
    return logs, result


def test_support_and_followup(fake):
    logs, result = fake
    reply, state = hook.respond("我摔東西", [], None)
    assert reply == "回覆" and state["mode"] == "DBT"
    assert "我摔東西" not in str(logs)  # 紀錄不含原文
    result.update(suds=2, signals=[], mode="CBT")
    assert hook.respond("好一點了", [], state)[1]["mode"] == "DBT"


def test_risk_first_and_footer(fake):
    fake[1].update(suds=0, signals=[], mode="CBT")
    reply, state = hook.respond("我不想活了", [], None)
    assert "1925" in reply and "119" in reply
    reply, state = hook.respond("姊姊來陪我了", [], state)
    assert "1925" in reply and state["mode"] == "CBT→DBT"


def test_medical_footer(fake):
    assert "由醫師評估" in hook.respond("我是不是有憂鬱症？", [], None)[0]


def test_service_passes_through(fake):
    _, result = fake
    result["topic"] = "service"
    reply, state = hook.respond("健保卡讀不到", [], None)
    assert reply is None and state["mode"] == "DBT"


def test_every_message_is_assessed(fake):
    logs, result = fake
    for text in ("INV-1001 繳了嗎", "我不想活了", "我摔東西"):  # 編號、風險語句、情緒
        hook.respond(text, [], None)
    assert [(r["event"], r["suds"], r["mode"]) for r in logs] == [
        ("service", 8, "DBT"), ("risk", 8, "DBT"), ("support", 8, "DBT")]
    result["self_harm"] = True  # 含編號的訊息也會做模型風險判斷
    assert "1925" in hook.respond("INV-1001 不用查了", [], None)[0]


def test_service_never_lowers_mode(fake):
    fake[1].update(topic="service", suds=0, signals=[], mode="CBT")
    state = {"mode": "DBT", "low": 1}
    for _ in range(3):
        _, state = hook.respond("APT-5001 哪天", [], state)
    assert state["mode"] == "DBT" and state["low"] == 1


def test_model_failure_uses_nearest_case(fake, monkeypatch):
    def broken(*_):
        raise RuntimeError("model down")
    monkeypatch.setattr(a, "assess", broken)
    monkeypatch.setattr(a, "search_cases", lambda t: [
        {"case_id": "A01", "score": 0.9, "suds_level": 8, "signals": "impulse"}])
    reply, state = hook.respond("我摔東西", [], None)
    assert reply is None and (state["suds"], state["mode"]) == (8, "DBT")
    monkeypatch.setattr(a, "search_cases", broken)
    assert "1925" in hook.respond("我不想活了", [], None)[0]  # 全部故障仍給求助資訊


def test_slow_assessment_does_not_block_risk_reply(fake, monkeypatch):
    monkeypatch.setattr(hook, "RISK_WAIT", 0.05)
    monkeypatch.setattr(a, "assess", lambda *x: __import__("time").sleep(0.3) or dict(fake[1]))
    reply, state = hook.respond("我不想活了", [], None)
    assert "1925" in reply and state == {"risk": True}
    __import__("time").sleep(0.5)  # 等背景評估寫完，才不會在還原後寫進正式紀錄
    assert fake[0][-1]["event"] == "risk"


def test_reply_failure_keeps_assessment(fake, monkeypatch):
    monkeypatch.setattr(hook, "generate", lambda *x: {"strategy": "停一停", "reply": ""})
    reply, state = hook.respond("我摔東西", [], None)
    assert reply is None and state["mode"] == "DBT" and fake[0][-1]["suds"] == 8


@pytest.mark.parametrize("text,topic", [
    ("我必須讓每個人都滿意，一定不能出錯", "support"), ("我一定要準時掛號嗎", "service"), ("網頁一直打不開", "service")])
def test_rigid_demand_is_not_service(text, topic, monkeypatch):
    monkeypatch.setattr(a, "chat_json", lambda *x, **k: {"topic": "service", "self_harm": False, "signals": [], "suds": 4})
    assert a.assess(text)["topic"] == topic


def test_retry_on_simplified(monkeypatch):
    replies = iter(["你现在感觉如何？", "你現在感覺如何？"])
    monkeypatch.setattr(a, "chat_json", lambda *x, **k: {"strategy": "停一停", "reply": next(replies)})
    assert hook.generate("嗨", [], {"suds": 8, "signals": [], "mode": "DBT"})["reply"] == "你現在感覺如何？"


def test_search_failure_still_replies(fake, monkeypatch):
    def broken(_):
        raise RuntimeError("qdrant down")
    monkeypatch.setattr(a, "search_cases", broken)
    assert hook.respond("我摔東西", [], None)[0] == "回覆"
