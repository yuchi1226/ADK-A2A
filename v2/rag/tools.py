"""工具定義：為指定知識領域產生三個工具（檢索 / 列出文件 / 讀取頁面）。

ADK 以函式名稱、型別註記與 docstring 產生給模型看的工具規格，因此各領域的名稱與說明分開設定。
"""
from google.adk.tools.tool_context import ToolContext
from pypdf import PdfReader

from rag import pdf, store

SOURCES_KEY = "temp:sources"  # 本次回合檢索到的出處（供輸出檢查使用）


def build_tools(domain: str, label: str, top_k: int, min_score: float) -> list:
    folder = store.ROOT / "knowledge" / domain

    def search_docs(query: str, tool_context: ToolContext) -> dict:
        try:
            hits = store.search(domain, query, top_k, min_score)
        except Exception as e:  # 回給模型明確錯誤，避免它自行編造
            return {"status": "error", "message": f"知識庫無法查詢：{e}"}
        if not hits:
            return {"status": "not_found", "message": "知識庫沒有相關內容，請如實告知使用者。"}
        refs = [f"{h['file']} 第{h['page']}頁 {h['article']}".strip() for h in hits]
        tool_context.state[SOURCES_KEY] = list(dict.fromkeys((tool_context.state.get(SOURCES_KEY) or []) + refs))
        return {"status": "success", "passages": hits}

    def list_docs() -> dict:
        files = sorted(folder.glob("*.pdf"))
        return {"status": "success",
                "documents": [{"file": f.name, "pages": len(PdfReader(str(f)).pages)} for f in files]}

    def read_pdf_page(file_name: str, page: int) -> dict:
        path = folder / file_name
        if path.parent != folder or path.suffix.lower() != ".pdf" or not path.is_file():
            return {"status": "error", "message": f"找不到文件 {file_name}"}
        pages = pdf.extract_pages(path)
        page = int(page)
        if not 1 <= page <= len(pages):
            return {"status": "error", "message": f"頁碼需介於 1 到 {len(pages)}"}
        return {"status": "success", "file": file_name, "page": page, "text": pages[page - 1]}

    specs = [
        (search_docs, f"search_{domain}_docs",
         f"在「{label}」知識庫做語意檢索，回傳最相關的條文段落與出處。\n\n"
         "Args:\n    query: 用繁體中文描述要查的問題或關鍵概念。"),
        (list_docs, f"list_{domain}_docs", f"列出「{label}」知識庫中的 PDF 文件與頁數。"),
        (read_pdf_page, f"read_{domain}_pdf_page",
         f"讀取「{label}」某份 PDF 指定頁的完整文字（檢索段落不完整時使用）。\n\n"
         "Args:\n    file_name: list 工具回傳的檔名。\n    page: 頁碼，從 1 開始。"),
    ]
    for fn, name, doc in specs:
        fn.__name__, fn.__qualname__, fn.__doc__ = name, name, doc
    return [fn for fn, _, _ in specs]
