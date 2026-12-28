"""能力门控:声明每个能力的模型/权重依赖,运行时检查可用性并给引导。

定位(2026-12-28 v2):layerize 分两层——引擎(本包)+UI(画布)。UI/CLI 据此门控:
云依赖能力(编辑/文字替换/大洞补全)在缺模型时禁用+引导;本地能力照常。
网页版(serve)脱离 agent 时读 .env 自接模型,未配置则禁用云功能+引导。
"""
from __future__ import annotations

import os
from pathlib import Path

# 依赖类型: none=纯本地计算; local-weights=本地神经权重(离线); local-lib=本地库(cv2 等); cloud-ai=云端 AI 模型
CAPABILITIES = {
    "matting": {
        "label": "背景移除/抠图/拆分图层",
        "deps": "local-weights",
        "guide": "python scripts/download_models.py 下载 BiRefNet 权重",
    },
    "fill_small": {
        "label": "补全(小洞,本地)",
        "deps": "local-lib",
        "guide": "pip install -r requirements-fill.txt (cv2/LaMa)",
    },
    "fill_large": {
        "label": "补全(大洞高质量,云)",
        "deps": "cloud-ai",
        "guide": ".env 设 MODELSCOPE_TOKEN(ModelScope)或 LAYERIZE_FILL_ENDPOINT(OpenAI 兼容)",
    },
    "edit": {
        "label": "逐层编辑/文字替换(云)",
        "deps": "cloud-ai",
        "guide": ".env 设 MODELSCOPE_TOKEN 或 LAYERIZE_FILL_ENDPOINT;或在 agent 会话内使用",
    },
    "crop": {"label": "裁剪", "deps": "none", "guide": ""},
    "export": {"label": "导出多格式", "deps": "none", "guide": ""},
    "psd": {"label": "分层 PSD 封装", "deps": "none", "guide": ""},
    "verify": {"label": "四判据验收", "deps": "none", "guide": ""},
}


def _has_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _model_dir_ready() -> bool:
    from .matting import _resolve_model_dir

    try:
        d = _resolve_model_dir(None)
        return (d / "model.safetensors").exists()
    except Exception:
        return False


def _cloud_ready(load_env: bool = True) -> bool:
    if load_env:
        from .fill import _load_dotenv

        _load_dotenv()
    return bool(os.environ.get("MODELSCOPE_TOKEN")
                or os.environ.get("LAYERIZE_MODELSCOPE_TOKEN")
                or os.environ.get("LAYERIZE_FILL_ENDPOINT"))


def check_capabilities(load_env: bool = True) -> dict:
    """返回 {cap: {available, deps, label, guide}};供 CLI caps / UI 门控共用。

    load_env=False 时不读 .env(测试用,验证"缺模型"门控分支)。
    """
    out = {}
    for cap, meta in CAPABILITIES.items():
        deps = meta["deps"]
        if deps == "none":
            avail = _has_module("PIL") or _has_module("numpy")
        elif deps == "local-lib":
            avail = _has_module("cv2")
        elif deps == "local-weights":
            avail = _has_module("torch") and _model_dir_ready()
        elif deps == "cloud-ai":
            avail = _cloud_ready(load_env)
        else:
            avail = False
        out[cap] = {
            "available": bool(avail),
            "deps": deps,
            "label": meta["label"],
            "guide": "" if avail else meta["guide"],
        }
    return out