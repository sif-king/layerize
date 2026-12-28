"""本地网页画布(layerize serve):给任意 agent / 浏览器一个可视化入口。

CLI 是编程/编排接口;本模块补「支持而非唯一」的可视化操作面——一个浏览器可打开的
本地页面,不依赖某个 agent 的私有画布渲染器(Codex/Hermes/人 都能打开)。

界面仿 WorkBuddy 画布:顶部操作栏 + 图片卡片网格(每卡顶部一行操作栏)+ loading 遮罩。
后端 subprocess 调同一套 CLI(真实路径,不绕逻辑)。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = Path(__file__).resolve().parents[1]

_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>layerize · 图层画布</title>
<style>
:root{--bg:#f2f3f5;--card:#fff;--line:#e5e6eb;--text:#1d2129;--muted:#86909c;
  --blue:#165dff;--blue-soft:#e8f3ff;--r:10px;--sh:0 1px 4px rgba(0,0,0,.06);}
@media (prefers-color-scheme:dark){:root{--bg:#17171a;--card:#232324;--line:#333;
  --text:#e5e6eb;--muted:#86909c;--blue:#4080ff;--blue-soft:#1d2a45;--sh:0 1px 4px rgba(0,0,0,.4);}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
  font:14px/1.6 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}
/* 顶部操作栏 */
.topbar{position:sticky;top:0;z-index:20;display:flex;align-items:center;gap:10px;
  padding:10px 16px;background:var(--card);border-bottom:1px solid var(--line);}
.topbar .logo{font-weight:700;font-size:15px;}
.topbar .sub{color:var(--muted);font-size:12px;margin-right:auto;}
.btn{border:1px solid var(--line);background:var(--card);color:var(--text);
  border-radius:8px;padding:6px 12px;font-size:13px;cursor:pointer;}
.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff;}
.btn:hover{filter:brightness(.97);}
.wrap{max-width:1200px;margin:0 auto;padding:16px;}
/* 上传区 */
.drop{border:1.5px dashed var(--line);border-radius:var(--r);background:var(--card);
  padding:22px;text-align:center;cursor:pointer;margin-bottom:16px;}
.drop.over{border-color:var(--blue);background:var(--blue-soft);}
.drop b{display:block;font-size:14px;}
.drop span{color:var(--muted);font-size:12px;}
.opts{display:flex;gap:10px;justify-content:center;margin-top:12px;flex-wrap:wrap;}
.opt{display:flex;gap:6px;align-items:center;font-size:13px;color:var(--muted);cursor:pointer;}
.opt input{accent-color:var(--blue);}
/* 卡片网格 */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;}
.tile{background:var(--card);border:1px solid var(--line);border-radius:var(--r);
  box-shadow:var(--sh);overflow:hidden;}
/* 每卡顶部一行操作栏 */
.tile .bar{display:flex;align-items:center;gap:6px;padding:8px 10px;border-bottom:1px solid var(--line);}
.tile .name{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis;margin-right:auto;}
.tile .op{border:0;background:transparent;color:var(--muted);cursor:pointer;
  font-size:12px;padding:4px 6px;border-radius:6px;text-decoration:none;}
.tile .op:hover{background:var(--blue-soft);color:var(--blue);}
.tile .img{aspect-ratio:1;display:flex;align-items:center;justify-content:center;
  background:repeating-conic-gradient(#e5e6eb 0% 25%,#fff 0% 50%) 50%/16px 16px;}
@media (prefers-color-scheme:dark){.tile .img{background:repeating-conic-gradient(#2b2b2e 0% 25%,#232324 0% 50%) 50%/16px 16px;}}
.tile .img img{max-width:100%;max-height:100%;}
.editbox{padding:10px;display:none;border-top:1px solid var(--line);}
.editbox.open{display:block;}
.editbox input{width:100%;border:1px solid var(--line);border-radius:8px;padding:7px;
  background:var(--bg);color:var(--text);font-size:13px;}
.editbox .row{display:flex;gap:8px;margin-top:8px;}
/* loading 遮罩 */
.loading{position:fixed;inset:0;z-index:50;background:rgba(0,0,0,.45);
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;}
.loading[hidden]{display:none;}
.spin{width:42px;height:42px;border:4px solid rgba(255,255,255,.25);
  border-top-color:#fff;border-radius:50%;animation:sp 0.9s linear infinite;}
@keyframes sp{to{transform:rotate(360deg)}}
.loading .txt{color:#fff;font-size:15px;}
.loading .time{color:rgba(255,255,255,.7);font-size:13px;}
/* 大图查看 */
.lightbox{position:fixed;inset:0;z-index:60;background:rgba(0,0,0,.8);
  display:flex;align-items:center;justify-content:center;cursor:zoom-out;}
.lightbox[hidden]{display:none;}
.lightbox img{max-width:92%;max-height:92%;border-radius:8px;}
.empty{color:var(--muted);text-align:center;padding:40px 0;font-size:13px;}
</style></head><body>
<div class="topbar">
  <span class="logo">layerize</span><span class="sub">图层画布</span>
  <button class="btn" id="pick">上传图片</button>
  <button class="btn primary" id="run" disabled>拆分图层</button>
</div>
<div class="wrap">
  <div class="drop" id="drop"><b>点击或拖拽图片到此处</b>
    <span>png / jpg · 生图模型的产出也可以</span>
    <div class="opts">
      <label class="opt"><input type="checkbox" id="fillOn" checked>补全背景</label>
      <label class="opt"><input type="checkbox" id="elemAuto">拆成多个元件</label>
    </div>
  </div>
  <input type="file" id="file" accept="image/*" hidden>
  <div class="grid" id="grid"></div>
  <div class="empty" id="empty">上传图片后点「拆分图层」</div>
</div>
<div class="loading" id="loading" hidden>
  <div class="spin"></div><div class="txt" id="ltxt">处理中…</div>
  <div class="time" id="ltime">0s</div>
</div>
<div class="lightbox" id="lightbox" hidden><img id="lbimg"></div>
<script>
const $=id=>document.getElementById(id);
let imgData=null,lastRun=null,timer=null;
function showLoad(t){$("loading").hidden=false;$("ltxt").textContent=t;
  let s=0;$("ltime").textContent="0s";clearInterval(timer);
  timer=setInterval(()=>{$("ltime").textContent=(++s)+"s";},1000);}
function hideLoad(){$("loading").hidden=true;clearInterval(timer);}
$("pick").onclick=()=>$("file").click();
$("drop").onclick=e=>{if(!e.target.closest(".opt"))$("file").click();};
$("drop").ondragover=e=>{e.preventDefault();$("drop").classList.add("over");};
$("drop").ondragleave=()=>$("drop").classList.remove("over");
$("drop").ondrop=e=>{e.preventDefault();$("drop").classList.remove("over");
  if(e.dataTransfer.files[0])load(e.dataTransfer.files[0]);};
$("file").onchange=e=>{if(e.target.files[0])load(e.target.files[0]);};
function load(f){imgData=f;$("drop").querySelector("b").textContent="已选："+f.name;
  $("run").disabled=false;$("empty").style.display="block";}
$("run").onclick=async()=>{
  if(!imgData)return;
  const b64=await new Promise(r=>{const fr=new FileReader();
    fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(imgData);});
  showLoad("拆分图层中…抠图约 15 秒，补全更久");
  try{
    const res=await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({image_b64:b64,
        fill:$("fillOn").checked?"auto":"none",
        elements:$("elemAuto").checked?"auto":"single"})});
    lastRun=await res.json();render(lastRun);
  }catch(e){$("empty").textContent="失败："+e+"。若在 WorkBuddy 内置预览里，请用浏览器直接打开 http://127.0.0.1:8766";
    $("empty").style.display="block";}
  finally{hideLoad();}
};
function tile(url,name,editable,editKey){
  const d=document.createElement("div");d.className="tile";
  d.innerHTML=`<div class="bar"><span class="name">${name}</span>
    <button class="op" data-a="view">查看</button>
    ${editable?'<button class="op" data-a="edit">编辑</button>':""}
    <a class="op" href="${url}" download="${editKey}">下载</a></div>
    <div class="img"><img src="${url}"></div>
    ${editable?'<div class="editbox"><input placeholder="例：把木牌文字改成 HELLO"><div class="row"><button class="btn primary" data-a="apply">应用</button><button class="btn" data-a="cancel">取消</button></div></div>':""}`;
  d.querySelector('[data-a=view]').onclick=()=>{$("lbimg").src=url;$("lightbox").hidden=false;};
  if(!editable)return d;
  const box=d.querySelector(".editbox");
  d.querySelector('[data-a=edit]').onclick=()=>box.classList.toggle("open");
  d.querySelector('[data-a=cancel]').onclick=()=>box.classList.remove("open");
  d.querySelector('[data-a=apply]').onclick=async()=>{
    const p=box.querySelector("input").value.trim();if(!p)return;
    showLoad("编辑该层中…");
    try{
      const r=await fetch("/edit",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({run_id:lastRun.run_id,layer:editKey,prompt:p})});
      const e=await r.json();
      if(e.url){d.querySelector(".img img").src=e.url;
        d.querySelector(".name").textContent=name+" · 已编辑";
        d.querySelector("a").href=e.url;d.querySelector("a").download=editKey;
        box.classList.remove("open");}
      else{$("empty").textContent="编辑未通过校验，未应用";$("empty").style.display="block";}
    }finally{hideLoad();}
  };
  return d;
}
function render(j){
  const g=$("grid");g.innerHTML="";$("empty").style.display="none";
  if(j.composite)g.appendChild(tile(j.composite,"合成预览",false,"composite.png"));
  (j.layers||[]).forEach(L=>{
    g.appendChild(tile(L.url,L.name.replace(/^layer_\\d_/,""),true,L.name));});
}
$("lightbox").onclick=()=>$("lightbox").hidden=true;
</script></body></html>"""


def _run_cli(args: list[str]) -> tuple[int, str]:
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    p = subprocess.run([sys.executable, "-m", "layerize.cli", *args],
                       capture_output=True, text=True, env=env, cwd=str(REPO))
    return p.returncode, (p.stdout or "") + (p.stderr or "")


class _Handler(BaseHTTPRequestHandler):
    base_out: Path = Path(tempfile.gettempdir()) / "layerize-serve"
    counter = 0
    lock = threading.Lock()

    def log_message(self, *a):  # 安静
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            self._send(200, _HTML.encode(), "text/html; charset=utf-8")
        elif u.path == "/file":
            q = urllib.parse.parse_qs(u.query)
            rel = (q.get("p") or [""])[0]
            full = (self.base_out / rel).resolve()
            if not str(full).startswith(str(self.base_out.resolve())) or not full.is_file():
                self._send(404, b'{"error":"not found"}')
                return
            self._send(200, full.read_bytes(), _mime(full.suffix))
        else:
            self._send(404, b'{"error":"not found"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            self._send(400, b'{"error":"bad json"}')
            return
        u = urllib.parse.urlparse(self.path)
        if u.path == "/run":
            self._handle_run(data)
        elif u.path == "/edit":
            self._handle_edit(data)
        else:
            self._send(404, b'{"error":"not found"}')

    def _handle_run(self, data):
        img = data.get("image_b64")
        if not img:
            self._send(400, b'{"error":"no image"}')
            return
        with self.lock:
            self.counter += 1
            run_id = f"run{self.counter:03d}"
        outdir = self.base_out / run_id
        outdir.mkdir(parents=True, exist_ok=True)
        inp = outdir / "input.png"
        inp.write_bytes(base64.b64decode(img))
        exit_code, _ = _run_cli(["run", str(inp), "--out", str(outdir / "out"),
                                 "--fill", data.get("fill", "auto"),
                                 "--elements", data.get("elements", "single"),
                                 "--res", "1024"])
        report = {}
        rp = outdir / "out" / "report.json"
        if rp.exists():
            try:
                report = json.loads(rp.read_text())
            except ValueError:
                report = {}
        comp = outdir / "out" / "composite.png"
        layers = []
        ldir = outdir / "out" / "layers"
        if ldir.exists():
            for f in sorted(ldir.glob("layer_*.png")):
                layers.append({"name": f.name,
                               "url": f"/file?p={run_id}/out/layers/{f.name}"})
        self._send(200, json.dumps({
            "run_id": run_id, "exit": exit_code, "report": report,
            "composite": f"/file?p={run_id}/out/composite.png" if comp.exists() else None,
            "layers": layers,
        }).encode())

    def _handle_edit(self, data):
        run_id = data.get("run_id", "")
        layer = data.get("layer", "")
        prompt = data.get("prompt", "")
        src = (self.base_out / run_id / "out" / "layers" / layer).resolve()
        if not str(src).startswith(str(self.base_out.resolve())) or not src.is_file():
            self._send(404, b'{"error":"layer not found"}')
            return
        outp = src.with_name(src.stem + "_edited.png")
        exit_code, _ = _run_cli(["edit", str(src), "--prompt", prompt, "--out", str(outp)])
        url = (f"/file?p={run_id}/out/layers/{outp.name}" if exit_code == 0 else None)
        self._send(200, json.dumps({"exit": exit_code, "url": url}).encode())


def _mime(suffix: str) -> str:
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".json": "application/json", ".psd": "application/octet-stream"}.get(suffix, "application/octet-stream")


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    _Handler.base_out = Path(tempfile.gettempdir()) / f"layerize-serve-{os.getpid()}"
    _Handler.base_out.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((host, port), _Handler)
    print(f"layerize 画布: http://{host}:{port}  (Ctrl-C 停止)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


if __name__ == "__main__":
    serve()