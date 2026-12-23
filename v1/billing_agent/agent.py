"""帳單代理人（Billing Agent）— 以 A2A 對外提供服務，埠號 8001。"""
from google.adk.agents import Agent
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, MODEL, PORTS

# 模擬資料庫（實務上請改為真實 DB / API）
_INVOICES = {
    "INV-1001": {"order_id": "ORD-5001", "amount": 1200, "currency": "TWD",
                 "status": "已付款", "paid_by": "信用卡 ****1234", "paid_at": "2026-12-01"},
    "INV-1002": {"order_id": "ORD-5002", "amount": 3500, "currency": "TWD",
                 "status": "逾期未付", "due_date": "2026-12-10"},
}


def get_invoice(invoice_id: str) -> dict:
    """依帳單編號查詢帳單內容與付款狀態。

    Args:
        invoice_id: 帳單編號，例如 INV-1001。
    """
    inv = _INVOICES.get(invoice_id.upper())
    return {"status": "success", "invoice": {"invoice_id": invoice_id.upper(), **inv}} \
        if inv else {"status": "error", "message": f"找不到帳單 {invoice_id}"}


def get_invoice_by_order(order_id: str) -> dict:
    """依訂單編號查詢對應的帳單（跨代理人協作時常用）。

    Args:
        order_id: 訂單編號，例如 ORD-5001。
    """
    for iid, inv in _INVOICES.items():
        if inv["order_id"] == order_id.upper():
            return {"status": "success", "invoice": {"invoice_id": iid, **inv}}
    return {"status": "error", "message": f"找不到訂單 {order_id} 的帳單"}


root_agent = Agent(
    name="billing_agent",
    model=MODEL,
    description="負責帳單查詢、付款資訊、逾期與退款等帳務問題。",
    instruction=(
        "你是帳單客服專員。僅處理帳單、付款、帳務問題，使用工具查詢後以繁體中文簡潔回覆。"
        "查無資料時如實說明，不可捏造。若問題屬於訂單物流或技術故障，請說明不在你的範圍。"
    ),
    tools=[get_invoice, get_invoice_by_order],
)

# A2A 應用（Starlette ASGI app），自動產生 Agent Card
a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["billing"])
