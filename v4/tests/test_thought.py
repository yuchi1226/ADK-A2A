"""想法辨識與提問進度測試（不需要 Ollama 或 Qdrant）。執行：python -m pytest tests"""
import json
import re

import pytest

from suds import assess as a
from suds import hook
from suds import thought

NONE = {"harm": False, "theme": "無", "thought": "", "pattern": "無", "event": "", "feeling": ""}
MIND = {**NONE, "thought": "他一定討厭我", "pattern": "讀心", "event": "他沒回訊息", "theme": "我不被喜愛"}
MUST = {**NONE, "thought": "我一定不能出錯", "pattern": "應該句", "event": "報告被退回"}


@pytest.fixture
def talk(monkeypatch):
    """可逐輪指定評估、辨識與回應判斷的對話；記錄每輪傳給生成步驟的內容與紀錄。"""
    class Talk:
        state, logs, plans = None, [], []
        suds, signals, found, answer, event = 4, [], NONE, "回答了", "同一件事"

        def say(self, text="一般訊息", **k):
            for key, value in k.items():
                setattr(self, key, value)
            reply, self.state = hook.respond(text, [], self.state)
            json.dumps(self.state)  # 對話狀態必須能序列化
            self.route = self.logs[-1].get("route")
            return reply
    t = Talk()
    t.logs, t.plans = [], []

    def generate(text, history, r):
        t.plans.append(r)
        return {"strategy": "測試", "reply": "我聽到了。" + (r["question"]["ask"] if r["question"] else "")}
    monkeypatch.setattr(hook, "log", lambda **k: t.logs.append(k))
    monkeypatch.setattr(a, "search_cases", lambda x: [])
    monkeypatch.setattr(a, "assess", lambda *x: {"topic": "support", "self_harm": False, "signals": t.signals,
                                                 "suds": t.suds, "mode": a.decide_mode(t.suds, t.signals)})
    monkeypatch.setattr(hook, "generate", generate)
    monkeypatch.setattr(thought, "identify", lambda x: dict(t.found))
    monkeypatch.setattr(thought, "follow", lambda x, s, f: {"event": t.event, "answer": t.answer})
    return t


@pytest.mark.parametrize("text,kind", [
    ("他昨天打了我", "harm"), ("先生常常對我大吼", "harm"), ("同學一直在群組罵我", "harm"), ("我被同事排擠", "harm"),
    ("爸爸上週過世了", "grief"), ("狗狗昨天走了", "grief"),
    ("他打電話給我", None), ("他打我手機沒接到", None), ("昨天被主管唸了兩句", None), ("朋友走了之後我去洗碗", None),
    ("我累死了", None)])
def test_guard(text, kind):
    assert thought.guard(text) == kind


def test_quote_must_come_from_message():
    text = "考試沒過，我真的是個失敗者。"
    assert thought._quote("我真的是個失敗者。", text) == "我真的是個失敗者"
    assert thought._quote("我是個失敗者", text) == "我真的是個失敗者"  # 少抄字時改用原文
    assert thought._quote("沒有人會愛我", text) == ""


def test_identify_drops_invented_quote(monkeypatch):
    answers = iter([{"act": "", "harm": True, "theme": "我做不到"},  # 說不出傷害行為就不算
                    {"thought": "沒有人會愛我", "pattern": "過度類化", "event": ""}])
    monkeypatch.setattr(a, "chat_json", lambda *x, **k: next(answers))
    r = thought.identify("今天加班好累")
    assert (r["harm"], r["pattern"], r["theme"], r["feeling"]) == (False, "無", "無", "好累")


@pytest.mark.parametrize("suds,signals", [(3, []), (6, []), (9, ["impulse"])])
def test_harm_and_grief_come_first(talk, suds, signals):
    reply = talk.say("他昨天打了我，一定是我不好", suds=suds, signals=signals, found=MIND)
    assert talk.route == "harm" and "113" in reply and not talk.plans[-1]["question"]
    later = talk.say("也許是我太敏感", suds=0, signals=[])  # 同一段對話之後也不質疑想法
    assert "113" not in later
    assert not talk.plans[-1]["question"] and "abcde" not in talk.state


def test_model_harm(talk):
    assert "113" in talk.say(found={**NONE, "harm": True})


def test_grief_has_no_question_plan(talk):
    talk.say("外婆過世了，都是我的錯", found=MIND)
    assert talk.route == "grief" and "陪伴哀傷" in talk.plans[-1]["options"]


def test_high_suds_skips_identification(talk, monkeypatch):
    monkeypatch.setattr(thought, "identify", lambda x: pytest.fail("7 分以上不應辨識想法"))
    talk.say(suds=7)
    assert talk.route == "stabilise"


def test_socratic_steps_and_summary(talk):
    talk.say(found=MIND)
    assert (talk.route, talk.logs[-1]["step"]) == ("socratic", 2)  # 已說出事件與想法，直接找依據
    talk.say(found=NONE)
    talk.say()
    assert talk.logs[-1]["step"] == 4
    talk.say()
    assert talk.route == "summary" and talk.state["question"] == ""  # 連問三輪後先整理
    talk.say()
    assert (talk.route, talk.logs[-1]["step"]) == ("socratic", 5)  # 接續未完成的步驟，不重複
    talk.say()
    assert talk.route == "summary"
    talk.say()
    assert talk.route == "support"


@pytest.mark.parametrize("text,confirm,answer", [
    ("可能是他最近比較忙", "", "回答了"), ("我不想談這個了", "", "不想談"), ("算了，講這些也沒用", "", "不想談"),
    ("想不出來", "", "不清楚"), ("沒有，他就是討厭我", "", "回答了"), ("不是，我沒有這種感覺", "我不被喜愛", "否認"),
    ("不知道，可能吧", "我不被喜愛", "不清楚"), ("對，好像是", "我不被喜愛", "回答了")])
def test_follow_reads_answer(text, confirm, answer):
    state = {"abcde": {"A": "", "B": "他討厭我"}, "confirm": confirm}
    assert thought.follow(text, state, NONE) == {"event": "同一件事", "answer": answer}  # 沒提到事件就不呼叫模型


def test_unclear_answer_rephrases_once(talk):
    talk.say(found=MIND)
    first = talk.plans[-1]["question"]["ask"]
    talk.say(found=NONE, answer="不清楚")
    assert talk.logs[-1]["step"] == 2 and talk.plans[-1]["question"]["ask"] != first
    talk.say()
    assert talk.logs[-1]["step"] == 3


def test_abcde_asks_missing_cell(talk):
    talk.say(found=MUST)
    assert talk.route == "abcde" and "感覺" in talk.plans[-1]["question"]["ask"]  # A、B 已有，缺 C
    talk.say("很焦慮", found=NONE)
    assert talk.state["abcde"]["C"] == "很焦慮" and talk.state["step"] == 4


def test_rising_suds_stops_questions(talk):
    talk.say(suds=2, found=MIND)
    talk.say(suds=3, found=NONE)
    assert talk.route == "stop" and not talk.plans[-1]["question"]


def test_signal_or_mode_change_pauses_and_resumes(talk):
    talk.say(suds=3, found=MIND)
    talk.say(suds=3, signals=["impulse"], found=NONE)
    assert talk.route == "stabilise" and talk.state["question"] == ""
    talk.say(signals=[])
    talk.say()
    assert (talk.route, talk.logs[-1]["step"]) == ("socratic", 3)


def test_two_refusals_stop_until_new_event(talk):
    talk.say(found=MIND)
    talk.say(found=NONE, answer="不想談")
    assert talk.route == "support"
    talk.say(answer="回答了")
    assert talk.route == "socratic"
    talk.say(answer="不想談")
    assert talk.route == "stop"
    talk.say(answer="回答了")
    assert talk.route == "support" and not talk.plans[-1]["question"]
    talk.say(event="另一件事", found=MIND)
    assert talk.route == "socratic" and talk.state["declined"] == 0


def test_refusal_without_pending_question_counts(talk):
    talk.say(found=MIND)
    talk.say(found=NONE, answer="不想談")
    assert talk.route == "support"
    talk.say(found=NONE, answer="不想談")  # 上一輪沒有提問，連續第二次拒絕仍要停止
    assert talk.route == "stop" and not talk.plans[-1]["question"]


def test_belief_needs_three_mentions_and_two_events(talk):
    for _ in range(4):  # 同一件事說再多次也不觸發
        talk.say(found=MIND)
        assert talk.route != "belief"
    talk.say(event="另一件事")
    assert talk.route == "belief" and "我不被喜愛" not in talk.plans[-1]["question"]["ask"]
    talk.say(event="同一件事", answer="否認")
    assert "我不被喜愛" not in talk.state["themes"] and talk.route != "belief"
    talk.say(event="另一件事")
    assert talk.route != "belief"  # 否認後不再問


def test_identification_failure_means_no_thought(talk, monkeypatch):
    def broken(_):
        raise RuntimeError("model down")
    monkeypatch.setattr(thought, "identify", broken)
    assert talk.say() and talk.route == "support"


def test_short_message_searches_with_previous(talk, monkeypatch):
    seen = []
    monkeypatch.setattr(a, "search_cases", lambda x: seen.append(x) or [])
    history = ["患者：報告被主管退回", "助理：辛苦了。"]
    hook.evaluate("我不知道", history)
    hook.evaluate("我今天在公司又被主管唸了一頓", history)
    assert seen == ["報告被主管退回 我不知道", "我今天在公司又被主管唸了一頓"]


def test_log_has_no_patient_words(talk):
    talk.say("他沒回訊息，他一定討厭我", found=MIND)
    assert "討厭" not in str(talk.logs) and "回訊息" not in str(talk.logs)


def test_disabled_keeps_original_flow(talk, monkeypatch):
    monkeypatch.setitem(hook.CFG["thought"], "enabled", False)
    monkeypatch.setattr(hook, "generate", lambda t, h, r: {"strategy": "辨識想法", "reply": str("route" in r)})
    assert talk.say() == "False"


def _generate(monkeypatch, replies, **result):
    replies, calls = iter(replies), []

    def chat(*x, **k):
        calls.append(x[0])
        return {"strategy": "一起看想法", "reply": next(replies)}
    monkeypatch.setattr(a, "chat_json", chat)
    out = hook.generate("嗨", [], {"suds": 3, "signals": [], "mode": "CBT", **result})["reply"]
    return out, len(calls)


def test_reply_checks(monkeypatch):
    many = "聽起來很累。你還好嗎？要不要休息？"
    assert _generate(monkeypatch, ["辛苦了。你還好嗎？"]) == ("辛苦了。你還好嗎？", 1)
    assert _generate(monkeypatch, [many, "辛苦了。"]) == ("辛苦了。", 2)
    assert _generate(monkeypatch, [many, many]) == ("聽起來很累。要不要休息？", 2)  # 仍超過就由程式刪減
    assert _generate(monkeypatch, [many, many], route="summary") == ("聽起來很累。", 2)
    assert _generate(monkeypatch, ["這是認知扭曲。"] * 3) == (hook.CFG["fallback_reply"], 3)
    question = {"aim": "", "ask": "哪裡不太符合？"}  # 指定的問句由程式接上，模型自己寫的問句會刪去
    assert _generate(monkeypatch, ["我聽到了。"], route="socratic", question=question) == ("我聽到了。哪裡不太符合？", 1)
    assert _generate(monkeypatch, [many, many], route="socratic", question=question)[0] == "聽起來很累。哪裡不太符合？"


def test_repeated_question_is_removed(monkeypatch):
    monkeypatch.setattr(a, "chat_json", lambda *x, **k: {"strategy": "x", "reply": "辛苦了。你今天想先做什麼呢？"})
    history = ["患者：好累", "助理：慢慢來。你今天想先做什麼？"]
    assert hook.generate("嗯", history, {"suds": 3, "signals": [], "mode": "CBT"})["reply"] == "辛苦了。"


def test_prompt_has_no_leftover_fields(monkeypatch):
    seen = []
    monkeypatch.setattr(a, "chat_json", lambda s, *x, **k: seen.append(s) or {"strategy": "x", "reply": "好。"})
    hook.generate("嗨", [], {"suds": 3, "signals": [], "mode": "CBT"})
    hook.generate("嗨", [], {"suds": 3, "signals": [], "mode": "CBT", "question": {"aim": "", "ask": "好嗎？"}})
    assert len(seen) == 2 and not any(re.search(r"\{\w+\}", s) for s in seen)
