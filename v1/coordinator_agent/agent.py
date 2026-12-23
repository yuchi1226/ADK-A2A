"""協調代理人（Coordinator Agent）— 以 A2A 連接三個專家，並自身也以 A2A 對外服務（埠號 8000）。

作法：以 RemoteA2aAgent 代表遠端專家，再用 AgentTool 包成「工具」。
好處：Coordinator 可在同一輪對話中呼叫多個專家（跨 Agent 協作），並整合為單一回覆；
      若改用 sub_agents 轉移（transfer）則控制權會被移交，無法整合多個回覆。
"""
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.tools.agent_tool import AgentTool
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, MODEL, PORTS, card_url

billing = RemoteA2aAgent(
    name="billing_agent",
    description="帳單查詢、付款資訊、逾期與帳務問題。輸入需包含帳單或訂單編號。",
    agent_card=card_url("billing"),
)
order = RemoteA2aAgent(
    name="order_agent",
    description="訂單查詢、訂單狀態、出貨與物流追蹤。輸入需包含訂單編號。",
    agent_card=card_url("order"),
)
tech = RemoteA2aAgent(
    name="tech_support_agent",
    description="產品技術問題分析與疑難排解（藍牙、開機、韌體等）。",
    agent_card=card_url("tech"),
)

root_agent = Agent(
    name="coordinator_agent",
    model=MODEL,
    description="客服總機：判斷需求、分派給專家並整合回覆。",
    instruction=(
        "你是客服協調員。流程：\n"
        "1. 判斷使用者問題涉及哪些領域（帳單 / 訂單 / 技術支援），可能同時涉及多個。\n"
        "2. 呼叫對應專家工具，request 要寫清楚且自足（含編號、要問什麼）。\n"
        "3. 若問題之間有依賴（例如先查訂單再查其帳單），依序呼叫並把前一個結果帶入下一個。\n"
        "4. 整合所有專家的結果，以繁體中文給出單一、條理清楚的最終回覆，並註明資訊來自哪位專家。\n"
        "5. 一般寒暄可直接回答；不要捏造專家未提供的資訊。"
    ),
    tools=[AgentTool(agent=billing), AgentTool(agent=order), AgentTool(agent=tech)],
)

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["coordinator"])
