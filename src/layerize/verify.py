"""验证 harness:图层 PNG → PSD 封装 + 数值验收(合成保真/层隔离/背景空洞/PSD 回读)。

用法: verify.py <original.png> <layer_0.png> <layer_1.png> ... (自底向上顺序)
输出: 同目录 out/ 下 composite.png、report.json
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from psd_tools import PSDImage

from .composite import composite, to_u8

# 验收阈值 = 配置(变更走 DECISIONS,不散落魔法数,门禁 C7)
# 门控指标 = composite_psnr_unedited_db(非编辑区保真,业界验收判据③):
#   排除"洞掩码+羽化带"后,合成必须逐像素==原图(健康栈≈99);
#   能抓:mask 错位、后端越界改图、错序/丢层破坏栈(<20)。
# 信息指标 = composite_psnr_db(全局合成):补全栈在软边环有固有双混合偏差
#   (bg=补全内容 vs 原边像素,架构取舍,见 ADR-0005 增补;云栈实测 ~31),
#   只解释不作门;带洞栈(fill=none/partial)全局合成按契约无损(底层=画布基线)。
# 旧口径"填充栈 45-68 / 带洞栈 43.6"作废:前者混入羽化带偏差,后者是零画布 bug 测量值。
COMPOSITE_PSNR_MIN = 45.0
FEATHER_PX = 8  # 与 fill 羽化同值:非编辑区 = 洞掩码外扩 FEATHER_PX 的补集
LEAK_MAX = 0.02       # 层隔离:去层后包围盒外最大差异
BBOX_ALPHA_MIN = 0.02 # 层隔离:判定层包围盒的 alpha 下限
ALPHA_HI = 0.5        # 背景空洞:上层 alpha 高于此值算"有内容"
ALPHA_LO = 0.5        # 背景空洞:底层 alpha 低于此值算"洞"
ROUNDTRIP_MAX = 0.02  # PSD 回读:逐层最大差异


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return 99.0 if mse == 0 else float(10 * np.log10(255**2 / mse))


def run(orig_path: Path, layer_paths: list[Path], out_dir: Path | None = None,
        exclude_mask_path: Path | None = None) -> dict:
    """验收主流程(单一实现):CLI 与 layerize.cli 共用(门禁:验证走真实路径)。

    exclude_mask_path: 补全洞掩码(L 灰度,fg=洞);给出时额外报"非编辑区保真"
    (洞掩码外扩 FEATHER_PX 的补集上,合成必须==原图),作门控指标。
    """
    out = Path(out_dir) if out_dir else Path(orig_path).parent / "out"
    if not out.exists():
        out.mkdir()

    orig = np.asarray(Image.open(orig_path).convert("RGB"), dtype=np.float64) / 255.0
    layers = [
        np.asarray(Image.open(p).convert("RGBA"), dtype=np.float64) / 255.0
        for p in layer_paths
    ]

    # 1) 合成保真:逐层 alpha 合成回原图
    comp = composite(layers)
    comp_rgb = comp[..., :3]
    l1 = float(np.mean(np.abs(comp_rgb - orig)))
    report = {
        "n_layers": len(layers),
        "size": [int(layers[0].shape[1]), int(layers[0].shape[0])],
        "composite_rgb_l1": round(l1, 4),
        "composite_psnr_db": round(psnr(to_u8(comp_rgb), to_u8(orig)), 2),
    }
    Image.fromarray(to_u8(comp)).save(out / "composite.png")

    # 1b) 非编辑区保真(门控):洞掩码外扩羽化带取补集,合成须逐像素==原图
    if exclude_mask_path is not None and Path(exclude_mask_path).exists():
        from PIL import ImageFilter

        from .masks import read_fg_mask
        edited = read_fg_mask(exclude_mask_path)
        m = Image.fromarray((edited * 255).astype(np.uint8), "L").filter(
            ImageFilter.MaxFilter(2 * FEATHER_PX + 1))
        edited = np.asarray(m) > 128
        unedited = ~edited
        if unedited.any():
            report["composite_psnr_unedited_db"] = round(
                psnr(to_u8(comp_rgb[unedited]), to_u8(orig[unedited])), 2)
        else:
            report["composite_psnr_unedited_db"] = 0.0

    # 2) 层隔离:去掉第 i 层后,差异应只落在第 i 层的 alpha 包围盒内
    isolation_ok, isolation_detail = True, []
    for i, la in enumerate(layers):
        without = composite(layers[:i] + layers[i + 1 :])
        diff = np.abs(without[..., :3] - comp[..., :3]).max(axis=-1)
        ys, xs = np.where(la[..., 3] > BBOX_ALPHA_MIN)
        if len(ys) == 0:
            isolation_detail.append({"layer": i, "empty": True})
            continue
        y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
        outside = diff.copy()
        outside[y0 : y1 + 1, x0 : x1 + 1] = 0
        leak = float(outside.max())
        isolation_detail.append(
            {"layer": i, "bbox": [int(x0), int(y0), int(x1), int(y1)], "leak_outside_bbox": round(leak, 4)}
        )
        if leak > LEAK_MAX:
            isolation_ok = False
    report["isolation_ok"] = isolation_ok
    report["isolation_detail"] = isolation_detail

    # 3) 背景空洞:上层有 alpha 而底层 alpha≈0 的像素占比(挪层露洞风险)
    upper_alpha = np.max([la[..., 3] for la in layers[1:]], axis=0) if len(layers) > 1 else np.zeros(orig.shape[:2])
    bottom_alpha = layers[0][..., 3]
    holes = float(np.mean((upper_alpha > ALPHA_HI) & (bottom_alpha < ALPHA_LO)))
    report["bg_hole_ratio"] = round(holes, 4)
    report["bottom_layer_alpha_mean"] = round(float(bottom_alpha.mean()), 4)

    # 4) 鬼影风险(信息指标,不作 pass/fail 门):fg 区域(逐像素 alpha,非包围盒——bbox 四角
    #    非 fg 处填充栈也等于原图,用 bbox 会假阳)内底层不透明且与原图逐像素相同的占比。
    #    =1 意味背景板烧进了主体(挪层露鬼影,需补全槽位);filled 栈应趋近 0。
    ghost = 0.0
    if len(layers) > 1:
        upper_a = np.max([la[..., 3] for la in layers[1:]], axis=0)
        fg_m = upper_a > ALPHA_HI
        if fg_m.any():
            same = (np.abs(layers[0][..., :3] - orig) < 1 / 255).all(axis=-1)
            same &= layers[0][..., 3] > ALPHA_HI
            ghost = float((same & fg_m).sum() / fg_m.sum())
    report["ghost_risk_ratio"] = round(ghost, 4)

    # 5) PSD 封装 + 回读
    psd_path = out / "layers.psd"
    w, h = int(layers[0].shape[1]), int(layers[0].shape[0])
    psd = PSDImage.new("RGBA", (w, h), color=(255, 255, 255, 0))
    n = len(layers)
    # psd-tools:先创建的层在 PSD 顶层,故自顶向下创建;名称按原始自底向上索引
    for pos, la in enumerate(reversed(layers)):
        psd.create_pixel_layer(Image.fromarray(to_u8(la)), name=f"layer_{n - pos}", top=0, left=0)
    psd.save(str(psd_path))
    re = PSDImage.open(str(psd_path))
    readback = []
    for lay in reversed(list(re)):  # psd-tools 迭代为顶→底,反转回自底向上
        # 单像素层读原始数据用 topil();composite() 会对单层做混合/预乘,失真
        readback.append(np.asarray(lay.topil().convert("RGBA"), dtype=np.float64) / 255.0)
    readback_ok = len(readback) == len(layers) and all(
        np.abs(a - b).max() < ROUNDTRIP_MAX for a, b in zip(readback, layers)
    )
    report["psd_path"] = str(psd_path)
    report["psd_layers_readback"] = len(readback)
    report["psd_roundtrip_ok"] = bool(readback_ok)
    report["readback_max_diffs"] = [
        round(float(np.abs(a - b).max()), 4) for a, b in zip(readback, layers)
    ]
    report["readback_names"] = [lay.name for lay in re]

    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    orig_path, layer_paths = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
    print(json.dumps(run(orig_path, layer_paths), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()