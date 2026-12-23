"""測試客戶端：透過 A2A（RemoteA2aAgent）對 Coordinator（:8000）送出問題。

用 ADK 自己的 RemoteA2aAgent 當客戶端，可避免直接依賴 a2a-sdk 的底層型別（各版本差異大）。
用法：python client.py "我的掛號 APT-5001 是哪一天？"   （不帶參數 = 執行內建 7 個案例）
"""
import asyncio
import os
import sys

from dotenv import load_dotenv
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

load_dotenv()
for _s in (sys.stdout, sys.stderr):  # Windows cp950 console safety
    _s.reconfigure(encoding="utf-8", errors="replace")
CARD = os.getenv("COORDINATOR_CARD", "http://localhost:8000/.well-known/agent-card.json")

CASES = [
    "我的收據 INV-1001 繳費狀態是什麼？",                        # → billing
    "掛號 APT-5001 是哪一天、哪個診間？",                        # → order
    "健保卡插卡後讀不到，怎麼辦？",                              # → tech
    "掛號 APT-5002 為什麼還沒確認？另外費用繳了沒？",            # → order + billing（跨 Agent）
    "門診時醫院應該怎麼保護病人隱私？",                          # → order（隱私）
    "電子病歷系統需要哪些資訊安全措施？",                        # → tech（安全）
    "我可以向醫院申請病歷複製本嗎？依據是哪一條？",              # → billing（合規）
]


async def main():
    agent = RemoteA2aAgent(name="client_proxy", agent_card=CARD)
    runner = InMemoryRunner(agent=agent, app_name="a2a_demo")
    for q in (sys.argv[1:] or CASES):
        session = await runner.session_service.create_session(app_name="a2a_demo", user_id="u1")
        print(f"\n[Q] {q}")
        final = ""
        async for ev in runner.run_async(
            user_id="u1", session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=q)]),
        ):
            if ev.content and ev.content.parts:
                final = "".join(p.text or "" for p in ev.content.parts) or final
        print(f"[A] {final or '(no reply)'}")


asyncio.run(main())
