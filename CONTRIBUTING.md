# 贡献指南 · layerize

感谢关注。layerize 把「改代码」当成「过验收」，不是改完就交。

## 开发流程

1. 修 bug 先写**失败测试**，再修；不允许假绿。
2. 交付前跑全部测试（见下），要求全绿。
3. 行为改动与纯重构分开提交；一次提交一件事。
4. commit message 用 `feat/fix/docs/test(layerize): …`。
5. 阈值/常量进模块常量（不硬编码在调用处）；注释写「为什么」不写「是什么」。

## 测试

```bash
python tests/selftest_synth.py     # 合成自测(合成保真/隔离/空洞/回读)
python tests/test_fill_contract.py # 补全/编辑契约
python tests/test_elements.py      # 元件拆分
python tests/extreme_matrix.py     # 极端用例矩阵
```

CI 会在每次 push 跑 selftest 冒烟。

## 文档同步

新手指南在 `docs/GETTING_STARTED.md`，agent 契约在 `docs/AGENT_USAGE.md`，架构在 `docs/ARCHITECTURE.md`。改能力请同步 README 能力表。

## 许可与归属

Apache-2.0（见 [LICENSE](LICENSE)）。模型权重不入库（`.gitignore` 排除 `models/`），下载见 `scripts/download_models.py`。