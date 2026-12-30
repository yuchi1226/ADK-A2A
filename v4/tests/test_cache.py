"""快取測試（不需要 Ollama；嵌入以假函式代替）。執行：python -m pytest tests

假嵌入讓所有問句相似度都是 1.0，等於最壞情況：只靠防呆規則擋陷阱題。
"""
import datetime as dt

import pytest

from cache import guard, qa, store, version
from cache.engine import Cache
from rag import store as rag_store

# 絕不可命中：字面相近、答案不同
TRAPS = [
    ("病歷要保存多久？", "病歷要銷毀多久？"),
    ("病歷要保存多久？", "未成年人的病歷要保存多久？"),
    ("病歷要保存多久？", "人體試驗的病歷要保存多久？"),
    ("病歷要保存多久？", "電子病歷要保存多久？"),
    ("病歷要保存七年嗎？", "病歷要保存五年嗎？"),
    ("醫療法第70條的內容是什麼？", "醫療法第71條的內容是什麼？"),
    ("第一百條的規定", "第一百零一條的規定"),
    ("第100條的規定", "第100-1條的規定"),
    ("醫院可以提供病歷複製本嗎？", "醫院不可以提供病歷複製本嗎？"),
    ("病人本人可以申請病歷複製本嗎？", "家屬可以申請病歷複製本嗎？"),
    ("住院病歷可以申請影本嗎？", "門診病歷可以申請影本嗎？"),
    ("可以申請病歷摘要嗎？", "可以申請病歷影本嗎？"),
    ("安全事故要在72小時內通報嗎？", "安全事故要在24小時內通報嗎？"),
    ("停業期間病歷怎麼保存？", "病歷怎麼保存？"),
    ("看診時可以錄音嗎？", "看診時可以不經同意錄音嗎？"),
    ("中文病歷摘要可以申請嗎？", "英文病歷摘要可以申請嗎？"),
    ("初診要帶什麼證件？", "複診要帶什麼證件？"),
    ("病歷可以給雇主嗎？", "病歷可以給學校嗎？"),
    ("外籍病人可以申請病歷嗎？", "本國病人可以申請病歷嗎？"),
    ("X光片可以申請複製嗎？", "病理切片可以申請複製嗎？"),
    ("看診前可以取消掛號嗎？", "看診當天可以取消掛號嗎？"),
]
# 應該通過細節比對的換句話說
SAME = [
    ("病歷要保存多久？", "病歷的保存期限是多長？"),
    ("可以申請病歷複製本嗎？", "能不能申請病歷影本？"),
    ("病歷要保存七年嗎？", "病歷是否要保存7年？"),
    ("看診時可以錄影嗎？", "看診時能不能攝影？"),
]


@pytest.mark.parametrize("a,b", TRAPS)
def test_traps_rejected(a, b):
    assert not guard.same_details(a, b)[0], guard.slots(a)


@pytest.mark.parametrize("a,b", SAME)
def test_paraphrase_accepted(a, b):
    ok, why = guard.same_details(a, b)
    assert ok, why


@pytest.mark.parametrize("q", ["掛號 APT-5001 是哪一天？", "收據INV-1001繳了嗎", "我的費用是多少",
                               "胸痛可以掛哪科", "今天門診到幾點", "最新的醫療法規定", "那費用呢？",
                               "A123456789 的病歷"])
def test_bypass(q):
    assert guard.bypass_reason(q)


REF = {"file": "a.pdf", "article": "第70條"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_DIR", str(tmp_path))
    manifest = {"index": "v1", "articles": {"a.pdf|第70條": "h1"}}
    monkeypatch.setattr(version, "load_manifest", lambda d: dict(manifest))
    monkeypatch.setattr(rag_store, "embed", lambda texts: [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(rag_store, "search", lambda *a, **k: [dict(REF)])
    return manifest, Cache("billing", "billing_agent", "m", "compliance", 4, 0.35)


def test_exact_and_semantic(env):
    _, c = env
    c.save("病歷要保存多久？", "七年", [REF])
    assert c.lookup("請問病歷要保存多久")["layer"] == "exact"
    assert c.lookup("病歷的保存期限是多長？")["layer"] == "semantic"
    assert c.lookup("未成年人的病歷要保存多久？") is None


def test_retrieval_gate(env, monkeypatch):
    _, c = env
    c.save("病歷要保存多久？", "七年", [REF])
    monkeypatch.setattr(rag_store, "search", lambda *a, **k: [{"file": "a.pdf", "article": "第71條"}])
    assert c.lookup("病歷的保存期限是多長？") is None


def test_no_refs_means_exact_only(env):
    _, c = env
    c.save("掛號系統怎麼重設密碼", "步驟", [])
    assert c.lookup("掛號系統怎麼重設密碼")["layer"] == "exact"
    assert c.lookup("掛號系統如何重設密碼") is None


def test_stale(env, monkeypatch):
    manifest, c = env
    c.save("病歷要保存多久？", "七年", [REF])
    manifest["index"] = "v2"  # 知識庫更新
    assert c.lookup("病歷要保存多久？") is None
    monkeypatch.setenv("CACHE_TTL_DAYS", "0")
    c.save("收據要載明什麼", "項目及金額", [REF])
    assert store.get_exact("billing", guard.normalize("收據要載明什麼"), c.state()[1]) is None


def test_unknown_index_disables(env, monkeypatch):
    _, c = env
    monkeypatch.setattr(version, "load_manifest", lambda d: None)
    assert c.save("病歷要保存多久？", "七年", [REF]) is False
    assert c.lookup("病歷要保存多久？") is None


def test_qa_status_hash_and_dates(env):
    manifest, _ = env
    item = {"status": "approved", "sources": [{"file": "a.pdf", "article": "第70條", "hash": "h1"}]}
    assert qa.problem(item, manifest) is None
    assert qa.problem({**item, "status": "draft"}, manifest)
    assert qa.problem({**item, "valid_until": "2026-01-01"}, manifest, dt.date(2026, 12, 23))
    assert qa.problem({**item, "valid_from": "2027-01-01"}, manifest, dt.date(2026, 12, 23))
    assert qa.problem(item, {"articles": {"a.pdf|第70條": "changed"}})
