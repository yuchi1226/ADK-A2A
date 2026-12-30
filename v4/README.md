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

## 快取（精確 → 審核 Q&A → 語意）
只加在三個專家 Agent；Coordinator 不快取。資料放在 `cache_data/`。

**首次啟用**：先停止服務，重跑 `python ingest.py`（切條方式已修正，也會寫出知識庫版本；沒跑之前快取不會啟用）。

| `CACHE_MODE` | 行為 |
|---|---|
| `shadow`（預設） | 照常呼叫模型，只記錄「本來會命中什麼」 |
| `on` | 命中就直接回覆，不呼叫專家模型 |
| `off` | 停用 |

未命中時，知識題由程式先檢索再交給模型，答案因此有依據、可存入快取（`log.jsonl` 的 `retrieved` 會記錄檢索毫秒數）。Coordinator 對知識題會傳送使用者原句。修改 `.env` 後需重啟服務。

其他設定：`CACHE_SEMANTIC_THRESHOLD`（0.93；設 1.01 等於停用自動語意快取）、`CACHE_QA_THRESHOLD`（0.90）、`CACHE_TTL_DAYS`（30）、`CACHE_DIR`。兩個門檻是起始值，尚未用實際 BGE-M3 校準。

**不快取**：含編號或個資、緊急症狀、時間詞、依賴前文的追問；呼叫過查費用／查掛號工具；工具失敗或查無資料；回覆缺欄位。
**語意命中要連過**：相似度門檻、細節欄位一致（數字、條號、否定、對象、動作、條件）、檢索第一名條文在原答案依據內。沒有條文依據的自動快取只做精確比對。
**失效**：知識庫、PDF、YAML、模型、`slm.py`、`rag/tools.py` 或該 Agent 的 `agent.py` 改變，或超過有效期限。

**Q&A**（`cache_data/qa/<領域>.yaml`）：附的內容是依條文起草的草稿，**核可前不會使用**。請對照原文後執行：
```bash
python -m cache.cli qa-check
python -m cache.cli qa-approve compliance law-70-retention 您的名字
```
條文改版後該筆自動停用；重新確認答案後執行 `qa-hash` 再核可。自行新增的項目也用 `qa-hash` 填雜湊。

**看影子紀錄與調門檻**：`cache_data/log.jsonl`（含問句原文，請控管存取）。
```bash
python -m cache.cli stats
python -m cache.cli show            # 列出自動快取 ID；加上 ID 顯示完整內容
python -m cache.cli compare "病歷要保存多久？" "病歷要銷毀多久？"
python -m cache.cli clear          # 清空自動快取
python -m pytest tests             # 陷阱題測試（需 pip install pytest）
```
**限制**：細節比對靠詞表（`cache/guard.py`），詞表外的差異可能漏掉，請從影子紀錄補詞。Coordinator 可能省略專家回覆中的「快取回覆」標示。

## SUDS 評估與回應模式（CBT／CBT→DBT／DBT）
掛在 Coordinator 最前面。**每則訊息都會評估 SUDS 並判定模式**，包括含收據或掛號編號的問題與風險語句。情緒困擾由這裡回覆；掛號、費用、病歷等服務問題評估後照原流程交給專家。

流程：風險語句檢查（比對到就回覆求助資訊，最多等評估 5 秒）→ 從 Qdrant `suds_cases` 檢索相似案例 → 模型推估 SUDS（0–10）與失調訊號 → **程式依規則表決定模式** → 想法辨識與提問路徑（見下）→ 選一項策略並生成回覆 → 檢查回覆。

| `.env` 設定 | 說明 |
|---|---|
| `SUDS_MODE` | `on` 啟用；`off`（未設定時的預設）停用，系統與原本相同 |
| `SUDS_QDRANT_URL` | 預設 `http://127.0.0.1:6333`。**不要改用 `QDRANT_URL`**，那會讓三個法規知識庫也改連伺服器 |
| `SUDS_MODEL` | 選填，覆寫 `configs/suds.yaml` 的模型 |

量尺、訊號定義、規則表、策略與風險回覆都在 `configs/suds.yaml`，修改後重啟 Coordinator。評估紀錄在 `cache_data/suds_log.jsonl`，不含對話原文。
服務問題只會讓同一段對話的模式升高，不會降低。評分模型故障時改用最相似案例的分數；模型與案例庫都無法使用時才沒有評估，並留下錯誤紀錄。
```bash
python client.py --chat "第一句" "第二句"   # 同一段對話，會列出 SUDS、模式、策略與參考案例
python client.py --test                   # 測試例句（client.py 的 TESTS），比對模式、想法類別、路徑與步驟，約 2.5 分鐘
python client.py --test REBT 核心信念      # 只測部分類別：模式、DBT、認知扭曲、核心信念、蘇格拉底、REBT、防線
python -m suds.evaluate                   # 獨立測試題 tests/suds_eval.yaml
python -m suds.evaluate cases             # Qdrant 案例（檢索時排除題目本身）；加 no-rag 可比較
```
### 想法辨識與提問（CBT 認知扭曲、蘇格拉底式對話、REBT、核心信念）
程式碼在 `suds/thought.py`，設定在 `configs/suds.yaml` 的 `thought`。模型只負責辨識與寫同理的句子；要不要問、問哪一題由程式決定，問句直接採用設定檔裡的句子。依序判斷，符合就停：

| 情況 | 這一輪做什麼 |
|---|---|
| 受他人傷害（詞表或模型判斷） | 相信與支持，附上 113／1953／110；同一段對話之後不再檢視想法 |
| 哀傷（詞表） | 只陪伴；同一段對話之後不再檢視想法 |
| 模式是 DBT 或 CBT→DBT | 先穩定，暫停提問並保留進度；7 分以上連想法都不辨識 |
| 提問後分數上升，或第二次表示不想談 | 停止提問；拒絕兩次後，換了事件才再問 |
| 沒有可談的想法 | 同理支持 |
| 已連續問三輪，或步驟走完 | 整理與肯定，不提問 |
| 同一信念主題出現三次以上且來自兩件事以上 | 請患者確認一次；否認就清除，不再問 |
| 想法是「必須、應該」一類的要求 | ABCDE：缺哪一格問哪一格 |
| 其他想法 | 蘇格拉底式五步：釐清、找依據、換角度、看影響、收斂 |

- 回覆檢查：簡體字、術語或診斷用語會重新生成（最多三次，仍不合格就用 `fallback_reply`）；多餘或重複的問句由程式刪去。
- `thought.enabled: false` 可整段停用。提問進度與信念主題只存在該次對話，不寫入 `suds_log.jsonl`；該檔只有路徑、步驟、想法類別與耗時（完整內容在 `dataset/`，見下）。
```bash
python -m suds.evaluate thought           # 想法辨識與防線，題目 tests/thought_eval.yaml（未經臨床審核）
```
類別定義、詞表、問句與門檻都是起始值，正式使用前需由臨床人員審閱。

**限制**：分數是模型推估，不是患者自評；不是診斷工具。風險判斷可能漏接，正式使用前需由臨床人員審閱並安排人工接手。

### 意圖分析與可追溯紀錄
**意圖分析**（`suds/intent.py`，設定在 `configs/suds.yaml` 的 `intent`）：情緒對話先拆成症狀、用藥、效果、感受、事件、需求。明說的內容必須逐字出現在原文，否則捨棄；推得的感受標為「推測」，回覆只能說「可能會覺得…」。患者說治療沒有改善而回覆沒提到時，會重新生成（最多三次）。`enabled: false` 可停用。風險語句與服務問題不做意圖分析。

**紀錄**（`tracelog.py`）：寫入 `dataset/trace.sqlite`，不會自動刪除。可用環境變數 `DATASET_DIR` 改位置。**含患者原文，請控管資料夾存取。**

| 資料表 | 內容 |
|---|---|
| `runs` | 每則訊息一筆：`run_id`（唯一識別碼）、`session_id`、來源、患者原文、AI 回覆、狀態、當時的程式／設定／模型版本 |
| `steps` | 每個階段一筆，以 `run_id` 串起四個服務：前文、風險檢查、案例檢索、SUDS、模式、意圖、路徑、草稿檢查、專家分派、快取、知識庫檢索、工具結果、最後回覆 |
| `texts` | 提示詞與設定檔全文，以雜湊值對應，內容相同只存一次 |

`steps.kind` 分三種，審核時不可混用：`execution`（程式實際執行的紀錄）、`model_call`（送給模型的內容與原始輸出）、`model_summary`（模型寫出的評估摘要，**不代表模型真實的內部推理過程**）。`runs.status` 停在 `started` 代表沒有正常完成；資料庫寫入失敗時改記到 `dataset/trace_failed.jsonl`，不影響回覆。用 `client.py` 送出的測試，`source` 為 `client.py`。

備份時請先停止服務，再複製整個 `dataset/`（`-wal` 檔可能有尚未併入的紀錄）。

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
| 4 | APT-5002 為何未確認？費用繳了沒？ | Coord→Appointment＋Billing（含編號時由程式補足，同時查詢） | 待繳費；INV-1002 逾期未繳 NT$3,500 |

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
