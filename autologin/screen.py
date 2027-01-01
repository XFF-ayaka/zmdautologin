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


def recognize_items(path: str | Path) -> list[dict]:
    """识别图片里的文字与位置，返回 [{text, cx, cy, w, h}]（cx/cy 为文字框中心，单位=图片像素）。"""
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
        result, _ = _engine(str(path))
    items: list[dict] = []
    if not result:
        return items
    for box, text, _score in result:
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        items.append({
            "text": str(text),
            "cx": (min(xs) + max(xs)) / 2.0,
            "cy": (min(ys) + max(ys)) / 2.0,
            "w": max(xs) - min(xs),
            "h": max(ys) - min(ys),
        })
    return items
