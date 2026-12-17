"use strict";
const $ = (id) => document.getElementById(id);
const scene = $("scene");
const step = $("step");
for (let n=1;n<=9;n++) step.add(new Option(String(n),String(n)));
let frame = null;
let running = true;
const steps = () => Number(step.value);
async function issue(command) {
  try {
    const r = await fetch("/input",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(command)});
    if(!r.ok) throw new Error("rejected");
  } catch {
    $("event").textContent = "输入未接受，请核对状态";
  }
}
async function update() {
  try {
    const r = await fetch("/frame",{cache:"no-store"});
    if(!r.ok) throw new Error("Waiting");
    const state = await r.json();
    const picture = new Image();
    picture.src = "data:image/png;base64," + state.screen;
    await picture.decode();
    scene.src = picture.src;
    frame = state;
    $("user").hidden = !state.model;
    $("phase").textContent = state.phase;
    $("event").textContent = state.event;
  } catch {
    frame=null;
    $("phase").textContent="等待本机仿真";
  }
  if (running) setTimeout(update,55);
}
scene.addEventListener("click",e=>{
  if (!frame) return;
  const rect=scene.getBoundingClientRect();
  const x=Math.floor((e.clientX-rect.left)*1024/rect.width);
  const y=Math.floor((e.clientY-rect.top)*672/rect.height);
  issue({click:[frame.layout,x,y,steps()]});
});
$("stop").onclick=()=>issue({control:"stop"});
$("reset").onclick=()=>issue({control:"reset"});
$("panel").onsubmit=e=>e.preventDefault();
$("user").onsubmit=e=>{
  e.preventDefault();
  const value=$("text").value.trim();
  if(value) {
    issue({text:value});
    $("text").value="";
  }
};
document.addEventListener("keydown",e=>{
  if(e.key==="Escape") {e.preventDefault();issue({control:"stop"});return;}
  if(e.repeat||e.isComposing||e.altKey||e.metaKey||e.ctrlKey||!frame||/INPUT|SELECT/.test(e.target.tagName)) return;
  const key=e.key.toUpperCase();
  if(/^[A-P]$/.test(key)) {
    e.preventDefault();
    issue({key:[frame.layout,key,steps()]});
  }
});
window.addEventListener("pagehide",()=>{running=false;});
window.addEventListener("pageshow",()=>{if(!running){running=true;update();}});
update();
