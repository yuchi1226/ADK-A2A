"""讀取 knowledge/<domain>/*.pdf → 切塊 → BGE-M3 嵌入 → 寫入 Qdrant。

用法：python ingest.py            # 全部領域
      python ingest.py privacy    # 單一領域
本機檔案模式下，若 Agent 正在查詢可能鎖住資料夾，建議先停止服務。
"""
import sys

from dotenv import load_dotenv

from cache import version
from rag import pdf, store

load_dotenv()
for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")

failed = False
for domain in sys.argv[1:] or ["privacy", "security", "compliance"]:
    files = sorted((store.ROOT / "knowledge" / domain).glob("*.pdf"))
    if not files:
        print(f"[{domain}] knowledge/{domain}/ 沒有 PDF，請先執行 python download_pdfs.py")
        failed = True
        continue
    chunks = [c for f in files for c in pdf.chunk_pdf(f)]
    articles = len({c["article"] for c in chunks if c["article"]})
    version.drop_manifest(domain)  # 重建期間停用該領域快取
    n = store.rebuild(domain, chunks)
    version.write_manifest(domain, chunks)  # 供快取判斷知識庫是否已更新
    print(f"[{domain}] {len(files)} 份 PDF、{n} 個段落、偵測到 {articles} 個條號")
sys.exit(1 if failed else 0)
