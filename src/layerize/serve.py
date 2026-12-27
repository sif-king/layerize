"""本地网页画布(layerize serve):给任意 agent / 浏览器一个可视化入口。

CLI 是编程/编排接口;本模块补「支持而非唯一」的可视化操作面——一个浏览器可打开的
本地页面,不依赖某个 agent 的私有画布渲染器(Codex/Hermes/人 都能打开)。

流程:选图 → 分层 → 看图层/合成/报告 → 点某层「编辑」→ 看结果。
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
<title>layerize 画布</title>
<style>
:root{color-scheme:light dark}
body{font-family:system-ui,-apple-system,"PingFang SC",sans-serif;margin:0;background:#14161c;color:#e6e8ee}
header{padding:14px 20px;border-bottom:1px solid #2a2e3a;display:flex;gap:12px;align-items:center}
h1{font-size:16px;margin:0}
main{padding:20px;max-width:1100px;margin:0 auto}
.card{background:#1c202a;border:1px solid #2a2e3a;border-radius:10px;padding:16px;margin-bottom:16px}
button{background:#3b82f6;color:#fff;border:0;border-radius:8px;padding:8px 14px;cursor:pointer;font-size:14px}
button:disabled{opacity:.5;cursor:default}
input[type=file]{color:#e6e8ee}
select,input[type=number]{background:#14161c;color:#e6e8ee;border:1px solid #2a2e3a;border-radius:6px;padding:6px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}
.tile{background:#14161c;border:1px solid #2a2e3a;border-radius:8px;padding:8px;text-align:center}
.tile img{max-width:100%;border-radius:6px;background:
  repeating-conic-gradient(#2a2e3a 0% 25%,#1c202a 0% 50%) 50%/16px 16px}
.tile .name{font-size:12px;color:#9aa2b1;margin:6px 0}
.tile button{font-size:12px;padding:4px 10px}
pre{background:#14161c;border:1px solid #2a2e3a;border-radius:8px;padding:10px;overflow:auto;font-size:12px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.badge{font-size:12px;padding:2px 8px;border-radius:999px}
.ok{background:#14532d;color:#86efac}.warn{background:#713f12;color:#fde047}.err{background:#7f1d1d;color:#fecaca}
.muted{color:#9aa2b1;font-size:13px}
</style></head><body>
<header><h1>layerize 画布</h1><span class="muted">选图 → 分层 → 看图层 → 点层编辑</span></header>
<main>
<div class="card">
  <div class="row">
    <input type="file" id="file" accept="image/*">
    <label>fill <select id="fill"><option>auto</option><option>lama</option><option>local</option><option>none</option></select></label>
    <label>elements <select id="elements"><option>single</option><option>auto</option></select></label>
    <button id="run">拆分图层</button>
    <span id="status" class="muted"></span>
  </div>
</div>
<div class="card" id="reportCard" hidden><h3>验收报告</h3><pre id="report"></pre></div>
<div class="card" id="layersCard" hidden><h3>图层（点「编辑」改这一层）</h3><div class="grid" id="layers"></div></div>
</main>
<script>
const $=id=>document.getElementById(id);
let lastRun=null;
$("run").onclick=async()=>{
  const f=$("file").files[0]; if(!f){alert("先选一张图");return;}
  const b64=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(f);});
  $("run").disabled=true;$("status").textContent="跑分层中(抠图~15s,云补全更久)…";
  try{
    const res=await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({image_b64:b64,fill:$("fill").value,elements:$("elements").value})});
    const j=await res.json(); lastRun=j; render(j);
  }catch(e){$("status").textContent="失败:"+e;}
  finally{$("run").disabled=false;}
};
function badge(exit){const c=exit===0?"ok":(exit===1?"warn":"err");const t=exit===0?"全绿":(exit===1?"降级":"硬失败");return `<span class="badge ${c}">exit ${exit} ${t}</span>`;}
function render(j){
  $("status").innerHTML=badge(j.exit);
  $("reportCard").hidden=false;$("report").textContent=JSON.stringify(j.report,null,2);
  $("layersCard").hidden=false;const g=$("layers");g.innerHTML="";
  (j.layers||[]).forEach(L=>{
    const d=document.createElement("div");d.className="tile";
    d.innerHTML=`<img src="${L.url}"><div class="name">${L.name}</div><button>编辑</button>`;
    d.querySelector("button").onclick=async()=>{
      const p=prompt("对这一层的编辑指令(如:把木牌文字改成 HELLO)","");if(!p)return;
      d.querySelector("button").disabled=true;
      const r=await fetch("/edit",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({run_id:j.run_id,layer:L.path,prompt:p})});
      const e=await r.json();
      if(e.url){d.querySelector("img").src=e.url;d.querySelector(".name").textContent=L.name+" (已编辑)";}
      d.querySelector("button").disabled=false;
    };
    g.appendChild(d);
  });
  if(j.composite){const d=document.createElement("div");d.className="tile";
    d.innerHTML=`<img src="${j.composite}"><div class="name">合成预览</div>`;g.prepend(d);}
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
            for f in sorted(ldir.glob("*.png")):
                layers.append({"name": f.name, "path": f"{run_id}/out/layers/{f.name}",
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
        src = (self.base_out / run_id / layer).resolve()
        if not str(src).startswith(str(self.base_out.resolve())) or not src.is_file():
            self._send(404, b'{"error":"layer not found"}')
            return
        outp = src.with_name(src.stem + "_edited.png")
        exit_code, _ = _run_cli(["edit", str(src), "--prompt", prompt, "--out", str(outp)])
        url = f"/file?p={run_id}/{layer.parent.name}/{outp.name}" if exit_code == 0 else None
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