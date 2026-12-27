"""醫療費用代理人（Billing Agent）— 以 A2A 對外提供服務，埠號 8001。"""
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, PORTS
from slm import build_agent

# 模擬資料庫（全部為虛構資料；實務上請改接院內批價系統並先做身分驗證）
_INVOICES = {
    "INV-1001": {"appointment_id": "APT-5001", "items": {"掛號費": 150, "健保部分負擔": 420},
                 "amount": 570, "currency": "TWD", "status": "已繳費",
                 "paid_by": "信用卡 ****1234", "paid_at": "2026-12-01"},
    "INV-1002": {"appointment_id": "APT-5002", "items": {"自費健康檢查": 3500},
                 "amount": 3500, "currency": "TWD", "status": "逾期未繳", "due_date": "2026-12-10"},
}


def get_invoice(invoice_id: str) -> dict:
    """依收據編號查詢醫療費用明細與繳費狀態。

    Args:
        invoice_id: 收據編號，例如 INV-1001。
    """
    inv = _INVOICES.get(invoice_id.upper())
    return {"status": "success", "invoice": {"invoice_id": invoice_id.upper(), **inv}} \
        if inv else {"status": "error", "message": f"找不到收據 {invoice_id}"}


def get_invoice_by_appointment(appointment_id: str) -> dict:
    """依掛號編號查詢對應的醫療費用（跨代理人協作時常用）。

    Args:
        appointment_id: 掛號編號，例如 APT-5001。
    """
    for iid, inv in _INVOICES.items():
        if inv["appointment_id"] == appointment_id.upper():
            return {"status": "success", "invoice": {"invoice_id": iid, **inv}}
    return {"status": "error", "message": f"找不到掛號 {appointment_id} 的費用資料"}


# 專屬 SLM 設定見 configs/billing.yaml（模型、提示詞、規則、輸出格式、知識庫）
root_agent = build_agent("billing", [get_invoice, get_invoice_by_appointment])

# A2A 應用（Starlette ASGI app），自動產生 Agent Card
a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["billing"])
