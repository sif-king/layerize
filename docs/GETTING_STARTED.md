# 新手指南 · layerize

最后核对:2026-12-27 ｜ 适用:第一次接触本项目的 agent 或人

## 0. 一句话

把任意生图模型产出的**扁平图**，变成**带验收门的可编辑图层栈**：RGBA 图层 + 分层 PSD + 数值验收报告。它不替代生图模型，也不替代画布软件，只补「生图之后的分层 / 补全 / 逐层编辑 / 验收」这一段。

![demo](img/demo.png)

*一张扁平图进来，拆成前景层+背景层，背景洞自动补全，合成回去≈原图。下面教你怎么跑。*

## 在 agent 里用：生图 → 分层 → 编辑（新手逐步）

先说清一个常见误解：**layerize 是命令行工具，没有「点击图片就触发」的界面**。它的正确触发方式是**对话触发**——你在 agent（WorkBuddy/Codex/任意编排器）会话里，用一句话让 agent 替你跑它，agent 再把结果渲染到画布给你看。想要真·「点图即跑」需要另加一个小 GUI/文件监听器，目前不在范围内。

**第 1 步 · 生图。** 用任意生图模型 / vibe coding 产出一张扁平图，记下它的路径（例：`~/generated-images/猫举牌.png`）。

**第 2 步 · 让 agent 分层。** 在会话里直接说（示例提示词，可照抄）：

> 用 layerize 把这张图拆成图层：`<图片路径>`，输出到 `/tmp/demo`，补全用 auto。跑完读 report.json 告诉我四判据是否绿，并把 composite.png 和各个图层渲染给我看。

agent 会执行等价的命令：

```bash
layerize run <图片路径> --out /tmp/demo --fill auto
```

**第 3 步 · 验收与查看。** agent 读 `report.json`：exit 0=全绿；exit 1=降级（留洞/判据未绿，勿重试）；exit 2=硬失败。然后它把 `composite.png` 与各图层**渲染到可视化画布/预览面板**，你不用懂 CLI 也能验收。

**第 4 步 · 改一层。** 想改主体或换文字，继续对 agent 说：

> 把前景层木牌上的文字改成 HELLO，其余保持不变。

agent 会调 `layerize edit <层.png> --prompt "…" --out edited.png`，严格只改层内、层外不动。

**第 5 步 · 拿产物。** `layers.psd` 可进 Photoshop/Krita 继续编辑；`composite.png` 是合成预览。

> 提示：不装 pip 包也行，agent 可用 `PYTHONPATH=src python -m layerize.cli run …` 源码直跑。云补全/云编辑需在 `.env` 配 `MODELSCOPE_TOKEN`（见下文「云端令牌」）。
>
> **看图 vs 画布**：agent 生图后默认用**图片预览**（快、低成本）看一眼；要 拆分/编辑/裁剪/导出/多画板 时才打开**画布**（`layerize serve`，默认 `http://127.0.0.1:8765`）。画布提供 miora 式交互：画板横向排布+选中高亮+每画板操作栏（背景移除/文字替换/拆分/裁剪/导出）+滚轮缩放+图层面板+撤销重做。缺模型时云功能自动禁用+引导，本地功能照常。

## 1. 安装

```bash
# 基础(验收/PSD 封装/合成,零 GPU)
pip install -e .

# 需要本地抠图(默认分层路径,BiRefNet CPU 可跑)
pip install -e ".[matting]"

# 需要本地补全后端(cv2/LaMa)
pip install -e ".[matting,fill]"
```

**下载模型权重**(权重不入库,约 512MB):

```bash
pip install -U huggingface_hub
python scripts/download_models.py
```

国内网络默认走 hf-mirror;可用 `HF_ENDPOINT` 覆盖。不想下载可设 `LAYERIZE_BIREFNET_DIR` 指向已有权重目录。

## 2. 第一次运行

```bash
# 自测(合成数据),exit 0 = 环境就绪
python tests/selftest_synth.py

# 一条命令分层(背景移除 + 图层栈 + 补全 + PSD + 验收)
layerize run 你的图.png --out runs/demo --fill auto
```

不想 `pip install` 也可源码直跑(任意目录):

```bash
PYTHONPATH=src python -m layerize.cli run 你的图.png --out runs/demo
```

## 3. 看懂产物

`runs/demo/` 下:

| 文件 | 含义 |
|---|---|
| `layers/layer_00_bg.png` | 背景层(被主体遮挡的洞已补全) |
| `layers/layer_01_*.png` | 前景/元件层(抠出的主体) |
| `layers.psd` | 分层 PSD(可进 Photoshop/Krita 继续编辑) |
| `composite.png` | 合成预览(应≈原图) |
| `report.json` | 数值验收报告(四判据) |

**四判据**(report.json):合成保真 `composite_psnr_unedited_db`(门控≥45)、层隔离 `isolation_ok`、背景空洞 `bg_hole_ratio`、PSD 回读 `psd_roundtrip_ok`。

**退出码契约**(agent 集成必读):`0`=全绿;`1`=降级交付(留洞/判据未绿,**勿重试**,看 `fill_reason`);`2`=硬失败(按消息里的动作修复)。

## 4. 常见任务

```bash
# 只背景移除(前景单层)
layerize run 图.png --out runs/a

# 拆成多个元件层(连通域)
layerize run 图.png --out runs/b --elements auto

# 补全背景洞(自动路由:云→LaMa→cv2→留洞)
layerize run 图.png --out runs/c --fill auto

# 逐层编辑 / 文字替换(云后端)
layerize edit runs/c/layers/layer_01_element_01.png \
  --prompt "把木牌文字改成 HELLO,其余保持不变" --out edited.png
```

## 5. 云端令牌（ModelScope）什么时候需要？

**不是必需。** 分两档：

- **不配令牌也能用**：本地抠图 + 分层 + PSD + 验收全链路零配置可跑；背景补全走本地后端（LaMa/cv2，小洞可用；大洞会诚实留洞+标记）。
- **配令牌才解锁**：① 大洞（>896px）的完美 amodal 补全；② `layerize edit` 逐层编辑/文字替换（云后端）。

要配时：

```bash
# 1) modelscope.cn 注册 → 头像 → 账号设置 → 账号绑定（绑定阿里云,免费推理算力）
# 2) 创建令牌 modelscope.cn/my/myaccesstoken
echo "MODELSCOPE_TOKEN=ms-你的令牌" >> .env   # .env 已被 .gitignore 排除,不入库
```

不配令牌时 `--fill auto` 会自动降级到本地后端，不会报错崩溃（大洞时 exit 1 + `FILL_SKIPPED`/`FILL_PARTIAL` 标记，属正常降级）。

## 6. 多元素拆分 `--elements` 默认为什么是 off？

默认 `single`（前景单层）是**安全默认**：显著前景+连通域拆分对相贴物体（猫+杯+书）会合并/过拆，结果不稳定，所以不默认开。它**能用**，需要多元件时显式开：

```bash
layerize run 图.png --out runs/b --elements auto   # 连通域拆成 element_NN 独立层
```

已知局限：相贴的块仍会合并（连通域固有）；更细粒度需 SAM/VLM 框（后续轮次）。

## 7. 常见问题与解决

**Q: `BiRefNet 权重缺失: …/models`?**
A: 跑 `python scripts/download_models.py`,或 `export LAYERIZE_BIREFNET_DIR=<权重目录>`。

**Q: exit 1 是不是失败了?**
A: 不是。1=降级交付(如 `--fill none` 留洞、或大洞无云时诚实留洞+标记),管线完成但判据未全绿,**不要重试**。看 `report.json` 的 `fill_reason`。2 才是硬失败。

**Q: 大洞补全是浅色/糊?**
A: 已知局限。>896px 的大洞本地后端(LaMa/cv2)必糊,分层路由会自动走云;无云配置时诚实留洞+标记,不做欺骗性涂抹。要完美补全请配 `MODELSCOPE_TOKEN`(.env)走 ModelScope amodal。

**Q: ModelScope 报 401?**
A: 需先绑定阿里云账号:modelscope.cn → 头像 → 账号设置 → 账号绑定(免费推理算力由阿里云提供)。

**Q: edit 会不会把没改的地方也弄坏?**
A: 不会。edit 用「白底主体化 + bbox 对齐 + IoU 连贯门」,严格只改层内、层外逐像素不变;若模型输出错位/变形,IoU 门会**硬失败**而不是交付坏图。

**Q: 抠图把多个物体(猫+杯+书)归成一层?**
A: 显著前景+连通域的固有粒度。要分开用 `--elements auto`;相贴的块仍会合并(连通域局限),更细需 SAM/VLM 框(后续轮次)。

**Q: 合成保真全局 PSNR 很低但 exit 0?**
A: 门控看的是**非编辑区** PSNR(`composite_psnr_unedited_db`),全局 PSNR 只是信息指标(软边/重渲染会拉低它)。exit 0 即门控过。

**Q: 云编辑很慢?**
A: ModelScope 异步任务约 1-7 分钟/次,正常。勿盲目重提(可能已计费)。

## 8. 给 agent 的集成契约

完整字段表、job spec、漂移检测见 [docs/AGENT_USAGE.md](AGENT_USAGE.md)。核心:退出码三态 + `report.json` 机器可读 + `run --spec job.json`(未知字段立即报错=防 spec 漂移)。

agent 不只是吐命令行：它把 `composite.png` 与各图层**渲染到可视化画布/预览面板**给用户看，用户无需懂 CLI 就能验收分层与编辑效果（本项目的 demo 即如此跑通并可视呈现）。