"""醫療資訊系統支援代理人（Technical Support Agent）— 以 A2A 對外提供服務，埠號 8003。"""
from google.adk.a2a.utils.agent_to_a2a import to_a2a

from common import HOST, PORTS
from slm import build_agent

_KB = {
    "健保卡": "1) 擦拭健保卡晶片後重新插卡；2) 重插讀卡機 USB 或更換連接埠；3) 重新啟動讀卡元件；4) 仍失敗請聯絡院內資訊室。",
    "掛號系統登入": "1) 確認網址為院方官方網站；2) 使用「忘記密碼」重設；3) 清除瀏覽器快取或換瀏覽器；4) 帳號鎖定請洽服務台。",
    "視訊看診": "1) 允許瀏覽器使用相機與麥克風；2) 改用穩定的網路；3) 關閉其他占用相機的程式；4) 看診前重新進入候診室。",
}


_ALIASES = {"讀卡": "健保卡", "密碼": "掛號系統登入", "登入": "掛號系統登入",
            "遠距": "視訊看診", "遠端看診": "視訊看診", "鏡頭": "視訊看診", "視訊": "視訊看診"}


def search_knowledge_base(keyword: str) -> dict:
    """搜尋技術支援知識庫。keyword 請用繁體中文短詞，例如「健保卡」、「掛號系統登入」、「視訊看診」。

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


# 專屬 SLM 設定見 configs/tech.yaml（模型、提示詞、規則、輸出格式、知識庫）
root_agent = build_agent("tech", [search_knowledge_base])

a2a_app = to_a2a(root_agent, host=HOST, port=PORTS["tech"])
