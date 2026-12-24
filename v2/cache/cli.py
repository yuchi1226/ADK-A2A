"""維護指令（在專案根目錄執行）：
  python -m cache.cli stats              各 Agent 快取筆數、命中次數、影子模式紀錄
  python -m cache.cli show [ID]          列出自動快取的 ID；加上 ID（含 Q&A 的 ID）則顯示完整內容
  python -m cache.cli clear              清空自動快取（不動 Q&A）
  python -m cache.cli qa-check           列出每筆 Q&A 能否使用及原因
  python -m cache.cli qa-approve 領域 ID 審核人   核可一筆 Q&A
  python -m cache.cli qa-hash 領域 ID    依目前知識庫重填依據雜湊（代表您已重新確認答案）
  python -m cache.cli compare "問句A" "問句B"    看兩句是否通過細節比對、相似度多少
"""
import collections
import datetime as dt
import json
import sys

import yaml
from dotenv import load_dotenv

from cache import guard, qa, settings, store, version
from rag import store as rag_store

DOMAINS = ("privacy", "security", "compliance")


def _write(domain, items):
    header = "# 人工審核 Q&A。status: draft（未審核）/ approved（啟用）/ hold（暫緩）\n"
    qa.path(domain).write_text(header + yaml.safe_dump(items, allow_unicode=True, sort_keys=False, width=1000),
                               encoding="utf-8")


def _find(domain, qid):
    items = qa.load(domain)
    item = next((i for i in items if i["id"] == qid), None)
    if item is None:
        sys.exit(f"找不到 {domain}/{qid}")
    return items, item


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "stats":
        print(f"模式：{settings.mode()}")
        for name in ("appointment", "tech", "billing"):
            print(name, store.stats(name))
        log = settings.data_dir() / "log.jsonl"
        if log.exists():
            recs = []
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:  # 多個服務同時寫入時，偶爾會有不完整的行
                    continue
                if isinstance(r, dict) and "event" in r:
                    recs.append(r)
            print("紀錄：", dict(collections.Counter(r["event"] for r in recs)))
    elif cmd == "show" and len(args) <= 1:
        found = False
        for name in ("appointment", "tech", "billing"):
            for e in store.entries(name):
                eid = store.entry_id(name, e)
                if not args:
                    print(f"{eid}  命中 {e['hits']} 次  {e['question']}")
                elif eid == args[0]:
                    found = True
                    refs = "、".join(f"{r['file']} {r['article']}".strip() for r in e["refs"]) or "無"
                    print(f"ID：{eid}\n問句：{e['question']}\n建立：{dt.datetime.fromtimestamp(e['created']):%Y-%m-%d %H:%M:%S}"
                          f"\n命中：{e['hits']} 次\n檢索條文：{refs}\n答案：\n{e['answer']}")
        for d in DOMAINS if args else ():
            for i in qa.load(d):
                if i["id"] == args[0]:
                    found = True
                    print(yaml.safe_dump(i, allow_unicode=True, sort_keys=False, width=1000))
        if args and not found:
            sys.exit(f"找不到 {args[0]}（可能已清空，或知識庫、設定更新後換了 ID）")
    elif cmd == "clear":
        for name in ("appointment", "tech", "billing"):
            print(name, "刪除", store.clear(name), "筆")
    elif cmd == "qa-check":
        for d in DOMAINS:
            m = version.load_manifest(d)
            if m is None:
                print(f"[{d}] 知識庫版本未知，請先執行 python ingest.py")
                continue
            for i in qa.load(d):
                print(f"[{d}] {i['id']}: {qa.problem(i, m) or '可用'}")
    elif cmd == "qa-approve" and len(args) == 3:
        items, item = _find(args[0], args[1])
        m = version.load_manifest(args[0]) or sys.exit("請先執行 python ingest.py")
        item.update(status="approved", reviewed_by=args[2], reviewed_at=dt.date.today().isoformat())
        why = qa.problem(item, m)
        if why:
            sys.exit(f"無法核可：{why}")
        _write(args[0], items)
        print("已核可", args[1])
    elif cmd == "qa-hash" and len(args) == 2:
        items, item = _find(args[0], args[1])
        m = version.load_manifest(args[0]) or sys.exit("請先執行 python ingest.py")
        for s in item["sources"]:
            s["hash"] = (version.file_hash(s["code"]) if "code" in s
                         else m["articles"].get(f"{s['file']}|{s['article']}"))
            if not s["hash"]:
                sys.exit(f"知識庫找不到 {s}")
        item.update(status="draft", reviewed_by=None, reviewed_at=None)
        _write(args[0], items)
        print("已更新雜湊並改回 draft，請重新核可")
    elif cmd == "compare" and len(args) == 2:
        ok, why = guard.same_details(*args)
        print("細節比對：", "一致" if ok else why)
        try:
            a, b = rag_store.embed(args)
            print(f"相似度：{store.cosine(a, b):.3f}（語意門檻 {settings.semantic_threshold()}、"
                  f"Q&A 門檻 {settings.qa_threshold()}）")
        except Exception as e:
            print("無法計算相似度：", e)
    else:
        print(__doc__)


if __name__ == "__main__":
    load_dotenv()
    for _s in (sys.stdout, sys.stderr):
        _s.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1:])
