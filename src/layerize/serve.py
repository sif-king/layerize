"""本地网页画布(layerize serve):仿 miora/Ardot 设计画布范式。

左侧图层列表 + 中间画布(棋盘格+缩放) + 顶部工具栏 + 右侧属性/编辑面板,深色工具风。
后端 subprocess 调同一套 CLI(真实路径,不绕逻辑)。CLI 仍是 agent 编排接口;本页面是可视化面。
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
:root{--bg:#1e1e1e;--panel:#252526;--panel2:#2d2d30;--line:#3c3c3c;--text:#d4d4d4;
  --muted:#9d9d9d;--blue:#0e639c;--blue-h:#1177bb;--accent:#4080ff;}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--text);
  font:13px/1.5 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
  display:flex;flex-direction:column;}
/* 顶部工具栏 */
.tb{display:flex;align-items:center;gap:8px;padding:8px 12px;background:var(--panel);
  border-bottom:1px solid var(--line);flex-wrap:wrap;}
.tb .logo{font-weight:700;font-size:13px;color:#fff;margin-right:4px;}
.tb .sub{color:var(--muted);font-size:12px;margin-right:auto;}
.btn{background:var(--panel2);color:var(--text);border:1px solid var(--line);
  border-radius:6px;padding:5px 12px;font-size:12.5px;cursor:pointer;}
.btn:hover{background:#37373b;}
.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff;}
.btn.primary:hover{background:var(--blue-h);}
.tgl{display:flex;align-items:center;gap:5px;color:var(--muted);font-size:12.5px;cursor:pointer;}
.tgl input{accent-color:var(--accent);}
.zoom{display:flex;align-items:center;gap:2px;border:1px solid var(--line);border-radius:6px;overflow:hidden;}
.zoom button{background:var(--panel2);border:0;color:var(--text);width:26px;height:26px;cursor:pointer;}
.zoom span{min-width:44px;text-align:center;font-size:12px;color:var(--muted);}
/* 三栏 */
.app{flex:1;display:flex;min-height:0;}
.layers{width:220px;background:var(--panel);border-right:1px solid var(--line);
  display:flex;flex-direction:column;}
.layers .hd{padding:8px 12px;font-size:12px;color:var(--muted);border-bottom:1px solid var(--line);
  display:flex;justify-content:space-between;}
#llist{flex:1;overflow:auto;padding:6px;}
.li{display:flex;gap:8px;align-items:center;padding:6px;border-radius:6px;cursor:pointer;margin-bottom:2px;}
.li:hover{background:var(--panel2);}
.li.sel{background:#37373d;outline:1px solid var(--accent);}
.li .th{width:34px;height:34px;border-radius:4px;background:
  repeating-conic-gradient(#3a3a3a 0% 25%,#2a2a2a 0% 50%) 50%/10px 10px;flex:none;
  display:flex;align-items:center;justify-content:center;overflow:hidden;}
.li .th img{max-width:100%;max-height:100%;}
.li .nm{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
/* 画布 */
.canvas{flex:1;position:relative;display:flex;align-items:center;justify-content:center;
  overflow:auto;background:
  repeating-conic-gradient(#262626 0% 25%,#1e1e1e 0% 50%) 50%/24px 24px;}
.canvas img{max-width:92%;max-height:92%;box-shadow:0 4px 24px rgba(0,0,0,.5);}
.hint{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  color:var(--muted);font-size:13px;pointer-events:none;}
.capnote{background:#3a2d1f;border-bottom:1px solid #6b4a2b;color:#e8c39e;
  font-size:12.5px;padding:8px 14px;}
/* 右侧编辑面板 */
.props{width:250px;background:var(--panel);border-left:1px solid var(--line);
  padding:12px;display:flex;flex-direction:column;gap:10px;}
.props[hidden]{display:none;}
.props h3{margin:0;font-size:12px;color:var(--muted);font-weight:600;}
.props textarea{width:100%;min-height:70px;background:var(--panel2);border:1px solid var(--line);
  border-radius:6px;color:var(--text);padding:8px;font-size:12.5px;resize:vertical;}
.props .row{display:flex;gap:8px;}
.props .meta{color:var(--muted);font-size:12px;}
/* loading */
.loading{position:fixed;inset:0;z-index:50;background:rgba(0,0,0,.55);
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;}
.loading[hidden]{display:none;}
.spin{width:38px;height:38px;border:4px solid rgba(255,255,255,.2);border-top-color:var(--accent);
  border-radius:50%;animation:sp .9s linear infinite;}
@keyframes sp{to{transform:rotate(360deg)}}
.loading .txt{color:#fff;font-size:14px;}
.loading .time{color:var(--muted);font-size:12px;}
input[type=file]{display:none;}
</style></head><body>
<div class="tb">
  <span class="logo">layerize</span><span class="sub">图层画布</span>
  <button class="btn" id="pick">上传图片</button>
  <button class="btn primary" id="run">拆分图层</button>
  <label class="tgl"><input type="checkbox" id="fillOn" checked>补全背景</label>
  <label class="tgl"><input type="checkbox" id="elemAuto">拆成多个元件</label>
  <div class="zoom"><button id="zout">−</button><span id="zpct">100%</span><button id="zin">+</button></div>
</div>
<div class="capnote" id="capnote" hidden></div>
<div class="app">
  <aside class="layers"><div class="hd"><span>图层</span><span id="lcount"></span></div>
    <div id="llist"></div></aside>
  <main class="canvas" id="canvas">
    <div class="hint" id="hint">上传图片后点「拆分图层」</div>
  </main>
  <aside class="props" id="props" hidden>
    <h3>编辑当前层</h3>
    <div class="meta" id="pname"></div>
    <textarea id="prompt" placeholder="例：把木牌文字改成 HELLO，其余保持不变"></textarea>
    <div class="row"><button class="btn primary" id="apply">应用编辑</button>
      <button class="btn" id="dl">下载</button></div>
  </aside>
</div>
<input type="file" id="file" accept="image/*">
<div class="loading" id="loading" hidden><div class="spin"></div>
  <div class="txt" id="ltxt">处理中…</div><div class="time" id="ltime">0s</div></div>
<script>
const $=id=>document.getElementById(id);
let layers=[],sel=-1,zoom=1,lastRun=null,timer=null,imgData=null;
function showLoad(t){$("loading").hidden=false;$("ltxt").textContent=t;let s=0;
  $("ltime").textContent="0s";clearInterval(timer);
  timer=setInterval(()=>{$("ltime").textContent=(++s)+"s";},1000);}
function hideLoad(){$("loading").hidden=true;clearInterval(timer);}
$("pick").onclick=()=>$("file").click();
$("file").onchange=e=>{if(e.target.files[0]){imgData=e.target.files[0];
  $("hint").textContent="已选："+imgData.name;}};
$("zin").onclick=()=>{zoom=Math.min(4,zoom*1.25);applyZoom();};
$("zout").onclick=()=>{zoom=Math.max(.2,zoom/1.25);applyZoom();};
function applyZoom(){const im=$("canvas").querySelector("img");if(!im)return;
  im.style.maxWidth="none";im.style.width=(zoom*100)+"%";$("zpct").textContent=Math.round(zoom*100)+"%";}
$("run").onclick=async()=>{
  if(!imgData){$("hint").textContent="先点「上传图片」选一张图";return;}
  const b64=await new Promise(r=>{const fr=new FileReader();
    fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(imgData);});
  showLoad("拆分图层中…抠图约 15 秒，补全更久");
  try{
    const res=await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({image_b64:b64,fill:$("fillOn").checked?"auto":"none",
        elements:$("elemAuto").checked?"auto":"single"})});
    lastRun=await res.json();
    layers=[{name:"合成预览",url:lastRun.composite,edit:false}];
    (lastRun.layers||[]).forEach(L=>layers.push(
      {name:L.name.replace(/^layer_\\d_/,""),url:L.url,file:L.name,edit:true}));
    sel=0;renderList();showSel();
  }catch(e){$("hint").textContent="失败："+e+(location.port?"。若用内置预览请用浏览器打开":"");}
  finally{hideLoad();}
};
function renderList(){
  const g=$("llist");g.innerHTML="";
  layers.forEach((L,i)=>{
    const d=document.createElement("div");d.className="li"+(i===sel?" sel":"");
    d.innerHTML=`<div class="th"><img src="${L.url}"></div><span class="nm">${L.name}</span>`;
    d.onclick=()=>{sel=i;renderList();showSel();};
    g.appendChild(d);
  });
  $("lcount").textContent=layers.length+" 层";
}
function showSel(){
  const L=layers[sel];if(!L)return;
  $("hint").style.display="none";
  const c=$("canvas");const old=c.querySelector("img");if(old)old.remove();
  const im=document.createElement("img");im.src=L.url;c.appendChild(im);zoom=1;
  im.style.maxWidth="92%";$("zpct").textContent="100%";
  const p=$("props");
  if(L.edit){p.hidden=false;$("pname").textContent=L.name;
    $("dl").onclick=()=>{const a=document.createElement("a");a.href=L.url;
      a.download=L.file||L.name;a.click();};}
  else{p.hidden=true;}
}
$("apply").onclick=async()=>{
  const L=layers[sel];if(!L||!L.edit)return;
  const p=$("prompt").value.trim();if(!p){$("pname").textContent="先输入编辑指令";return;}
  showLoad("编辑该层中…");
  try{
    const r=await fetch("/edit",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({run_id:lastRun.run_id,layer:L.file,prompt:p})});
    const e=await r.json();
    if(e.url){L.url=e.url;L.name=L.name.replace(/ · 已编辑$/,"")+" · 已编辑";
      renderList();showSel();}
    else{$("pname").textContent="编辑未通过校验，未应用";}
  }finally{hideLoad();}
};
fetch("/caps").then(r=>r.json()).then(c=>{
  const miss=Object.entries(c).filter(([k,v])=>!v.available&&v.deps!=="none"&&v.guide);
  if(miss.length){const n=$("capnote");n.hidden=false;
    n.textContent="部分功能需接入模型："+miss.map(([k,v])=>v.label+"→"+v.guide).join("；");}
  if(c.edit&&!c.edit.available){const b=$("apply");if(b){b.disabled=true;b.title=c.edit.guide;}}
}).catch(()=>{});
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
        elif u.path == "/caps":
            from .capabilities import check_capabilities

            self._send(200, json.dumps(check_capabilities()).encode())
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