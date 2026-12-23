"""技術支援代理人（Technical Support Agent）— 以 A2A 對外提供服務，埠號 8003。"""
from google.adk.agents import Agent
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, MODEL, PORTS

_KB = {
    "藍牙": "1) 長按電源鍵 10 秒重置；2) 刪除手機中的舊配對紀錄；3) 重新進入配對模式；4) 更新韌體至最新版。",
    "無法開機": "1) 以原廠充電器充電 30 分鐘；2) 長按電源鍵 15 秒強制重啟；3) 仍失敗請申請維修。",
    "耳機": "1) 清潔耳塞與充電接點；2) 重置耳機；3) 更新韌體。",
}


_ALIASES = {"bluetooth": "藍牙", "bt": "藍牙", "喇叭": "藍牙",
            "power": "無法開機", "開機": "無法開機",
            "headphone": "耳機", "earphone": "耳機"}


def search_knowledge_base(keyword: str) -> dict:
    """搜尋技術支援知識庫。keyword 請用繁體中文短詞，例如「藍牙」、「無法開機」。

    Args:
        keyword: 問題關鍵字。
    """
    kw = keyword.lower()
    for alias, target in _ALIASES.items():
        if alias in kw:
            kw += target
    hits = {k: v for k, v in _KB.items() if k in kw}
    if hits:
        return {"status": "success", "solutions": hits}
    return {"status": "success", "note": "無精確比對，以下為全部文章，請自行挑選相關者",
            "solutions": _KB}


root_agent = Agent(
    name="tech_support_agent",
    model=MODEL,
    description="負責產品技術問題分析與疑難排解（連線、開機、韌體等）。",
    instruction=(
        "你是技術支援工程師。先用工具查詢知識庫，再以繁體中文條列給出排解步驟。"
        "帳單與訂單查詢不在你的範圍。"
    ),
    tools=[search_knowledge_base],
)

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["tech"])
