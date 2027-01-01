"""游戏画面 OCR（RapidOCR），用于识别云终末地串流画面里的提示文字。

没有安装 rapidocr-onnxruntime 时 available() 返回 False，流程会退化为固定等待。
"""
from __future__ import annotations

import threading
from pathlib import Path

_engine = None
_lock = threading.Lock()
_import_error: str | None = None


def available() -> bool:
    global _import_error
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except Exception as e:  # pragma: no cover
        _import_error = str(e)
        return False


def import_error() -> str | None:
    return _import_error


def recognize_lines(path: str | Path) -> list[str]:
    """识别图片中的文字，返回逐行字符串列表。"""
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
        result, _ = _engine(str(path))
    if not result:
        return []
    return [str(item[1]) for item in result if str(item[1]).strip()]


def recognize(path: str | Path) -> str:
    return " ".join(recognize_lines(path))
