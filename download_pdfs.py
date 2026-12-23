"""下載三份官方 PDF（隱私／安全／合規）到 knowledge/。下載失敗時可用瀏覽器另存到同一路徑。"""
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent / "knowledge"
DOCS = {
    # 存檔路徑: ([候選網址], 說明)
    "privacy/醫療機構醫療隱私維護規範.pdf": (
        ["https://orgws.kcg.gov.tw/001/KcgOrgUploadFiles/463/RelFile/77827/519789/dc4e2073-2730-4706-ae39-c61904164493.pdf"],
        "高雄市政府網站；衛福部 104-01-30 公告"),
    "security/醫療機構電子病歷製作及管理辦法.pdf": (
        ["https://www.chshb.gov.tw/sites/default/files/2022-07/%E9%86%AB%E7%99%82%E6%A9%9F%E6%A7%8B%E9%9B%BB%E5%AD%90%E7%97%85%E6%AD%B7%E8%A3%BD%E4%BD%9C%E5%8F%8A%E7%AE%A1%E7%90%86%E8%BE%A6%E6%B3%95%E4%BF%AE%E6%AD%A3%E6%A2%9D%E6%96%87.pdf"],
        "彰化縣衛生局網站；111-07-18 修正"),
    "compliance/醫療法.pdf": (
        ["https://laws.gov.taipei/law/LawSearch/LawExport/FL013534?type=0"],
        "臺北市法規查詢系統；115-09-23 修正"),
}

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")
failed = False
for rel, (urls, note) in DOCS.items():
    target = ROOT / rel
    if target.exists():
        print(f"已存在  {rel}")
        continue
    for url in urls:
        try:
            r = httpx.get(url, follow_redirects=True, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            if not r.content.startswith(b"%PDF"):
                raise ValueError("回應不是 PDF")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(r.content)
            print(f"完成    {rel}（{note}）")
            break
        except Exception as e:
            print(f"失敗    {rel}: {e}")
    else:
        failed = True
        print(f"        請開啟 {urls[0]}\n        另存／列印為 PDF 到 {target}")

wanted = {ROOT / rel for rel in DOCS}
for extra in sorted(ROOT.glob("*/*.pdf")):
    if extra not in wanted:
        print(f"注意    {extra} 不在本次清單，ingest.py 仍會匯入；舊版文件請刪除")
sys.exit(1 if failed else 0)
