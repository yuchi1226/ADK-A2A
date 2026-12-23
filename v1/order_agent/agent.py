"""訂單代理人（Order Agent）— 以 A2A 對外提供服務，埠號 8002。"""
from google.adk.agents import Agent
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, MODEL, PORTS

_ORDERS = {
    "ORD-5001": {"item": "智慧型藍牙喇叭", "status": "已出貨", "carrier": "黑貓宅急便",
                 "tracking": "TC123456789", "eta": "2026-12-23"},
    "ORD-5002": {"item": "無線降噪耳機", "status": "待付款", "eta": None},
    "ORD-5003": {"item": "智慧手錶", "status": "已送達", "delivered_at": "2026-12-15"},
}


def get_order_status(order_id: str) -> dict:
    """依訂單編號查詢訂單內容與狀態（含物流資訊）。

    Args:
        order_id: 訂單編號，例如 ORD-5001。
    """
    o = _ORDERS.get(order_id.upper())
    return {"status": "success", "order": {"order_id": order_id.upper(), **o}} \
        if o else {"status": "error", "message": f"找不到訂單 {order_id}"}


root_agent = Agent(
    name="order_agent",
    model=MODEL,
    description="負責訂單查詢、訂單狀態、出貨與物流追蹤。",
    instruction=(
        "你是訂單客服專員。僅處理訂單、出貨、物流問題，使用工具查詢後以繁體中文簡潔回覆。"
        "查無資料時如實說明，不可捏造。帳單金額或裝置故障不在你的範圍。"
    ),
    tools=[get_order_status],
)

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["order"])
