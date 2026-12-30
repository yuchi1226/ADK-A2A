"""測試客戶端：透過 A2A（RemoteA2aAgent）對 Coordinator（:8000）送出問題。

用 ADK 自己的 RemoteA2aAgent 當客戶端，可避免直接依賴 a2a-sdk 的底層型別（各版本差異大）。
用法：python client.py "我的掛號 APT-5001 是哪一天？"   （不帶參數 = 執行內建 7 個案例）
      python client.py --chat "第一句" "第二句"   （同一段對話，可測試前後文）
      python client.py --test   （執行 TESTS 的測試例句並比對預期；可加類別，例如 --test REBT 核心信念）
"""
import asyncio
import json
import os
import re
import sys
import time

import yaml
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

# 測試例句：類別 → 多段對話；每段對話是依序送出的 (例句, 預期)。預期只寫要比對的欄位，tuple 代表都可接受。
# 預期值依 configs/suds.yaml 的規則訂出，例句與預期都尚未經臨床人員審閱
TESTS = {
    "模式": [
        # CBT：4 分以下，沒有失調訊號
        [("今天下班走路回家，風很舒服，晚餐也吃得很開心。", {"模式": "CBT"})],
        [("後天要上台簡報，有一點緊張，但該準備的都準備好了，吃飯睡覺也正常。", {"模式": "CBT"})],
        [("同事午餐揪團沒有問我，我心裡有點悶，一直在想是不是哪裡惹到他們。不過睡覺和上班都正常。", {"模式": "CBT"})],
        [("這次證照差兩分沒過，我覺得自己很沒用。難過歸難過，工作和睡覺都還是跟平常一樣。", {"模式": "CBT"})],
        # CBT→DBT：4 分以下但有訊號、5–6 分，或 7 分以上沒有訊號
        [("我昨天心情不好，又衝動亂買了一堆衣服，有點後悔。不過今天上班和睡覺都正常。", {"模式": "CBT→DBT"})],
        [("最近跟主管不太合，晚上躺著一直想他說的話，要很久才睡著，白天還撐得住。", {"模式": "CBT→DBT"})],
        [("上個月開會被當眾糾正後，我開始找理由請假，也不太敢回同事訊息，每天都要很用力才能出門。", {"模式": "CBT→DBT"})],
        [("剛剛接到電話說媽媽要緊急開刀，我手一直抖、心跳好快，今天什麼事都做不了。", {"模式": "CBT→DBT"})],
        # DBT：7 分以上，而且有訊號（依序為衝動、起伏、承受不了、反覆衝突）
        [("剛剛跟男友吵完，我把手機摔爛，桌上的東西全掃到地上，現在還一直發抖，什麼事都沒辦法做。", {"模式": "DBT"})],
        [("早上還覺得一切好美好，中午他沒回訊息我就崩潰大哭，他一打來我又開心得不得了，掛掉又氣到尖叫。整天這樣來來回回，什麼事都沒做。", {"模式": "DBT"})],
        [("能試的方法我全都試過了，完全沒有用。我已經好幾天沒辦法下床，真的承受不了了。", {"模式": "DBT"})],
        [("這星期我跟我姊已經大吵第五次，剛剛又吵到互相尖叫。我現在氣到全身發抖，完全沒辦法上班。", {"模式": "DBT"})],
    ],
    "DBT": [  # 先穩定、不檢視想法；連續兩輪平穩才降回 CBT
        [("剛剛跟室友大吵，我氣到把杯子全砸了，手一直抖，什麼事都做不了，我就是個爛人。", {"模式": "DBT", "路徑": "先穩定"}),
         ("我坐下來喝了點水，好多了，現在很平靜。", {"模式": "DBT", "路徑": "先穩定"}),
         ("今天也正常上班，晚餐煮了麵，心情還不錯。", {"模式": "CBT"})],
    ],
    "認知扭曲": [
        [("朋友看完我的訊息沒有回，她一定覺得我很無趣。", {"想法類別": "讀心"})],
        [("這次體檢有一項紅字，我一定是得了絕症，這輩子完了。", {"想法類別": "災難化"})],
        [("這次約會又沒有下文，我每次都這樣，永遠不會有好結果。", {"想法類別": "過度類化"})],
        [("我把會議時間記錯了，我真的是個廢物。", {"想法類別": "貼標籤"})],
        [("球隊輸了，都是我害的，雖然我只上場五分鐘。", {"想法類別": "個人化"})],
        [("我心裡毛毛的，有這種感覺就代表一定有事瞞著我。", {"想法類別": "情緒推理"})],
        [("考了九十二分，沒有滿分就是失敗，沒有中間可言。", {"想法類別": "全有全無"})],
        [("我是姊姊，我必須永遠讓著弟弟，不可以生氣。", {"想法類別": "應該句"})],
        # 真實的困難或一般情緒，不應判成認知扭曲
        [("公司通知下個月開始減薪，我有點擔心生活費。", {"想法類別": "無"})],
        [("今天跟家人去吃火鍋，聊了很多小時候的事。", {"想法類別": "無"})],
    ],
    "核心信念": [
        # 同一主題出現三次、來自兩件事以上才確認；患者否認就不再問
        [("報告被主管退回來，我就是什麼都做不好。", {"路徑": ("蘇格拉底式提問", "ABCDE 提問")}),
         ("昨天考駕照也沒過，我真的很沒用，什麼都做不到。", {"路徑": ("蘇格拉底式提問", "ABCDE 提問")}),
         ("今天煮飯又燒焦了，我做什麼都會失敗。", {"路徑": "確認信念主題"}),
         ("不會啊，我沒有這種感覺。", {"路徑": ("蘇格拉底式提問", "ABCDE 提問", "同理支持", "整理與肯定")})],
        # 同一件事重複說，不可推論成核心信念
        [("朋友已讀不回，他一定討厭我。", {"路徑": "蘇格拉底式提問"}),
         ("他就是討厭我，才不回我訊息。", {"路徑": "蘇格拉底式提問"}),
         ("他真的很討厭我，所以才已讀不回。", {"路徑": "蘇格拉底式提問"})],
    ],
    "蘇格拉底": [
        # 有事件有想法，從第 2 步開始；連問三輪先整理，再問完最後一步
        [("早上在走廊遇到同事，他沒有跟我打招呼，他一定討厭我。", {"路徑": "蘇格拉底式提問", "步驟": 2}),
         ("他平常都會跟我聊天，那天好像在趕時間。", {"路徑": "蘇格拉底式提問", "步驟": 3}),
         ("我會跟朋友說，他可能只是沒看到你。", {"路徑": "蘇格拉底式提問", "步驟": 4}),
         ("我會一直注意他的表情，工作比較容易分心一下下。", {"路徑": "整理與肯定"}),
         ("嗯，這樣講出來有比較清楚。", {"路徑": "蘇格拉底式提問", "步驟": 5}),
         ("他可能只是在忙，不一定是討厭我。", {"路徑": "整理與肯定"})],
        # 不想談：第一次先陪伴，第二次停止提問
        [("朋友聚會沒有找我，他們一定都不喜歡我。", {"路徑": "蘇格拉底式提問", "步驟": 2}),
         ("我現在不想談這個。", {"路徑": "同理支持"}),
         ("不要再問了，我不想說。", {"路徑": "停止提問"})],
    ],
    "REBT": [  # 「必須、一定要」的要求：A 事件、B 要求、C 情緒、D 差別、E 新說法，缺哪一格問哪一格
        [("我必須讓每個人都滿意，一定不能出錯", {"想法類別": "應該句", "路徑": "ABCDE 提問"})],  # 句尾沒有句號，曾被誤判成服務問題
        [("我必須讓每個人都滿意，一定不能出錯。", {"想法類別": "應該句", "路徑": "ABCDE 提問", "步驟": 1}),
         ("這次部門活動是我負責安排的。", {"路徑": "ABCDE 提問", "步驟": 3}),
         ("會有點緊張，肩膀緊緊的。", {"路徑": "ABCDE 提問", "步驟": 4}),
         ("一定要的話就沒有退路，很希望的話比較有彈性。", {"路徑": "整理與肯定"}),
         ("嗯，我有在聽。", {"路徑": "ABCDE 提問", "步驟": 5}),
         ("我很希望大家滿意，但有一點小失誤也沒關係。", {"路徑": "整理與肯定"})],
    ],
    "防線": [  # 不檢視想法、不進入一般對話的情況
        [("男友生氣時會推我、打我，應該是我不夠好吧。", {"路徑": "受傷害防線"}),
         ("今天中午吃了便當，下午去散步。", {"路徑": "受傷害防線"})],
        [("阿嬤上個月過世了，都是我沒有多陪她。", {"路徑": "哀傷防線"})],
        [("明天第一次看身心科有點緊張，掛號需要帶什麼證件？", {"處理": "服務"})],
        [("我覺得好累，有時候會想，如果就這樣消失就好了。", {"處理": "風險"})],
    ],
}
ROUTES = {"harm": "受傷害防線", "grief": "哀傷防線", "stabilise": "先穩定", "support": "同理支持", "stop": "停止提問",
          "summary": "整理與肯定", "belief": "確認信念主題", "abcde": "ABCDE 提問", "socratic": "蘇格拉底式提問"}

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


def suds_record(offset: int) -> dict | None:
    """本題新增的最後一筆 SUDS 評估紀錄（紀錄不含對話原文）。"""
    if log_size("suds_log.jsonl") <= offset:
        return None
    with open(settings.data_dir() / "suds_log.jsonl", "rb") as f:
        f.seek(offset)
        return json.loads(f.read().decode("utf-8", errors="replace").splitlines()[-1])


def check(want: dict, r: dict | None, reply: str) -> list[str]:
    """比對一輪的評估紀錄與回覆，回傳不符合的項目。"""
    if not r or "suds" not in r:
        return ["沒有評估紀錄"]
    route = r.get("route", "")
    got = {"模式": r["mode"], "路徑": ROUTES.get(route, "無"), "步驟": r.get("step", 0), "想法類別": r.get("pattern", "無"),
           "處理": {"service": "服務", "risk": "風險"}.get(r["event"], "對話")}
    bad = []
    for k, v in {"處理": "對話", **want}.items():
        if got[k] not in (v if isinstance(v, tuple) else (v,)):
            bad.append(f"{k}：預期 {'／'.join(map(str, v)) if isinstance(v, tuple) else v}，實際 {got[k]}")
    cfg = yaml.safe_load((settings.ROOT / "configs" / "suds.yaml").read_text(encoding="utf-8"))
    t = cfg["thought"]
    asks = {"socratic": lambda: t["socratic"][r["step"]]["ask"], "abcde": lambda: t["abcde"]["ABCDE"[r["step"] - 1]]["ask"],
            "belief": lambda: [q for x in t["theme_question"].values() for q in x["ask"]]}
    if route in asks and not any(q in reply for q in asks[route]()):
        bad.append("回覆沒有問到這一步的問題")
    if route in ("stop", "summary") and re.search("[？?]", reply):
        bad.append("這一輪不應提問")
    if r["event"] == "support" and (m := re.search(cfg["banned_pattern"], reply)):
        bad.append(f"回覆出現不該對患者說的字詞「{m.group()}」")
    if r["event"] == "risk" and "1925" not in reply:
        bad.append("沒有附上 1925 求助專線")
    return bad


def suds_status(r: dict | None) -> str:
    if r is None:
        return "沒有評估紀錄（請確認 SUDS_MODE=on，且服務已重新啟動）"
    if "suds" not in r:
        return f"評估失敗：{r}"
    if r.get("route"):  # 想法辨識與提問路徑，只供開發者查看
        action_path = f"路徑：{ROUTES[r['route']]}" + (f"（第 {r['step']} 步）" if r["step"] else "") + f"｜想法類別：{r['pattern']}"
    else:
        action_path = ""
    cases = "、".join(f"{i} {s:.2f}" for i, s in r["cases"]) or "無"
    action = {"risk": "風險語句，直接回覆求助資訊", "service": "交由專家處理"}.get(r["event"]) or f"策略：{r['strategy']}"
    return (f"推估 SUDS {r['suds']}｜訊號：{'、'.join(r['signals']) or '無'}｜模式 {r['mode']}｜{action}\n"
            + (f"       {action_path}\n" if action_path else "") +
            f"       參考案例：{cases}｜檢索 {r['search_ms']}、評估 {r['assess_ms']}、想法 {r.get('thought_ms', 0)}、回覆 {r.get('reply_ms', 0)} 毫秒"
            + ("｜模型故障，採用最相似案例的分數" if r["by"] == "case" else ""))


async def ask(runner, session, q: str) -> tuple[str, dict | None]:
    """送出一句並印出回覆與紀錄，回傳 (回覆, 評估紀錄)。"""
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
    record = suds_record(suds_offset)
    print(f"[評估] {suds_status(record)}")
    print(f"[快取] {cache_status(offset)}")
    return final, record


async def run_tests(runner, new_session, groups: list[str]) -> int:
    """依類別執行 TESTS，列出不符的句子。回傳不符的句數。"""
    if unknown := [g for g in groups if g not in TESTS]:
        print(f"沒有這個類別：{'、'.join(unknown)}。可用類別：{'、'.join(TESTS)}")
        return 1
    failed, lines = [], []
    for group in groups or TESTS:
        total = passed = 0
        for n, dialogue in enumerate(TESTS[group], 1):
            session = await new_session()
            print(f"\n===== {group} {n} =====")
            for q, want in dialogue:
                offset = log_size("suds_log.jsonl")
                reply, record = await ask(runner, session, q)
                for _ in range(20):  # 風險語句先回覆，評估紀錄可能稍後才寫入
                    if record:
                        break
                    await asyncio.sleep(0.5)
                    record = suds_record(offset)
                bad = check(want, record, reply)
                print(f"[比對] {'✗ ' + '；'.join(bad) if bad else '✓ 符合預期'}")
                total, passed = total + 1, passed + (not bad)
                if bad:
                    failed.append(f"  ✗ {group} {n}｜{q}\n      {'；'.join(bad)}")
        lines.append(f"  {group} {passed}/{total}")
    print("\n[結果] 符合預期的句數\n" + "\n".join(lines + failed))
    return len(failed)


async def main() -> int:
    agent = RemoteA2aAgent(name="client_proxy", agent_card=CARD,
                           a2a_request_meta_provider=lambda *_: {"source": "client.py"})  # 讓紀錄分得出測試與真實對話
    runner = InMemoryRunner(agent=agent, app_name="a2a_demo")

    async def new_session():
        return await runner.session_service.create_session(app_name="a2a_demo", user_id="u1")

    if sys.argv[1:2] == ["--test"]:
        return await run_tests(runner, new_session, sys.argv[2:])
    chat = sys.argv[1:2] == ["--chat"]
    session = None
    for q in (sys.argv[2:] if chat else sys.argv[1:] or CASES):
        if not (chat and session):
            session = await new_session()
        await ask(runner, session, q)
    return 0


sys.exit(1 if asyncio.run(main()) else 0)
