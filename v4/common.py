"""共用設定：模型名稱與各 Agent 的 host/port（皆可用環境變數覆寫）。"""
import os

from google.adk.models.lite_llm import LiteLlm

# 本地 Ollama 模型；前綴必須是 ollama_chat/（不是 ollama/），工具呼叫才正常。此模型僅供 Coordinator；三個專家見 configs/
os.environ.setdefault("OLLAMA_API_BASE", "http://localhost:11434")
MODEL = LiteLlm(
    model=os.getenv("ADK_MODEL", "ollama_chat/llama3.1:8b"),
    temperature=0,  # 降低亂選工具的機率
)
HOST = os.getenv("AGENT_HOST", "localhost")

PORTS = {
    "billing": int(os.getenv("BILLING_PORT", "8001")),
    "appointment": int(os.getenv("APPOINTMENT_PORT", "8002")),
    "tech": int(os.getenv("TECH_PORT", "8003")),
    "coordinator": int(os.getenv("COORDINATOR_PORT", "8000")),
}


def card_url(name: str) -> str:
    """A2A Agent Card 的標準位置。"""
    return f"http://{HOST}:{PORTS[name]}/.well-known/agent-card.json"