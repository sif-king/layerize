"""本地网页画布(layerize serve):给任意 agent / 浏览器一个可视化入口。

CLI 是编程/编排接口;本模块补「支持而非唯一」的可视化操作面——一个浏览器可打开的
本地页面,不依赖某个 agent 的私有画布渲染器(Codex/Hermes/人 都能打开)。

流程:选图 → 分层 → 看图层/合成/验收 → 点某层「编辑」→ 看结果。
实现:stdlib http.server + 内嵌 HTML;后端 subprocess 调同一套 CLI(真实路径,不绕逻辑)。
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
:root{
  --bg:#f5f6f8; --card:#ffffff; --line:#e6e8ec; --text:#1f2329; --muted:#8a919c;
  --blue:#2563eb; --blue-soft:#eff4ff; --radius:14px;
  --shadow:0 1px 2px rgba(16,24,40,.05),0 4px 16px rgba(16,24,40,.06);
}
@media (prefers-color-scheme:dark){
  :root{--bg:#101216; --card:#181b21; --line:#262a32; --text:#e7e9ee; --muted:#8b93a1;
        --blue:#3b82f6; --blue-soft:#1b2537; --shadow:0 1px 2px rgba(0,0,0,.4);}
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
  font:14px/1.6 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 60px;}
header{display:flex;align-items:baseline;gap:10px;margin-bottom:22px;}
header h1{font-size:20px;font-weight:700;margin:0;letter-spacing:.2px;}
header .sub{color:var(--muted);font-size:13px;}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:20px;margin-bottom:18px;}
.drop{border:1.5px dashed var(--line);border-radius:12px;padding:34px 20px;text-align:center;
  cursor:pointer;transition:.15s;}
.drop:hover,.drop.over{border-color:var(--blue);background:var(--blue-soft);}
.drop .ico{font-size:30px;}
.drop b{display:block;margin-top:8px;font-size:15px;}
.drop span{color:var(--muted);font-size:13px;}
.opts{display:flex;gap:14px;margin:16px 0;flex-wrap:wrap;}
.opt{flex:1;min-width:240px;display:flex;gap:10px;align-items:flex-start;border:1px solid var(--line);
  border-radius:10px;padding:12px;cursor:pointer;}
.opt input{margin-top:3px;width:16px;height:16px;accent-color:var(--blue);}
.opt b{font-size:14px;}
.opt i{display:block;color:var(--muted);font-size:12.5px;font-style:normal;margin-top:2px;}
.go{width:100%;background:var(--blue);color:#fff;border:0;border-radius:10px;
  padding:12px;font-size:15px;font-weight:600;cursor:pointer;}
.go:disabled{opacity:.55;cursor:default;}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px;}
.chip{font-size:12.5px;padding:4px 10px;border-radius:999px;border:1px solid var(--line);}
.chip.ok{background:#e8f7ee;color:#1a7f4b;border-color:#bfe6cf;}
.chip.bad{background:#fdecec;color:#b42318;border-color:#f3c1bd;}
@media (prefers-color-scheme:dark){.chip.ok{background:#122b1d;color:#7ce0a8;border-color:#1d4a31;}
  .chip.bad{background:#33191a;color:#fda29b;border-color:#5c2626;}}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:14px;}
.tile{border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card);}
.tile .img{aspect-ratio:1;display:flex;align-items:center;justify-content:center;
  background:repeating-conic-gradient(#d8dbe1 0% 25%,#fff 0% 50%) 50%/18px 18px;}
@media (prefers-color-scheme:dark){.tile .img{background:repeating-conic-gradient(#2a2e36 0% 25%,#181b21 0% 50%) 50%/18px 18px;}}
.tile .img img{max-width:100%;max-height:100%;}
.tile .bar{display:flex;align-items:center;justify-content:space-between;padding:9px 12px;gap:8px;}
.tile .name{font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.tile .edit{background:var(--blue-soft);color:var(--blue);border:0;border-radius:8px;
  padding:5px 10px;font-size:12.5px;cursor:pointer;white-space:nowrap;}
.tile .edit:disabled{opacity:.5;}
.editbox{padding:0 12px 12px;display:none;}
.editbox.open{display:block;}
.editbox input{width:100%;border:1px solid var(--line);border-radius:8px;padding:8px;
  background:var(--bg);color:var(--text);font-size:13px;}
.editbox button{margin-top:8px;background:var(--blue);color:#fff;border:0;border-radius:8px;
  padding:6px 12px;font-size:13px;cursor:pointer;}
h2{font-size:15px;margin:0 0 12px;}
.muted{color:var(--muted);font-size:13px;}
</style></head><body><div class="wrap">
<header><h1>layerize 图层画布</h1><span class="sub">把一张扁平图拆成可编辑的图层</span></header>

<div class="card">
  <div class="drop" id="drop"><div class="ico">🖼️</div><b>点击或拖拽上传图片</b>
    <span>支持 png / jpg，生图模型的产出也可以</span></div>
  <input type="file" id="file" accept="image/*" hidden>
  <div class="opts">
    <label class="opt"><input type="checkbox" id="fillOn" checked>
      <span><b>补全背景</b><i>主体挡住的地方，自动补成连贯背景</i></span></label>
    <label class="opt"><input type="checkbox" id="elemAuto">
      <span><b>拆成多个元件</b><i>把前景拆成独立小层，方便单独移动</i></span></label>
  </div>
  <button class="go" id="run">开始分层</button>
  <p class="muted" id="status" style="margin:10px 0 0"></p>
</div>

<div class="card" id="result" hidden>
  <h2>验收</h2>
  <div class="chips" id="chips"></div>
  <h2>图层（点「编辑」只改这一层）</h2>
  <div class="grid" id="layers"></div>
</div>
</div>
<script>
const $=id=>document.getElementById(id);
let imgData=null;
$("drop").onclick=()=>$("file").click();
$("drop").ondragover=e=>{e.preventDefault();$("drop").classList.add("over");};
$("drop").ondragleave=()=>$("drop").classList.remove("over");
$("drop").ondrop=e=>{e.preventDefault();$("drop").classList.remove("over");
  if(e.dataTransfer.files[0])load(e.dataTransfer.files[0]);};
$("file").onchange=e=>{if(e.target.files[0])load(e.target.files[0]);};
function load(f){imgData=f;$("drop").querySelector("b").textContent="已选："+f.name;
  $("status").textContent="";$("result").hidden=true;}
$("run").onclick=async()=>{
  if(!imgData){$("status").textContent="先选一张图";return;}
  const b64=await new Promise(r=>{const fr=new FileReader();
    fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(imgData);});
  $("run").disabled=true;$("status").textContent="分层中…（抠图约 15 秒，补全背景更久）";
  try{
    const res=await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({image_b64:b64,
        fill:$("fillOn").checked?"auto":"none",
        elements:$("elemAuto").checked?"auto":"single"})});
    render(await res.json());
  }catch(e){$("status").textContent="失败："+e;}
  finally{$("run").disabled=false;}
};
function chip(ok,label){return `<span class="chip ${ok?"ok":"bad"}">${ok?"✓":"✕"} ${label}</span>`;}
function render(j){
  const r=j.report||{};
  const unedited=r.composite_psnr_unedited_db;
  $("status").textContent=j.exit===0?"完成，四判据全绿":(j.exit===1?"完成（有降级，见下方标记）":"失败");
  $("chips").innerHTML=
    chip(unedited>=45,"背景没被改坏")+chip(!!r.isolation_ok,"层与层不串")+
    chip((r.bg_hole_ratio||0)===0,"背景无空洞")+chip(!!r.psd_roundtrip_ok,"PSD 可回读");
  $("result").hidden=false;
  const g=$("layers");g.innerHTML="";
  const add=(url,name,editable,orig)=>{
    const d=document.createElement("div");d.className="tile";
    d.innerHTML=`<div class="img"><img src="${url}"></div>
      <div class="bar"><span class="name">${name}</span>
      ${editable?'<button class="edit">编辑</button>':""}</div>
      <div class="editbox"><input placeholder="例：把木牌文字改成 HELLO">
      <button>应用</button></div>`;
    if(editable){
      const box=d.querySelector(".editbox");
      d.querySelector(".edit").onclick=()=>box.classList.toggle("open");
      box.querySelector("button").onclick=async()=>{
        const p=box.querySelector("input").value.trim();if(!p)return;
        const btn=box.querySelector("button");btn.disabled=true;
        const r2=await fetch("/edit",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({run_id:j.run_id,layer:(orig||name),prompt:p})});
        const e=await r2.json();
        if(e.url){d.querySelector(".img img").src=e.url;d.querySelector(".name").textContent=name+" · 已编辑";}
        else{$("status").textContent="编辑未通过校验，未应用";}
        btn.disabled=false;
      };
    }
    g.appendChild(d);
  };
  if(j.composite)add(j.composite,"合成预览",false);
  (j.layers||[]).forEach(L=>add(L.url,L.name.replace(/^layer_\\d_/,""),true,L.name));
}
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