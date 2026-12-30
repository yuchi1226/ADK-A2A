"""快取設定。每次讀取環境變數，方便測試與臨時切換。"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.getenv("CACHE_DIR") or ROOT / "cache_data")


def mode() -> str:
    """off：停用｜shadow（預設）：只記錄本來會命中什麼｜on：命中就直接回覆。"""
    m = os.getenv("CACHE_MODE", "shadow").strip().lower()
    return m if m in ("off", "shadow", "on") else "shadow"


def semantic_threshold() -> float:
    return float(os.getenv("CACHE_SEMANTIC_THRESHOLD", "0.93"))


def qa_threshold() -> float:
    return float(os.getenv("CACHE_QA_THRESHOLD", "0.90"))


def ttl_days() -> float:
    return float(os.getenv("CACHE_TTL_DAYS", "30"))
