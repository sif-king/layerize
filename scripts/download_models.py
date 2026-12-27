"""下载抠图/补全权重到 models/(权重不入库,.gitignore 已排除)。

用法:
    pip install -U huggingface_hub
    python scripts/download_models.py

来源(hf-mirror 国内可达):BiRefNet=ZhengPeng7/BiRefNet(抠图,~444MB);
LaMa=opencv/inpainting_lama(本地补全,~92MB)。可用 HF_ENDPOINT 覆盖镜像端点。
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    from huggingface_hub import snapshot_download

    models = ROOT / "models"
    models.mkdir(exist_ok=True)

    # BiRefNet 抠图权重(trust_remote_code 需要 .py 与 config.json)
    snapshot_download(
        "ZhengPeng7/BiRefNet", local_dir=str(models),
        allow_patterns=["*.safetensors", "*.py", "config.json"],
    )
    # 代码约定:model.safetensors 是指向 BiRefNet-model.safetensors 的软链
    w = models / "BiRefNet-model.safetensors"
    link = models / "model.safetensors"
    if w.exists() and not link.exists():
        link.symlink_to(w.name)

    # LaMa 本地补全权重
    snapshot_download("opencv/inpainting_lama", local_dir=str(models / "lama"))

    print(f"权重就绪: {models}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())