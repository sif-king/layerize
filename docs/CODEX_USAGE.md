# 在 Codex 里使用 layerize

最后核对:2026-12-28 ｜ 适用:在 Codex(或任意终端型 agent)里驱动 layerize

## 1. 安装(一次性)

```bash
cd layerize
python3 -m venv .venv && .venv/bin/pip install -e ".[matting,fill]"
.venv/bin/python scripts/download_models.py   # 下载 BiRefNet/LaMa 权重
```

## 2. 命令行用法(Codex 可直接调用)

```bash
PY=.venv/bin/python
# 完整分层(抠图→补全→PSD→验收),exit 0=绿
PYTHONPATH=src $PY -m layerize.cli run 图.png --out runs/demo --fill auto
# 语义分解(人物/物件/文字/背景,保留原位,非抠图)→ 拆分图层用这个
PYTHONPATH=src $PY -m layerize.cli split 图.png --out runs/split
# 裁剪 / 导出 / 编辑
PYTHONPATH=src $PY -m layerize.cli crop 图.png --box 0,0,512,512 --out c.png
PYTHONPATH=src $PY -m layerize.cli export 图.png --format webp --out e.webp
PYTHONPATH=src $PY -m layerize.cli edit 层.png --prompt "把文字改成 HELLO" --out ed.png
# 能力可用性(缺模型时云功能会引导)
PYTHONPATH=src $PY -m layerize.cli caps
```

退出码:0=全绿 / 1=降级(勿重试) / 2=硬失败(按提示修)。

## 3. 可视化画布(跨 agent,含 Codex)

**生图后自动打开(推荐,用户零手动)**:agent 生图后直接跑

```bash
PYTHONPATH=src .venv/bin/layerize open <图片路径>
```

它会自动起服务(若未起)并打开浏览器深链 `http://127.0.0.1:8766/?img=<路径>`,画布即加载该图。**agent 应在生图后主动执行这一句**,不要让用户手动开。

或手动起服务再开网页:

```bash
PYTHONPATH=src .venv/bin/layerize serve --port 8766
```

然后用浏览器打开 `http://127.0.0.1:8766`。画布提供:画板横向网格、拖动画板、滚轮平移、Ctrl+滚轮缩放、双击大图、小地图定位、图层面板、撤销/重做、每画板操作栏(背景移除/文字替换/拆分/裁剪/导出/文件夹/删除)。

> 注意:服务需保持运行。若在 Codex 里用 `&` 后台起,确保进程不被回收;建议用 `nohup ... &` 或 tmux。

## 4. 在 Codex 里测试的建议路径

1. 先 `caps` 确认模型/依赖就绪。
2. `run` 一张图,看 report.json 四判据。
3. `serve` 起画布,浏览器打开,试拆分/文字替换/导出。
4. 有问题把 Codex 会话日志(或报错输出)发回来,我据此修。

## 5. 与 WorkBuddy 的区别

WorkBuddy 右侧的「设计创意模式/批注」是 WorkBuddy 内置能力,与 layerize 无关。layerize 的画布是独立的本地网页,任何 agent(含 Codex)都通过上面的 CLI/serve 使用,互不依赖。