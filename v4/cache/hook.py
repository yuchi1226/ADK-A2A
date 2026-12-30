"""把快取掛到 ADK Agent。任何快取錯誤都只會略過快取，不影響原本流程。"""
import re
import time

from google.adk.models.llm_response import LlmResponse
from google.genai import types

import tracelog
from cache import guard, settings
from cache.engine import Cache
from rag import store as rag_store
from rag.tools import SOURCES_KEY

FOLDERS = {"billing": "billing_agent", "appointment": "appointment_agent", "tech": "tech_support_agent"}
LAYERS = {"exact-qa": "審核 Q&A", "qa": "審核 Q&A", "exact": "精確快取", "semantic": "語意快取"}
_TOOLS = "temp:cache_tools"      # 本回合呼叫過的工具與是否成功
_CHECKED = "temp:cache_checked"  # 本回合是否已查過快取
_PREFETCH = "temp:cache_prefetch"  # 本回合由程式先檢索的結果 [工具名稱, 參數, 回應]


def _text(content) -> str:
    return "".join(p.text or "" for p in (content.parts or [])) if content else ""


def _question(ctx) -> str:
    return _text(ctx.user_content).strip()


def _has_history(ctx) -> bool:
    return any(e.author == "user" and e.invocation_id != ctx.invocation_id and _text(e.content)
               for e in ctx.session.events)


def cacheable_tools(domain: str) -> set[str]:
    """只有這些工具的結果與個人無關。其他工具（查費用、查掛號）一律不快取。"""
    return {f"search_{domain}_docs", f"list_{domain}_docs", f"read_{domain}_pdf_page", "search_knowledge_base"}


def attach_cache(agent, name: str, cfg: dict, model_id: str):
    kb = cfg["knowledge"]
    cache = Cache(name, FOLDERS[name], model_id, kb["domain"], kb["top_k"], kb["min_score"])
    guard_callback = agent.after_model_callback
    allowed = cacheable_tools(kb["domain"])
    kb_tool = next((t for t in agent.tools if getattr(t, "__name__", "") == "search_knowledge_base"), None)

    def trace(ctx, stage, data, kind="execution", ms=None, system=None):
        run_id = tracelog.metadata(ctx).get("run_id") or getattr(ctx, "invocation_id", None)
        tracelog.step(stage, data, kind, ms, run_id, FOLDERS[name], system)

    def prefetch(ctx, question, docs=True):
        """未命中時由程式先檢索，不依賴模型是否記得呼叫工具；沒有檢索結果的答案不會存入快取。

        docs=False：只查排解文章，不查法規。
        """
        start = time.perf_counter()
        name, args, result = f"search_{kb['domain']}_docs", {"query": question}, None
        if kb_tool:  # 技術排解文章有對應關鍵字時優先使用
            r = kb_tool(question)
            if "note" not in r:
                name, args, result = "search_knowledge_base", {"keyword": question}, r
        if result is None and not docs:
            return
        if result is None:
            hits = rag_store.search(kb["domain"], question, kb["top_k"], kb["min_score"])
            if not hits:
                return
            result = {"status": "success", "passages": hits}
            refs = [f"{h['file']} 第{h['page']}頁 {h['article']}".strip() for h in hits]
            ctx.state[SOURCES_KEY] = list(dict.fromkeys(refs))
        ctx.state[_TOOLS] = [[name, True]]
        ctx.state[_PREFETCH] = [name, args, result]
        cache.log("retrieved", tool=name, ms=round((time.perf_counter() - start) * 1000))
        trace(ctx, "retrieval", {"tool": name, "args": args, "result": result}, ms=(time.perf_counter() - start) * 1000)

    def inject(ctx, llm_request):
        """把先檢索的結果以「已呼叫過工具」的形式放在使用者問題之後。"""
        if not ctx.state.get(_PREFETCH):
            return
        name, args, result = ctx.state[_PREFETCH]
        llm_request.contents[1:1] = [
            types.Content(role="model", parts=[types.Part(
                function_call=types.FunctionCall(id="prefetch", name=name, args=args))]),
            types.Content(role="user", parts=[types.Part(
                function_response=types.FunctionResponse(id="prefetch", name=name, response=result))]),
        ]

    def before_model(callback_context, llm_request):
        opened(callback_context)
        answer = check_cache(callback_context, llm_request)
        if answer is None:
            requested(callback_context, llm_request)
        else:
            done(callback_context, _text(answer.content))
        return answer

    @tracelog.safe
    def opened(ctx):
        if not ctx.state.get(_CHECKED) and not tracelog.metadata(ctx).get("run_id"):  # 沒有經過協調員，直接詢問專家
            tracelog.begin(ctx.invocation_id, _question(ctx), ctx.session.id, ctx.user_id, "direct", FOLDERS[name])

    @tracelog.safe
    def requested(ctx, llm_request):
        data, system = tracelog.llm_request(llm_request)
        trace(ctx, "model_request", data, "model_call", system=system)
        ctx.state["temp:trace_ms"] = tracelog.timer()

    @tracelog.safe
    def responded(ctx, llm_response):
        start = ctx.state.get("temp:trace_ms")
        trace(ctx, "model_response", tracelog.llm_response(llm_response), "model_call", start and tracelog.timer() - start)

    @tracelog.safe
    def done(ctx, answer):
        trace(ctx, "answer", {"answer": answer, "sources": ctx.state.get(SOURCES_KEY) or []})
        if not tracelog.metadata(ctx).get("run_id"):
            tracelog.finish(answer, "service", ctx.invocation_id)

    def check_cache(callback_context, llm_request):
        try:
            if settings.mode() == "off":
                return None
            if callback_context.state.get(_CHECKED):
                inject(callback_context, llm_request)  # 同一回合再次呼叫模型時，仍帶著檢索結果
                return None
            callback_context.state[_CHECKED] = True
            question = _question(callback_context)
            reason = guard.bypass_reason(question) or ("有前文" if _has_history(callback_context) else None)
            if reason:
                cache.log("bypass", reason=reason)  # 不記錄問句，避免個資落檔
                trace(callback_context, "cache", {"question": question, "result": "不使用快取", "reason": reason})
                prefetch(callback_context, question, docs=False)  # 不能快取的問題仍先查排解文章，避免模型憑空編步驟
                inject(callback_context, llm_request)
                return None
            hit = cache.lookup(question)
            serve = settings.mode() == "on"
            trace(callback_context, "cache", {"question": question, "result": "命中" if hit else "未命中", "served": bool(hit and serve), **(hit or {})})
            if not (hit and serve):
                prefetch(callback_context, question)
                inject(callback_context, llm_request)
            if not hit:
                return None
            cache.log("hit" if serve else "shadow_hit", layer=hit["layer"], question=question,
                      matched=hit["matched"], score=hit["score"], id=hit["id"], candidates=hit["candidates"])
            if not serve:
                return None
            note = f"（快取回覆：{LAYERS[hit['layer']]}，建立/審核日期 {hit['created'] or '未填'}）"
            return LlmResponse(content=types.Content(
                role="model", parts=[types.Part(text=f"{hit['answer']}\n\n{note}")]))
        except Exception as e:
            cache.log("error", stage="lookup", error=repr(e))
            return None

    def after_tool(tool, args, tool_context, tool_response):
        ok = isinstance(tool_response, dict) and tool_response.get("status") == "success"
        trace(tool_context, "tool", {"tool": tool.name, "args": args, "result": tool_response, "ok": ok})
        tool_context.state[_TOOLS] = (tool_context.state.get(_TOOLS) or []) + [[tool.name, ok]]
        return None

    def after_model(callback_context, llm_response):
        responded(callback_context, llm_response)  # 先記下模型的原始輸出，再做輸出檢查
        changed = guard_callback(callback_context, llm_response)
        final = changed or llm_response
        if final.content and not final.partial and not any(p.function_call for p in final.content.parts or []):
            done(callback_context, _text(final.content))
        try:
            _maybe_save(callback_context, changed or llm_response)
        except Exception as e:
            cache.log("error", stage="save", error=repr(e))
        return changed

    def _maybe_save(ctx, resp):
        parts = resp.content.parts if resp.content else None
        if (settings.mode() == "off" or not parts or resp.partial or resp.error_code
                or any(p.function_call for p in parts)):
            return
        answer = "".join(p.text for p in parts if p.text and not p.thought)
        question = _question(ctx)
        called = ctx.state.get(_TOOLS) or []
        reason = (guard.bypass_reason(question) and "問題不可快取"
                  or (_has_history(ctx) and "有前文")
                  or (not answer and "沒有文字回覆")
                  or (not called and "未呼叫工具")
                  or (any(t not in allowed for t, _ in called) and "使用了業務資料工具")
                  or (any(not ok for _, ok in called) and "工具失敗或查無資料")
                  or (any(h not in answer for h in cfg["required_headings"]) and "回覆缺少欄位")
                  or (str(resp.finish_reason or "").endswith("MAX_TOKENS") and "回覆被截斷"))
        if reason:
            cache.log("not_saved", reason=reason, tools=[t for t, _ in called])
            return
        refs = []
        for s in ctx.state.get(SOURCES_KEY) or []:  # 「檔名 第N頁 第X條」
            m = re.match(r"(.+?\.pdf) 第\d+頁 ?(.*)", s)
            if m:
                refs.append({"file": m.group(1), "article": m.group(2)})
        cache.save(question, answer, refs)

    agent.before_model_callback = before_model
    agent.after_tool_callback = after_tool
    agent.after_model_callback = after_model
    return agent
