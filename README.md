# ADK + A2A + Uvicorn 多代理人客服系統

## 架構
```
使用者/client.py ──A2A──▶ Coordinator :8000 ──A2A──▶ Billing :8001
                                           ├─A2A──▶ Order   :8002
                                           └─A2A──▶ Tech    :8003
```
每個 Agent 是獨立 Uvicorn 行程；`to_a2a()` 自動產生 `/.well-known/agent-card.json`。
Coordinator 以 `RemoteA2aAgent` + `AgentTool` 呼叫專家，可於同一輪呼叫多位並整合回覆。

## 安裝與啟動
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 填入 GOOGLE_API_KEY
./run_all.sh           # 啟動 4 個服務（日誌在 logs/）
python client.py       # 另開終端機，執行 4 個測試案例
```
手動啟動單一服務：`PYTHONPATH=. uvicorn billing_agent.agent:a2a_app --port 8001`

## 測試案例與預期
| # | 問題 | 預期路徑 | 預期結果 |
|---|------|---------|---------|
| 1 | 帳單 INV-1001 付款狀態？ | Coord→Billing | 已付款，NT$1,200，信用卡 ****1234，12/01 |
| 2 | 訂單 ORD-5001 到哪了？ | Coord→Order | 已出貨，黑貓 TC123456789，預計 12/23 |
| 3 | 藍牙喇叭連不上手機 | Coord→Tech | 重置、刪除舊配對、重新配對、更新韌體 |
| 4 | ORD-5002 為何未出貨？帳單已付款？ | Coord→Order→Billing | 訂單待付款；帳單 INV-1002 逾期未付 NT$3,500；結論：因未付款所以未出貨 |

## Windows 使用者
需要 **Python 3.10+（建議 3.11/3.12，64 位元）**；Python 3.6 無法安裝 google-adk。
```powershell
py -3.11 -m venv .venv          # 若沒有 3.11，先從 python.org 安裝
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -r requirements.txt
copy .env.example .env          # 填入 GOOGLE_API_KEY
.\run_all.ps1                   # 啟動四個服務（日誌在 logs\）
python client.py                # 執行測試案例
.\stop_all.ps1                  # 結束服務
```
若 PowerShell 擋腳本：`Set-ExecutionPolicy -Scope Process Bypass`
