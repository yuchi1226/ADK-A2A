"""PDF 讀取、內容擷取與切塊（依「第 X 條」切分，保留頁碼供引用）。"""
import re
from pathlib import Path

from pypdf import PdfReader

_DIGIT = r"[0-9一二三四五六七八九十百零〇]"
# 有些 PDF 會寫成「第 十 一 條」，數字之間允許空白
_NUM = rf"{_DIGIT}(?:[ \t]*{_DIGIT})*"
# 只認「位於行首」的條號，避免把內文引用（依第十二條規定）當成新條文
ARTICLE_RE = re.compile(
    rf"^[ \t\u3000]*(第[ \t]*{_NUM}(?:-{_NUM})?[ \t]*條(?:之{_NUM})?)(?=[ \t\u3000]|$)", re.M
)

# 沒有條號的行政規範（例如維護規範）以行首「一、二、」分點
POINT_RE = re.compile(r"^[ \t\u3000]*([一二三四五六七八九十]+)、", re.M)


def extract_pages(path: Path) -> list[str]:
    """回傳每一頁的純文字。"""
    return [(p.extract_text() or "").strip() for p in PdfReader(str(path)).pages]


def chunk_pdf(path: Path, size: int = 600, overlap: int = 100) -> list[dict]:
    """切塊。有條號就以條為單位（過長再滑動切分）；沒有條號則整篇滑動切分。"""
    pages = extract_pages(path)
    text, starts = "", []
    for p in pages:
        starts.append(len(text))
        text += p + "\n"
    if not text.strip():
        raise ValueError(f"{path.name} 擷取不到文字（可能是掃描影像 PDF，需先做 OCR）")

    marks = [(m.start(), re.sub(r"\s+", "", m.group(1))) for m in ARTICLE_RE.finditer(text)]
    if not marks:
        marks = [(m.start(), f"第{m.group(1)}點") for m in POINT_RE.finditer(text)]
    bounds = [(0, "")] + marks
    chunks = []
    for i, (begin, article) in enumerate(bounds):
        end = bounds[i + 1][0] if i + 1 < len(bounds) else len(text)
        pos = begin
        while pos < end:
            piece = text[pos:min(pos + size, end)].strip()
            # 有條號的短條文（例如「本法自公布日施行」）也要保留
            if len(piece) >= 20 or (article and pos == begin):
                page = sum(1 for s in starts if s <= pos)
                chunks.append({"file": path.name, "page": page, "article": article, "text": piece})
            if pos + size >= end:
                break
            pos += size - overlap
    return chunks
