"""協調員：含編號的問題由程式決定必查哪幾位專家。不需要 Ollama 或其他服務。"""
import asyncio
from types import SimpleNamespace as NS

import pytest

from coordinator_agent import agent as c

BOTH = {"compliance", "privacy"}


@pytest.mark.parametrize("question,domains", [
    ("掛號 APT-5002 為什麼還沒確認？費用繳了沒？", BOTH), ("apt-5001 哪一天看診？總共多少錢？", BOTH),
    ("掛號 APT-5002 的費用是多少？", {"compliance"}), ("我的收據 INV-1001 繳費狀態是什麼？", {"compliance"}),
    ("APT-5001 是哪一天、哪個診間？", {"privacy"}), ("INV-1001 是什麼時候繳費的？", {"compliance"}),
    ("病歷複製本要多少錢？", set()), ("APT-5001 我可以帶家人嗎？", set())])
def test_lookups(question, domains):
    assert set(c.lookups(question)) == domains


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(name):
        async def run_async(*, args, tool_context):
            seen.append((name, args["request"]))
            return f"{name} 的答案"
        return NS(name=name, run_async=run_async)
    monkeypatch.setattr(c, "TOOLS", {d: fake(t.name) for d, t in c.TOOLS.items()})
    return seen


def ask(question, domain, state, request="模型整理的問題"):
    context = NS(user_content=NS(parts=[NS(text=question)]), state=state)
    return asyncio.run(c.pass_original_question(c.TOOLS[domain], {"request": request}, context))


def test_both_experts_are_asked_once(calls):
    state, question = {}, "掛號 APT-5002 為什麼還沒確認？費用繳了沒？"
    first = ask(question, "privacy", state)
    assert set(first) == {"appointment_agent", "billing_agent"} and len(calls) == 2
    assert all("APT-5002" in request for _, request in calls)
    assert ask(question, "compliance", state) == first and len(calls) == 2  # 模型又呼叫另一位時不重查


def test_single_expert(calls):
    question = "掛號 APT-5002 的費用是多少？"
    assert ask(question, "compliance", {}) is None and not calls  # 選對了就照原流程
    assert set(ask(question, "privacy", {})) == {"billing_agent"}  # 選錯就改查收費專家


def test_system_question_keeps_model_call(calls):
    answers = ask("APT-5002 費用繳了沒？健保卡也讀不到", "security", {})
    assert set(answers) == {"billing_agent", "tech_support_agent"}
