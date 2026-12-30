"""技術專家：不能快取的問題也要先查排解文章，不靠模型記得呼叫工具。不需要 Ollama 或其他服務。"""
from types import SimpleNamespace as NS

import pytest

from cache import hook


def search_knowledge_base(keyword):
    if "健保卡" in keyword:
        return {"status": "success", "solutions": {"健保卡": "1) 擦拭晶片"}}
    return {"status": "success", "note": "無精確比對", "solutions": {}}


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(hook, "Cache", lambda *x: NS(log=lambda *a, **k: None, lookup=None, save=None))
    monkeypatch.setattr(hook.settings, "mode", lambda: "on")
    monkeypatch.setattr(hook.rag_store, "search", lambda *x: pytest.fail("不應檢索法規"))
    agent = NS(tools=[search_knowledge_base], after_model_callback=None)
    hook.attach_cache(agent, "tech", {"knowledge": {"domain": "security", "top_k": 4, "min_score": 0.35}}, "m")

    def go(text):
        content = NS(parts=[NS(text=text)])
        ctx = NS(user_content=content, state={}, session=NS(events=[]), invocation_id="1")
        request = NS(contents=[content])
        assert agent.before_model_callback(ctx, request) is None
        return request.contents
    return go


def test_uncacheable_question_gets_article(run):
    contents = run("我今天插健保卡讀不到")  # 「今天」不能快取
    assert len(contents) == 3
    assert contents[2].parts[0].function_response.response["solutions"] == {"健保卡": "1) 擦拭晶片"}


def test_no_article_leaves_request_unchanged(run):
    assert len(run("今天系統當掉了")) == 1
