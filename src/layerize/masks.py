"""mask 读写:统一各后端的 mask 语义(K28 教训:必须按 mode 分支,否则灰度 mask 被当 RGBA 读会空转)。

语义约定:返回 bool 数组,True = 前景/待补全区域。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def read_fg_mask(path: str | Path) -> np.ndarray:
    """读 mask 为 bool 数组:RGBA→alpha>128;灰度/RGB→像素值>128(3D 先取均值)。"""
    m = Image.open(path)
    arr = np.asarray(m)
    if m.mode == "RGBA":
        return arr[..., 3] > 128
    if arr.ndim == 3:
        arr = arr.mean(axis=2)
    return arr > 128


def write_fill_mask(path: str | Path, fg: np.ndarray, for_cloud: bool, dilate_px: int = 0) -> None:
    """写补全掩码:local 用灰度 L(fg>128);cloud 用 RGBA(alpha=0 标记待补全区,OpenAI edits 约定)。

    dilate_px>0 时先做形态学膨胀(PIL MaxFilter,免 cv2 硬依赖):
    吃掉 BiRefNet 软边 halo,防止物体边缘像素烧进 bg 层(K29:挪层露毛边)。
    """
    fg = np.asarray(fg, dtype=bool)
    if dilate_px > 0:
        m = Image.fromarray((fg * 255).astype(np.uint8), "L")
        m = m.filter(ImageFilter.MaxFilter(2 * dilate_px + 1))
        fg = np.asarray(m) > 128
    if for_cloud:
        rgba = np.zeros(fg.shape + (4,), dtype=np.uint8)
        rgba[..., :3] = 255
        rgba[..., 3] = np.where(fg, 0, 255).astype(np.uint8)
        Image.fromarray(rgba, "RGBA").save(path)
    else:
        Image.fromarray((fg * 255).astype(np.uint8), "L").save(path)