import pytest

from suds import intent


@pytest.fixture(autouse=True)
def isolated(request, tmp_path, monkeypatch):
    """測試不寫進正式的 dataset/；意圖分析預設不呼叫模型。"""
    monkeypatch.setenv("DATASET_DIR", str(tmp_path / "dataset"))
    if "test_intent" not in request.node.nodeid:
        monkeypatch.setattr(intent, "analyse", lambda text: {"items": [], "dropped": [], "no_effect": False})
