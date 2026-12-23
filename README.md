# ADK + A2A + Uvicorn 多代理人醫院服務系統

## 架構
```
使用者/client.py ──A2A──▶ Coordinator :8000 ──A2A──▶ Billing :8001
                                           ├─A2A──▶ Appointment :8002
                                           └─A2A──▶ Tech    :8003
```
每個 Agent 是獨立 Uvicorn 行程；`to_a2a()` 自動產生 `/.well-known/agent-card.json`。
Coordinator 以 `RemoteA2aAgent` + `AgentTool` 呼叫專家，可於同一輪呼叫多位並整合回覆。

## 專業知識檢索與專屬 SLM

醫院服務情境。所有掛號、費用與醫師資料皆為虛構。

| Agent | 專業領域 | SLM（基底） | temperature | 知識文件 | 輸出格式 |
|---|---|---|---|---|---|
| Appointment :8002（掛號看診） | 隱私 | appointment-slm（qwen2.5:3b） | 0.1 | 醫療機構醫療隱私維護規範 | 結果／依據／下一步 |
| Tech :8003（資訊系統支援） | 安全 | tech-slm（qwen2.5:7b） | 0.2 | 醫療機構電子病歷製作及管理辦法 | 問題判斷／處理步驟／依據 |
| Billing :8001（醫療費用） | 合規 | billing-slm（qwen2.5:7b） | 0.0 | 醫療法 | 費用結果／法遵依據／注意事項 |

此處「專屬 SLM」是指各自的模型、參數、提示詞、規則與輸出格式設定，未做微調（fine-tuning）。
全部設定在 `configs/<agent>.yaml`。Coordinator 仍使用 `ADK_MODEL`。

### 工具定義
| 工具 | 功能 |
|---|---|
| `search_<領域>_docs(query)` | BGE-M3 + Qdrant 語意檢索，回傳段落、檔名、頁碼、條號、分數 |
| `list_<領域>_docs()` | 列出 PDF 與頁數 |
| `read_<領域>_pdf_page(file_name, page)` | PDF 讀取與內容擷取 |
| 原有業務工具 | `get_invoice`、`get_invoice_by_appointment`、`get_appointment_status`、`search_knowledge_base` |

領域為 `privacy`、`security`、`compliance`，每個 Agent 只能查自己的 collection。

### 首次建置（在安裝套件之後、啟動服務之前）
```bash
ollama pull bge-m3
python build_slm.py       # 拉基底模型並建立 appointment-slm / tech-slm / billing-slm
python download_pdfs.py   # 下載三份官方 PDF
python ingest.py          # 切塊、嵌入、寫入 Qdrant
```
- 下載失敗時，依畫面提示用瀏覽器另存或列印成 PDF，放進 `knowledge/<領域>/`。
- 要加文件，把 PDF 放進同一資料夾後重跑 `python ingest.py`。掃描影像檔需先 OCR。
- Qdrant 預設用本機檔案模式。要用伺服器：`docker compose up -d`，在 `.env` 設 `QDRANT_URL`，再重跑 ingest。
- 記憶體不足時，把 YAML 的 `base` 改成 `qwen2.5:3b` 後重跑 `build_slm.py`。
- `min_score`（預設 0.35）是起始值，請用實際問題調整。

### 注意
- 醫療法 115-09-23 修正條文的施行狀態請自行確認。
- 模擬系統沒有病人身分驗證，不可直接接上真實病歷資料。
- 換過情境後，請刪除 `knowledge/` 內舊 PDF 與 `qdrant_data/`，再重跑 `python ingest.py`。
- 小型模型可能漏用工具或格式走樣；程式會附上實際檢索出處，缺欄位時加註提醒，但無法保證內容正確。

## 安裝與啟動
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 填入 GOOGLE_API_KEY
./run_all.sh           # 啟動 4 個服務（日誌在 logs/）
python client.py       # 另開終端機，執行 7 個測試案例
```
手動啟動單一服務：`PYTHONPATH=. uvicorn billing_agent.agent:a2a_app --port 8001`

## 測試案例與預期
| # | 問題 | 預期路徑 | 預期結果 |
|---|------|---------|---------|
| 1 | 收據 INV-1001 繳費狀態？ | Coord→Billing | 已繳費 NT$570 |
| 2 | 掛號 APT-5001 是哪天、哪個診間？ | Coord→Appointment | 12/28 上午診，203 診，12 號 |
| 3 | 健保卡讀不到怎麼辦？ | Coord→Tech | 讀卡排解步驟 |
| 4 | APT-5002 為何未確認？費用繳了沒？ | Coord→Appointment→Billing | 待繳費；INV-1002 逾期未繳 NT$3,500 |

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
