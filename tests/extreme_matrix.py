#!/usr/bin/env python3
"""极端用例矩阵(I4 全功能回归 / 老板 2026-12-27 指令④):边界输入过 CLI,断言"不崩、语义诚实"。

用例来源:WorkBuddy 拆分图层错误码约束(像素 ≥512×512、宽高比 1:16–16:1、alpha 通道)
+ 边界形态(超小/超宽/超高/灰度/调色板/低对比/多元素/裁切式 RGBA)。
断言(每用例):
  - exit ∈ {0,1}:0=四判据全绿,1=降级但交付(fill=none 语义);
  - exit=2 仅当 stderr 带可行动 LAYERIZE_FAIL 消息(四态),且任何退出码都不得有 Traceback;
  - exit ∈ {0,1} 时:report.json 可解析且含四判据键,layers.psd 产出。
用法: .venv/bin/python tests/extreme_matrix.py  (慢:matting CPU 重,约 2-4 分钟)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def _grad(w: int, h: int) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[..., 0] = (xx * 255 // max(w - 1, 1)).astype(np.uint8)
    arr[..., 1] = ((yy * 200 // max(h - 1, 1)) + 30).clip(0, 255).astype(np.uint8)
    arr[..., 2] = 140
    return arr


def build_cases(td: Path) -> list[tuple[str, Path]]:
    cases: list[tuple[str, Path]] = []

    def add(name: str, img: Image.Image) -> None:
        p = td / f"{name}.png"
        img.save(p)
        cases.append((name, p))

    im = Image.fromarray(_grad(512, 512))
    ImageDraw.Draw(im).ellipse([180, 180, 340, 340], fill=(220, 40, 40))
    add("e01_512", im)  # WorkBuddy 像素下限;我们无下限,应能跑

    im = Image.fromarray(_grad(256, 256))
    ImageDraw.Draw(im).ellipse([80, 80, 170, 170], fill=(40, 120, 220))
    add("e02_256", im)  # 低于 WorkBuddy 下限

    im = Image.fromarray(_grad(128, 2048))
    ImageDraw.Draw(im).ellipse([30, 900, 100, 1100], fill=(220, 40, 40))
    add("e03_1x16", im)  # 极端宽高比 1:16

    im = Image.fromarray(_grad(2048, 128))
    ImageDraw.Draw(im).ellipse([900, 30, 1100, 100], fill=(220, 40, 40))
    add("e04_16x1", im)  # 极端宽高比 16:1

    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([150, 150, 360, 360], fill=(60, 160, 90, 255))
    add("e05_rgba", im)  # 带既有透明区

    add("e06_gray", Image.fromarray(_grad(512, 512)[..., 0], mode="L"))  # 灰度

    im = Image.fromarray(_grad(64, 64))
    ImageDraw.Draw(im).ellipse([16, 16, 48, 48], fill=(220, 40, 40))
    add("e07_tiny", im)  # 超小

    add("e08_palette", Image.fromarray(_grad(512, 512)).convert("P"))  # 调色板

    im = Image.fromarray(_grad(1024, 1024))
    d = ImageDraw.Draw(im)
    for i in range(4):
        for j in range(3):
            x, y = 120 + i * 240, 160 + j * 300
            d.ellipse([x, y, x + 120, y + 120], fill=(30 * (i + 1), 90 + 20 * j, 200))
    add("e09_many", im)  # 多元素

    arr = np.full((512, 512, 3), 128, dtype=np.uint8)
    arr[250:260, 250:260] = 132  # 极弱对比 → mask 可能为空(--elements auto 空组件路径)
    add("e10_lowcontrast", Image.fromarray(arr))

    im = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([120, 120, 380, 380], fill=(200, 120, 60, 255))
    add("e11_cardlike", im)  # 裁切式(模拟踩 WorkBuddy 报错的卡片图形态)
    return cases


def main() -> int:
    results: dict[str, dict] = {}
    ok_all = True
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name, img_path in build_cases(td):
            out = td / f"out_{name}"
            r = subprocess.run(
                [sys.executable, "-m", "layerize.cli", "run", str(img_path),
                 "--out", str(out), "--elements", "auto", "--fill", "none"],
                capture_output=True, text=True, timeout=600, env=ENV, cwd=str(ROOT),
            )
            trace = "Traceback" in r.stderr
            rec: dict = {"exit": r.returncode, "traceback": trace}
            if r.returncode in (0, 1):
                rep_path = out / "report.json"
                rec["report_ok"] = rep_path.exists()
                if rep_path.exists():
                    rep = json.loads(rep_path.read_text())
                    rec["four_criteria"] = all(
                        k in rep for k in
                        ("composite_psnr_db", "isolation_ok", "bg_hole_ratio", "psd_roundtrip_ok"))
                rec["psd_ok"] = (out / "layers.psd").exists()
            elif r.returncode == 2:
                rec["actionable"] = "LAYERIZE_FAIL" in r.stderr
            ok = (not trace) and (
                (r.returncode in (0, 1)
                 and rec.get("report_ok") and rec.get("four_criteria") and rec.get("psd_ok"))
                or (r.returncode == 2 and rec.get("actionable"))
            )
            rec["ok"] = ok
            results[name] = rec
            ok_all = ok_all and ok
            print(f"{name}: exit={r.returncode} ok={ok} "
                  f"{json.dumps({k: v for k, v in rec.items() if k != 'exit'}, ensure_ascii=False)}")
    print(json.dumps(results, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())