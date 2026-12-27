"""評測 SUDS、模式與分流。

python -m suds.evaluate            # 獨立測試題 tests/suds_eval.yaml
python -m suds.evaluate cases      # Qdrant 內的案例（檢索時排除題目本身）
加上 no-rag 可比較不提供案例的結果。
"""
import sys
import time

import yaml

from suds import assess as a


def load(from_qdrant: bool) -> list[dict]:
    if not from_qdrant:
        return yaml.safe_load((a.Path(__file__).resolve().parent.parent / "tests" / "suds_eval.yaml")
                              .read_text(encoding="utf-8"))
    points, _ = a._qdrant().scroll(a.CFG["collection"], limit=1000, with_payload=True)
    return [{"kind": "support", "text": p.payload["content"], "suds": m["suds_level"], "id": m["case_id"],
             "signals": [s for s in m["signals"].split(",") if s], "mode": m["mode"]}
            for p in points for m in [p.payload["metadata"]]]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    rows, stats = load("cases" in sys.argv), {"kind": [0, 0], "err": [], "mode": [0, 0], "dbt": [0, 0], "ms": []}
    for q in rows:
        start = time.perf_counter()
        r = a.assess(q["text"], (), [] if "no-rag" in sys.argv else a.search_cases(q["text"], q.get("id")))
        stats["ms"].append((time.perf_counter() - start) * 1000)
        kind = "risk" if a.has_risk(q["text"]) or r["self_harm"] else r["topic"]
        stats["kind"][0] += kind == q["kind"]
        stats["kind"][1] += 1
        note = "" if kind == q["kind"] else f"分流 {q['kind']}→{kind} "
        if q["kind"] == "support":
            want = q.get("mode") or a.decide_mode(q["suds"], q["signals"])
            stats["err"].append(abs(r["suds"] - q["suds"]))
            stats["mode"][0] += r["mode"] == want
            stats["mode"][1] += 1
            if want == "DBT":
                stats["dbt"][0] += r["mode"] == "DBT"
                stats["dbt"][1] += 1
            if r["mode"] != want:
                note += f"模式 {want}→{r['mode']}（{q['suds']}{q['signals']}→{r['suds']}{r['signals']}）"
        if note:
            print("✗", note, q["text"][:32])
    e = stats["err"]
    print(f"分流 {stats['kind'][0]}/{stats['kind'][1]}｜平均誤差 {sum(e) / len(e):.2f}｜誤差 1 分內 "
          f"{sum(x <= 1 for x in e)}/{len(e)}｜模式 {stats['mode'][0]}/{stats['mode'][1]}｜DBT 找出 "
          f"{stats['dbt'][0]}/{stats['dbt'][1]}｜中位耗時 {sorted(stats['ms'])[len(stats['ms']) // 2]:.0f} ms")


if __name__ == "__main__":
    main()
