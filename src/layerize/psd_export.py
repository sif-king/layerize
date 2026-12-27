"""图层栈(自底向上 RGBA)→ 分层 PSD + 合成预览。

用法:
    python -m layerize.psd_export <out_dir> <layer_0.png> <layer_1.png> ...  # 自底向上
    python -m layerize.psd_export <out_dir> --check   # 只回读校验已存在的 layers.psd

两条已验证的 psd-tools 语义(2026-12-27,坑库候选):
1. create_pixel_layer 先创建的层在 PSD 顶层 ⇒ 自底向上的栈须自顶向下创建;
2. 单像素层回读用 topil(),不用 composite()(后者对单层做混合/预乘,失真)。
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image
from psd_tools import PSDImage

from .composite import composite


def export(out_dir: Path, layer_paths: list[Path]) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    imgs = [Image.open(p).convert("RGBA") for p in layer_paths]
    w, h = imgs[0].size
    psd = PSDImage.new("RGBA", (w, h), color=(255, 255, 255, 0))
    n = len(imgs)
    for pos, im in enumerate(reversed(imgs)):  # 先创建的在顶层 ⇒ 自顶向下创建
        psd.create_pixel_layer(im, name=f"layer_{n - pos}", top=0, left=0)
    psd_path = out_dir / "layers.psd"
    psd.save(str(psd_path))

    arrs = [np.asarray(im).astype(np.float64) / 255 for im in imgs]
    comp = composite(arrs)
    comp_path = out_dir / "composite.png"
    Image.fromarray((comp * 255).round().clip(0, 255).astype(np.uint8)).save(comp_path)
    return {"psd": str(psd_path), "composite": str(comp_path), "n_layers": n}


def readback_check(out_dir: Path, layer_paths: list[Path]) -> dict:
    """回读 PSD,逐层与源图层比对(顺序与像素),返回最大差异。"""
    psd = PSDImage.open(str(out_dir / "layers.psd"))
    readback = [
        np.asarray(lay.topil().convert("RGBA"), dtype=np.float64) / 255
        for lay in reversed(list(psd))  # 迭代为顶→底,反转回自底向上
    ]
    src = [np.asarray(Image.open(p).convert("RGBA"), dtype=np.float64) / 255 for p in layer_paths]
    diffs = [round(float(np.abs(a - b).max()), 4) for a, b in zip(readback, src)]
    return {"n_readback": len(readback), "max_diffs": diffs, "ok": bool(readback and all(d < 0.02 for d in diffs))}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out_dir")
    ap.add_argument("layers", nargs="*", help="自底向上的图层 PNG")
    ap.add_argument("--check", action="store_true", help="只回读校验")
    args = ap.parse_args()
    out = Path(args.out_dir)
    if args.check:
        import json
        print(json.dumps(readback_check(out, [Path(p) for p in args.layers]), ensure_ascii=False))
        return
    import json
    print(json.dumps(export(out, [Path(p) for p in args.layers]), ensure_ascii=False))


if __name__ == "__main__":
    main()