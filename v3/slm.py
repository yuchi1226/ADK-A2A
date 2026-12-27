"""專屬 SLM：讀取 configs/<name>.yaml，組出模型、系統提示詞、工具與輸出檢查。"""
import os
from pathlib import Path

import yaml
from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

from cache.hook import attach_cache
from rag.tools import SOURCES_KEY, build_tools

ROOT = Path(__file__).resolve().parent


def load_config(name: str) -> dict:
    return yaml.safe_load((ROOT / "configs" / f"{name}.yaml").read_text(encoding="utf-8"))


def build_instruction(cfg: dict) -> str:
    rules = "\n".join(f"{i}. {r}" for i, r in enumerate(cfg["rules"], 1))
    return (f"# 角色\n{cfg['role'].strip()}\n\n# 執行規則\n{rules}\n\n"
            f"# 輸出格式（標題文字與順序固定）\n{cfg['output_format'].strip()}")


def make_guard(required: list[str]):
    """輸出檢查：小模型不一定遵守格式，因此用程式把關並補上實際檢索出處。"""
    def guard(callback_context, llm_response):
        parts = llm_response.content.parts if llm_response.content else None
        if not parts or llm_response.partial or any(p.function_call for p in parts):
            return None
        text_parts = [p for p in parts if p.text and not p.thought]
        if not text_parts:
            return None
        text = "".join(p.text for p in text_parts)
        extra = ""
        sources = callback_context.state.get(SOURCES_KEY)
        if sources:
            extra += "\n\n【本次檢索出處】\n" + "\n".join(f"- {s}" for s in sources[:6])
        missing = [h for h in required if h not in text]
        if missing:
            extra += f"\n\n（系統提醒：回覆缺少欄位 {'、'.join(missing)}，請人工複核。）"
        if not extra:
            return None
        text_parts[-1].text += extra
        return llm_response
    return guard


def build_agent(name: str, business_tools: list) -> Agent:
    cfg = load_config(name)
    m, kb = cfg["model"], cfg["knowledge"]
    # 環境變數可暫時覆寫模型，例如 ORDER_MODEL=ollama_chat/qwen2.5:7b
    model_id = os.getenv(f"{name.upper()}_MODEL", f"ollama_chat/{m['name']}")
    agent = Agent(
        name=cfg["agent_name"],
        model=LiteLlm(model=model_id, **m["params"]),
        description=cfg["description"],
        instruction=build_instruction(cfg),
        tools=business_tools + build_tools(kb["domain"], kb["label"], kb["top_k"], kb["min_score"]),
        after_model_callback=make_guard(cfg["required_headings"]),
    )
    # 快取掛在原有輸出檢查外層：命中就不呼叫模型，未命中照原流程（見 cache/hook.py）
    return attach_cache(agent, name, cfg, model_id)
