#!/usr/bin/env python3
"""验收自测(合成数据):证明验收 harness 本身正确,exit 0 = 全绿。

走真实路径:子进程跑 `python -m layerize.verify`(与 CLI 主流程同一函数),
解析其 report.json 后对四判据断言。合成数据的期望值:
composite PSNR>=60(合成保真无损)、层隔离 leak=0、背景空洞=0、PSD 回读一致。
原图用独立实现的 src-over 合成(交叉验证 verify 的合成公式,防恒真)。

用法: python3 tests/selftest_synth.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def build_synthetic(st: Path) -> tuple[Path, list[Path]]:
    h, w = 64, 96
    yy, xx = np.mgrid[0:h, 0:w]
    # 底层:不透明渐变背景
    bg = np.zeros((h, w, 4), dtype=np.uint8)
    bg[..., 0] = (xx * 255 // w).astype(np.uint8)
    bg[..., 1] = 128
    bg[..., 2] = (yy * 255 // h).astype(np.uint8)
    bg[..., 3] = 255
    # 中层:不透明圆
    circle = ((xx - 30) ** 2 + (yy - 30) ** 2) < 400
    mid = np.zeros((h, w, 4), dtype=np.uint8)
    mid[..., 0] = 255
    mid[..., 3] = np.where(circle, 255, 0).astype(np.uint8)
    # 顶层:半透明矩形(压在圆上,制造遮挡)
    rect = (xx > 50) & (xx < 90) & (yy > 10) & (yy < 50)
    top = np.zeros((h, w, 4), dtype=np.uint8)
    top[..., 2] = 255
    top[..., 3] = np.where(rect, 128, 0).astype(np.uint8)

    layers = [bg, mid, top]
    paths = []
    for i, la in enumerate(layers):
        p = st / f"layer_{i}.png"
        Image.fromarray(la).save(p)
        paths.append(p)

    # 原图 = 三层 src-over 合成(独立实现,交叉验证 verify 的公式)
    acc = np.zeros((h, w, 4), dtype=np.float64)
    for la in layers:
        a = la.astype(np.float64) / 255.0
        rgb = a[..., :3] * a[..., 3:]
        al = a[..., 3:]
        acc = np.concatenate([rgb + acc[..., :3] * (1 - al), al + acc[..., 3:] * (1 - al)], -1)
    orig = st / "orig.png"
    Image.fromarray((acc * 255).round().clip(0, 255).astype(np.uint8)).save(orig)
    return orig, paths


def build_holed(st: Path) -> tuple[Path, list[Path]]:
    """场景二(T1 回归 2026-12-27):带洞底层 + 软边带双层半透明。

    锁两件事:① 合成必须无损——底层是画布基线,不得被自身 alpha 衰减
    (零画布 src_over 会把半透明底层 RGB 衰减,软边区变暗:fill=none 栈曾实测 41dB,真值无损);
    ② 洞必须被 bg_hole_ratio 显式标记(exit 1 降级语义依赖它)。
    形态取自真实 demo:物体内部不透明、软边带两层各半透明(BiRefNet soft edge)。
    """
    h, w = 64, 96
    yy, xx = np.mgrid[0:h, 0:w]
    orig = np.zeros((h, w, 3), dtype=np.uint8)
    orig[..., 0] = (xx * 255 // w).astype(np.uint8)
    orig[..., 1] = 128
    orig[..., 2] = (yy * 255 // h).astype(np.uint8)
    orig_p = st / "orig_holed.png"
    Image.fromarray(orig).save(orig_p)

    d2 = (xx - 48) ** 2 + (yy - 32) ** 2
    fg_a = np.zeros((h, w), dtype=np.uint8)
    fg_a[d2 < 200] = 255                 # 物体内部:不透明
    fg_a[(d2 >= 200) & (d2 < 400)] = 128  # 软边带:两层各半透明
    bg_a = (255 - fg_a).astype(np.uint8)
    bg_p, fg_p = st / "holed_bg.png", st / "holed_fg.png"
    Image.fromarray(np.dstack([orig, bg_a])).save(bg_p)
    Image.fromarray(np.dstack([orig, fg_a])).save(fg_p)
    return orig_p, [bg_p, fg_p]


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        st = Path(td)
        orig, paths = build_synthetic(st)
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        r = subprocess.run(
            [sys.executable, "-m", "layerize.verify", str(orig), *[str(p) for p in paths]],
            capture_output=True, text=True, timeout=180, env=env, cwd=str(ROOT),
        )
        print(r.stdout[-2000:])
        if r.returncode != 0:
            print("STDERR:", r.stderr[-1500:])
            return 1
        report = json.loads((st / "out" / "report.json").read_text())
        # 证据落盘(PROJECT-STATE/evidence),供 E2E-DATA 指位
        ev = ROOT / "PROJECT-STATE" / "evidence"
        if not ev.exists():
            ev.mkdir(parents=True)
        (ev / "selftest-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))

        # 场景二:带洞底层+软边(T1 回归:合成衰减 bug 在此场景为红)
        orig2, paths2 = build_holed(st)
        r2 = subprocess.run(
            [sys.executable, "-m", "layerize.verify", str(orig2), *[str(p) for p in paths2]],
            capture_output=True, text=True, timeout=180, env=env, cwd=str(ROOT),
        )
        if r2.returncode != 0:
            print("STDERR2:", r2.stderr[-1500:])
            return 1
        report2 = json.loads((st / "out" / "report.json").read_text())
        (ev / "selftest-report-holed.json").write_text(json.dumps(report2, ensure_ascii=False, indent=2))
    checks = {
        "n_layers": report["n_layers"] == 3,
        "composite_lossless": report["composite_psnr_db"] >= 60,
        "isolation_ok": report["isolation_ok"],
        "no_bg_holes": report["bg_hole_ratio"] == 0.0,
        "psd_roundtrip": report["psd_roundtrip_ok"],
        "ghost_low": report.get("ghost_risk_ratio", 1.0) < 0.5,
        "holed_composite_lossless": report2["composite_psnr_db"] >= 60,
        "holed_holes_marked": report2["bg_hole_ratio"] > 0,
        "holed_isolation": report2["isolation_ok"],
        "holed_psd_roundtrip": report2["psd_roundtrip_ok"],
    }
    print(json.dumps(checks, ensure_ascii=False))
    print(json.dumps({k: report[k] for k in
                      ("composite_psnr_db", "bg_hole_ratio", "psd_layers_readback")},
                     ensure_ascii=False))
    print(json.dumps({"holed": {k: report2[k] for k in
                                ("composite_psnr_db", "bg_hole_ratio", "psd_roundtrip_ok")}},
                     ensure_ascii=False))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())