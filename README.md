# layerize

> 把任意生图模型产出的**扁平图**，变成**带验收门的可编辑图层栈**：RGBA 图层 + 分层 PSD + 数值验收报告。改一层，不碰其余。

装上只用一条命令，不需要 GPU。它站在「生图模型」和「画布软件」中间，补它们都不做的那一段：**生图之后的分层、背景补全、逐层编辑与机器可验的验收**。

<sub>English: turn any flat AI-generated image into a verifiable editable layer stack — RGBA layers + layered PSD + numeric acceptance report. Edit one layer without touching the rest.</sub>

[![CI](https://github.com/sif-king/layerize/actions/workflows/ci.yml/badge.svg)](https://github.com/sif-king/layerize/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

![demo](docs/img/demo.png)

*① 任意生图模型的扁平图 → ② 抠出前景层 → ③ 补全背景层 → ④ 合成≈原图（可数值验收）。*

**跳着看**：[30 秒看懂](#30-秒看懂) · [普通用户快速开始](#普通用户快速开始) · [在 agent 里怎么用](#在-agent-里怎么用) · [它和别的东西什么关系](#它和别的东西什么关系) · [优势与局限](#优势与局限) · [常见问题](#常见问题)

---

## 30 秒看懂

你用 z-image / 云端模型 / 任意 agent 生了一张图，想「把猫换个姿势」或「把背景换掉」，但扁平图做不到——改一处要整张重生成，或手抠半小时。layerize 把图拆成可编辑的层：

```mermaid
flowchart LR
  A["扁平图<br/>(任意生图模型)"] --> B["抠图 BiRefNet<br/>(CPU, ~14s)"]
  B --> C["图层栈<br/>bg + 前景/元件"]
  C --> D["背景补全<br/>(云/LaMa/cv2 分层路由)"]
  D --> E["分层 PSD + 验收四判据<br/>report.json"]
  E --> F["逐层编辑<br/>(改一层不碰其余)"]
```

每次产出都带一份**数值验收报告**（合成保真/层隔离/背景空洞/PSD 回读），机器可判绿或降级，不是「看起来差不多」。

## 普通用户快速开始

```bash
pip install -e ".[matting]"          # 基础+抠图,零 GPU
python scripts/download_models.py    # 下载抠图/补全权重(~512MB,不入库)

layerize run 你的图.png --out runs/demo --fill auto
```

打开 `runs/demo/`：`layers.psd` 进 Photoshop/Krita 可继续编辑，`composite.png` 是合成预览，`report.json` 是验收报告。exit 0 = 全绿。

不想安装也可源码直跑（任意目录）：`PYTHONPATH=src python -m layerize.cli run 图.png --out runs/demo`。

完整新手指南与常见问题：[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)。

## 在 agent 里怎么用（主路径，不离开 agent）

layerize 是**引擎**，**agent 是编排者和呈现者**：你对 agent 说一句话，它调 layerize 拆分/编辑，再把它自己的画布/预览（WorkBuddy 的产物卡、Codex 的 open_in_codex）用来展示图层与合成——**全程不跳浏览器、不用人工传图**。

> 对话触发示例与逐步走查见 [GETTING_STARTED · 在 agent 里用](docs/GETTING_STARTED.md#在-agent-里用生图--分层--编辑新手逐步)。

```bash
layerize run --spec job.json   # agent 编排调用(参数全在 spec,防漂移)
```

## 画布交互层（本地网页，跨 agent 通用）

`layerize serve` 起一个本地网页画布（浏览器打开，或 agent 内嵌预览），提供轻量画布交互。它是**交互层**而非设计画布产品，不追求与商业设计工具对齐：

- **画板横向排布**：每张图/每个拆分元件是一个画板，带名称标签；选中绿框、悬浮高亮。
- **每画板操作栏**：背景移除 / 文字替换 / 拆分图层 / 裁剪 / 导出；操作产物生成新画板。
- **缩放**：滚轮(Ctrl/⌘+滚轮)或 +/− 按钮，百分比实时。
- **图层面板**：右下角 ▤ 查看全部画板/元件，点击定位。
- **撤销/重做**：顶栏按钮，误删可恢复。
- **能力门控**：缺模型时云功能（编辑/文字替换/大洞补全）自动禁用并给引导；本地功能照常。

它是**交互层**，引擎（CLI）才是主路径；画布与 agent 编排共用同一引擎。

layerize 是纯 CLI + 机器可读输出，天然适合被 agent 编排：

```bash
# job spec 调用(参数全在 spec,未知字段立即报错=防漂移)
layerize run --spec job.json

# 退出码契约:0=全绿 | 1=降级交付(留洞/判据未绿,勿重试) | 2=硬失败(按消息修复)
```

agent（WorkBuddy/Codex/任意编排器）典型流程：调 `layerize run` 拆分 → 读 `report.json` 判质量 → 调 `layerize edit` 逐层修改 → 把 `composite.png` 与各层**渲染到可视化画布**呈现给用户（而非只吐命令行）。字段表与实操走查见 [docs/AGENT_USAGE.md](docs/AGENT_USAGE.md)。

## 它和别的东西什么关系

| 方案 | 它做 | layerize 补 |
|---|---|---|
| 生图模型(z-image/云) | 产出扁平图 | 生图**之后**的分层/补全/逐层改 |
| 分解模型(Qwen-Image-Layered) | 需 CUDA/50GB | 零 GPU,CPU 可跑,权重 444MB |
| 画布软件(ComfyUI/Krita) | 手动编辑 | 机器可验的自动分层+验收 |
| 商业分层服务 | 闭源按次计费 | 开源 Apache-2.0,本地跑 |

## 优势与局限

**优势**
- 零 GPU 必需：抠图 BiRefNet CPU ~14s/图，全链可在 Mac/普通机器跑。
- 后端可插拔：补全/编辑支持 cloud(OpenAI 兼容)/ModelScope/LaMa/cv2/none，缺配置 fail loudly。
- 验收门控：四判据数值化，exit 0/1/2 三态，agent 可机器判读。
- 诚实降级：大洞无云时**留洞+标记**，不做欺骗性涂抹。

**局限**(如实标出)
- 大洞(>896px)本地补全必糊，需云后端才能完美补全；无云时浅色 amodal 延续。
- 前景粒度：显著前景+连通域，相贴物体(猫+杯)会归一层；更细需 SAM/VLM(后续)。
- 语义分解(`split`)的人物/物件层仍基于 BiRefNet 显著前景(抠图类)，文字/背景是语义的；要做到「每个物件独立干净分解」需研究级分解模型，本地开放模型达不到，**不对标商业设计工具的语义分层**。
- 文字替换：本地擦除逐像素保留场景但新字为基础字体；云端风格接近但会重绘裁切区(字体/周边可能变化)。二者互斥，默认本地(安全)，云端为显式选项。
- 云编辑(ModelScope)约 1-7 分钟/次，非实时。

## 常见问题

见 [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)。最常被问：exit 1 不是失败（是降级交付）；ModelScope 令牌**只有**要云补全/云编辑时才需要；`--elements auto` 默认关是因为相贴块会合并，需要多元件时显式开。

## 文档

新手 [GETTING_STARTED](docs/GETTING_STARTED.md) ｜ agent 契约 [AGENT_USAGE](docs/AGENT_USAGE.md) ｜ 架构 [ARCHITECTURE](docs/ARCHITECTURE.md) ｜ 贡献 [CONTRIBUTING](CONTRIBUTING.md) ｜ 变更 [CHANGELOG](CHANGELOG.md)

## 许可

Apache-2.0（见 [LICENSE](LICENSE)）。