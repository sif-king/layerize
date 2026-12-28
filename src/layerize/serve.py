"""本地网页画布(layerize serve):miora/Ardot 式画板交互,自包含无外部库。

画板(artboard)横向排布 + 选中/悬浮高亮 + 每画板操作栏 + 滚轮缩放 + 图层面板 + 撤销/重做。
能力门控:缺模型时云功能禁用+引导(/caps)。后端 subprocess/引擎调同一套逻辑。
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
:root{--bg:#1b1b1e;--panel:#232326;--panel2:#2c2c30;--line:#3a3a3f;--text:#e4e4e7;
--muted:#9b9ba3;--blue:#3b82f6;--green:#22c55e;}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--text);display:flex;flex-direction:column;
font:13px/1.5 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}
.tb{display:flex;align-items:center;gap:8px;padding:8px 12px;background:var(--panel);
border-bottom:1px solid var(--line);flex-wrap:wrap;}
.logo{font-weight:700;color:#fff}.sub{color:var(--muted);font-size:12px;margin-right:auto}
.btn{background:var(--panel2);border:1px solid var(--line);color:var(--text);
border-radius:7px;padding:5px 11px;font-size:12.5px;cursor:pointer}
.btn:hover{background:#37373c}.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff}
.btn:disabled{opacity:.45;cursor:default}
.tgl{display:flex;gap:5px;align-items:center;color:var(--muted);font-size:12.5px;cursor:pointer}
.tgl input{accent-color:var(--blue)}
.zoom{display:flex;border:1px solid var(--line);border-radius:7px;overflow:hidden}
.zoom button{background:var(--panel2);border:0;color:var(--text);width:26px;cursor:pointer}
.zoom span{min-width:46px;text-align:center;font-size:12px;color:var(--muted)}
.capnote{background:#3a2d1f;border-bottom:1px solid #6b4a2b;color:#e8c39e;font-size:12.5px;padding:7px 14px}
/* 画布舞台 */
.stage{flex:1;overflow:auto;position:relative;
background:repeating-conic-gradient(#232326 0% 25%,#1b1b1e 0% 50%) 50%/26px 26px;}
.boards{display:flex;gap:26px;padding:26px;transform-origin:0 0;width:max-content;}
.hint{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--muted)}
/* 画板 */
.ab{position:relative;background:var(--panel);border:1px solid var(--line);border-radius:10px;
overflow:visible;flex:none;}
.ab .head{display:flex;align-items:center;gap:6px;padding:6px 10px;font-size:12px;color:var(--muted);
border-bottom:1px solid var(--line);border-radius:10px 10px 0 0;}
.ab .nm{color:var(--text);max-width:180px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ab .sz{margin-left:auto}
.ab .img{padding:10px;display:flex;justify-content:center;background:
repeating-conic-gradient(#2a2a2e 0% 25%,#232326 0% 50%) 50%/14px 14px;}
.ab .img img{max-width:340px;max-height:340px;display:block}
.ab:hover{border-color:#5a5a62}
.ab.sel{outline:2px solid var(--green);border-color:transparent}
/* 操作栏 */
.opbar{position:absolute;left:50%;transform:translateX(-50%);bottom:-40px;display:none;gap:2px;
background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:4px;z-index:5;white-space:nowrap}
.ab.sel .opbar{display:flex}
.opbar button{background:transparent;border:0;color:var(--text);font-size:12px;padding:5px 8px;
border-radius:6px;cursor:pointer;display:flex;gap:4px;align-items:center}
.opbar button:hover{background:#3a3a40}.opbar button:disabled{opacity:.4}
/* 右下浮动控制 */
.fab{position:fixed;right:16px;bottom:16px;display:flex;gap:6px;align-items:center;
background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:6px;z-index:8}
.fab button{background:transparent;border:0;color:var(--text);width:30px;height:30px;border-radius:7px;cursor:pointer}
.fab button:hover{background:#3a3a40}.fab button.on{background:var(--blue);color:#fff}
.fab .pct{color:var(--muted);font-size:12px;min-width:44px;text-align:center}
/* 图层面板 */
.lp{position:fixed;right:16px;bottom:64px;width:280px;max-height:60vh;overflow:auto;background:var(--panel);
border:1px solid var(--line);border-radius:12px;padding:8px;z-index:9;display:none}
.lp.open{display:block}
.lp .li{display:flex;gap:8px;align-items:center;padding:6px;border-radius:7px;cursor:pointer}
.lp .li:hover{background:var(--panel2)}.lp .li.sel{background:#31313a}
.lp .th{width:30px;height:30px;border-radius:5px;overflow:hidden;flex:none;background:#2a2a2e}
.lp .th img{max-width:100%;max-height:100%}
.lp .nm{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.loading{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:50;display:flex;
flex-direction:column;align-items:center;justify-content:center;gap:12px}
.loading[hidden]{display:none}
.spin{width:36px;height:36px;border:4px solid rgba(255,255,255,.2);border-top-color:var(--blue);
border-radius:50%;animation:sp .9s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
input[type=file]{display:none}
</style></head><body>
<div class="tb">
 <span class="logo">layerize</span><span class="sub">图层画布</span>
 <button class="btn" id="pick">上传图片</button>
 <button class="btn primary" id="run">拆分图层</button>
 <label class="tgl"><input type="checkbox" id="fillOn" checked>补全背景</label>
 <label class="tgl"><input type="checkbox" id="elemAuto">拆成多个元件</label>
 <button class="btn" id="undo">撤销</button><button class="btn" id="redo">重做</button>
 <div class="zoom"><button id="zout">−</button><span id="zpct">100%</span><button id="zin">+</button></div>
</div>
<div class="capnote" id="capnote" hidden></div>
<div class="stage" id="stage"><div class="boards" id="boards"></div>
 <div class="hint" id="hint">上传图片后点「拆分图层」</div></div>
<div class="fab"><button id="btLayers" title="图层">▤</button>
 <span class="pct" id="fpct">100%</span></div>
<div class="lp" id="lp"></div>
<input type="file" id="file" accept="image/*">
<div class="loading" id="loading" hidden><div class="spin"></div>
 <div id="ltxt">处理中…</div><div id="ltime" style="color:var(--muted);font-size:12px">0s</div></div>
<script>
const $=id=>document.getElementById(id);
let boards=[],sel=-1,zoom=1,undoS=[],redoS=[],imgData=null,lastRun=null,timer=null,caps={};
function showLoad(t){$("loading").hidden=false;$("ltxt").textContent=t;let s=0;
 $("ltime").textContent="0s";clearInterval(timer);
 timer=setInterval(()=>{$("ltime").textContent=(++s)+"s"},1000);}
function hideLoad(){$("loading").hidden=true;clearInterval(timer);}
function hist(){undoS.push(JSON.stringify(boards));redoS=[];}
function undo(){if(!undoS.length)return;redoS.push(JSON.stringify(boards));boards=JSON.parse(undoS.pop());render();}
function redo(){if(!redoS.length)return;undoS.push(JSON.stringify(boards));boards=JSON.parse(redoS.pop());render();}
$("undo").onclick=undo;$("redo").onclick=redo;
function setZoom(z){zoom=Math.min(4,Math.max(.1,z));$("boards").style.transform=`scale(${zoom})`;
 $("zpct").textContent=$("fpct").textContent=Math.round(zoom*100)+"%";}
$("zin").onclick=()=>setZoom(zoom*1.25);$("zout").onclick=()=>setZoom(zoom/1.25);
$("stage").addEventListener("wheel",e=>{if(e.ctrlKey||e.metaKey){e.preventDefault();setZoom(zoom*(e.deltaY<0?1.1:0.9));}},{passive:false});
$("pick").onclick=()=>$("file").click();
$("file").onchange=async e=>{
 const f=e.target.files[0];if(!f)return;imgData=f;
 const b64=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(f);});
 const r=await(await fetch("/upload",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({image_b64:b64})})).json();
 if(r.ok){hist();boards.push({name:f.name,url:r.url,path:r.path,w:r.w,h:r.h});sel=boards.length-1;render();}
 else $("hint").textContent="上传失败";
};
$("run").onclick=async()=>{
 if(!imgData){$("hint").textContent="先点「上传图片」";return;}
 const b64=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(imgData);});
 showLoad("拆分图层中…");
 try{const res=await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({image_b64:b64,fill:$("fillOn").checked?"auto":"none",
     elements:$("elemAuto").checked?"auto":"single"})});
  const j=await res.json();lastRun=j;hist();boards=[];
  if(j.composite)boards.push({name:"合成预览",url:j.composite,path:null});
  (j.layers||[]).forEach(L=>boards.push({name:L.name.replace(/^layer_\\d_/,""),url:L.url,path:L.url.split("p=")[1]}));
  sel=0;render();
 }catch(e){$("hint").textContent="失败 "+e;}finally{hideLoad();}
};
const OPS=[["背景移除","mat"],["文字替换","edit"],["拆分图层","split"],["裁剪","crop"],["导出","export"],["删除","delete"]];
function render(){
 $("hint").style.display=boards.length?"none":"flex";
 const b=$("boards");b.innerHTML="";
 boards.forEach((bd,i)=>{
  const d=document.createElement("div");d.className="ab"+(i===sel?" sel":"");
  const ob=document.createElement("div");ob.className="opbar";
  OPS.forEach(([lab,op])=>{
   const btn=document.createElement("button");btn.textContent=lab;
   if(op==="export"){btn.onclick=()=>dl(bd);return;}
   if(op==="delete"){btn.onclick=()=>{hist();boards.splice(i,1);
     sel=Math.max(0,Math.min(sel,boards.length-1));render();};return;}
   if(!bd.path){btn.disabled=true;return;}
   if((op==="edit")&&caps.edit&&!caps.edit.available){btn.disabled=true;btn.title=caps.edit.guide;return;}
   btn.onclick=()=>doOp(bd,op,btn);ob.appendChild(btn);
  });
  d.innerHTML=`<div class="head"><span>▣</span><span class="nm">${bd.name}</span><span class="sz">${bd.w?bd.w+"x"+bd.h:"…"}</span></div>
   <div class="img"><img src="${bd.url}"></div>`;
  const im=d.querySelector(".img img");
  im.onload=()=>{if(!bd.w){bd.w=im.naturalWidth;bd.h=im.naturalHeight;
    d.querySelector(".sz").textContent=bd.w+"x"+bd.h;}};
  d.appendChild(ob);
  d.onclick=e=>{if(!e.target.closest(".opbar")){sel=i;render();}};
  b.appendChild(d);
 });
 renderLayers();
 $("undo").disabled=!undoS.length;$("redo").disabled=!redoS.length;
}
function dl(bd){if(!bd.url)return;const a=document.createElement("a");a.href=bd.url;
 a.download=bd.name+".png";a.click();}
async function doOp(bd,op,btn){
 if(op==="edit"){const p=prompt("文字替换指令(新文字,风格保持)","");if(!p)return;
   showLoad("文字替换中…");
   try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
     body:JSON.stringify({path:bd.path,op:"edit",prompt:p})})).json();
     if(r.ok){hist();r.urls.forEach(u=>boards.push({name:bd.name+"·改",url:u,path:u.split("p=")[1]}));sel=boards.length-1;render();}
     else alert(r.guide||"编辑未通过");}finally{hideLoad();}
   return;}
 if(op==="crop"){const box=prompt("裁剪 x,y,w,h","0,0,512,512");if(!box)return;
   const parts=box.split(",").map(v=>parseInt(v));if(parts.length!==4||parts.some(isNaN)){alert("格式 x,y,w,h");return;}
   showLoad("裁剪中…");
   try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
     body:JSON.stringify({path:bd.path,op:"crop",box:parts})})).json();
     if(r.ok){hist();boards.push({name:bd.name+"·裁",url:r.urls[0],path:r.urls[0].split("p=")[1]});sel=boards.length-1;render();}
     else alert(r.guide||"裁剪失败");}finally{hideLoad();}
   return;}
 showLoad(op==="mat"?"背景移除中…":"拆分图层中…");
 try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({path:bd.path,op})})).json();
   if(r.ok){hist();r.urls.forEach((u,k)=>boards.push({name:(op==="mat"?bd.name+"·抠":bd.name+"·件"+(k+1)),url:u,path:u.split("p=")[1]}));sel=boards.length-1;render();}
   else alert(r.guide||"操作失败");}finally{hideLoad();}
}
function renderLayers(){
 const lp=$("lp");lp.innerHTML="";
 boards.forEach((bd,i)=>{const d=document.createElement("div");d.className="li"+(i===sel?" sel":"");
  d.innerHTML=`<div class="th"><img src="${bd.url}"></div><span class="nm">${bd.name}</span>`;
  d.onclick=()=>{sel=i;render();};lp.appendChild(d);});
}
$("btLayers").onclick=()=>{$("lp").classList.toggle("open");$("btLayers").classList.toggle("on");};
fetch("/caps").then(r=>r.json()).then(c=>{caps=c;
 const miss=Object.entries(c).filter(([k,v])=>!v.available&&v.deps!=="none"&&v.guide);
 if(miss.length){$("capnote").hidden=false;
  $("capnote").textContent="部分功能需接入模型："+miss.map(([k,v])=>v.label+"→"+v.guide).join("；");}
 render();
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

    def log_message(self, *a):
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
        elif u.path == "/op":
            self._handle_op(data)
        elif u.path == "/upload":
            self._handle_upload(data)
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
            "layers": layers}).encode())

    def _handle_edit(self, data):
        run_id = data.get("run_id", "")
        layer = data.get("layer", "")
        src = (self.base_out / run_id / "out" / "layers" / layer).resolve()
        if not str(src).startswith(str(self.base_out.resolve())) or not src.is_file():
            self._send(404, b'{"error":"layer not found"}')
            return
        outp = src.with_name(src.stem + "_edited.png")
        code, _ = _run_cli(["edit", str(src), "--prompt", data.get("prompt", ""), "--out", str(outp)])
        self._send(200, json.dumps({"exit": code,
            "url": f"/file?p={run_id}/out/layers/{outp.name}" if code == 0 else None}).encode())

    def _handle_op(self, data):
        rel = data.get("path", "")
        op = data.get("op", "")
        src = (self.base_out / rel).resolve()
        if not str(src).startswith(str(self.base_out.resolve())) or not src.is_file():
            self._send(404, b'{"error":"source not found"}')
            return
        from PIL import Image
        stem = src.stem
        outdir = src.parent / f"{stem}_{op}"
        outdir.mkdir(parents=True, exist_ok=True)

        def url(p):
            return f"/file?p={Path(p).relative_to(self.base_out)}"

        if op == "mat":
            from layerize.matting import _resolve_model_dir, matte
            md = _resolve_model_dir(None)
            if not (md / "model.safetensors").exists():
                self._send(200, json.dumps({"ok": False,
                    "guide": "BiRefNet 权重缺失: python scripts/download_models.py"}).encode())
                return
            st = matte(src, outdir, md, 1024)
            self._send(200, json.dumps({"ok": True, "urls": [url(st["cutout"])]}).encode())
        elif op == "split":
            import numpy as np
            from layerize.elements import sort_top_to_bottom, split_components
            from layerize.matting import _resolve_model_dir, matte
            md = _resolve_model_dir(None)
            if not (md / "model.safetensors").exists():
                self._send(200, json.dumps({"ok": False, "guide": "BiRefNet 权重缺失"}).encode())
                return
            st = matte(src, outdir / "m", md, 1024)
            comps = sort_top_to_bottom(split_components(st["mask"]))
            if not comps:
                self._send(200, json.dumps({"ok": False, "guide": "未识别到显著元件"}).encode())
                return
            orig = np.asarray(Image.open(src).convert("RGB"))
            urls = []
            for i, comp in enumerate(comps):
                outp = outdir / f"elem_{i + 1:02d}.png"
                arr = (np.dstack([orig, np.asarray(comp)[..., None]]) * 255).round().clip(0, 255).astype(np.uint8)
                Image.fromarray(arr).save(outp)
                urls.append(url(outp))
            self._send(200, json.dumps({"ok": True, "urls": urls}).encode())
        elif op == "edit":
            outp = outdir / "edited.png"
            code, _ = _run_cli(["edit", str(src), "--prompt", data.get("prompt", ""), "--out", str(outp)])
            self._send(200, json.dumps({"ok": code == 0,
                "urls": [url(outp)] if code == 0 else []}).encode())
        elif op == "crop":
            box = data.get("box")
            try:
                x, y, w, h = (int(v) for v in box)
            except Exception:
                self._send(400, b'{"error":"bad box"}')
                return
            outp = outdir / "cropped.png"
            Image.open(src).convert("RGBA").crop((x, y, x + w, y + h)).save(outp)
            self._send(200, json.dumps({"ok": True, "urls": [url(outp)]}).encode())
        else:
            self._send(400, b'{"error":"bad op"}')

    def _handle_upload(self, data):
        """存上传图并返回 url/path/尺寸,供前端立刻上墙预览+后续 /op 使用。"""
        img = data.get("image_b64")
        if not img:
            self._send(400, b'{"error":"no image"}')
            return
        with self.lock:
            self.counter += 1
            n = f"upload{self.counter:03d}.png"
        p = self.base_out / n
        p.write_bytes(base64.b64decode(img))
        from PIL import Image
        w, h = Image.open(p).size
        self._send(200, json.dumps({"ok": True, "url": f"/file?p={n}",
                                    "path": n, "w": w, "h": h}).encode())


def _mime(suffix: str) -> str:
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".json": "application/json", ".psd": "application/octet-stream"}.get(suffix, "application/octet-stream")


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    # resolve():macOS /var 是 /private/var 软链,不解析会导致 relative_to 失败
    _Handler.base_out = (Path(tempfile.gettempdir()) / f"layerize-serve-{os.getpid()}").resolve()
    _Handler.base_out.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((host, port), _Handler)
    print(f"layerize 画布: http://{host}:{port}  (Ctrl-C 停止)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


if __name__ == "__main__":
    serve()