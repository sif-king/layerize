"""layerize CLI:抠图 → 图层栈 → (补全) → PSD → 验收四判据。

用法:
    python -m layerize.cli run <input.png> --out <dir> [--fill auto] [--elements single]
    python -m layerize.cli run --spec job.json          # agent 集成面:参数全在 spec 内
    python -m layerize.cli edit <layer.png> --prompt "..." --out edited.png

退出码(agent 集成面契约,详见 docs/AGENT_USAGE.md):
    0 = 四判据全绿
    1 = 降级交付(管线完成但 fill_skipped 或判据未绿——不是崩溃,勿重试)
    2 = 硬失败(输入/权重/依赖/配置缺失——需行动,消息含可执行动作)

四态(门禁 U2):输入缺失 / 权重缺失 / 依赖缺失 / 阶段失败——
一律 fail loudly 并给一条可行动作,不静默降级(C6/K02)。

图层栈契约(DECISIONS/0002):自底向上 [bg, elements...]。
补全槽位分层路由(2026-12-27):cloud → modelscope → lama → local(cv2) → none;
大洞+本地后端填不好 → auto 降级为"留洞+显式标记"(宁可诚实露洞,不做欺骗性涂抹)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

import numpy as np
from PIL import Image

FILL_CHOICES = ["auto", "cloud", "modelscope", "lama", "local", "none"]


def _fail(msg: str) -> None:
    """硬失败:exit 2(agent 侧据此与"降级交付"exit 1 区分,勿把降级当崩溃重试)。"""
    print(f"LAYERIZE_FAIL: {msg}", file=sys.stderr)
    sys.exit(2)


def _load_spec(path_str: str) -> dict:
    """job spec JSON(ADR-0003 核心契约):一切输入在 spec 内;未知字段=spec 漂移,立即报错。"""
    p = Path(path_str)
    if not p.exists():
        _fail(f"job spec 不存在: {p}")
    try:
        spec = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        _fail(f"job spec 不是合法 JSON: {e}")
    if not isinstance(spec, dict):
        _fail("job spec 顶层必须是 JSON 对象")
    allowed = {"input", "out", "model_dir", "res", "fill", "elements"}
    unknown = sorted(set(spec) - allowed)
    if unknown:
        _fail(f"job spec 含未知字段(spec 漂移): {unknown};允许: {sorted(allowed)}")
    for req in ("input", "out"):
        if req not in spec:
            _fail(f"job spec 缺必填字段: {req}")
    return spec


def cmd_run(args: argparse.Namespace) -> None:
    # 参数来源:--spec 独占(agent 集成面)或 CLI 参数(人用),不混合合并
    if args.spec:
        spec = _load_spec(args.spec)
        input_s, out_s = spec["input"], spec["out"]
        model_dir_s = spec.get("model_dir")
        res_s = int(spec.get("res", 1024))
        fill_s = spec.get("fill", "auto")
        elements_s = spec.get("elements", "single")
        if fill_s not in FILL_CHOICES:
            _fail(f"spec.fill 非法: {fill_s}(可选 {FILL_CHOICES})")
        if elements_s not in ("single", "auto"):
            _fail(f"spec.elements 非法: {elements_s}(可选 single/auto)")
    else:
        if not args.input or not args.out:
            _fail("run 需要输入图与 --out(或使用 --spec job.json)")
        input_s, out_s = args.input, args.out
        model_dir_s, res_s = args.model_dir, args.res
        fill_s, elements_s = args.fill, args.elements

    inp = Path(input_s)
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    out = Path(out_s)

    from .matting import _resolve_model_dir, matte

    model_dir = _resolve_model_dir(model_dir_s)
    if not (model_dir / "model.safetensors").exists():
        _fail(f"BiRefNet 权重缺失: {model_dir}(安装命令见 docs/DESIGN.md §6)")

    try:
        stats = matte(inp, out / "matted", model_dir, res_s)
    except ImportError as e:
        _fail(f"抠图依赖缺失({e}):.venv/bin/pip install -r requirements-matting.txt")
    except OSError as e:
        _fail(f"模型目录不完整(缺 birefnet.py/config?): {e}")

    orig = np.asarray(Image.open(inp).convert("RGB"), dtype=np.float64) / 255.0
    cut = np.asarray(Image.open(stats["cutout"]).convert("RGBA"), dtype=np.float64) / 255.0
    layers_dir = out / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)

    # 元件层栈:single=前景;auto=连通域拆分(I3 断路器:无递归/无 SAM/位置命名)
    from .elements import sort_top_to_bottom, split_components
    from .fill import (FILL_DILATE_PX, FILL_MASK_MIN, LARGE_HOLE_SIDE_PX, FillError,
                       fill, hole_stats, resolve_auto_backend)
    from .masks import write_fill_mask

    if elements_s == "auto":
        comps = sort_top_to_bottom(split_components(stats["mask"]))
        if not comps:
            # 极端用例矩阵 e06/e10 实证:无显著组件时 np.max(空列表) 会 traceback;
            # 四态原则 fail loudly + 可行动作,不静默回退(C6/K02)
            _fail("抠图未识别到面积阈值以上的显著组件(图可能无明确主体或对比度过低):"
                  "改用 --elements single 强制单层前景,或更换输入图")
        alphas = [cut[..., 3] * comp for comp in comps]
        names = [f"element_{i + 1:02d}" for i in range(len(alphas))]
    else:
        alphas = [cut[..., 3]]
        names = ["foreground"]
    union = np.max(alphas, axis=0)

    element_paths = []
    for i, (name, a) in enumerate(zip(names, alphas)):
        p = layers_dir / f"layer_{i + 1:02d}_{name}.png"
        Image.fromarray(
            (np.dstack([orig, a[..., None]]) * 255).round().clip(0, 255).astype(np.uint8)
        ).save(p)
        element_paths.append(p)

    # 补全槽位(DECIDED-DATA ② + 分层路由):bg 初始带洞(alpha=1-union),由后端填
    holes_path = layers_dir / "_bg_holes.png"
    bg_holes = np.dstack([orig, 1.0 - union[..., None]])
    Image.fromarray((bg_holes * 255).round().clip(0, 255).astype(np.uint8)).save(holes_path)

    backend = fill_s
    if backend == "auto":
        backend = resolve_auto_backend()
    # 洞掩码:低阈值含软边+膨胀吃 halo(K29:防物体边缘晕环烧进 bg 层)
    fg_fill = union > FILL_MASK_MIN
    mask_path = layers_dir / "_fill_mask.png"
    write_fill_mask(mask_path, fg_fill, for_cloud=(backend == "cloud"), dilate_px=FILL_DILATE_PX)

    # 分层路由:大洞+本地后端填不好 → auto 降级"留洞+标记";显式后端照跑+警告
    hstats = hole_stats(fg_fill)
    fill_skipped = backend == "none"
    fill_reason = ""
    if (not fill_skipped and backend in ("lama", "local")
            and hstats["max_hole_side"] > LARGE_HOLE_SIDE_PX):
        msg = (f"大洞(最大边 {hstats['max_hole_side']}px > 阈值 {LARGE_HOLE_SIDE_PX}px),"
               f"本地后端会糊;配置云端(.env 的 MODELSCOPE_TOKEN 或 LAYERIZE_FILL_ENDPOINT)")
        if fill_s == "auto":
            backend, fill_skipped = "none", True
            fill_reason = f"hole_too_large: {msg}"
        else:
            print(f"FILL_BLUR_WARNING: {msg}", file=sys.stderr)

    bg_layer = layers_dir / "layer_00_bg.png"
    if fill_skipped:
        Image.fromarray((bg_holes * 255).round().clip(0, 255).astype(np.uint8)).save(bg_layer)
    else:
        try:
            fill(holes_path, mask_path, bg_layer, backend)
        except FillError as e:
            _fail(str(e))
        # 声明态≠运行态防线:填充跑了但仍有洞残留(大洞被后端诚实跳过)→ 机器可读标记
        bg_alpha = np.asarray(Image.open(bg_layer).convert("RGBA"))[..., 3]
        residual = float((bg_alpha < 128).mean())
        if residual > 0:
            fill_reason = f"partial_fill: 残留洞占比 {residual:.4f}(大洞被后端保留为洞,未涂抹)"
    layer_paths = [bg_layer] + element_paths

    from . import verify
    from .psd_export import export

    t0 = time.time()
    res = export(out, layer_paths)
    report = verify.run(inp, layer_paths, out, exclude_mask_path=mask_path)
    ghost = report.get("ghost_risk_ratio", 0.0)
    report["cli"] = {
        "matte": stats,
        "export": res,
        "seconds": round(time.time() - t0, 1),
        "fill_backend": backend,
        "fill_skipped": fill_skipped,
        "fill_reason": fill_reason,
        "hole_stats": hstats,
        "elements": len(alphas),
        "ghost_warning": (
            "bg 带洞或未填充:挪动元件层会露洞/鬼影;fill_reason 见原因"
            if (fill_skipped or ghost > 0.5) else ""
        ),
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))

    # 门控看非编辑区保真(未给 mask 时回退全局值,兼容无补全路径)
    psnr_gate = report.get("composite_psnr_unedited_db", report["composite_psnr_db"])
    core_ok = (
        psnr_gate >= verify.COMPOSITE_PSNR_MIN
        and report["isolation_ok"]
        and report["psd_roundtrip_ok"]
        and (report["bg_hole_ratio"] == 0.0 or fill_skipped)
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if fill_skipped:
        detail = f"({fill_reason})" if fill_reason else "(fill=none)"
        print(f"FILL_SKIPPED: bg 保留洞{detail},空洞判据未绿,属显式降级交付", file=sys.stderr)
    elif fill_reason:
        print(f"FILL_PARTIAL: {fill_reason}", file=sys.stderr)
    if report["cli"]["ghost_warning"]:
        print("GHOST_WARNING: " + report["cli"]["ghost_warning"], file=sys.stderr)
    # exit 0 的充分条件 = 四判据绿 且 未跳过补全(fill_skipped 豁免只判产物质量,不洗白退出码;
    # 与 docs/AGENT_USAGE.md §6 一致:降级交付=1,硬失败=2)
    sys.exit(0 if (core_ok and not fill_skipped) else 1)


def cmd_edit(args: argparse.Namespace) -> None:
    from .fill import FillError, _load_dotenv, edit_modelscope

    _load_dotenv()
    inp = Path(args.input)
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    out = Path(args.out)
    try:
        if os.environ.get("LAYERIZE_FILL_ENDPOINT"):
            from .fill import edit_cloud
            edit_cloud(inp, args.prompt, out)
        elif os.environ.get("MODELSCOPE_TOKEN") or os.environ.get("LAYERIZE_MODELSCOPE_TOKEN"):
            edit_modelscope(inp, args.prompt, out)
        else:
            _fail("edit 需云端配置:.env 设 MODELSCOPE_TOKEN(ModelScope)"
                  "或 LAYERIZE_FILL_ENDPOINT(OpenAI 兼容 /v1/images/edits)")
    except FillError as e:
        _fail(str(e))
    print(f"EDIT_OK {out}")


def cmd_caps(args: argparse.Namespace) -> None:
    from .capabilities import check_capabilities

    print(json.dumps(check_capabilities(), ensure_ascii=False, indent=2))


def cmd_crop(args: argparse.Namespace) -> None:
    inp = Path(args.input)
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    try:
        x, y, w, h = (int(v) for v in args.box.split(","))
    except ValueError:
        _fail(f"--box 格式应为 x,y,w,h,收到: {args.box}")
    out = Path(args.out)
    Image.open(inp).convert("RGBA").crop((x, y, x + w, y + h)).save(out)
    print(f"CROP_OK {out}")


def cmd_export(args: argparse.Namespace) -> None:
    inp = Path(args.input)
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    fmt = args.format.lower()
    if fmt not in ("png", "jpg", "webp"):
        _fail(f"--format 仅支持 png/jpg/webp,收到: {fmt}")
    im = Image.open(inp)
    out = Path(args.out)
    if fmt == "jpg":
        im = im.convert("RGB")
    im.save(out, "WEBP" if fmt == "webp" else fmt.upper())
    print(f"EXPORT_OK {out}")


def cmd_open(args: argparse.Namespace) -> None:
    """自动起服务(若未起)+打开浏览器深链加载该图;agent 生图后一句命令即开画布。"""
    import subprocess
    import time
    import urllib.request

    port = args.port
    inp = Path(args.input).expanduser().resolve()
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    url = f"http://127.0.0.1:{port}/?img={urllib.parse.quote(str(inp))}"

    def alive() -> bool:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            return True
        except Exception:
            return False

    if not alive():
        repo = Path(__file__).resolve().parents[2]
        src = Path(__file__).resolve().parents[1]
        subprocess.Popen(
            [sys.executable, "-m", "layerize.cli", "serve", "--port", str(port)],
            cwd=str(repo), env={**os.environ, "PYTHONPATH": str(src)},
            start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(40):
            time.sleep(0.5)
            if alive():
                break
    subprocess.run(["open", url], check=False)
    print(f"OPENED {url}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="layerize", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="抠图 → 图层栈 → 补全 → PSD → 验收四判据")
    r.add_argument("input", nargs="?", help="输入图(用 --spec 时省略)")
    r.add_argument("--out", default=None, help="输出目录(不用 --spec 时必填)")
    r.add_argument("--spec", default=None, help="job spec JSON 路径(与 CLI 参数独占;agent 集成面)")
    r.add_argument("--model-dir", default=None)
    r.add_argument("--res", type=int, default=1024)
    r.add_argument("--fill", choices=FILL_CHOICES, default="auto",
                   help="补全后端:auto=cloud(端点)→modelscope(令牌)→lama(权重)→local(cv2)→none")
    r.add_argument("--elements", choices=["single", "auto"], default="single",
                   help="元件拆分:single=前景单层;auto=连通域拆多元件")
    r.set_defaults(fn=cmd_run)
    e = sub.add_parser("edit", help="单层编辑(云端后端:ModelScope 或 OpenAI 兼容 edits)")
    e.add_argument("input")
    e.add_argument("--prompt", required=True)
    e.add_argument("--out", required=True)
    e.set_defaults(fn=cmd_edit)
    s = sub.add_parser("serve", help="本地网页画布(可视化入口,跨 agent 通用;CLI 仍是编排接口)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)
    c = sub.add_parser("caps", help="打印各能力可用性+依赖+引导(门控用)")
    c.set_defaults(fn=cmd_caps)
    cr = sub.add_parser("crop", help="裁剪(纯本地,无模型依赖)")
    cr.add_argument("input")
    cr.add_argument("--box", required=True, help="x,y,w,h")
    cr.add_argument("--out", required=True)
    cr.set_defaults(fn=cmd_crop)
    ex = sub.add_parser("export", help="导出 png/jpg/webp(纯本地)")
    ex.add_argument("input")
    ex.add_argument("--format", default="png", choices=["png", "jpg", "webp"])
    ex.add_argument("--out", required=True)
    ex.set_defaults(fn=cmd_export)
    op = sub.add_parser("open", help="自动起服务+打开浏览器深链加载该图(agent 生图后一句即开)")
    op.add_argument("input")
    op.add_argument("--port", type=int, default=8766)
    op.set_defaults(fn=cmd_open)
    sp = sub.add_parser("split", help="语义分解(人物/物件/文字/背景,保留原位;非抠图)")
    sp.add_argument("input")
    sp.add_argument("--out", required=True)
    sp.add_argument("--model-dir", default=None)
    sp.add_argument("--res", type=int, default=1024)
    sp.set_defaults(fn=cmd_split)
    args = ap.parse_args()
    args.fn(args)


def cmd_split(args: argparse.Namespace) -> None:
    """语义分解:人物/物件/文字/背景,保留原图位置(非抠图)。独立于 run 的验收契约。"""
    from .matting import _resolve_model_dir
    from .segments import _ocr_available, semantic_layers

    inp = Path(args.input)
    if not inp.exists():
        _fail(f"输入图不存在: {inp}")
    model_dir = _resolve_model_dir(args.model_dir)
    if not (model_dir / "model.safetensors").exists():
        _fail(f"BiRefNet 权重缺失: {model_dir}(安装命令见 docs/DESIGN.md §6)")
    out = Path(args.out)
    (out / "layers").mkdir(parents=True, exist_ok=True)
    layers = semantic_layers(inp, out / "layers", model_dir, args.res)
    texts = []
    if _ocr_available():
        from .ocr import detect_texts
        try:
            texts = detect_texts(inp)
        except Exception:
            texts = []
    report = {"input": str(inp), "mode": "semantic",
              "layers": [l["name"] for l in layers], "texts": texts}
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("SPLIT_OK semantic layers: " + ",".join(l["name"] for l in layers))


def cmd_serve(args: argparse.Namespace) -> None:
    from .serve import serve

    serve(args.host, args.port)


if __name__ == "__main__":
    main()