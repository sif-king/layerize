# Changelog · layerize

格式参照 Keep a Changelog;许可 Apache-2.0。

## [0.6.0] - 2026-12-27

### 修复(硬伤)
- **edit 整景重绘错位/串色**:旧版把层 RGB(整幅原图,丢 alpha)喂模型重绘再按 alpha 裁剪,导致主体压变形、背景串入。改为白底主体化 + bbox 对齐 + IoU 连贯门(<0.45 硬失败不交付)。
- **edit 语义错位**:严格层内采纳、层外逐像素不变、alpha 保留;不向外羽化(避免模型漂移混入未改区)。
- **ModelScope 5MB 输入限**:统一 `_encode_for_modelscope` 渐进降质/降分辨率。

### 新增
- 局部重绘轮:真云 amodal 补全打通;门控改 `composite_psnr_unedited_db`(全局 PSNR 降为信息指标)。
- 极端用例矩阵 `tests/extreme_matrix.py`(11 例),抓到空组件 traceback 并修。

## [0.5.0] - 2026-12-27 (I4)

- agent 集成面:`run --spec job.json` + 退出码三态契约 + `docs/AGENT_USAGE.md`。
- 补全分层路由(ADR-0005):大洞>896px 有云走云/无云诚实留洞+标记。
- ModelScope 后端接入。
- 修 composite 零画布衰减、fill=none 退出码洗白两个真 bug。

## [0.4.1] - 2026-12-27

- LaMa 本地补全后端(窗口式推理+向外 8px 羽化只贴洞区),条纹消失。

## [0.4.0] - 2026-12-27 (I3)

- 多元素拆分 `--elements auto`(连通域元件层);mask 语义收口 `masks.py`(K28)。

## [0.3.0] - 2026-12-27 (I2)

- fill/edit 槽位可插拔(cloud=OpenAI 兼容 edits / local=cv2 / none=显式跳过);LICENSE=Apache-2.0。

## [0.2.0] - 2026-12-27 (I1)

- 竖切片:`cli run` 打通 抠图→图层栈→PSD→验收四判据;verify 单一实现+鬼影指标。

## [0.1.0] - 2026-12-27 (I0)

- 立项:调研+设计+骨架+基线迁移+守卫接入。