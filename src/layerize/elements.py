"""多元素拆分(I3 v1):BiRefNet 多目标 mask → 连通域 → 独立元件层。

断路器(ROADMAP I3):不做递归分解、不接 SAM;命名为位置占位(element_NN),
VLM 语义命名留 I4。面积阈值过滤碎屑(蒸汽毛边等),避免产生无意义小层。
"""
from __future__ import annotations

import numpy as np
import cv2
from PIL import Image

from .masks import read_fg_mask


def split_components(mask_path: str | Path, min_area_ratio: float = 0.002,
                     min_area_px: int = 64) -> list[np.ndarray]:
    """返回 bool mask 列表(每个=一个连通元件),按面积降序调用方自行排序。"""
    fg = read_fg_mask(mask_path)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8), 8)
    threshold = max(min_area_ratio * fg.size, min_area_px)
    comps = [labels == i for i in range(1, num) if stats[i, cv2.CC_STAT_AREA] >= threshold]
    return comps


def sort_top_to_bottom(comps: list[np.ndarray]) -> list[np.ndarray]:
    """按包围盒(上→下,左→右)排序,命名与阅读顺序一致。"""
    def key(m: np.ndarray):
        ys, xs = np.where(m)
        return (int(ys.min()), int(xs.min()))
    return sorted(comps, key=key)