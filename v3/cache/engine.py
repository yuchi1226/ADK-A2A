"""查詢順序與三道語意防線。與 ADK 無關，方便單獨測試。"""
import json
import time

from cache import guard, qa, settings, store, version
from rag import store as rag_store


class Cache:
    def __init__(self, name, agent_folder, model_id, domain, top_k, min_score):
        self.name, self.agent_folder, self.model_id = name, agent_folder, model_id
        self.domain, self.top_k, self.min_score = domain, top_k, min_score

    def state(self):
        """(manifest, fingerprint)；無法確認知識庫版本時回傳 (None, None)。"""
        m = version.load_manifest(self.domain)
        if m is None:
            return None, None
        return m, version.fingerprint(m, self.name, self.agent_folder, self.model_id)

    def log(self, event, **info):
        folder = settings.data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "agent": self.name, "event": event, **info}
        with open(folder / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _embed(self, texts):
        try:
            return rag_store.embed(texts)
        except Exception as e:  # 嵌入服務故障時只略過語意比對
            self.log("embed_error", error=str(e))
            return None

    def _retrieval_agrees(self, question, refs) -> bool:
        """第三道防線：新問題檢索到的第一名條文，必須是舊答案引用過的。"""
        docs = {(r["file"], r["article"]) for r in refs if "file" in r}
        if not docs:
            return False
        try:
            hits = rag_store.search(self.domain, question, self.top_k, self.min_score)
        except Exception as e:
            self.log("search_error", error=str(e))
            return False
        return bool(hits) and (hits[0]["file"], hits[0]["article"]) in docs

    def lookup(self, question: str) -> dict | None:
        """命中回傳 {layer, id, answer, matched, score, created, candidates}，否則 None。

        candidates 是相似度達門檻的 [ID, 分數]（語意比對才有多筆），實際採用的是 id 那一筆。
        """
        manifest, fp = self.state()
        if manifest is None:
            self.log("disabled", reason="知識庫版本未知，請執行 python ingest.py")
            return None
        key = guard.normalize(question)
        items = qa.usable(self.domain, manifest)

        def qa_hit(layer, item, matched, score, candidates=None):
            return {"layer": layer, "answer": item["answer"].strip(), "matched": matched, "score": score,
                    "created": str(item.get("reviewed_at") or ""), "id": item["id"],
                    "candidates": candidates or [[item["id"], score]]}

        # ① 精確：人工 Q&A 優先於自動快取
        for item in items:
            for v in item["questions"]:
                if guard.normalize(v) == key:
                    return qa_hit("exact-qa", item, v, 1.0)
        entry = store.get_exact(self.name, key, fp)
        if entry:
            store.count_hit(self.name, key, fp)
            return self._auto_hit("exact", entry, 1.0)

        vectors = self._embed([question])
        if not vectors:
            return None
        vec = vectors[0]

        # ② 人工 Q&A 語意比對
        pairs = [(i, v) for i in items for v in i["questions"]]
        if pairs:
            qa_vecs = self._embed([v for _, v in pairs]) or []
            scored = sorted(((store.cosine(vec, qv), i, v) for (i, v), qv in zip(pairs, qa_vecs)),
                            key=lambda s: -s[0])
            best = {}  # 同一筆 Q&A 有多個問法，只計最高分
            for score, item, _ in scored:
                if score >= settings.qa_threshold():
                    best.setdefault(item["id"], round(score, 3))
            for score, item, matched in scored[:3]:
                if score < settings.qa_threshold():
                    break
                ok, why = guard.same_details(question, matched)
                if ok:
                    code_only = all("code" in s for s in item["sources"])
                    ok = code_only or self._retrieval_agrees(question, item["sources"])
                    why = "" if ok else "檢索依據不一致"
                if ok:
                    return qa_hit("qa", item, matched, round(score, 3), [list(b) for b in best.items()])
                self.log("rejected", layer="qa", question=question, matched=matched,
                         score=round(score, 3), reason=why)

        # ③ 語意快取
        similar = store.similar(self.name, fp, vec, settings.semantic_threshold())
        for score, entry in similar:
            ok, why = guard.same_details(question, entry["question"])
            if ok and not self._retrieval_agrees(question, entry["refs"]):
                ok, why = False, "檢索依據不一致"
            if ok:
                store.count_hit(self.name, entry["qkey"], fp)
                return self._auto_hit("semantic", entry, round(score, 3),
                                      [[store.entry_id(self.name, e), round(s, 3)] for s, e in similar])
            self.log("rejected", layer="semantic", question=question, matched=entry["question"],
                     score=round(score, 3), reason=why)
        return None

    def _auto_hit(self, layer, entry, score, candidates=None):
        eid = store.entry_id(self.name, entry)
        return {"layer": layer, "id": eid, "candidates": candidates or [[eid, score]], "answer": entry["answer"], "matched": entry["question"], "score": score,
                "created": time.strftime("%Y-%m-%d", time.localtime(entry["created"]))}

    def save(self, question: str, answer: str, refs: list[dict]) -> bool:
        _, fp = self.state()
        if fp is None:
            return False
        vectors = self._embed([question])
        store.put(self.name, guard.normalize(question), fp, question,
                  vectors[0] if vectors else None, answer, refs)
        return True
