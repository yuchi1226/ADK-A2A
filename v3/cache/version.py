"""版本指紋：知識庫、設定、模型或業務程式任一改變，舊快取即失效。"""
import hashlib
import json
import os
import re

from cache import settings


def sha(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def _manifest_path(domain: str):
    return settings.data_dir() / f"index_{domain}.json"


def article_hashes(chunks: list[dict]) -> dict[str, str]:
    """每一條（或點）的內容雜湊；忽略空白，避免排版差異造成誤判。"""
    texts: dict[str, str] = {}
    for c in chunks:
        key = f"{c['file']}|{c['article']}"
        texts[key] = texts.get(key, "") + re.sub(r"\s+", "", c["text"])
    return {k: sha(v) for k, v in texts.items()}


def write_manifest(domain: str, chunks: list[dict]) -> None:
    articles = article_hashes(chunks)
    pdfs = _pdf_hashes(domain)
    path = _manifest_path(domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"index": sha(json.dumps(articles, sort_keys=True, ensure_ascii=False)),
            "pdfs": pdfs, "articles": articles}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def drop_manifest(domain: str) -> None:
    _manifest_path(domain).unlink(missing_ok=True)


def _pdf_hashes(domain: str) -> dict[str, str]:
    folder = settings.ROOT / "knowledge" / domain
    return {f.name: sha(f.read_bytes()) for f in sorted(folder.glob("*.pdf"))}


def load_manifest(domain: str) -> dict | None:
    """回傳 None 代表無法確認知識庫版本（未重新 ingest，或 PDF 改了但沒重跑），此時不使用快取。"""
    try:
        data = json.loads(_manifest_path(domain).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("pdfs") == _pdf_hashes(domain) else None


def file_hash(rel: str) -> str | None:
    """專案內某個檔案的雜湊（換行格式不影響）。"""
    try:
        return sha((settings.ROOT / rel).read_bytes().replace(b"\r\n", b"\n"))
    except OSError:
        return None


def fingerprint(manifest: dict, name: str, agent_folder: str, model_id: str) -> str:
    code = [file_hash(f) for f in (f"configs/{name}.yaml", f"{agent_folder}/agent.py",
                                   "slm.py", "rag/tools.py")]
    return sha(manifest["index"], model_id, os.getenv("EMBED_MODEL", "bge-m3"), *code)
