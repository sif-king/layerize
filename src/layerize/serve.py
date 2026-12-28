"""本地网页画布(layerize serve):miora/Ardot 式无限画布,自包含无外部库。

嵌套模型:画板可包含多个子元素;元素可在画板间拖拽(re-parent),拖出画板自动成新画板。
图层面板两级展示(画板→子元素)。拖动实时对齐参考线。
无限画布:画板自由定位 + 拖拽平移 + 滚轮缩放(围绕光标) + 双击大图预览。
选中/悬浮高亮 + 每画板操作栏 + 撤销/重做 + 能力门控。后端 subprocess/引擎调同一套逻辑。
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
--muted:#9b9ba3;--blue:#3b82f6;--green:#22c55e;--rose:#f43f5e;}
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
.zoom{display:flex;border:1px solid var(--line);border-radius:7px;overflow:hidden}
.zoom button{background:var(--panel2);border:0;color:var(--text);width:26px;cursor:pointer}
.zoom span{min-width:46px;text-align:center;font-size:12px;color:var(--muted)}
.capnote{background:#3a2d1f;border-bottom:1px solid #6b4a2b;color:#e8c39e;font-size:12.5px;padding:7px 14px}
/* 无限画布 */
.stage{flex:1;overflow:hidden;position:relative;cursor:grab;
background:repeating-conic-gradient(#232326 0% 25%,#1b1b1e 0% 50%) 50%/26px 26px;}
.stage.grabbing{cursor:grabbing}
.world{position:absolute;left:0;top:0;transform-origin:0 0;}
.hint{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--muted);pointer-events:none}
/* 对齐参考线 */
.guide{position:absolute;background:var(--rose);z-index:9;pointer-events:none}
.guide.v{width:1px;top:-100000px;height:200000px}
.guide.h{height:1px;left:-100000px;width:200000px}
/* 画板 */
.ab{position:absolute;background:var(--panel);border:1px solid var(--line);border-radius:10px;}
.ab .head{display:flex;align-items:center;gap:6px;padding:6px 10px;font-size:12px;color:var(--muted);
border-bottom:1px solid var(--line);border-radius:10px 10px 0 0;}
.ab .nm{color:var(--text);max-width:170px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ab .sz{margin-left:auto}
.ab .img{padding:10px;display:flex;justify-content:center;background:
repeating-conic-gradient(#2a2a2e 0% 25%,#232326 0% 50%) 50%/14px 14px;border-radius:0 0 10px 10px;}
.ab .img img{max-width:320px;max-height:320px;display:block;cursor:zoom-in}
/* 子元素网格(re-parent 容器) */
.items{display:flex;flex-wrap:wrap;gap:8px;padding:10px;background:
repeating-conic-gradient(#2a2a2e 0% 25%,#232326 0% 50%) 50%/14px 14px;border-radius:0 0 10px 10px;}
.item{position:relative;width:120px;border:1px solid var(--line);border-radius:7px;overflow:hidden;
background:#2a2a2e;cursor:grab}
.item img{width:100%;height:90px;object-fit:contain;display:block}
.item .inm{font-size:11px;color:var(--muted);text-align:center;padding:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.item.selitem{outline:2px solid var(--green)}
/* 语义分解:全画布叠放(保留原图位置) */
.fullstack{position:relative;width:320px;background:
repeating-conic-gradient(#2a2a2e 0% 25%,#232326 0% 50%) 50%/14px 14px;border-radius:0 0 10px 10px;}
.fitem{position:absolute;inset:0}
.fitem img{width:100%;height:100%;object-fit:contain;display:block}
.fitem.selitem{outline:2px solid var(--green)}
.ab:hover{border-color:#5a5a62}
.ab.sel{outline:2px solid var(--green);border-color:transparent}
.ab.droptarget{outline:2px dashed var(--blue)}
.opbar{position:absolute;left:50%;transform:translateX(-50%);bottom:-40px;display:none;gap:2px;
background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:4px;z-index:5;white-space:nowrap}
.ab.sel .opbar,.ab:hover .opbar{display:flex}
.opbar button{background:transparent;border:0;color:var(--text);font-size:12px;padding:5px 8px;
border-radius:6px;cursor:pointer}
.opbar button:hover{background:#3a3a40}.opbar button:disabled{opacity:.4}
/* 拖拽跟随克隆 */
#ghost{position:fixed;z-index:80;pointer-events:none;opacity:.85;width:110px;display:none}
#ghost img{width:100%;border:1px solid var(--blue);border-radius:7px;background:#2a2a2e}
.minimap{position:fixed;left:16px;bottom:16px;width:170px;height:110px;background:var(--panel);
border:1px solid var(--line);border-radius:10px;z-index:8;overflow:hidden}
.minimap .mm{position:absolute;background:var(--blue);opacity:.45;border-radius:2px;cursor:pointer}
.fab{position:fixed;right:16px;bottom:16px;display:flex;gap:6px;align-items:center;
background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:6px;z-index:8}
.fab button{background:transparent;border:0;color:var(--text);width:30px;height:30px;border-radius:7px;cursor:pointer}
.fab button:hover{background:#3a3a40}.fab button.on{background:var(--blue);color:#fff}
.fab .pct{color:var(--muted);font-size:12px;min-width:44px;text-align:center}
.lp{position:fixed;right:16px;bottom:64px;width:280px;max-height:60vh;overflow:auto;background:var(--panel);
border:1px solid var(--line);border-radius:12px;padding:8px;z-index:9;display:none}
.lp.open{display:block}
.lp .li{display:flex;gap:8px;align-items:center;padding:6px;border-radius:7px;cursor:pointer}
.lp .li:hover{background:var(--panel2)}.lp .li.sel{background:#31313a}
.lp .li.child{margin-left:26px}
.lp .th{width:30px;height:30px;border-radius:5px;overflow:hidden;flex:none;background:#2a2a2e}
.lp .th img{max-width:100%;max-height:100%}
.lp .nm{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lightbox{position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:60;display:flex;
align-items:center;justify-content:center;cursor:zoom-out}
.lightbox[hidden]{display:none}
.lightbox img{max-width:92%;max-height:92%;border-radius:8px}
.loading{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:50;display:flex;
flex-direction:column;align-items:center;justify-content:center;gap:12px}
.loading[hidden]{display:none}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:70;display:flex;align-items:center;justify-content:center}
.modal[hidden]{display:none}
.mbox{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;min-width:320px;display:flex;flex-direction:column;gap:10px}
.mbox input,.mbox select{background:var(--bg);border:1px solid var(--line);border-radius:8px;color:var(--text);padding:8px}
.mrow{display:flex;gap:8px;justify-content:flex-end}
.spin{width:36px;height:36px;border:4px solid rgba(255,255,255,.2);border-top-color:var(--blue);
border-radius:50%;animation:sp .9s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
input[type=file]{display:none}
</style></head><body>
<div class="tb">
 <span class="logo">layerize</span><span class="sub">图层画布</span>
 <button class="btn" id="pick">上传图片</button>
 <button class="btn" id="tidy">排列画板</button>
 <button class="btn" id="snap">吸附:开</button>
 <button class="btn" id="undo">撤销</button><button class="btn" id="redo">重做</button>
 <div class="zoom"><button id="zout">−</button><span id="zpct">100%</span><button id="zin">+</button></div>
</div>
<div class="capnote" id="capnote" hidden></div>
<div class="stage" id="stage"><div class="world" id="world"></div>
 <div class="hint" id="hint">上传图片后点「拆分图层」;元素可拖入其他画板;拖拽平移、滚轮缩放、双击看大图</div></div>
<div class="minimap" id="minimap" hidden></div>
<div class="fab"><button id="btLayers" title="图层">▤</button><span class="pct" id="fpct">100%</span></div>
<div class="lp" id="lp"></div>
<div class="lightbox" id="lightbox" hidden><img id="lbimg"></div>
<div id="ghost"><img></div>
<input type="file" id="file" accept="image/*">
<div class="modal" id="modal" hidden><div class="mbox">
 <div id="mtext" style="font-size:13px"></div>
 <input id="minput">
 <div class="mrow"><button class="btn" id="mok">确定</button><button class="btn" id="mcancel">取消</button></div>
</div></div>
<div class="modal" id="sform" hidden><div class="mbox">
 <div style="font-size:13px;font-weight:600">拆分图层</div>
 <label style="font-size:12px;color:var(--muted)">模式</label>
 <select id="smode" style="background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px">
  <option value="semantic">语义分解(人物/物件/背景,保留原位)</option>
  <option value="split">只拆元件</option>
  <option value="full">完整分层(补全+PSD)</option>
 </select>
 <label style="font-size:12px;color:var(--muted)">层数(只拆元件时填,留空=自动全部)</label>
 <input id="scount" placeholder="留空=自动">
 <label style="font-size:12px;color:var(--muted)">质量</label>
 <select id="sq" style="background:var(--bg);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px">
  <option value="1024">标准(更精细)</option>
  <option value="512">快速(更快)</option>
 </select>
 <div class="mrow"><button class="btn primary" id="sok">确定</button><button class="btn" id="scancel">取消</button></div>
</div></div>
<div class="modal" id="tform" hidden><div class="mbox" style="max-height:70vh;overflow:auto;min-width:360px">
 <div style="font-size:13px;font-weight:600">文字替换(已识别,可编辑后应用)</div>
 <div id="trows" style="display:flex;flex-direction:column;gap:8px"></div>
 <label class="tgl" style="font-size:12px"><input type="checkbox" id="tcloud"> 使用云端(风格更接近,但可能改变周边/字体;默认本地擦除保留场景)</label>
 <div class="mrow"><button class="btn primary" id="tok">应用</button><button class="btn" id="tcancel">取消</button></div>
</div></div>
<div class="loading" id="loading" hidden><div class="spin"></div>
 <div id="ltxt">处理中…</div><div id="ltime" style="color:var(--muted);font-size:12px">0s</div></div>
<script>
const $=id=>document.getElementById(id);
let _uid=0;const uid=()=>"n"+(++_uid);
let boards=[],sel={b:-1,i:-1},zoom=1,panX=60,panY=60,undoS=[],redoS=[],imgData=null,timer=null,caps={};
let snapOn=true;const GRID=20;const g=v=>Math.round(v/GRID)*GRID;
function askBox(text,def,showInput){return new Promise(res=>{
 $("mtext").textContent=text;const inp=$("minput");
 inp.hidden=!showInput;inp.value=def||"";$("modal").hidden=false;
 $("mok").onclick=()=>{$("modal").hidden=true;res(showInput?inp.value:true);};
 $("mcancel").onclick=()=>{$("modal").hidden=true;res(null);};});}
function splitForm(){return new Promise(res=>{
 $("scount").value="";$("sform").hidden=false;
 $("sok").onclick=()=>{$("sform").hidden=true;
   res({mode:$("smode").value,count:$("scount").value,res:$("sq").value});};
 $("scancel").onclick=()=>{$("sform").hidden=true;res(null);};});}
function showLoad(t){$("loading").hidden=false;$("ltxt").textContent=t;let s=0;
 $("ltime").textContent="0s";clearInterval(timer);
 timer=setInterval(()=>{$("ltime").textContent=(++s)+"s"},1000);}
function hideLoad(){$("loading").hidden=true;clearInterval(timer);}
function hist(){undoS.push(JSON.stringify({boards,sel}));redoS=[];}
function undo(){if(!undoS.length)return;redoS.push(JSON.stringify({boards,sel}));
 const s=JSON.parse(undoS.pop());boards=s.boards;sel=s.sel;render();}
function redo(){if(!redoS.length)return;undoS.push(JSON.stringify({boards,sel}));
 const s=JSON.parse(redoS.pop());boards=s.boards;sel=s.sel;render();}
$("undo").onclick=undo;$("redo").onclick=redo;
function updateChrome(){document.querySelectorAll(".opbar").forEach(o=>{
 o.style.transform=`translateX(-50%) scale(${1/zoom})`;});}
function applyT(){$("world").style.transform=`translate(${panX}px,${panY}px) scale(${zoom})`;
 $("zpct").textContent=$("fpct").textContent=Math.round(zoom*100)+"%";updateChrome();}
$("zin").onclick=()=>setZoom(zoom*1.25);$("zout").onclick=()=>setZoom(zoom/1.25);
function setZoom(nz){const r=$("stage").getBoundingClientRect();const cx=r.width/2,cy=r.height/2;
 nz=Math.min(4,Math.max(.1,nz));panX=cx-(cx-panX)*(nz/zoom);panY=cy-(cy-panY)*(nz/zoom);zoom=nz;applyT();}
$("stage").addEventListener("wheel",e=>{e.preventDefault();
 if(e.ctrlKey||e.metaKey){const r=$("stage").getBoundingClientRect();
  const cx=e.clientX-r.left,cy=e.clientY-r.top;
  const nz=Math.min(4,Math.max(.1,zoom*(e.deltaY<0?1.1:0.9)));
  panX=cx-(cx-panX)*(nz/zoom);panY=cy-(cy-panY)*(nz/zoom);zoom=nz;applyT();}
 else{panX-=e.deltaX;panY-=e.deltaY;applyT();}},{passive:false});
let panning=false,px=0,py=0;
$("stage").addEventListener("mousedown",e=>{if(e.target.closest(".ab"))return;
 panning=true;px=e.clientX;py=e.clientY;$("stage").classList.add("grabbing");});
window.addEventListener("mousemove",e=>{if(!panning)return;panX+=e.clientX-px;panY+=e.clientY-py;
 px=e.clientX;py=e.clientY;applyT();});
window.addEventListener("mouseup",()=>{panning=false;$("stage").classList.remove("grabbing");});
function openLB(u){$("lbimg").src=u;$("lightbox").hidden=false;}
$("lightbox").onclick=()=>$("lightbox").hidden=true;
$("pick").onclick=()=>$("file").click();
$("file").onchange=async e=>{
 const f=e.target.files[0];if(!f)return;imgData=f;
 const b64=await new Promise(r=>{const fr=new FileReader();fr.onload=()=>r(fr.result.split(",")[1]);fr.readAsDataURL(f);});
 const r=await(await fetch("/upload",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({image_b64:b64})})).json();
 if(r.ok){hist();place({id:uid(),name:f.name,url:r.url,path:r.path,w:r.w,h:r.h,items:[]});sel={b:boards.length-1,i:-1};render();}
 else $("hint").textContent="上传失败";
};
function dims(bd){if(bd.items&&bd.items.length){
  const n=bd.items.length;return {w:Math.min(340,80+n*60),h:150};}
 return {w:Math.min(bd.w||320,320)+24,h:Math.min(bd.h||320,320)+60};}
function avoidOverlap(nb){boards.forEach(b=>{if(b===nb)return;
 const a=dims(nb),c=dims(b);
 const ox=nb.x<b.x+c.w&&b.x<nb.x+a.w;const oy=nb.y<b.y+c.h&&b.y<nb.y+a.h;
 if(ox&&oy)b.x=nb.x+a.w+40;});}
function place(bd){const n=boards.length;
 bd.x=60+(n%3)*400;bd.y=60+Math.floor(n/3)*300;
 boards.push(bd);avoidOverlap(bd);}
/* 画板拖动 + 对齐参考线 */
let dragI=-1,dragOX=0,dragOY=0,moved=false,gv=null,gh=null;
function clearGuides(){document.querySelectorAll(".guide").forEach(e=>e.remove());gv=gh=null;}
function showGuideV(x){clearGuide("v");const d=document.createElement("div");d.className="guide v";d.style.left=x+"px";$("world").appendChild(d);}
function showGuideH(y){clearGuide("h");const d=document.createElement("div");d.className="guide h";d.style.top=y+"px";$("world").appendChild(d);}
function clearGuide(t){document.querySelectorAll(".guide."+t).forEach(e=>e.remove());}
function startDrag(i,e){dragI=i;moved=false;dragOX=e.clientX-boards[i].x*zoom;dragOY=e.clientY-boards[i].y*zoom;}
window.addEventListener("pointermove",e=>{if(dragI<0)return;e.preventDefault();moved=true;
 let nx=(e.clientX-dragOX)/zoom,ny=(e.clientY-dragOY)/zoom;
 gv=gh=null;
 if(snapOn){ // 实时吸附:网格 + 其他画板边缘/中心
  nx=g(nx);ny=g(ny);
  const me=dims(boards[dragI]);
  boards.forEach((b,j)=>{if(j===dragI)return;const c=dims(b);
   [b.x,b.x+c.w/2,b.x+c.w].forEach(cx=>{if(Math.abs(nx-cx)<6){nx=cx;gv=cx;}});
   [b.y,b.y+c.h/2,b.y+c.h].forEach(cy=>{if(Math.abs(ny-cy)<6){ny=cy;gh=cy;}});});
 }
 boards[dragI].x=nx;boards[dragI].y=ny;
 const el=document.querySelectorAll(".ab")[dragI];
 if(el){el.style.left=nx+"px";el.style.top=ny+"px";}
 clearGuides();if(gv!=null)showGuideV(gv);if(gh!=null)showGuideH(gh);});
$("snap").onclick=()=>{snapOn=!snapOn;$("snap").textContent="吸附:"+(snapOn?"开":"关");};
window.addEventListener("pointerup",()=>{if(dragI<0)return;
 if(!moved){sel={b:dragI,i:-1};render();}
 else render();
 dragI=-1;clearGuides();});
/* 元素拖拽 re-parent:按住子元素拖到别的画板=移入;拖到空白=成新画板 */
let dragItem=null; // {bi,ii}
$("world").addEventListener("pointerdown",e=>{
 const it=e.target.closest(".item");if(!it)return;
 const abEl=it.closest(".ab");if(!abEl)return;
 const bi=[...$("world").children].filter(c=>c.classList.contains("ab")).indexOf(abEl);
 const ii=+it.dataset.j;
 dragItem={bi,ii};moved=false;
 const gh=$("ghost");gh.querySelector("img").src=boards[bi].items[ii].url;
 gh.style.display="block";gh.style.left=e.clientX+"px";gh.style.top=e.clientY+"px";
 e.preventDefault();
});
window.addEventListener("pointermove",e=>{if(!dragItem)return;moved=true;
 const gh=$("ghost");gh.style.left=(e.clientX-55)+"px";gh.style.top=(e.clientY-40)+"px";
 // 高亮目标画板
 document.querySelectorAll(".ab").forEach(el=>el.classList.remove("droptarget"));
 const t=boardAt(e.clientX,e.clientY);
 if(t!=null&&t!==dragItem.bi){const els=[...$("world").children].filter(c=>c.classList.contains("ab"));
   if(els[t])els[t].classList.add("droptarget");}
});
window.addEventListener("pointerup",e=>{if(!dragItem)return;
 const gh=$("ghost");gh.style.display="none";
 document.querySelectorAll(".ab").forEach(el=>el.classList.remove("droptarget"));
 const d=dragItem;dragItem=null;
 if(!moved)return;
 const src=boards[d.bi].items[d.ii];
 const t=boardAt(e.clientX,e.clientY);
 hist();
 if(t!=null&&t!==d.bi){boards[d.bi].items.splice(d.ii,1);boards[t].items.push(src);}
 else if(t==null){place({id:uid(),name:src.name,url:src.url,path:src.path,items:[src]});}
 sel={b:d.bi,i:-1};render();
});
function boardAt(cx,cy){ // 屏幕坐标→画板索引
 for(let i=0;i<boards.length;i++){const b=boards[i],dm=dims(b);
  const x=b.x*zoom+panX+ $("stage").getBoundingClientRect().left;
  const y=b.y*zoom+panY+ $("stage").getBoundingClientRect().top;
  if(cx>=x&&cx<=x+dm.w*zoom&&cy>=y&&cy<=y+dm.h*zoom)return i;}
 return null;}
$("tidy").onclick=()=>{hist();
 const els=[...document.querySelectorAll(".ab")];const gap=40;let x=GRID,y=GRID,rowH=0;
 els.forEach((el,i)=>{const w=el.offsetWidth,h=el.offsetHeight;
  if(x+w>window.innerWidth-gap&&x>GRID){x=GRID;y+=rowH+gap;rowH=0;}
  boards[i].x=snapOn?g(x):x;boards[i].y=snapOn?g(y):y;x+=w+gap;rowH=Math.max(rowH,h);});
 render();};
async function doExport(bd){const src=active(bd);if(!src.path){dl(bd);return;}
 const f=await askBox("导出格式:png / jpg / webp","png",true);if(!f)return;
 showLoad("导出中…");
 try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({path:src.path,op:"export",format:f})})).json();
   if(r.ok){const a=document.createElement("a");a.href=r.urls[0];
     a.download=src.name+"."+(f==="jpg"?"jpg":f);a.click();}
   else alert("导出失败");}finally{hideLoad();}
}
const OPS=[["背景移除","mat"],["文字替换","edit"],["拆分图层","split"],["裁剪","crop"],["导出","export"],["文件夹","folder"],["删除","delete"]];
function active(bd){if(sel.i>=0&&bd.items[sel.i])return bd.items[sel.i];return bd;}
function render(){
 $("hint").style.display=boards.length?"none":"flex";
 const w=$("world");w.innerHTML="";
 boards.forEach((bd,i)=>{
  const d=document.createElement("div");d.className="ab"+(sel.b===i?" sel":"");
  d.style.left=bd.x+"px";d.style.top=bd.y+"px";
  const ob=document.createElement("div");ob.className="opbar";
  OPS.forEach(([lab,op])=>{
   const src=active(bd);
   const btn=document.createElement("button");btn.textContent=lab;
   if(op==="export"){btn.onclick=ev=>{ev.stopPropagation();doExport(bd);};return;}
   if(op==="folder"){btn.onclick=ev=>{ev.stopPropagation();doFolder(bd);};return;}
   if(op==="delete"){btn.onclick=ev=>{ev.stopPropagation();hist();
     if(sel.b===i&&sel.i>=0)bd.items.splice(sel.i,1);
     else{boards.splice(i,1);sel={b:Math.max(0,Math.min(sel.b,boards.length-1)),i:-1};}
     render();};return;}
   if(!src.path){btn.disabled=true;return;}
   if(op==="edit"&&caps.edit&&!caps.edit.available){btn.disabled=true;btn.title=caps.edit.guide;return;}
   btn.onclick=ev=>{ev.stopPropagation();doOp(bd,op);};ob.appendChild(btn);
  });
  const hasItems=bd.items&&bd.items.length;
  d.innerHTML=`<div class="head"><span>▣</span><span class="nm">${bd.name}</span><span class="sz">${hasItems?bd.items.length+" 元素":(bd.w?bd.w+"x"+bd.h:"…")}</span></div>`;
  const content=document.createElement("div");
  if(hasItems&&bd.full){content.className="fullstack";
   [...bd.items].reverse().forEach(it=>{const j=bd.items.indexOf(it);
     const el=document.createElement("div");
     el.className="fitem"+(sel.b===i&&sel.i===j?" selitem":"");
     el.innerHTML=`<img src="${it.url}">`;
     el.querySelector("img").addEventListener("dblclick",ev=>{ev.stopPropagation();openLB(it.url);});
     el.onclick=ev=>{ev.stopPropagation();sel={b:i,i:j};render();};
     content.appendChild(el);});
  }else if(hasItems){content.className="items";
   bd.items.forEach((it,j)=>{const el=document.createElement("div");
     el.className="item"+(sel.b===i&&sel.i===j?" selitem":"");el.dataset.j=j;
     el.innerHTML=`<img src="${it.url}"><div class="inm">${it.name}</div>`;
     el.querySelector("img").addEventListener("dblclick",ev=>{ev.stopPropagation();openLB(it.url);});
     content.appendChild(el);});
  }else{content.className="img";content.innerHTML=`<img src="${bd.url}">`;
   const im=content.querySelector("img");
   im.onload=()=>{if(!bd.w){bd.w=im.naturalWidth;bd.h=im.naturalHeight;
     d.querySelector(".sz").textContent=bd.w+"x"+bd.h;}};
   im.addEventListener("dblclick",ev=>{ev.stopPropagation();openLB(bd.url);});}
  d.appendChild(content);
  d.appendChild(ob);
  d.onpointerdown=e=>{if(e.target.closest(".opbar")||e.target.closest("button")||e.target.closest(".item"))return;
    sel={b:i,i:-1};startDrag(i,e);};
  w.appendChild(d);
 });
 renderLayers();
 renderMinimap();
 $("undo").disabled=!undoS.length;$("redo").disabled=!redoS.length;
}
function renderMinimap(){const mm=$("minimap");if(!mm)return;mm.innerHTML="";
 if(!boards.length){mm.hidden=true;return;}mm.hidden=false;
 let minx=1e9,miny=1e9,maxx=-1e9,maxy=-1e9;
 boards.forEach(b=>{minx=Math.min(minx,b.x);miny=Math.min(miny,b.y);
  maxx=Math.max(maxx,b.x+dims(b).w);maxy=Math.max(maxy,b.y+dims(b).h);});
 const W=170,H=110,pad=8;
 const s=Math.min((W-2*pad)/Math.max(1,maxx-minx),(H-2*pad)/Math.max(1,maxy-miny));
 boards.forEach((b,i)=>{const d=document.createElement("div");d.className="mm";
  d.style.left=(pad+(b.x-minx)*s)+"px";d.style.top=(pad+(b.y-miny)*s)+"px";
  d.style.width=Math.max(4,dims(b).w*s)+"px";d.style.height=Math.max(4,dims(b).h*s)+"px";
  if(sel.b===i)d.style.opacity=1;
  d.onclick=()=>{const r=$("stage").getBoundingClientRect();
   panX=r.width/2-(b.x+dims(b).w/2)*zoom;panY=r.height/2-(b.y+dims(b).h/2)*zoom;applyT();};
  mm.appendChild(d);});}
async function doFolder(bd){const src=active(bd);if(!src.path){alert("该画板无对应文件");return;}
 const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({path:src.path,op:"openfolder"})})).json();
 if(!r.ok)alert(r.guide||"打开文件夹失败");}
function dl(bd){const src=active(bd);if(!src.url)return;const a=document.createElement("a");a.href=src.url;
 a.download=src.name+".png";a.click();}
/* 拆分产物→一个新画板,元素作为子项(re-parent 容器) */
function nestBoards(bd,urls,names){hist();
 const items=urls.map((u,k)=>({id:uid(),name:(names?names[k]:(bd.name+"·件"+(k+1))),url:u,path:u.split("p=")[1]}));
 const nb={id:uid(),name:bd.name+"·拆",url:urls[0],path:urls[0].split("p=")[1],items};
 place(nb);sel={b:boards.length-1,i:0};render();}
/* 文字替换:先识别每处文字→预填可编辑→提交逐条替换 */
async function openTextForm(bd){
 const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({path:active(bd).path,op:"ocr"})})).json();
 if(!r.ok||!r.texts||!r.texts.length){alert(r.guide||"未检测到文字");return;}
 const rows=$("trows");rows.innerHTML="";
 const inputs=[];
 r.texts.forEach((t,k)=>{const row=document.createElement("div");
  const head=document.createElement("div");head.style.cssText="display:flex;align-items:center;gap:6px";
  head.innerHTML=`<span style="font-size:11px;color:var(--muted)">文字${k+1}(置信度${t.score})</span>`;
  const del=document.createElement("button");del.textContent="移除";del.className="btn";
  del.style.cssText="font-size:11px;padding:2px 8px;margin-left:auto";
  const inp=document.createElement("input");inp.value=t.text;
  del.onclick=()=>row.remove();
  head.appendChild(del);row.appendChild(head);row.appendChild(inp);
  inputs.push({inp,box:t.box,orig:t.text});rows.appendChild(row);});
 $("tform").hidden=false;
 $("tcancel").onclick=()=>{$("tform").hidden=true;};
 $("tok").onclick=async()=>{
   const changed=inputs.filter(o=>document.contains(o.inp)&&o.inp.value.trim()&&o.inp.value!==o.orig);
   if(!changed.length){$("tform").hidden=true;return;}
   $("tform").hidden=true;showLoad("替换文字中…");
   const mode=$("tcloud").checked?"cloud":"local";
   try{for(const o of changed){
     const rr=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
       body:JSON.stringify({path:active(bd).path,op:"replace_text",box:o.box,old:o.orig,text:o.inp.value.trim(),mode})})).json();
     if(rr.ok){hist();const nb={id:uid(),name:bd.name+"·改",url:rr.urls[0],path:rr.urls[0].split("p=")[1],items:[]};
       place(nb);sel={b:boards.length-1,i:-1};render();}
     else alert("替换失败:"+ (rr.guide||""));}
   }finally{hideLoad();}
 };
}
async function doOp(bd,op){
 const src=active(bd);
 if(op==="edit"){await openTextForm(bd);return;}
 if(op==="crop"){const box=await askBox("裁剪 x,y,w,h","0,0,512,512",true);if(!box)return;
   const parts=box.split(",").map(v=>parseInt(v));if(parts.length!==4||parts.some(isNaN)){alert("格式 x,y,w,h");return;}
   showLoad("裁剪中…");
   try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
     body:JSON.stringify({path:src.path,op:"crop",box:parts})})).json();
     if(r.ok){hist();const nb={id:uid(),name:src.name+"·裁",url:r.urls[0],path:r.urls[0].split("p=")[1],items:[]};
       place(nb);sel={b:boards.length-1,i:-1};render();}
     else alert(r.guide||"裁剪失败");}finally{hideLoad();}
   return;}
 if(op==="split"){
   const f=await splitForm();if(!f)return;
   if(f.mode==="semantic"){
     showLoad("语义分解中…(人物/物件/背景)");
     try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
       body:JSON.stringify({path:src.path,op:"semantic",res:f.res})})).json();
       if(r.ok){hist();
         const items=r.urls.map((u,k)=>({id:uid(),name:r.names[k],url:u,path:u.split("p=")[1]}));
         const nb={id:uid(),name:bd.name+"·语义",url:r.urls[0],path:r.urls[0].split("p=")[1],
           items,full:true,w:bd.w,h:bd.h};
         place(nb);sel={b:boards.length-1,i:0};render();}
       else alert(r.guide||"语义分解失败");}
     finally{hideLoad();}
     return;
   }
   if(f.mode==="full"){
     showLoad("完整分层中…(补全+PSD,较慢)");
     try{
       const buf=await(await fetch(src.url)).arrayBuffer();
       let bin="";const bs=new Uint8Array(buf);
       for(let i=0;i<bs.length;i+=8192)bin+=String.fromCharCode.apply(null,bs.subarray(i,i+8192));
       const r=await(await fetch("/run",{method:"POST",headers:{"Content-Type":"application/json"},
         body:JSON.stringify({image_b64:btoa(bin),fill:"auto",elements:"auto",res:f.res})})).json();
       if(r.composite||(r.layers&&r.layers.length)){hist();let i=0;
         const add=(n,u,p)=>{place({id:uid(),name:n,url:u,path:p,items:[]});i++;};
         if(r.composite)add(bd.name+"·合成",r.composite,null);
         (r.layers||[]).forEach(L=>add(L.name.replace(/^layer_\\d_/,""),L.url,L.url.split("p=")[1]));
         sel={b:boards.length-1,i:-1};render();}
       else alert("完整分层失败");
     }finally{hideLoad();}
     return;
   }
   showLoad("拆分图层中…");
   try{const body={path:src.path,op:"split",res:f.res};if(f.count&&parseInt(f.count)>0)body.count=parseInt(f.count);
     const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
       body:JSON.stringify(body)})).json();
     if(r.ok)nestBoards(bd,r.urls);
     else alert(r.guide||"拆分失败");}finally{hideLoad();}
   return;}
 showLoad(op==="mat"?"背景移除中…":"处理中…");
 try{const r=await(await fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
   body:JSON.stringify({path:src.path,op})})).json();
   if(r.ok){hist();const nb={id:uid(),name:src.name+"·抠",url:r.urls[0],path:r.urls[0].split("p=")[1],items:[]};
     place(nb);sel={b:boards.length-1,i:-1};render();}
   else alert(r.guide||"操作失败");}finally{hideLoad();}
}
/* 两级图层面板:画板→子元素 */
function renderLayers(){
 const lp=$("lp");lp.innerHTML="";
 boards.forEach((bd,i)=>{
  const thumb=(bd.items&&bd.items.length)?bd.items[0].url:bd.url;
  const d=document.createElement("div");d.className="li"+(sel.b===i&&sel.i===-1?" sel":"");
  d.innerHTML=`<div class="th"><img src="${thumb}"></div><span class="nm">${bd.name}</span>`;
  d.onclick=()=>{sel={b:i,i:-1};render();};lp.appendChild(d);
  (bd.items||[]).forEach((it,j)=>{
   const c=document.createElement("div");c.className="li child"+(sel.b===i&&sel.i===j?" sel":"");
   c.innerHTML=`<div class="th"><img src="${it.url}"></div><span class="nm">${it.name}</span>`;
   c.onclick=()=>{sel={b:i,i:j};render();};lp.appendChild(c);});
 });
}
$("btLayers").onclick=()=>{$("lp").classList.toggle("open");$("btLayers").classList.toggle("on");};
fetch("/caps").then(r=>r.json()).then(c=>{caps=c;
 const miss=Object.entries(c).filter(([k,v])=>!v.available&&v.deps!=="none"&&v.guide);
 if(miss.length){$("capnote").hidden=false;
  $("capnote").textContent="部分功能需接入模型："+miss.map(([k,v])=>v.label+"→"+v.guide).join("；");}
 render();
}).catch(()=>{});
/* 深链 ?img=<本机路径>:点开即加载该图 */
const qp=new URLSearchParams(location.search).get("img");
if(qp){fetch("/load?path="+encodeURIComponent(qp)).then(r=>r.json()).then(d=>{
 if(d.ok){place({id:uid(),name:d.name,url:d.url,path:d.path,w:d.w,h:d.h,items:[]});render();}
}).catch(()=>{});}
/* 调试钩子(?demo=split/reparent):无头浏览器可确定性验证嵌套/re-parent */
const demo=new URLSearchParams(location.search).get("demo");
fetch("/list").then(r=>r.json()).then(ls=>{
 if(!boards.length&&ls.length){ls.forEach(it=>place({id:uid(),name:it.name,url:it.url,path:it.path,w:it.w,h:it.h,items:[]}));}
 if(demo==="split"&&boards.length){const bd=boards[0];
   fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
     body:JSON.stringify({path:bd.path,op:"split",res:"512"})}).then(r=>r.json()).then(r=>{
     if(r.ok)nestBoards(bd,r.urls);});}
 if(demo==="reparent"&&boards.length){const bd=boards[0];
   fetch("/op",{method:"POST",headers:{"Content-Type":"application/json"},
     body:JSON.stringify({path:bd.path,op:"split",res:"512"})}).then(r=>r.json()).then(r=>{
     if(!r.ok)return;nestBoards(bd,r.urls);
     const nb=boards[boards.length-1];
     if(nb.items.length>1){hist();const it=nb.items.shift();boards[0].items.push(it);render();}});}
 render();
}).catch(()=>{});
applyT();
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
        elif u.path == "/load":
            # 深链:把本机任意路径图片拷入 base_out 供画布加载(本地工具,仅限本机)
            q = urllib.parse.parse_qs(u.query)
            p = Path((q.get("path") or [""])[0]).expanduser()
            if not p.is_file():
                self._send(404, b'{"error":"not found"}')
                return
            from PIL import Image
            with self.lock:
                self.counter += 1
                n = f"upload{self.counter:03d}.png"
            dst = self.base_out / n
            dst.write_bytes(p.read_bytes())
            w, h = Image.open(dst).size
            self._send(200, json.dumps({"ok": True, "url": f"/file?p={n}",
                                        "path": n, "name": p.stem, "w": w, "h": h}).encode())
        elif u.path == "/list":
            from PIL import Image
            items = []
            for p in sorted(self.base_out.glob("upload*.png")):
                try:
                    w, h = Image.open(p).size
                except Exception:
                    continue
                items.append({"name": p.stem, "url": f"/file?p={p.name}",
                              "path": p.name, "w": w, "h": h})
            self._send(200, json.dumps(items).encode())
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
                                 "--res", str(data.get("res", 1024))])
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
            # 画布显示用:元件层裁剪到 alpha 包围盒消除大空白(PSD/验收仍用原层)
            import numpy as _np
            for f in sorted(ldir.glob("layer_*.png")):
                try:
                    im = Image.open(f).convert("RGBA")
                    aa = _np.asarray(im)[..., 3]
                    ys, xs = _np.where(aa > 8)
                    if len(xs):
                        im.crop((int(xs.min()), int(ys.min()),
                                 int(xs.max()) + 1, int(ys.max()) + 1)).save(f)
                except Exception:
                    pass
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
            st = matte(src, outdir / "m", md, int(data.get("res", 1024)))
            comps = sort_top_to_bottom(split_components(st["mask"]))
            if not comps:
                self._send(200, json.dumps({"ok": False, "guide": "未识别到显著元件"}).encode())
                return
            # 指定层数:按面积取前 N 个元件(自定义拆分);不指定=全部
            count = data.get("count")
            if count:
                comps = sorted(comps, key=lambda c: float((c > 0.5).sum()), reverse=True)[:int(count)]
            # 颜色保真:orig 转 float 再 dstack,否则 uint8*255 溢出回绕变色(2026-12-28 bug)
            orig = np.asarray(Image.open(src).convert("RGB"), dtype=np.float64) / 255.0
            urls = []
            for i, comp in enumerate(comps):
                m = np.asarray(comp) > 0.5
                ys, xs = np.where(m)
                if len(xs) == 0:
                    continue
                # 裁剪到元件包围盒+8px 边距:新画板尺寸=元件真实尺寸,不复制原图画布
                pad = 8
                y0, y1 = max(0, ys.min() - pad), min(orig.shape[0], ys.max() + 1 + pad)
                x0, x1 = max(0, xs.min() - pad), min(orig.shape[1], xs.max() + 1 + pad)
                sub = orig[y0:y1, x0:x1]
                subm = m[y0:y1, x0:x1].astype(np.float64)
                arr = (np.dstack([sub, subm[..., None]]) * 255).round().clip(0, 255).astype(np.uint8)
                outp = outdir / f"elem_{i + 1:02d}.png"
                Image.fromarray(arr).save(outp)
                urls.append(url(outp))
            self._send(200, json.dumps({"ok": True, "urls": urls}).encode())
        elif op == "edit":
            outp = outdir / "edited.png"
            code, _ = _run_cli(["edit", str(src), "--prompt", data.get("prompt", ""), "--out", str(outp)])
            self._send(200, json.dumps({"ok": code == 0,
                "urls": [url(outp)] if code == 0 else []}).encode())
        elif op == "openfolder":
            import subprocess as sp
            try:
                sp.run(["open", str(src.parent)], check=False, timeout=10)
                self._send(200, json.dumps({"ok": True}).encode())
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "guide": str(e)}).encode())
        elif op == "semantic":
            from layerize.matting import _resolve_model_dir
            from layerize.segments import semantic_layers
            md = _resolve_model_dir(None)
            if not (md / "model.safetensors").exists():
                self._send(200, json.dumps({"ok": False,
                    "guide": "BiRefNet 权重缺失: python scripts/download_models.py"}).encode())
                return
            layers = semantic_layers(src, outdir / "sem", md, int(data.get("res", 1024)))
            self._send(200, json.dumps({"ok": True,
                "urls": [url(l["path"]) for l in layers],
                "names": [l["name"] for l in layers]}).encode())
        elif op == "ocr":
            from layerize.ocr import detect_texts
            try:
                texts = detect_texts(src)
                self._send(200, json.dumps({"ok": True, "texts": texts}).encode())
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "guide": str(e)}).encode())
        elif op == "replace_text":
            box = data.get("box")
            new = data.get("text", "")
            old = data.get("old", "")
            outp = outdir / "replaced.png"
            # 云端风格一致替换(区域回填):只裁文字区域送云端,缩放贴回原图,
            # 文字区以外逐像素保留原图(解决整图重绘改变分辨率/构图的问题)
            from layerize.fill import (_modelscope_token, _modelscope_edit,
                                       _encode_for_modelscope)
            # 默认本地擦除(逐像素保留场景);仅显式 mode=cloud 才走云端风格版
            if data.get("mode") == "cloud" and _modelscope_token() and old and box:
                try:
                    im = Image.open(src).convert("RGB")
                    xs = [p[0] for p in box]; ys = [p[1] for p in box]
                    x0, x1 = int(min(xs)), int(max(xs)); y0, y1 = int(min(ys)), int(max(ys))
                    pad = 16
                    cx0, cy0 = max(0, x0 - pad), max(0, y0 - pad)
                    cx1, cy1 = min(im.width, x1 + pad), min(im.height, y1 + pad)
                    crop = im.crop((cx0, cy0, cx1, cy1))
                    if max(crop.size) > 2048:
                        crop.thumbnail((2048, 2048))
                    data, mime = _encode_for_modelscope(crop)
                    prompt = (f"Replace the text '{old}' with '{new}' in this cropped image. "
                              f"Keep the exact same font, color, size, position and style as the original text. "
                              f"Do not change anything else.")
                    _modelscope_edit(data, mime, prompt, outp, poll_timeout=300)
                    edited = Image.open(outp).convert("RGB").resize((cx1 - cx0, cy1 - cy0))
                    res = im.copy(); res.paste(edited, (cx0, cy0))
                    res.save(outp)
                    self._send(200, json.dumps({"ok": True, "urls": [url(outp)],
                                                "backend": "cloud"}).encode())
                    return
                except Exception:
                    pass  # 云端不可用→落本地
            try:
                import numpy as _np
                from layerize.ocr import detect_texts  # noqa
                im = Image.open(src).convert("RGB")
                arr = _np.asarray(im)
                if box:
                    xs = [p[0] for p in box]; ys = [p[1] for p in box]
                    x0, x1 = int(min(xs)), int(max(xs)); y0, y1 = int(min(ys)), int(max(ys))
                else:
                    x0, y0, x1, y1 = 0, 0, im.width, im.height
                import cv2
                m = _np.zeros(arr.shape[:2], _np.uint8); m[y0:y1, x0:x1] = 255
                erased = cv2.inpaint(arr, m, 5, cv2.INPAINT_TELEA)
                outp = outdir / "replaced.png"
                res = Image.fromarray(erased)
                from PIL import ImageDraw, ImageFont
                d = ImageDraw.Draw(res)
                fh = max(12, int((y1 - y0) * 0.8))
                try:
                    font = ImageFont.truetype("/System/Library/Fonts/PingFang.ttc", fh)
                except Exception:
                    font = ImageFont.load_default()
                d.text((x0, y0), new, fill=(255, 255, 255), font=font)
                res.save(outp)
                self._send(200, json.dumps({"ok": True, "urls": [url(outp)]}).encode())
            except Exception as e:
                self._send(200, json.dumps({"ok": False, "guide": str(e)}).encode())
        elif op == "export":
            fmt = (data.get("format") or "png").lower()
            if fmt not in ("png", "jpg", "webp"):
                fmt = "png"
            ext = "jpg" if fmt == "jpg" else fmt
            outp = outdir / f"export.{ext}"
            im = Image.open(src)
            if fmt == "jpg":
                im = im.convert("RGB")
            im.save(outp, {"png": "PNG", "jpg": "JPEG", "webp": "WEBP"}[fmt])
            self._send(200, json.dumps({"ok": True, "urls": [url(outp)]}).encode())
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