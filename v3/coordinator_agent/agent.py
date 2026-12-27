"""協調代理人（Coordinator Agent）— 以 A2A 連接三個專家，並自身也以 A2A 對外服務（埠號 8000）。

作法：以 RemoteA2aAgent 代表遠端專家，再用 AgentTool 包成「工具」。
好處：Coordinator 可在同一輪對話中呼叫多個專家（跨 Agent 協作），並整合為單一回覆；
      若改用 sub_agents 轉移（transfer）則控制權會被移交，無法整合多個回覆。
"""
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.tools.agent_tool import AgentTool
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from cache import guard, qa, version
from common import HOST, MODEL, PORTS, card_url
from suds.hook import before_agent

billing = RemoteA2aAgent(
    name="billing_agent",
    description="醫療費用、繳費狀態、收據，以及醫療法問題：病歷保存年限、病歷內容、病歷複製本、轉院調病歷、診斷書、向醫師詢問病情與用藥說明、醫院對公司、學校或家人的病情保密。查費用時需包含收據或掛號編號。",
    agent_card=card_url("billing"),
)
appointment = RemoteA2aAgent(
    name="appointment_agent",
    description="掛號與看診進度，以及看診現場的隱私：叫號與候診名單、櫃台說話被旁人聽到、診間或諮商室隔音、陪同者與實習學生在場、錄音錄影、性騷擾申訴。查掛號時需包含掛號編號。",
    agent_card=card_url("appointment"),
)
tech = RemoteA2aAgent(
    name="tech_support_agent",
    description="健保卡讀卡、掛號系統登入、視訊看診等疑難排解，以及電子病歷的資訊安全：外洩、查閱紀錄、銷毀、跨院交換。一般病歷保存幾年不屬於此專家。",
    agent_card=card_url("tech"),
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


async def pass_original_question(tool, args, tool_context):
    """知識題改傳使用者原句：模型改寫會讓快取對不到。含編號、追問等不快取的問題仍用協調員整理的 request。

    問句已有核可 Q&A，但模型選錯專家時，改呼叫正確的專家。
    """
    question = "".join(p.text or "" for p in (tool_context.user_content.parts or [])).strip()
    if "request" in args and guard.bypass_reason(question) is None:
        args["request"] = question
        right = approved_tool(question)
        if right and right.name != tool.name:
            return await right.run_async(args=args, tool_context=tool_context)
    return None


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
        "5. 整合專家結果，以繁體中文給出單一回覆，註明來自哪位專家；引用的條號、點次與出處要保留。\n"
        "6. 不做診斷、不建議用藥；不要捏造專家未提供的資訊。"
    ),
    tools=list(TOOLS.values()),
    before_agent_callback=before_agent,  # 情緒困擾先評估並回覆（SUDS_MODE=on），服務問題照原流程
    before_tool_callback=pass_original_question,
)

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["coordinator"])
