# AGENT_USAGE · layerize 外部 agent 集成面

> 读者:任何本地 agent(codex / claude / 自研编排)或不看源码的人。
> 目标:不读源码,走完「生图 → 拆图层 → 改一层 → 拿验收报告」全流程。
> 正本口径:本文与 `src/layerize/cli.py` 的参数/退出码一一对应;改代码必须同步改本文(I4 退出条件)。

## 1. layerize 是什么

输入一张**完整图片**(任意生图模型的产物),输出**可独立编辑的图层栈**(PNG×N + PSD)和一份**机器可读验收报告**(report.json)。

- 抠图:本地 BiRefNet(CPU,~10-15s/图,像素保真);
- 背景补全:可插拔后端(ModelScope 云 / OpenAI 兼容云 / 本地 LaMa / cv2 / 显式跳过);
- 验收:四判据(合成保真 / 层隔离 / 背景空洞 / PSD 回读)机器判定。

**不含生图模型**——它是生图之后的后处理增强层。

## 2. 安装(一次性)

```bash
cd <layerize 目录>
python3 -m venv .venv
.venv/bin/pip install -r requirements-core.txt -r requirements-matting.txt -r requirements-fill.txt
# 权重(不入库,下载见 scripts/download_models.py):
#   BiRefNet  → models/(抠图,必需)
#   LaMa ONNX → models/lama/(本地补全,可选)
```

## 3. 快速开始(一条命令)

```bash
PYTHONPATH=src .venv/bin/python -m layerize.cli run 你的图.png --out runs/out1 --elements auto
```

看 `runs/out1/report.json` 与退出码(§6)。

## 4. 两种调用方式

### 4.1 CLI(人用)

```bash
PYTHONPATH=src .venv/bin/python -m layerize.cli run <input.png> --out <dir> \
    [--fill auto|cloud|modelscope|lama|local|none] [--elements single|auto] \
    [--res 1024] [--model-dir DIR]

PYTHONPATH=src .venv/bin/python -m layerize.cli edit <layer.png> --prompt "编辑指令" --out <edited.png>
```

### 4.2 job spec(agent 集成面,ADR-0003 核心契约)

一切输入在 spec JSON 内,**与 CLI 参数独占(不混合合并)**:

```bash
PYTHONPATH=src .venv/bin/python -m layerize.cli run --spec examples/job-demo.json
```

```jsonc
{
  "input": "/abs/path/生图.png",   // 必填
  "out": "runs/job1",              // 必填(相对 cwd)
  "fill": "auto",                  // 可选:auto|cloud|modelscope|lama|local|none
  "elements": "auto",              // 可选:single(前景单层)|auto(连通域多元件)
  "res": 1024,                     // 可选:抠图分辨率
  "model_dir": null                // 可选:BiRefNet 权重目录(默认项目 models/)
}
```

**spec 纪律**:含未知字段 → 立即报错 exit 2(spec 漂移检测,防字段悄悄改名);缺 `input`/`out` → exit 2。

## 5. 产物与 report.json 字段

```
runs/out1/
├── layers/
│   ├── layer_00_bg.png        # 背景层(已补全或留洞;洞=alpha 0)
│   ├── layer_01_element_01.png  # 元件层(--elements auto 时;single 时为 layer_01_foreground.png)
│   └── ...                    # 自底向上编号
├── layers.psd                 # 分层 PSD(顶层=最后元件)
├── composite.png              # 全层合成(应≈原图)
├── matted/                    # 抠图中间产物(mask.png / cutout.png)
└── report.json                # 验收报告(下述)
```

| 字段 | 含义 | 判绿线 |
|---|---|---|
| `composite_psnr_unedited_db` | **非编辑区保真**(排除洞+羽化带;门控指标,抓 mask 错位/后端越界改图) | ≥ 45(健康栈≈99) |
| `composite_psnr_db` | 全局合成保真(信息指标;补全栈软边环有固有双混合偏差,不作门) | 仅解释 |
| `isolation_ok` | 层隔离(去层不污染他层) | true |
| `bg_hole_ratio` | 背景残留洞占比 | 0.0(或 fill_skipped=true) |
| `psd_roundtrip_ok` | PSD 回读一致 | true |
| `ghost_risk_ratio` | 挪层露鬼影风险(信息指标) | 越低越好;填充栈应 <0.5 |
| `cli.fill_backend` | 实际使用的补全后端 | — |
| `cli.fill_skipped` / `cli.fill_reason` | 是否显式跳过及原因 | 跳过时 reason 必须非空 |
| `cli.hole_stats` | 洞统计(max_hole_side / hole_area_ratio / n_holes) | — |
| `cli.elements` | 元件层数 | — |
| `cli.ghost_warning` | 鬼影告警文本(空=无) | — |

## 6. 退出码契约(勿把降级当崩溃)

| exit | 含义 | agent 该做什么 |
|---|---|---|
| 0 | 四判据全绿 | 交付 |
| 1 | **降级交付**:管线完成但 fill_skipped 或判据未绿(stderr 有 `FILL_SKIPPED`/`GHOST_WARNING`) | 如实报告降级原因,**勿重试**(重试不会变绿) |
| 2 | **硬失败**:输入/权重/依赖/配置缺失(stderr `LAYERIZE_FAIL: <动作>`) | 按消息里的动作修复后重跑 |

## 7. 云端补全配置(.env,项目根)

```bash
# ModelScope API-Inference(免费额度,国内可达):
MODELSCOPE_TOKEN=ms-…            # 创建:modelscope.cn/my/myaccesstoken
# 或 OpenAI 兼容 /v1/images/edits 网关:
LAYERIZE_FILL_ENDPOINT=https://…
LAYERIZE_FILL_API_KEY=sk-…
LAYERIZE_FILL_MODEL=…
```

`.env` 已被 .gitignore 排除;**令牌绝不进代码/日志/报告**。未配置任何云时 auto 路由到本地 LaMa;大洞(最大边 >1024px)本地填不好会自动降级为「留洞+标记」(exit 1,`fill_reason=hole_too_large`)——这是设计语义,不是故障。

## 8. 实操走查:拆图层 → 改主体层

> 文字层槽位(OCR/文字分割)未实现——BiRefNet 设计上不含独立文字层,进后续轮次。
> 本走查用「改主体层」达成同一退出条件:**不读源码走完改一层**。

```bash
# ① 拆图层(用示例 spec,改 input 为你的图)
PYTHONPATH=src .venv/bin/python -m layerize.cli run --spec examples/job-demo.json; echo "exit=$?"
# ② 看报告关键字段
.venv/bin/python -c "import json;r=json.load(open('runs/job-demo/report.json'));print({k:r[k] for k in ('composite_psnr_db','isolation_ok','bg_hole_ratio','psd_roundtrip_ok')},r['cli']['fill_backend'])"
# ③ 改主体层(需云配置;.env 有 MODELSCOPE_TOKEN 即可)
PYTHONPATH=src .venv/bin/python -m layerize.cli edit runs/job-demo/layers/layer_01_element_01.png \
    --prompt "把主体换成一只棕色虎斑猫,保持姿态、光影与其余内容完全不变" --out runs/job-demo/edited_element.png
# ④ 交付:edited_element.png + report.json
```

## 9. FAQ

- **exit 1 是崩溃吗?** 不是。看 stderr:`FILL_SKIPPED`(留洞降级)/`GHOST_WARNING`(鬼影风险)/判据未绿数值。修复动作在 `fill_reason` 或补云配置。
- **edit 输出是什么?** 与输入层同尺寸的 RGBA 层:**仅层内(fg)像素被编辑,层外像素与 alpha 逐像素不变**(mask 限域采纳,无向外羽化——羽化会把模型漂移混进未改区,实测 0.68)。模型原始输出是扁平全景图且分辨率不保证,采纳后才构成"改一层不碰其余";可直接重新入栈,无需再 matting。
- **edit 输入超 5MB?** 自动 JPEG 降质/降分辨率到 ModelScope 限内(实测上限 5MB),无需手动压缩。
- **fill 后端怎么选?** 日常 `auto`(有云用云,无云本地);要像素级免费离线用 `lama`(小洞);`none` 只在你要自己后补时用。
- **跑一张多久?** 抠图 ~10-15s(CPU)+ 补全:本地 LaMa ~3-10s / 云任务 ~30-120s(异步轮询)。
- **合成图跟原图不一样?** `composite.png` 应≈原图(PSNR≥45);差异大看 `report.json` 的 `fill_backend` 与 `cli.fill_skipped`。
- **PSD 图层顺序?** 自底向上(layer_00 在最底);psd-tools 语义「先创建的在顶层」已在导出层处理。