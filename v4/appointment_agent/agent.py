"""掛號看診代理人（Appointment Agent）— 以 A2A 對外提供服務，埠號 8002。"""
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, PORTS
from slm import build_agent

# 模擬資料庫（全部為虛構資料，不含任何病人個資）
_APPOINTMENTS = {
    "APT-5001": {"department": "心臟內科", "doctor": "甲醫師", "date": "2026-12-28 上午診",
                 "room": "203 診", "queue_no": 12, "status": "已掛號"},
    "APT-5002": {"department": "健康檢查中心", "service": "自費健康檢查", "date": "2027-01-05 上午",
                 "status": "待繳費（預約尚未確認）"},
    "APT-5003": {"department": "家庭醫學科", "doctor": "乙醫師", "date": "2026-12-15 下午診",
                 "status": "已看診完成"},
}


def get_appointment_status(appointment_id: str) -> dict:
    """依掛號編號查詢看診科別、時間、診間、看診序號與狀態。

    Args:
        appointment_id: 掛號編號，例如 APT-5001。
    """
    a = _APPOINTMENTS.get(appointment_id.upper())
    return {"status": "success", "appointment": {"appointment_id": appointment_id.upper(), **a}} \
        if a else {"status": "error", "message": f"找不到掛號紀錄 {appointment_id}"}


# 專屬 SLM 設定見 configs/order.yaml（模型、提示詞、規則、輸出格式、知識庫）
root_agent = build_agent("appointment", [get_appointment_status])

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["appointment"])
