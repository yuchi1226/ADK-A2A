"""本地 SQLite 快取（標準函式庫，免安裝；每個 Agent 一個檔案）。"""
import json
import math
import sqlite3
import time
from contextlib import contextmanager

from cache import settings, version

_SCHEMA = """CREATE TABLE IF NOT EXISTS entries(
  qkey TEXT, fingerprint TEXT, question TEXT, vector TEXT, answer TEXT, refs TEXT,
  created REAL, expires REAL, hits INTEGER DEFAULT 0, PRIMARY KEY(qkey, fingerprint))"""


@contextmanager
def _db(name: str):
    folder = settings.data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(folder / f"{name}.sqlite", timeout=5)
    try:
        con.row_factory = sqlite3.Row
        con.execute(_SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _row(r) -> dict:
    return {**dict(r), "refs": json.loads(r["refs"]), "vector": json.loads(r["vector"] or "null")}


def put(name, qkey, fingerprint, question, vector, answer, refs) -> None:
    now = time.time()
    with _db(name) as c:
        c.execute("INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?,?,?,?,0)",
                  (qkey, fingerprint, question, json.dumps(vector), answer,
                   json.dumps(refs, ensure_ascii=False), now, now + settings.ttl_days() * 86400))


def get_exact(name, qkey, fingerprint) -> dict | None:
    with _db(name) as c:
        r = c.execute("SELECT * FROM entries WHERE qkey=? AND fingerprint=? AND expires>?",
                      (qkey, fingerprint, time.time())).fetchone()
    return _row(r) if r else None


def entry_id(name, entry) -> str:
    """自動快取的固定 ID：同一問句、同一知識庫版本會得到相同 ID。"""
    return f"{name}-{version.sha(entry['qkey'], entry['fingerprint'])[:8]}"


def entries(name) -> list[dict]:
    with _db(name) as c:
        return [_row(r) for r in c.execute("SELECT * FROM entries ORDER BY created")]


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def similar(name, fingerprint, vector, threshold) -> list[tuple[float, dict]]:
    with _db(name) as c:
        rows = c.execute("SELECT * FROM entries WHERE fingerprint=? AND expires>? AND vector!='null'",
                         (fingerprint, time.time())).fetchall()
    scored = [(cosine(vector, e["vector"]), e) for e in map(_row, rows)]
    return sorted((s for s in scored if s[0] >= threshold), key=lambda s: -s[0])[:5]


def count_hit(name, qkey, fingerprint) -> None:
    with _db(name) as c:
        c.execute("UPDATE entries SET hits=hits+1 WHERE qkey=? AND fingerprint=?", (qkey, fingerprint))


def clear(name) -> int:
    with _db(name) as c:
        return c.execute("DELETE FROM entries").rowcount


def stats(name) -> dict:
    with _db(name) as c:
        r = c.execute("SELECT COUNT(*) n, COALESCE(SUM(hits),0) h, COALESCE(SUM(expires<=?),0) x FROM entries",
                      (time.time(),)).fetchone()
    return {"entries": r["n"], "hits": r["h"], "expired": r["x"]}
