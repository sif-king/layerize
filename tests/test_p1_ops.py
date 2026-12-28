"""P1 测试:能力门控(capabilities)+ 裁剪(crop)+ 导出(export)。

exit 0 = 全过。云依赖能力在缺模型时应 available=False 且带引导。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PY = sys.executable


def main() -> int:
    checks = {}
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    # 清除云令牌,测门控"缺模型"分支
    for k in ("MODELSCOPE_TOKEN", "LAYERIZE_MODELSCOPE_TOKEN", "LAYERIZE_FILL_ENDPOINT"):
        env.pop(k, None)
    sys.path.insert(0, str(SRC))

    from layerize.capabilities import check_capabilities

    caps = check_capabilities(load_env=False)
    checks["caps_structure"] = all(
        k in caps and {"available", "deps", "label", "guide"} <= set(v)
        for k, v in caps.items())
    checks["caps_local_always_on"] = caps["crop"]["available"] and caps["export"]["available"] \
        and caps["verify"]["available"] and caps["psd"]["available"]
    checks["caps_cloud_off_without_token"] = (
        not caps["edit"]["available"] and not caps["fill_large"]["available"]
        and caps["edit"]["guide"] != "")

    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "in.png"
        from PIL import Image
        Image.new("RGB", (32, 32), (200, 120, 80)).save(src)

        p = subprocess.run([PY, "-m", "layerize.cli", "crop", str(src),
                            "--box", "2,2,10,10", "--out", str(Path(td) / "c.png")],
                           capture_output=True, text=True, env=env)
        ok_crop = p.returncode == 0 and (Path(td) / "c.png").exists() \
            and Image.open(Path(td) / "c.png").size == (10, 10)
        checks["crop_works"] = ok_crop

        p = subprocess.run([PY, "-m", "layerize.cli", "export", str(src),
                            "--format", "webp", "--out", str(Path(td) / "e.webp")],
                           capture_output=True, text=True, env=env)
        checks["export_works"] = p.returncode == 0 and (Path(td) / "e.webp").exists()

        p = subprocess.run([PY, "-m", "layerize.cli", "caps"],
                           capture_output=True, text=True, env=env)
        checks["caps_cmd"] = p.returncode == 0 and "edit" in p.stdout

    print(json.dumps(checks, ensure_ascii=False))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())