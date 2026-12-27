"""图层栈合成原语(单一实现):src-over 合成与 uint8 转换。

verify.py 与 psd_export.py 共用本模块(C4:重复实现比没有实现更贵)。
alpha 语义:straight(非预乘),见 docs/DECISIONS/0002。
"""
from __future__ import annotations

import numpy as np


def src_over(acc: np.ndarray, layer: np.ndarray) -> np.ndarray:
    """layer over acc,float64 RGBA straight-alpha 合成。"""
    a = layer[..., 3:4]
    return np.concatenate(
        [layer[..., :3] * a + acc[..., :3] * (1 - a), a + acc[..., 3:4] * (1 - a)], axis=-1
    )


def composite(layers: list[np.ndarray]) -> np.ndarray:
    """自底向上逐层合成:底层为画布基线(原样置入),上层逐层 src-over 其上。

    为什么不用零画布起步(T1 回归 2026-12-27):src_over 的非归一化公式
    `rgb + acc_rgb*(1-a)` 只在 acc 已是不透明合成时成立;零画布会让半透明底层
    的 RGB 先被自身 alpha 衰减,上层再合成到衰减后的基底上 → 软边区变暗
    (fill=none 栈合成曾实测 41dB,真值无损;tests/selftest_synth.py 场景二锁此回归)。
    底层=画布是图层栈契约(DECISIONS/0002):底层 RGB 通道承载原图像素、alpha 标洞,
    洞由上层覆盖;洞风险由 bg_hole_ratio 单独判,不走 PSNR。
    """
    acc = layers[0].copy()
    for la in layers[1:]:
        acc = src_over(acc, la)
    return acc


def to_u8(x: np.ndarray) -> np.ndarray:
    return (x * 255).round().clip(0, 255).astype(np.uint8)