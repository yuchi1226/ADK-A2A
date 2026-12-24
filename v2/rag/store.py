"""BGE-M3（經 Ollama）嵌入 + Qdrant 向量庫。每個知識領域一個 collection。

QDRANT_URL 有設定 → 連 Qdrant 伺服器（docker compose up -d）。
未設定 → 使用本機檔案模式 qdrant_data/<domain>/（免安裝伺服器）。
"""
import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
from qdrant_client import QdrantClient, models

ROOT = Path(__file__).resolve().parent.parent
EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")
DIM = 1024  # BGE-M3 稠密向量維度
_HTTP = httpx.Client(timeout=600)  # 重複使用連線，省去每次建立 client 的時間


def embed(texts: list[str]) -> list[list[float]]:
    base = os.getenv("OLLAMA_API_BASE", "http://localhost:11434").rstrip("/")
    r = _HTTP.post(f"{base}/api/embed", json={"model": EMBED_MODEL, "input": texts})
    r.raise_for_status()
    return r.json()["embeddings"]


@contextmanager
def client(domain: str):
    # 用完即關閉：本機檔案模式同一目錄只允許一個行程開啟
    url = os.getenv("QDRANT_URL")
    c = QdrantClient(url=url) if url else QdrantClient(path=str(ROOT / "qdrant_data" / domain))
    try:
        yield c
    finally:
        c.close()


def rebuild(domain: str, chunks: list[dict], batch: int = 16) -> int:
    """以新內容重建 collection。先完成全部嵌入，成功後才刪舊資料。"""
    vectors = []
    for i in range(0, len(chunks), batch):
        vectors += embed([f"{c['article']} {c['text']}" for c in chunks[i:i + batch]])
    with client(domain) as q:
        if q.collection_exists(domain):
            q.delete_collection(domain)
        q.create_collection(domain, vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE))
        q.upsert(domain, points=[
            models.PointStruct(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{domain}/{i}")), vector=v, payload=c)
            for i, (c, v) in enumerate(zip(chunks, vectors))
        ])
    return len(chunks)


def search(domain: str, query: str, top_k: int = 4, min_score: float = 0.0) -> list[dict]:
    vector = embed([query])[0]
    with client(domain) as q:
        if not q.collection_exists(domain):
            raise RuntimeError(f"知識庫 {domain} 尚未建立，請先執行 python ingest.py")
        hits = q.query_points(domain, query=vector, limit=top_k, with_payload=True).points
    return [{**h.payload, "score": round(h.score, 3)} for h in hits if h.score >= min_score]
