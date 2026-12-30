"""協調代理人（Coordinator Agent）— 以 A2A 連接三個專家，並自身也以 A2A 對外服務（埠號 8000）。

作法：以 RemoteA2aAgent 代表遠端專家，再用 AgentTool 包成「工具」。
好處：Coordinator 可在同一輪對話中呼叫多個專家（跨 Agent 協作），並整合為單一回覆；
      若改用 sub_agents 轉移（transfer）則控制權會被移交，無法整合多個回覆。
"""
import asyncio
import re

from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.tools.agent_tool import AgentTool
from google.adk.a2a.utils.agent_to_a2a import to_a2a

import tracelog
from cache import guard, qa, version
from common import HOST, MODEL, PORTS, card_url
from suds.hook import before_agent


def run_metadata(ctx, message):
    """把這則訊息的識別碼帶給專家，四個服務的紀錄才能串在一起。"""
    return {"run_id": ctx.session.state.get("temp:run_id")}


billing = RemoteA2aAgent(
    name="billing_agent",
    description="醫療費用、繳費狀態、收據，以及醫療法問題：病歷保存年限、病歷內容、病歷複製本、轉院調病歷、診斷書、向醫師詢問病情與用藥說明、醫院對公司、學校或家人的病情保密。查費用時需包含收據或掛號編號。",
    agent_card=card_url("billing"),
    a2a_request_meta_provider=run_metadata,
)
appointment = RemoteA2aAgent(
    name="appointment_agent",
    description="掛號與看診進度，以及看診現場的隱私：叫號與候診名單、櫃台說話被旁人聽到、診間或諮商室隔音、陪同者與實習學生在場、錄音錄影、性騷擾申訴。查掛號時需包含掛號編號。",
    agent_card=card_url("appointment"),
    a2a_request_meta_provider=run_metadata,
)
tech = RemoteA2aAgent(
    name="tech_support_agent",
    description="健保卡讀卡、掛號系統登入、視訊看診等疑難排解，以及電子病歷的資訊安全：外洩、查閱紀錄、銷毀、跨院交換。一般病歷保存幾年不屬於此專家。",
    agent_card=card_url("tech"),
    a2a_request_meta_provider=run_metadata,
)


TOOLS = {"compliance": AgentTool(agent=billing), "privacy": AgentTool(agent=appointment), "security": AgentTool(agent=tech)}


def approved_tool(question):
    """問句與某筆已核可 Q&A 相同時，回傳該領域的專家工具；否則 None。"""
    key = guard.normalize(question)
    for domain, tool in TOOLS.items():
        manifest = version.load_manifest(domain)
        if manifest and any(guard.normalize(v) == key for i in qa.usable(domain, manifest) for v in i["questions"]):
            return tool
    return None


_CODE = re.compile(r"(?:INV|APT)-?\d+", re.I)
_FEE = re.compile(r"費用|繳費|繳了|繳清|繳錢|已繳|未繳|沒繳|付款|付費|付了|付清|收據|欠費|欠款|金額|帳單|多少錢")
_VISIT = re.compile(r"確認|預約|診間|看診|序號|進度|改期|取消|幾點|幾號|哪(一)?天|哪(一)?科|什麼時候|時間|日期")


def lookups(question):
    """依編號與用詞決定必查的專家：{領域: 要問的內容}。分開提問，專家才不會代答別人的範圍。"""
    codes = list(dict.fromkeys(c.upper() for c in _CODE.findall(question)))
    visits, plan = [c for c in codes if c.startswith("APT")], {}
    if codes and _FEE.search(question):
        plan["compliance"] = f"請查詢 {'、'.join(codes)} 的費用明細與繳費狀態。"
    if visits and _VISIT.search(question):
        plan["privacy"] = f"請查詢掛號 {'、'.join(visits)} 的科別、日期、診間與目前狀態。"
    return plan


async def run_lookups(plan, tool, args, tool_context):
    """一次查完必查的專家再交給模型整合，不靠模型記得呼叫第二位；同一則訊息只查一次。"""
    done = tool_context.state.get("temp:lookups")
    if done and tool.name in done:
        return done
    calls = {TOOLS[d].name: TOOLS[d].run_async(args={"request": q}, tool_context=tool_context) for d, q in plan.items()}
    if tool is TOOLS["security"]:  # 另外問到系統操作時，保留模型的呼叫
        calls[tool.name] = tool.run_async(args=args, tool_context=tool_context)
    answers = dict(zip(calls, await asyncio.gather(*calls.values())))
    tool_context.state["temp:lookups"] = answers
    return answers


async def pass_original_question(tool, args, tool_context):
    """知識題改傳使用者原句：模型改寫會讓快取對不到。含編號、追問等不快取的問題仍用協調員整理的 request。

    問句已有核可 Q&A，但模型選錯專家時，改呼叫正確的專家。
    """
    question = "".join(p.text or "" for p in (tool_context.user_content.parts or [])).strip()
    if "request" in args and guard.bypass_reason(question) is None:
        args["request"] = question
        right = approved_tool(question)
        if right and right.name != tool.name:
            tracelog.step("dispatch", {"model_chose": tool.name, "used": [right.name], "reason": "問句與已核可 Q&A 相同", "request": question},
                          run_id=getattr(tool_context, "invocation_id", None))
            return await right.run_async(args=args, tool_context=tool_context)
    plan = lookups(question)
    changed = plan and [TOOLS[d].name for d in plan] != [tool.name]
    tracelog.step("dispatch", {"model_chose": tool.name, "used": [TOOLS[d].name for d in plan] if changed else [tool.name],
                               "reason": "含編號，依用詞決定必查的專家" if changed else "採用模型的選擇",
                               "request": plan if changed else args.get("request")}, run_id=getattr(tool_context, "invocation_id", None))
    if changed:  # 模型只選對一位，或選錯專家
        return await run_lookups(plan, tool, args, tool_context)
    return None


@tracelog.safe
def trace_request(callback_context, llm_request):
    data, system = tracelog.llm_request(llm_request)
    tracelog.step("model_request", data, "model_call", run_id=callback_context.invocation_id, system=system)
    callback_context.state["temp:trace_ms"] = tracelog.timer()


@tracelog.safe
def trace_response(callback_context, llm_response):
    ctx, content = callback_context, llm_response.content
    tracelog.step("model_response", tracelog.llm_response(llm_response), "model_call",
                  tracelog.timer() - ctx.state["temp:trace_ms"], ctx.invocation_id)
    if content and not llm_response.partial and not any(p.function_call for p in content.parts or []):
        tracelog.finish("".join(p.text or "" for p in content.parts or [] if not p.thought), "service", ctx.invocation_id)


@tracelog.safe
def trace_tool(tool, args, tool_context, tool_response):
    tracelog.step("expert_answer", {"tool": tool.name, "args": args, "answer": tool_response}, run_id=tool_context.invocation_id)


root_agent = Agent(
    name="coordinator_agent",
    model=MODEL,
    description="醫院服務總機：判斷需求、分派給專家並整合回覆。",
    instruction=(
        "你是醫院服務協調員。流程：\n"
        "1. 若使用者描述胸痛、呼吸困難、大量出血、意識不清等緊急狀況，先請他立即撥打 119 或到急診，不要分派。\n"
        "2. 判斷問題涉及哪些領域（費用與醫療法規 / 掛號與病人隱私 / 資訊系統與電子病歷安全），可能同時涉及多個。"
        "病歷保存幾年、病情保密、診斷書屬醫療法，交給 billing_agent；診間與候診現場的隱私交給 appointment_agent。\n"
        "3. 呼叫對應專家工具，request 要寫清楚且自足（含編號、要問什麼）。\n"
        "4. 若問題之間有依賴（例如先查掛號再查其費用），依序呼叫並把前一個結果帶入下一個。\n"
        "5. 整合專家結果，每位專家回答的重點都要寫進回覆，以繁體中文給出單一回覆，註明來自哪位專家；引用的條號、點次與出處要保留。\n"
        "6. 不做診斷、不建議用藥；不要捏造專家未提供的資訊。"
    ),
    tools=list(TOOLS.values()),
    before_agent_callback=before_agent,  # 情緒困擾先評估並回覆（SUDS_MODE=on），服務問題照原流程
    before_tool_callback=pass_original_question,
    before_model_callback=trace_request,  # 以下三個只寫可追溯紀錄，不改變內容
    after_model_callback=trace_response,
    after_tool_callback=trace_tool,
)

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["coordinator"])
