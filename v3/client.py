"""測試客戶端：透過 A2A（RemoteA2aAgent）對 Coordinator（:8000）送出問題。

用 ADK 自己的 RemoteA2aAgent 當客戶端，可避免直接依賴 a2a-sdk 的底層型別（各版本差異大）。
用法：python client.py "我的掛號 APT-5001 是哪一天？"   （不帶參數 = 執行內建 7 個案例）
      python client.py --chat "第一句" "第二句"   （同一段對話，可測試前後文）
"""
import asyncio
import json
import os
import sys
import time

from dotenv import load_dotenv
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.runners import InMemoryRunner
from google.genai import types

from cache import settings

load_dotenv()
for _s in (sys.stdout, sys.stderr):  # Windows cp950 console safety
    _s.reconfigure(encoding="utf-8", errors="replace")
CARD = os.getenv("COORDINATOR_CARD", "http://localhost:8000/.well-known/agent-card.json")

CASES = [
    "我剛剛在診間外面的自助機台操作，我的收據 INV-1001 繳費狀態是什麼？ 你這邊能幫我確認一下嗎？",                        # → billing
    "不好意思，我之前有預約心智健康門診的回診，掛號 APT-5001 是哪一天、哪個診間？",                        # → order
    "我剛在門口的報到機搞了好久，我把健保卡插卡後讀不到，怎麼辦？ 是不是我的卡消磁了，還是機器的問題？我今天還能看診嗎？",                              # → tech
    "醫生您好，我前幾天有預約心智健康門診，掛號編號是 APT-5002，可是到現在系統還是顯示尚未確認。我有點擔心是不是預約沒有成功，而且我也不太記得之前有沒有完成繳費。可以幫我確認一下掛號為什麼還沒確認，以及費用是否已經繳清嗎？我怕到時候白跑一趟。",            # → order + billing（跨 Agent）
    "有時候在候診區叫號，或是在櫃檯說明自己的症狀，旁邊的人好像都聽得到。我的就醫資訊會不會被其他人隨便查到？",                          # → order（隱私）
    "醫生，我今天做了很多心智健康方面的檢查，這些結果是不是都會存進電子病歷裡面？因為裡面可能有一些比較私人的心理評估資料，我有點擔心資料外洩。",                        # → tech（安全）
    "不好意思，我想把這次心智健康評估的病歷和檢查報告帶回去，讓家人了解我的狀況，也可能會拿去其他醫院。我可以向醫院申請病歷複製本嗎？需要準備哪些資料、是否需要支付費用？",              # → billing（合規）
]

LAYERS = {"exact": "精準", "exact-qa": "QA（問句相同）", "qa": "QA（語意相近）", "semantic": "語意"}


def log_size(name: str = "log.jsonl") -> int:
    log = settings.data_dir() / name
    return log.stat().st_size if log.exists() else 0


def hit_detail(r: dict) -> str:
    """命中層級、筆數、ID 與相似度；多筆達門檻時逐筆列出，標明實際採用哪一筆。"""
    text = f"命中｜{LAYERS.get(r['layer'], r['layer'])}"
    if "id" not in r:
        return text + "｜無 ID（服務仍是舊版，請重啟）"
    found = r["candidates"]
    text += f"｜{len(found)} 筆｜ID：{r['id']}"
    if r["layer"] in ("qa", "semantic"):
        text += f"｜相似度 {r['score']:.3f}"
    text += f"\n        對應問句：{r['matched']}"
    if len(found) > 1:
        text += "".join(f"\n        - {i}　{s:.3f}{'（採用）' if i == r['id'] else ''}" for i, s in found)
    return text


def cache_status(offset: int) -> str:
    """讀取本題期間新增的快取紀錄（需與服務在同一台電腦，且同時間沒有其他人提問）。"""
    if log_size() <= offset:
        return "沒有快取紀錄（未呼叫專家，或快取已停用）"
    with open(settings.data_dir() / "log.jsonl", "rb") as f:
        f.seek(offset)
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    status = {}  # 專家名稱 → 結果
    for line in lines:
        try:
            r = json.loads(line)
            agent, event = r["agent"], r["event"]
        except (ValueError, KeyError, TypeError):  # 多個服務同時寫入時，偶爾會有不完整的行
            continue
        if event == "hit":
            status[agent] = hit_detail(r)
        elif event == "bypass":
            status[agent] = f"未命中｜不使用快取（{r['reason']}）"
        elif event == "shadow_hit":
            status[agent] = f"未命中｜shadow 模式只記錄（本可命中{LAYERS.get(r['layer'], r['layer'])}）"
        else:
            status.setdefault(agent, "未命中")
    return "\n       ".join(f"{a}：{s}" for a, s in status.items()) or "紀錄無法讀取"


def suds_status(offset: int) -> str:
    """讀取本題新增的 SUDS 評估紀錄（紀錄不含對話原文）。"""
    if log_size("suds_log.jsonl") <= offset:
        return "沒有評估紀錄（請確認 SUDS_MODE=on，且服務已重新啟動）"
    with open(settings.data_dir() / "suds_log.jsonl", "rb") as f:
        f.seek(offset)
        r = json.loads(f.read().decode("utf-8", errors="replace").splitlines()[-1])
    if "suds" not in r:
        return f"評估失敗：{r}"
    cases = "、".join(f"{i} {s:.2f}" for i, s in r["cases"]) or "無"
    action = {"risk": "風險語句，直接回覆求助資訊", "service": "交由專家處理"}.get(r["event"]) or f"策略：{r['strategy']}"
    return (f"推估 SUDS {r['suds']}｜訊號：{'、'.join(r['signals']) or '無'}｜模式 {r['mode']}｜{action}\n"
            f"       參考案例：{cases}｜檢索 {r['search_ms']}、評估 {r['assess_ms']}、回覆 {r.get('reply_ms', 0)} 毫秒"
            + ("｜模型故障，採用最相似案例的分數" if r["by"] == "case" else ""))


async def main():
    agent = RemoteA2aAgent(name="client_proxy", agent_card=CARD)
    runner = InMemoryRunner(agent=agent, app_name="a2a_demo")
    chat = sys.argv[1:2] == ["--chat"]
    session = None
    for q in (sys.argv[2:] if chat else sys.argv[1:] or CASES):
        if not (chat and session):
            session = await runner.session_service.create_session(app_name="a2a_demo", user_id="u1")
        print(f"\n[Q] {q}")
        final, offset, start = "", log_size(), time.perf_counter()
        suds_offset = log_size("suds_log.jsonl")
        async for ev in runner.run_async(
            user_id="u1", session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=q)]),
        ):
            if ev.content and ev.content.parts:
                final = "".join(p.text or "" for p in ev.content.parts) or final
        print(f"[A] {final or '(no reply)'}\n[耗時] {time.perf_counter() - start:.1f} 秒")
        print(f"[評估] {suds_status(suds_offset)}")
        print(f"[快取] {cache_status(offset)}")


asyncio.run(main())
