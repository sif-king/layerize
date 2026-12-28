"""OCR 文字检测/识别(RapidOCR,onnxruntime,模型内置,离线,Win/Mac)。

提供 detect_texts():返回 [{text, score, box(四点)}],供文字层与「先识别可编辑」替换流程使用。
"""
from __future__ import annotations

from pathlib import Path

_OCR = None


def _engine():
    global _OCR
    if _OCR is None:
        from rapidocr import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def detect_texts(src: Path) -> list[dict]:
    """检测图中文字,返回 [{text,score,box}],box 为四点坐标 [[x,y]x4]。"""
    r = _engine()(str(src))
    out = []
    txts = list(r.txts) if r.txts is not None else []
    scores = list(r.scores) if r.scores is not None else []
    boxes = list(r.boxes) if r.boxes is not None else []
    for i, t in enumerate(txts):
        box = boxes[i].tolist() if i < len(boxes) else None
        out.append({"text": str(t),
                    "score": round(float(scores[i]), 3) if i < len(scores) else 0.0,
                    "box": box})
    return out


def text_mask(src: Path, size) -> "np.ndarray":
    """把检测到的文字框填成 bool[H,W] 掩码(文字层用)。"""
    import numpy as np
    H, W = size
    m = np.zeros((H, W), dtype=bool)
    for d in detect_texts(src):
        box = d.get("box")
        if not box:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x0, x1 = int(min(xs)), int(max(xs))
        y0, y1 = int(min(ys)), int(max(ys))
        m[y0:y1, x0:x1] = True
    return m