# ARCHITECTURE · layerize

最后核对:2026-12-27

## 1. 本项目为什么这样切分

切分依据是**流水线阶段 + 后端可插拔**,不是分层架构模板:每个阶段(抠图/补全/编辑/封装/验收)是一个边界清晰的职责,阶段之间只通过**图层栈契约**与**可序列化 job spec** 通信;第三方能力(抠图模型、云端编辑、PSD 库)全部收在适配器后面,核心不 import 任何云 SDK 或 GPU 必需库。理由:agent 调用面要稳定(阶段与契约不变),模型后端要可替换(z-image 生态变化快)。

## 2. 模块图与依赖方向

```
            ┌────────────────────────── CLI / job spec (JSON) ──────────────────────────┐
            │                                                                            │
  src/layerize/pipeline.py   编排:按 job spec 顺序调阶段,记录每阶段 key=value 日志        │
            │                                                                            │
            ├── matting.py      阶段:像素保真抠图(BiRefNet 适配器)                        │
            ├── fill.py         阶段:背景 amodal 补全(适配器:cloud amodal / lama / cv2 / none,可插拔)  │
            ├── edit.py         阶段:逐层编辑(适配器:云端编辑模型/本地编辑模型)            │
            ├── psd_export.py   阶段:图层栈 → PSD + 合成预览                               │
            └── verify.py       阶段:数值验收四判据(合成保真/层隔离/背景空洞/PSD 回读)      │
                                                                                          │
  依赖方向:pipeline → 各阶段模块 → 适配器接口(matting/fill/edit 的 backend protocol)       │
            → 第三方库(psd_tools/PIL/numpy/torch)。核心与 pipeline 不 import 云 SDK。      │
```

- **数据所有者**:一次 run 的产物目录(`layers/`、`layers.psd`、`composite.png`、`report.json`、`run.log`)归该 run 所有;验收报告归 verify 阶段所有(唯一写入口)。
- **对外契约**:① 图层栈契约(自底向上 RGBA、straight alpha、`layer_<i>.png`);② job spec JSON(可序列化,借鉴 Krita AI Diffusion 的 `WorkflowInput` 语义:一切与生成/编辑相关的输入都在 spec 里);③ CLI 参数 = job spec 的扁平渲染。

## 3. 失败模式(依赖挂了怎么办)

| 依赖/环节 | 失败表现 | 检测 | 降级/恢复 |
|---|---|---|---|
| BiRefNet 权重缺失 | matte 阶段启动即报错 | 启动前检查权重路径 | fail loudly:给安装命令,不降级 |
| 云端编辑端点未配/不可达 | fill/edit 槽位无后端 | 阶段入口检查配置 | **显式跳过并在报告标记空洞/未编辑层**,不静默(C6/K02) |
| psd-tools 版本漂移 | 回读判据红 | verify 的 PSD 回读判据 | 钉版本于 requirements + 回读检查当回归门 |
| 部分层编辑失败 | run 半途失败 | 阶段级 try + run.log | 已完成的层保留在产物目录,run 标 partial,可断点重跑 |

## 4. 契约与版本

- 图层栈契约变更 = 破坏性变更:走 expand→migrate→contract(旧产物目录带 `contract_v` 标记);
- job spec 加字段只增不改语义(消费方无过渡期违反 A10);
- 验收四判据的阈值是配置不是代码常量(阈值变更需同步文档)。

## 5. 借鉴与不借鉴(成熟方案对照)

| 来源 | 借鉴 | 不借鉴 | 理由 |
|---|---|---|---|
| ComfyUI | 注册表模式(后端名→类映射)、API 化工作流 | 节点图引擎、GUI | A8:单人项目不上图引擎;agent 要 CLI 不要搭图 |
| Krita AI Diffusion | 可序列化请求对象、alpha-as-mask、后端客户端分离(comfy/cloud) | GPL 代码、Krita 宿主绑定 | 许可:只借思想不抄代码 |
| Qwen-Image-Layered | 图层顺序约定(自底向上)、递归分解语义、psd 导出槽位 | 把分解模型当必需路径 | 无 GPU;分解作为可插拔后端将来接入 |
| 商业产品(layer.ai/LayerPSD 等) | "抠图→补全→分层→PSD"管线形态与验收口径(挪层不露洞) | 计费/账号体系 | non-goal 4 |