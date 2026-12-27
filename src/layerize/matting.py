"""BiRefNet 本地抠图(像素保真路线):原图 → 前景 alpha mask → RGBA 抠图。

用法:
    python -m layerize.matting <input.png> <out_dir> [--model-dir DIR] [--res 1024]

模型目录解析顺序:--model-dir > 环境变量 LAYERIZE_BIREFNET_DIR > <repo>/models。
权重为 fp16 存储,CPU 推理必须 model.float()(已验证坑,2026-12-27)。
实测:Mac CPU 1024x1024 单图推理 ~14s(证据见 PROJECT-STATE/2026-12-27.md)。
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image


def _resolve_model_dir(cli_dir: str | None) -> Path:
    if cli_dir:
        return Path(cli_dir)
    env = os.environ.get("LAYERIZE_BIREFNET_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "models"


def matte(input_path: Path, out_dir: Path, model_dir: Path, res: int = 1024) -> dict:
    import torch
    from torchvision import transforms
    from transformers import AutoModelForImageSegmentation

    model = AutoModelForImageSegmentation.from_pretrained(str(model_dir), trust_remote_code=True)
    model.eval().float()  # 权重 fp16 存储,CPU 推理须转 float32

    img = Image.open(input_path).convert("RGB")
    proc = transforms.Compose([
        transforms.Resize((res, res)),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])(img).unsqueeze(0)

    t0 = time.time()
    with torch.no_grad():
        pred = model(proc)[-1].float().sigmoid().cpu()[0].squeeze()
    infer_s = round(time.time() - t0, 1)

    mask = transforms.ToPILImage()(pred.mul(255).round().byte()).resize(img.size)
    out_dir.mkdir(parents=True, exist_ok=True)
    mask.save(out_dir / "mask.png")
    rgba = np.dstack([np.asarray(img), np.asarray(mask)])
    cutout = out_dir / "cutout.png"
    Image.fromarray(rgba).save(cutout)

    m = np.asarray(mask).astype(np.float64) / 255
    stats = {
        "infer_seconds": infer_s,
        "fg_coverage": round(float((m > 0.5).mean()), 3),
        "soft_edge_ratio": round(float(((m > 0.05) & (m < 0.95)).mean()), 4),
        "mask": str(out_dir / "mask.png"),
        "cutout": str(cutout),
    }
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("out")
    ap.add_argument("--model-dir", default=None)
    ap.add_argument("--res", type=int, default=1024)
    args = ap.parse_args()
    stats = matte(Path(args.input), Path(args.out), _resolve_model_dir(args.model_dir), args.res)
    import json
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()