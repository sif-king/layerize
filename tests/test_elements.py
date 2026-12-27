#!/usr/bin/env python3
"""I3 元件拆分单测:连通域拆分 + mask 语义 parity(K28 回归)+ 碎屑过滤。

用法: python3 tests/test_elements.py  (exit 0 = 全绿)
"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        m = np.zeros((64, 64), dtype=np.uint8)
        m[5:20, 5:20] = 255  # 元件 A:矩形
        yy, xx = np.mgrid[0:64, 0:64]
        m[(xx - 45) ** 2 + (yy - 45) ** 2 < 64] = 255  # 元件 B:圆
        m[60:62, 60:62] = 255  # 碎屑(面积 4 < 阈值 64,应被过滤)
        p_l = td / "mask_L.png"
        Image.fromarray(m, "L").save(p_l)
        p_rgba = td / "mask_RGBA.png"
        rgba = np.zeros((64, 64, 4), dtype=np.uint8)
        rgba[..., :3] = m[..., None]
        rgba[..., 3] = m
        Image.fromarray(rgba, "RGBA").save(p_rgba)

        from layerize.elements import sort_top_to_bottom, split_components
        from layerize.masks import read_fg_mask

        comps = sort_top_to_bottom(split_components(p_l))
        areas = sorted(int(c.sum()) for c in comps)
        checks = {
            "two_components": len(comps) == 2,
            "areas_plausible": areas[0] >= 100,
            "top_to_bottom": int(np.where(comps[0])[0].min()) < int(np.where(comps[1])[0].min()),
            "mask_parity_L_vs_RGBA": bool((read_fg_mask(p_l) == read_fg_mask(p_rgba)).all()),
        }
    print(json.dumps(checks, ensure_ascii=False))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())