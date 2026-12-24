"""人工審核 Q&A（cache_data/qa/<領域>.yaml）。只提供 status: approved、依據未變、在效期內的項目。"""
import datetime as dt

import yaml

from cache import settings, version


def path(domain: str):
    return settings.data_dir() / "qa" / f"{domain}.yaml"


def load(domain: str) -> list[dict]:
    try:
        return yaml.safe_load(path(domain).read_text(encoding="utf-8")) or []
    except OSError:
        return []


def _date(v):
    return v if isinstance(v, dt.date) or v is None else dt.date.fromisoformat(str(v))


def problem(item: dict, manifest: dict, today: dt.date | None = None) -> str | None:
    """回傳不可使用的原因；None 代表可用。"""
    today = today or dt.date.today()
    if item.get("status") != "approved":
        return f"狀態為 {item.get('status')}"
    start, end = _date(item.get("valid_from")), _date(item.get("valid_until"))
    if start and today < start:
        return "尚未生效"
    if end and today > end:
        return "已超過有效日"
    if not item.get("sources"):
        return "沒有依據"
    for s in item["sources"]:
        if "code" in s:
            current = version.file_hash(s["code"])
        else:
            current = manifest["articles"].get(f"{s['file']}|{s['article']}")
        if not s.get("hash") or current != s["hash"]:
            return f"依據已變更或未填雜湊：{s.get('article') or s.get('code')}"
    return None


def usable(domain: str, manifest: dict) -> list[dict]:
    return [i for i in load(domain) if problem(i, manifest) is None]
