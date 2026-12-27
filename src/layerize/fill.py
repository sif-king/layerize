"""补全/编辑槽位:可插拔后端(DECISIONS/0003;老板 2026-12-27 拍板 DECIDED-DATA ①②)。

fill 后端(优先级即 auto 路由序):
  cloud      — OpenAI 兼容 /v1/images/edits;配置 LAYERIZE_FILL_ENDPOINT / LAYERIZE_FILL_API_KEY / LAYERIZE_FILL_MODEL
  modelscope — ModelScope API-Inference 异步任务(Qwen-Image-Edit-2509);配置 .env 的 MODELSCOPE_TOKEN
  lama       — LaMa 开权重神经 inpaint(CPU,窗口式);大洞质量有限 → 分层路由(见下)
  local      — cv2 inpaint(Telea) 回退;放射状条纹,仅小洞应急
  none       — 显式跳过:bg 保留洞,CLI 标记 fill_skipped(不静默降级,C6/K02)
edit 后端:cloud / modelscope(image+prompt → 编辑图);缺配置 fail loudly。

分层路由(老板 2026-12-27 问"留洞还是补全"后的定论):**补全是默认,但只在填得好时补**。
大洞(最大连通洞边长 > LARGE_HOLE_SIDE_PX)本地后端必糊(LaMa 原生 512/窗口上限 1024),
auto 模式下降级为"留洞+显式标记"(宁可诚实露洞,不做欺骗性涂抹);有云配置则走云。
洞掩码用低阈值+膨胀(FILL_MASK_MIN/FILL_DILATE_PX):含软边、吃 halo,防物体边缘烧进 bg(K29)。
"""
from __future__ import annotations

import base64
import os
import time
from pathlib import Path

DEFAULT_PROMPT = "补全被遮挡的区域,保持其余内容与构图完全不变"
# prompt 框架按 2026-12-27 成熟方案调研定案:写"缺失区应补成什么"(上下文延续),
# 不写"删除什么"(删除框架易诱发模型补出新前景);禁新增主体;非目标区逐像素不变。
FILL_PROMPT_MODELSCOPE = (
    "图中的白色区域是缺失区域,请补全为与周围环境连贯一致的背景"
    "(纹理、光影、透视自然延续);不要添加任何新的前景主体、人物或文字;"
    "图像中非白色区域保持完全不变"
)

# 分层路由阈值(观测值标定,改前实测;非永久规则)
LARGE_HOLE_SIDE_PX = 896   # 与 LaMa 窗口容量对齐:max_window 1024 - 2×margin 64;超过即装不下
FILL_MASK_MIN = 0.05       # 洞掩码低阈值:含 BiRefNet 软边,防边缘晕环烧进 bg
FILL_DILATE_PX = 4         # 洞掩码外扩像素:吃掉软边 halo


class FillError(RuntimeError):
    """槽位失败:消息必须含一条可行动作(门禁 U2)。"""


def _cloud_cfg(endpoint: str | None, api_key: str | None, model: str | None):
    endpoint = endpoint or os.environ.get("LAYERIZE_FILL_ENDPOINT")
    api_key = api_key or os.environ.get("LAYERIZE_FILL_API_KEY")
    model = model or os.environ.get("LAYERIZE_FILL_MODEL")
    if not endpoint:
        raise FillError(
            "云端补全未配置:设置 LAYERIZE_FILL_ENDPOINT(OpenAI 兼容 /v1/images/edits),"
            "或改用 --fill local / --fill none"
        )
    return endpoint, api_key, model


def _post_edits(endpoint: str, api_key: str | None, model: str | None, prompt: str,
                image_path: Path, mask_path: Path | None, out_path: Path, timeout: int) -> None:
    import requests

    endpoint = endpoint.rstrip("/")
    if not endpoint.endswith("/images/edits"):
        endpoint += "/v1/images/edits"
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    files = {"image": (image_path.name, open(image_path, "rb"), "image/png")}
    if mask_path:
        files["mask"] = (mask_path.name, open(mask_path, "rb"), "image/png")
    data = {"prompt": prompt}
    if model:
        data["model"] = model
    try:
        r = requests.post(endpoint, headers=headers, files=files, data=data, timeout=timeout)
    except requests.RequestException as e:
        raise FillError(f"云端补全请求失败({e}):检查 LAYERIZE_FILL_ENDPOINT 可达性") from e
    if r.status_code != 200:
        raise FillError(f"云端补全返回 {r.status_code}:{r.text[:200]}")
    try:
        item = r.json()["data"][0]
    except (KeyError, IndexError, ValueError) as e:
        raise FillError(f"云端补全响应结构不符 OpenAI edits 约定:{r.text[:200]}") from e
    if "b64_json" in item:
        out_path.write_bytes(base64.b64decode(item["b64_json"]))
    elif "url" in item:
        dl = requests.get(item["url"], timeout=timeout)
        if dl.status_code != 200:
            raise FillError(f"补全图下载失败 {dl.status_code}")
        out_path.write_bytes(dl.content)
    else:
        raise FillError("云端补全响应缺 b64_json/url 字段")


def fill_cloud(holes_path: Path, mask_path: Path, out_path: Path, *,
               endpoint=None, api_key=None, model=None, prompt=DEFAULT_PROMPT,
               timeout=120) -> Path:
    from .masks import read_fg_mask, write_fill_mask

    ep, key, mdl = _cloud_cfg(endpoint, api_key, model)
    # OpenAI edits 约定:mask 的 alpha=0 标记待补全区;本地灰度 mask 先转换
    cloud_mask = out_path.with_name("_cloud_mask.png")
    write_fill_mask(cloud_mask, read_fg_mask(mask_path), for_cloud=True)
    _post_edits(ep, key, mdl, prompt, holes_path, cloud_mask, out_path, timeout)
    return out_path


def fill_local(holes_path: Path, mask_path: Path, out_path: Path, *, radius=5) -> Path:
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        raise FillError(f"本地补全缺依赖({e}):pip install -r requirements-fill.txt") from e
    from PIL import Image

    from .masks import read_fg_mask

    img = np.asarray(Image.open(holes_path).convert("RGB"))
    hole_mask = read_fg_mask(mask_path).astype(np.uint8) * 255  # fg 覆盖处=洞
    try:
        filled = cv2.inpaint(img, hole_mask, radius, cv2.INPAINT_TELEA)
    except cv2.error as e:
        raise FillError(f"cv2 inpaint 失败({e}):检查 mask 与图像同尺寸") from e
    Image.fromarray(filled).convert("RGBA").save(out_path)
    return out_path


def lama_weights_path() -> Path:
    return Path(__file__).resolve().parents[2] / "models" / "lama" / "inpainting_lama_2025jan.onnx"


def _lama_infer(net, image_bgr: np.ndarray, mask_u8: np.ndarray) -> np.ndarray:
    """复刻官方 lama.py 的 I/O 契约(blobFromImage 双输入 + transpose/resize),窗口原生分辨率进出。"""
    import cv2
    import numpy as np
    h, w = image_bgr.shape[:2]
    image_blob = cv2.dnn.blobFromImage(image_bgr, 0.00392, (512, 512), (0, 0, 0), False, False)
    mask_blob = cv2.dnn.blobFromImage(mask_u8, 1.0, (512, 512), (0,), swapRB=False, crop=False)
    mask_blob = (mask_blob > 0).astype(np.float32)
    net.setInput(image_blob, "image")
    net.setInput(mask_blob, "mask")
    result = np.transpose(net.forward()[0], (1, 2, 0)).astype(np.uint8)
    return cv2.resize(result, (w, h))


def fill_lama(holes_path: Path, mask_path: Path, out_path: Path, *,
              min_window=512, max_window=1024, margin=64) -> Path:
    """LaMa(开权重神经 inpaint,CPU 可跑)窗口式填充:逐连通洞裁窗推理贴回,保填充分辨率。

    取代 cv2 Telea 的放射状条纹(老板 2026-12-27 指令:先试改进本地算法)。
    权重:hf-mirror opencv/inpainting_lama(inpainting_lama_2025jan.onnx,92.6MB)。
    """
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        raise FillError(f"本地补全缺依赖({e}):pip install -r requirements-fill.txt") from e
    from .masks import read_fg_mask

    onnx = lama_weights_path()
    if not onnx.exists():
        raise FillError(f"LaMa 权重缺失:{onnx}(下载:hf-mirror.com/opencv/inpainting_lama)")
    net = cv2.dnn.readNetFromONNX(str(onnx))
    img = cv2.imread(str(holes_path))
    mask_u8 = read_fg_mask(mask_path).astype(np.uint8) * 255
    num, labels, stats, _cent = cv2.connectedComponentsWithStats(mask_u8, 8)
    out = img.copy()
    hole_unfilled = mask_u8.copy()  # 起点:所有洞都未填;组件成功填充后清除标记
    for i in range(1, num):
        x, y, w, h, area = stats[i]
        if area < 64:
            continue  # 碎屑(蒸汽毛边等):保持洞,诚实
        if max(w, h) > max_window - 2 * margin:
            continue  # 大洞装不下窗口:保持洞——不做部分填充(窗口只盖住洞一部分会留垃圾,2026-12-27 demo 实证)
        cx, cy = x + w // 2, y + h // 2
        side = int(min(max(max(w, h) + 2 * margin, min_window), max_window))
        x0 = max(0, min(cx - side // 2, img.shape[1] - side))
        y0 = max(0, min(cy - side // 2, img.shape[0] - side))
        win = img[y0:y0 + side, x0:x0 + side]
        win_mask = mask_u8[y0:y0 + side, x0:x0 + side]
        filled_win = _lama_infer(net, win, win_mask).astype(np.float64)
        # 只贴洞区+向外 8px 羽化:洞内全量采纳填充,洞外渐隐回原背景。
        # 禁止向内羽化(会把物体边缘像素混进填充 → 鬼影/涂抹边缘,2026-12-27 老板 demo 实证)。
        dist_out = cv2.distanceTransform((win_mask == 0).astype(np.uint8), cv2.DIST_L2, 3)
        alpha = np.where(win_mask > 0, 1.0, np.clip(1.0 - dist_out / 8.0, 0.0, 1.0))[..., None]
        region = out[y0:y0 + side, x0:x0 + side].astype(np.float64)
        out[y0:y0 + side, x0:x0 + side] = (region * (1 - alpha) + filled_win * alpha).astype(np.uint8)
        hole_unfilled[labels == i] = 0
    # RGBA 输出:未填洞区 alpha=0(诚实留洞,verify 空洞判据相应不绿 → exit 1);其余不透明
    rgba = np.dstack([out, np.where(hole_unfilled > 0, 0, 255).astype(np.uint8)])
    cv2.imwrite(str(out_path), rgba)
    return out_path


def fill(holes_path: Path, mask_path: Path, out_path: Path, backend: str, **cfg) -> Path:
    if backend == "cloud":
        return fill_cloud(holes_path, mask_path, out_path, **cfg)
    if backend == "modelscope":
        return fill_modelscope(holes_path, mask_path, out_path)
    if backend == "lama":
        return fill_lama(holes_path, mask_path, out_path)
    if backend == "local":
        return fill_local(holes_path, mask_path, out_path)
    raise FillError(f"未知补全后端: {backend}(可选 cloud/modelscope/lama/local/none)")


# ---------------------------------------------------------------------------
# 配置解析与分层路由
# ---------------------------------------------------------------------------

def _load_dotenv() -> None:
    """读项目根 .env 入 os.environ(setdefault,不覆盖已有环境变量;绝不打印值)。"""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


def _modelscope_token() -> str | None:
    _load_dotenv()
    return os.environ.get("LAYERIZE_MODELSCOPE_TOKEN") or os.environ.get("MODELSCOPE_TOKEN")


def resolve_auto_backend() -> str:
    """auto 路由:cloud(有端点)→ modelscope(有令牌)→ lama(有权重)→ local(cv2)→ none。"""
    _load_dotenv()
    if os.environ.get("LAYERIZE_FILL_ENDPOINT"):
        return "cloud"
    if _modelscope_token():
        return "modelscope"
    if lama_weights_path().exists():
        return "lama"
    try:
        import cv2  # noqa: F401
        return "local"
    except ImportError:
        return "none"


def hole_stats(fg) -> dict:
    """洞掩码(布尔)统计:最大连通洞边长/面积占比/洞数——分层路由与报告用。

    无 cv2 时降级为整体包围盒口径(不报错,标 stats_fallback)。
    """
    import numpy as np

    fg = np.asarray(fg, dtype=bool)
    if not fg.any():
        return {"max_hole_side": 0, "hole_area_ratio": 0.0, "n_holes": 0, "stats_fallback": False}
    try:
        import cv2
        num, _labels, stats, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8), 8)
        sides = [max(int(stats[i, cv2.CC_STAT_WIDTH]), int(stats[i, cv2.CC_STAT_HEIGHT]))
                 for i in range(1, num)]
        max_side = max(sides) if sides else 0
        fallback = False
    except ImportError:
        ys, xs = np.where(fg)
        max_side = int(max(ys.max() - ys.min(), xs.max() - xs.min()))
        fallback = True
    return {
        "max_hole_side": max_side,
        "hole_area_ratio": round(float(fg.mean()), 4),
        "n_holes": int(num - 1) if not fallback else (1 if max_side else 0),
        "stats_fallback": fallback,
    }


# ---------------------------------------------------------------------------
# ModelScope API-Inference 后端(异步任务 + 轮询;契约源:模型页官方示例,2026-12-27 探针验证)
# ---------------------------------------------------------------------------

_MODELSCOPE_IMAGE_LIMIT = 4_900_000  # ModelScope 实测上限 5MB(400: exceed limit 5242880),留余量


def _encode_for_modelscope(im) -> tuple[bytes, str]:
    """JPEG 渐进降质/降分辨率编码至 ModelScope 5MB 限内(edit 路径曾发原始 PNG 6.6MB 被 400 拒)。"""
    import io

    from PIL import Image

    for q in (92, 85, 78):
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=q)
        if len(buf.getvalue()) <= _MODELSCOPE_IMAGE_LIMIT:
            return buf.getvalue(), "image/jpeg"
    small = im.copy()
    small.thumbnail((1600, 1600), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    return buf.getvalue(), "image/jpeg"


def _modelscope_edit(image_bytes: bytes, mime: str, prompt: str, out_path: Path,
                     *, poll_timeout: int = 600) -> Path:
    """提交 ModelScope 异步图像编辑任务并轮询到完成。令牌只从 env/.env 读,不进日志。"""
    import requests

    token = _modelscope_token()
    if not token:
        raise FillError(
            "ModelScope 未配置:在项目根 .env 写 MODELSCOPE_TOKEN=ms-…(创建:modelscope.cn/my/myaccesstoken),"
            "或改用 --fill lama / --fill none"
        )
    base = os.environ.get("LAYERIZE_MODELSCOPE_BASE", "https://api-inference.modelscope.cn")
    model = os.environ.get("LAYERIZE_MODELSCOPE_MODEL", "Qwen/Qwen-Image-Edit-2509")
    b64 = base64.b64encode(image_bytes).decode()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-ModelScope-Async-Mode": "true",
    }
    try:
        r = requests.post(
            f"{base}/v1/images/generations", headers=headers,
            json={"model": model, "prompt": prompt, "image_url": [f"data:{mime};base64,{b64}"]},
            timeout=60,
        )
    except requests.RequestException as e:
        raise FillError(f"ModelScope 提交请求失败({e}):检查网络可达 api-inference.modelscope.cn") from e
    if r.status_code != 200:
        hint = ""
        if r.status_code == 401 and "bind" in r.text.lower():
            hint = ("(ModelScope 要求先绑定阿里云账号:modelscope.cn → 头像 → 账号设置 → 账号绑定;"
                    "免费推理算力由阿里云提供,不绑定直接拒)")
        raise FillError(f"ModelScope 提交失败 {r.status_code}:{r.text[:200]}{hint}")
    task_id = (r.json() or {}).get("task_id")
    if not task_id:
        raise FillError(f"ModelScope 响应缺 task_id:{r.text[:200]}")

    poll_headers = {"Authorization": f"Bearer {token}", "X-ModelScope-Task-Type": "image_generation"}
    waited = 0
    while waited < poll_timeout:
        time.sleep(5)
        waited += 5
        try:
            d = requests.get(f"{base}/v1/tasks/{task_id}", headers=poll_headers, timeout=30).json()
        except (requests.RequestException, ValueError) as e:
            raise FillError(f"ModelScope 轮询失败({e}):task_id={task_id},远端可能仍在跑,勿盲目重提") from e
        status = d.get("task_status")
        if status == "SUCCEED":
            urls = d.get("output_images") or []
            if not urls:
                raise FillError(f"ModelScope 任务成功但无 output_images:{str(d)[:200]}")
            img = requests.get(urls[0], timeout=60)
            if img.status_code != 200:
                raise FillError(f"ModelScope 结果图下载失败 {img.status_code}")
            out_path.write_bytes(img.content)
            return out_path
        if status == "FAILED":
            raise FillError(f"ModelScope 任务失败:{str(d)[:200]}")
    raise FillError(f"ModelScope 任务超时({poll_timeout}s):task_id={task_id},勿盲目重提(可能已计费)")


def fill_modelscope(holes_path: Path, mask_path: Path, out_path: Path,
                    *, poll_timeout: int = 600) -> Path:
    """云端 amodal 补全(大洞主后端):白底洞图 → 指令补全 → 只采纳洞区(mask 限域+羽化)。

    非洞区保持原图像素 → 合成保真不受生成漂移影响;洞区为生成补全(语义连贯,非像素保真)。
    """
    import numpy as np
    from PIL import Image

    from .masks import read_fg_mask

    holes = Image.open(holes_path).convert("RGBA")
    W, H = holes.size
    white = Image.new("RGBA", holes.size, (255, 255, 255, 255))
    flat = Image.alpha_composite(white, holes).convert("RGB")
    data, mime = _encode_for_modelscope(flat)

    tmp_out = out_path.with_name("_modelscope_raw.png")
    _modelscope_edit(data, mime, FILL_PROMPT_MODELSCOPE, tmp_out,
                     poll_timeout=poll_timeout)
    model_img = Image.open(tmp_out).convert("RGB")
    if model_img.size != (W, H):
        model_img = model_img.resize((W, H), Image.LANCZOS)

    # mask 限域采纳:洞内全量采纳填充,向外 8px 羽化衔接原背景;洞外保持原图像素。
    # 禁止向内羽化(白底/物体边缘会渗进衔接带);白底只给模型看,不进输出。
    fg = read_fg_mask(mask_path)
    try:
        import cv2
        dist_out = cv2.distanceTransform((~fg).astype(np.uint8), cv2.DIST_L2, 3)
        alpha = np.where(fg, 1.0, np.clip(1.0 - dist_out / 8.0, 0.0, 1.0))[..., None]
    except ImportError:
        alpha = fg.astype(np.float64)[..., None]
    base = np.asarray(flat, dtype=np.float64)  # 洞外==原图;洞内 alpha=1,白底不会显形
    model = np.asarray(model_img, dtype=np.float64)
    result = base * (1 - alpha) + model * alpha
    Image.fromarray(result.round().clip(0, 255).astype(np.uint8)).convert("RGBA").save(out_path)
    tmp_out.unlink(missing_ok=True)
    return out_path


def _mask_bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """布尔掩码的外接框 (x0,y0,x1,y1);空掩码返回 None。"""
    import numpy as np

    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _mask_iou(a: np.ndarray, b: np.ndarray) -> float:
    inter = int((a & b).sum())
    union = int((a | b).sum())
    return inter / union if union else 0.0


def _adopt_within_alpha(layer: Image.Image, model_img: Image.Image) -> Image.Image:
    """编辑采纳:严格只换层内(fg)RGB,保留层 alpha;层外逐像素不变。

    指令式编辑不接受 alpha 且输出分辨率不保证:层 PNG 的 RGB 通道承载整幅原图像素,
    直接贴回会把"整景重绘"当"单层编辑"(2026-12-27 实测:输出 760×1280 扁平全图)。
    mask 限域采纳后,输出=同尺寸 RGBA 层,仅层内像素被编辑——"改一层不碰其余"成立。

    **与 fill 不同:不向外羽化**。fill 的羽化是藏"补全背景↔原背景"的缝;
    edit 层外是层自己的像素(=原图),向外羽化会把模型生成漂移混进未改区
    (2026-12-27 实测层外 maxdiff 0.68)。层自身的软边 alpha 已负责合成过渡。
    """
    import numpy as np
    from PIL import Image as _I

    la = np.asarray(layer.convert("RGBA"), dtype=np.float64) / 255.0
    W, H = layer.size
    mo = model_img.convert("RGB")
    if mo.size != (W, H):
        mo = mo.resize((W, H), _I.LANCZOS)
    ma = np.asarray(mo, dtype=np.float64) / 255.0
    alpha = (la[..., 3] > 0.05).astype(np.float64)[..., None]
    out = np.dstack([la[..., :3] * (1 - alpha) + ma * alpha, la[..., 3:4]])
    return _I.fromarray((out * 255).round().clip(0, 255).astype(np.uint8), "RGBA")


def edit_modelscope(image_path: Path, prompt: str, out_path: Path,
                    *, poll_timeout: int = 600) -> Path:
    """单层编辑(ModelScope 后端):白底主体化 + bbox 对齐 + IoU 连贯门,输出同尺寸 RGBA 层。

    2026-12-27 修硬伤:旧版把层 RGB(=整幅原图,丢 alpha)喂模型做整景重绘,输出与原图
    像素不对齐,再按输入 alpha 裁剪 → 裁到错位的主体+串进的背景(实测猫压变形、霓虹串入耳区)。
    新版三步:
      ① 白底主体化——层合成到纯白再送模型,模型只看到主体,无背景/霓虹可串;
      ② bbox 对齐——把输出主体外接框缩放/平移回输入 alpha 外接框,消除整景重绘的错位;
      ③ IoU 连贯门——对齐后输出主体与输入 alpha 的 IoU<0.45 判为变形/错位,硬失败不交付。
    严格层内采纳:层内=对齐后模型输出,层外=原层 RGB,alpha 不变。
    """
    import numpy as np
    from PIL import Image

    layer = Image.open(image_path).convert("RGBA")
    W, H = layer.size
    la = np.asarray(layer, dtype=np.float64) / 255.0
    in_alpha = la[..., 3] > 0.05

    white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    flat = Image.alpha_composite(white, layer).convert("RGB")
    data, mime = _encode_for_modelscope(flat)
    tmp = Path(out_path).with_name("_edit_raw.png")
    _modelscope_edit(data, mime, prompt, tmp, poll_timeout=poll_timeout)
    out = Image.open(tmp).convert("RGB")
    if out.size != (W, H):
        out = out.resize((W, H), Image.LANCZOS)
    tmp.unlink(missing_ok=True)

    oa = np.asarray(out, dtype=np.float64) / 255.0
    out_subj = np.abs(1.0 - oa).max(axis=2) > 0.08  # 非白=输出主体

    in_bbox = _mask_bbox(in_alpha)
    out_bbox = _mask_bbox(out_subj)
    if in_bbox is None or out_bbox is None:
        raise FillError("edit 对齐失败:输入 alpha 或输出主体为空,检查层内容是否为空图")
    ix0, iy0, ix1, iy1 = in_bbox
    ox0, oy0, ox1, oy1 = out_bbox
    crop = out.crop((ox0, oy0, ox1, oy1)).resize((ix1 - ix0, iy1 - iy0), Image.LANCZOS)
    aligned = Image.new("RGB", (W, H), (255, 255, 255))
    aligned.paste(crop, (ix0, iy0))
    aa = np.asarray(aligned, dtype=np.float64) / 255.0
    aligned_subj = np.abs(1.0 - aa).max(axis=2) > 0.08

    iou = _mask_iou(in_alpha, aligned_subj)
    if iou < 0.45:
        raise FillError(
            f"edit 连贯门未过(IoU={iou:.2f}<0.45):模型输出与层主体错位/变形,不交付;"
            "换更具体的提示词或改用支持 mask inpainting 的后端"
        )

    alpha = in_alpha[..., None].astype(np.float64)
    rgb = la[..., :3] * (1 - alpha) + aa * alpha
    result = np.dstack([rgb, la[..., 3:4]])
    Image.fromarray((result * 255).round().clip(0, 255).astype(np.uint8), "RGBA").save(out_path)
    return Path(out_path)


def edit_cloud(image_path: Path, prompt: str, out_path: Path, *,
               endpoint=None, api_key=None, model=None, timeout=120) -> Path:
    ep, key, mdl = _cloud_cfg(endpoint, api_key, model)
    _post_edits(ep, key, mdl, prompt, image_path, None, out_path, timeout)
    return out_path