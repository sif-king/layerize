#!/usr/bin/env python3
"""fill/edit 槽位契约测试:mock 一个 OpenAI 兼容 /v1/images/edits 服务,验请求形态与响应解析。

为什么用 mock:真实云端点未配置(老板拍板①:形态=OpenAI 兼容,端点走配置);
契约测试锁"请求带 image+mask+prompt、响应按 data[0].b64_json 解析"(门禁 T7)。
本地 cv2 后端用合成洞图真跑(行为断言,非 mock)。

用法: python3 tests/test_fill_contract.py  (exit 0 = 全绿)
"""
import base64
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

RECEIVED = {}
PNG_BYTES = base64.b64encode(
    np.asarray(Image.new("RGB", (8, 8), (200, 120, 60))).tobytes()
)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        RECEIVED["path"] = self.path
        RECEIVED["body"] = body
        RECEIVED["auth"] = self.headers.get("Authorization")
        payload = json.dumps({"data": [{"b64_json": PNG_BYTES.decode()}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):  # 静音
        pass


def main() -> int:
    checks = {}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        holes = td / "holes.png"
        mask = td / "mask.png"
        # 边框色背景 + 内部"烤进的主体的颜色":inpaint 应把内部填成边框色(可证伪)
        hb = np.zeros((8, 8, 3), dtype=np.uint8)
        hb[...] = (40, 80, 120)
        hb[2:6, 2:6] = (200, 120, 60)
        Image.fromarray(hb).save(holes)
        m = np.zeros((8, 8, 4), dtype=np.uint8)
        m[2:6, 2:6] = (255, 0, 0, 255)
        Image.fromarray(m).save(mask)

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        from layerize.fill import FillError, fill_cloud, fill_local

        out = td / "filled.png"
        fill_cloud(holes, mask, out, endpoint=f"http://127.0.0.1:{port}", api_key="tk_test")
        checks["cloud_request_shape"] = (
            RECEIVED["path"].endswith("/v1/images/edits")
            and b'name="mask"' in RECEIVED["body"]
            and b'name="prompt"' in RECEIVED["body"]
            and RECEIVED["auth"] == "Bearer tk_test"
        )
        checks["cloud_response_parsed"] = out.exists() and out.stat().st_size > 0

        try:
            fill_cloud(holes, mask, td / "x.png")  # 无端点配置
            checks["cloud_missing_endpoint_fails"] = False
        except FillError as e:
            checks["cloud_missing_endpoint_fails"] = "LAYERIZE_FILL_ENDPOINT" in str(e)

        # 本地 cv2 后端:合成洞图真跑,填后全图不透明(行为断言)
        out2 = td / "filled_local.png"
        fill_local(holes, mask, out2)
        a = np.asarray(Image.open(out2).convert("RGBA"))[..., 3]
        checks["local_fill_no_holes"] = bool((a > 250).all())

        # 灰度 mask(BiRefNet 实际形态):洞区必须被填上,像素必须变化(防 mask 语义空转)
        gray_mask = td / "mask_gray.png"
        g = np.zeros((8, 8), dtype=np.uint8)
        g[2:6, 2:6] = 255
        Image.fromarray(g, mode="L").save(gray_mask)
        out3 = td / "filled_local_gray.png"
        fill_local(holes, gray_mask, out3)
        before = np.asarray(Image.open(holes).convert("RGB"))
        after = np.asarray(Image.open(out3).convert("RGB"))
        checks["local_fill_gray_mask_actually_fills"] = bool(
            (after[2:6, 2:6] != before[2:6, 2:6]).all()
        )

        # ---- LaMa 后端(T1:2026-12-27 大洞部分填充垃圾修复的行为断言)----
        from layerize.fill import fill_lama, lama_weights_path

        if lama_weights_path().exists():
            # 小洞(~200px,窗口装得下):真填充,洞区不透明且像素变化,远处背景保持
            sh = sw = 640
            base = np.zeros((sh, sw, 4), dtype=np.uint8)
            base[..., 0], base[..., 1], base[..., 2], base[..., 3] = 60, 100, 140, 255
            base[220:420, 220:420, :3] = (220, 180, 120)
            holes_s = td / "holes_small.png"
            Image.fromarray(base).save(holes_s)
            ms = np.zeros((sh, sw), dtype=np.uint8)
            ms[220:420, 220:420] = 255
            mask_s = td / "mask_small.png"
            Image.fromarray(ms, mode="L").save(mask_s)
            out_s = td / "filled_small.png"
            fill_lama(holes_s, mask_s, out_s)
            ra = np.asarray(Image.open(out_s))
            checks["lama_small_hole_filled"] = bool(
                (ra[..., 3][230:410, 230:410] > 250).all()
                and (ra[..., :3][230:410, 230:410] != base[230:410, 230:410, :3]).any()
            )
            checks["lama_small_hole_bg_kept"] = bool(
                (ra[10:50, 10:50, :3] == base[10:50, 10:50, :3]).all()
            )

            # 大洞(1000px > 窗口容量 896):诚实留洞(alpha=0),不做部分填充
            lh = lw = 1200
            big = np.zeros((lh, lw, 4), dtype=np.uint8)
            big[..., 0], big[..., 1], big[..., 2], big[..., 3] = 60, 100, 140, 255
            big[100:1100, 100:1100, :3] = (220, 180, 120)
            holes_b = td / "holes_big.png"
            Image.fromarray(big).save(holes_b)
            mb = np.zeros((lh, lw), dtype=np.uint8)
            mb[100:1100, 100:1100] = 255
            mask_b = td / "mask_big.png"
            Image.fromarray(mb, mode="L").save(mask_b)
            out_b = td / "filled_big.png"
            fill_lama(holes_b, mask_b, out_b)
            rb = np.asarray(Image.open(out_b))
            checks["lama_big_hole_left_as_hole"] = bool((rb[..., 3][500:700, 500:700] == 0).all())
            checks["lama_big_hole_outside_kept"] = bool(
                (rb[10:50, 10:50, :3] == big[10:50, 10:50, :3]).all()
            )
        else:
            checks["lama_weights_missing"] = False

        # ModelScope 5MB 输入限:大图必须被编码压到限内(edit 路径曾发原始 PNG 被 400 拒)
        from layerize.fill import _MODELSCOPE_IMAGE_LIMIT, _encode_for_modelscope
        rng = np.random.RandomState(0)
        noise = Image.fromarray((rng.rand(2048, 2048, 3) * 255).astype(np.uint8))
        data_ms, mime_ms = _encode_for_modelscope(noise)
        checks["modelscope_limit_respected"] = (
            len(data_ms) <= _MODELSCOPE_IMAGE_LIMIT and mime_ms == "image/jpeg")

        # 编辑 mask 限域采纳:层内被改、层外与 alpha 保持(防"整景重绘当单层编辑")
        from layerize.fill import _adopt_within_alpha
        lay = np.zeros((64, 64, 4), np.uint8)
        lay[16:48, 16:48, 3] = 255
        lay[..., :3] = 10
        layer_im = Image.fromarray(lay, "RGBA")
        model_im = Image.new("RGB", (64, 64), (240, 240, 240))
        out_im = _adopt_within_alpha(layer_im, model_im)
        oa = np.asarray(out_im)
        checks["edit_adopt_inside_changed"] = bool((oa[24:40, 24:40, :3] > 200).all())
        checks["edit_adopt_outside_kept"] = bool(
            (oa[4:8, 4:8, :3] == 10).all() and (oa[4:8, 4:8, 3] == 0).all())
        # 紧邻层外也不许动(无向外羽化:fill 的羽化会把模型漂移混进未改区,实测 0.68)
        checks["edit_adopt_just_outside_kept"] = bool((oa[13:16, 13:16, :3] == 10).all())
        checks["edit_adopt_alpha_kept"] = bool((oa[16:48, 16:48, 3] == 255).all())

        # edit_modelscope 白底主体化+对齐+连贯门:对齐主体→正确采纳;空输出→硬失败
        import layerize.fill as F
        orig_ms = F._modelscope_edit

        def make_mock(img):
            def mock(image_bytes, mime, prompt, out_path, *, poll_timeout=600):
                img.save(out_path)
                return out_path
            return mock

        lay2 = np.zeros((64, 64, 4), np.uint8)
        lay2[16:48, 16:48, 3] = 255
        lay2[..., :3] = 10
        layer_p = td / "lay2.png"
        Image.fromarray(lay2, "RGBA").save(layer_p)

        good_arr = np.full((64, 64, 3), 255, np.uint8)
        good_arr[16:48, 16:48] = (200, 0, 0)  # 白底+红方块,与输入同位
        F._modelscope_edit = make_mock(Image.fromarray(good_arr))
        out_good = td / "edit_good.png"
        F.edit_modelscope(layer_p, "x", out_good)
        og = np.asarray(Image.open(out_good))
        checks["edit_good_inside_changed"] = bool((og[24:40, 24:40, 0] > 150).all())
        checks["edit_good_outside_kept"] = bool(
            (og[4:8, 4:8, :3] == 10).all() and (og[4:8, 4:8, 3] == 0).all())

        F._modelscope_edit = make_mock(Image.new("RGB", (64, 64), (255, 255, 255)))
        try:
            F.edit_modelscope(layer_p, "x", td / "edit_empty.png")
            checks["edit_empty_fails"] = False
        except F.FillError:
            checks["edit_empty_fails"] = True
        F._modelscope_edit = orig_ms
    print(json.dumps(checks, ensure_ascii=False))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())