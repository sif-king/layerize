"""语义图层分解:把一张图拆成「人物 / 物件 / 背景」等保留原图位置的整幅图层。

与 matting(只出显著前景抠图)不同,这里产出多个全画布 RGBA 层,默认位置=原图坐标,
可叠放(容器画板)或由用户拖出。人物用 DeepLabV3(COCO),物件用 BiRefNet 显著前景,
背景用 inpaint 做 amodal 补全。文字层需 OCR(可选,easyocr 可用时启用)。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

COCO_PERSON = 15
_PERSON_MODEL = None


def _person_model():
    global _PERSON_MODEL
    if _PERSON_MODEL is None:
        from torchvision.models.segmentation import (
            deeplabv3_resnet50, DeepLabV3_ResNet50_Weights)
        m = deeplabv3_resnet50(weights=DeepLabV3_ResNet50_Weights.DEFAULT)
        m.eval()
        _PERSON_MODEL = m
    return _PERSON_MODEL


def person_mask(img: Image.Image) -> np.ndarray:
    """DeepLabV3(COCO) 人物掩码,返回 bool[H,W]。模型单次加载。"""
    import torch
    import torchvision.transforms as T
    x = T.Compose([T.ToTensor(), T.Normalize(
        mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])])(img)[None]
    with torch.no_grad():
        cls = _person_model()(x)["out"].argmax(1)[0].numpy()
    m = cls == COCO_PERSON
    return _refine_mask(m)


def _refine_mask(m: "np.ndarray") -> "np.ndarray":
    """形态学闭运算+填洞,减少半空/破洞的人物层。"""
    import cv2
    u8 = (m.astype(np.uint8)) * 255
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    u8 = cv2.morphologyEx(u8, cv2.MORPH_CLOSE, k)
    # 填洞:取反再闭再取反
    inv = cv2.bitwise_not(u8)
    inv = cv2.morphologyEx(inv, cv2.MORPH_CLOSE, k)
    u8 = cv2.bitwise_not(inv)
    return u8 > 127


def salient_mask(src: Path, model_dir: Path, res: int = 1024) -> np.ndarray:
    """BiRefNet 显著前景掩码,返回 bool[H,W](含人物)。src 为图片路径。"""
    from .matting import matte
    st = matte(src, model_dir.parent / "_seg", model_dir, res)
    mk = st["mask"]
    if isinstance(mk, (str, Path)):
        a = np.asarray(Image.open(str(mk)).convert("L"))
    elif isinstance(mk, Image.Image):
        a = np.asarray(mk.convert("L"))
    else:
        a = np.asarray(mk)
    return a > 0.5


def inpaint(img: Image.Image, mask: np.ndarray) -> Image.Image:
    """对 mask 区域做 cv2 inpaint,得到 amodal 背景。"""
    import cv2
    rgb = np.asarray(img.convert("RGB"))
    m = mask.astype(np.uint8) * 255
    return Image.fromarray(cv2.inpaint(rgb, m, 5, cv2.INPAINT_TELEA)).convert("RGBA")


def overlay(img: Image.Image, mask: np.ndarray) -> Image.Image:
    """原图仅保留 mask 区,其余透明 → 全画布 RGBA 层(位置=原图)。"""
    rgb = np.asarray(img.convert("RGB")).astype(np.float64)
    a = mask.astype(np.float64) * 255
    arr = np.dstack([rgb, a[..., None]]).round().clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def semantic_layers(src: Path, outdir: Path, model_dir: Path,
                    res: int = 1024) -> list[dict]:
    """产出 [person, object, background] 全画布层,返回 [{name, path}]。

    person=人物掩码层; object=显著前景减人物; background=inpaint(显著前景)。
    """
    img = Image.open(src).convert("RGB")
    outdir.mkdir(parents=True, exist_ok=True)
    per = person_mask(img)
    sal = salient_mask(src, model_dir, res)
    obj = sal & ~per
    # 文字层(RapidOCR);背景补全需同时移除前景与文字
    from .ocr import text_mask
    txt = text_mask(src, img.size[::-1]) if _ocr_available() else None
    removed = sal | (txt if txt is not None else np.zeros_like(sal))
    specs = [("person", ("rgba", per)),
             ("object", ("rgba", obj))]
    if txt is not None:
        specs.append(("text", ("rgba", txt)))
    specs.append(("background", ("inpaint", removed)))
    layers = []
    for name, (kind, mask) in specs:
        p = outdir / f"layer_{name}.png"
        (inpaint(img, mask) if kind == "inpaint" else overlay(img, mask)).save(p)
        layers.append({"name": name, "path": p})
    return layers


_OCR_OK = None


def _ocr_available() -> bool:
    global _OCR_OK
    if _OCR_OK is None:
        try:
            import rapidocr  # noqa: F401
            _OCR_OK = True
        except Exception:
            _OCR_OK = False
    return _OCR_OK