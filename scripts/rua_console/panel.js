"use strict";
const el = id => document.getElementById(id);
const axes = ["X", "Y", "Z", "Roll", "Pitch", "Yaw"];
const labels = {
  idle:"准备", manual:"手动操作", jog:"微调", operator_stop:"已停止", thinking:"模型决策中",
  hold:"保持", approach:"靠近", descend:"下降", close:"抓取", lift:"提起", carry:"搬运",
  lower:"下放", release:"松开", withdraw:"撤回", clear:"复核", verified:"落点已复核",
  unconfirmed:"落点未确认", rescan:"重新观察", interrupted_contact:"接触中止",
  held_stopped:"暂停并保持夹持", tracking_stopped:"跟踪中止", budget:"请求次数已用完",
  abstained:"选择停手", error:"运行中止", stop:"停止", user:"用户", stale:"旧回复",
  veto:"提议被拒", finish:"结束", interrupt:"更新指令", wrist:"腕部复核",
  confirmed:"匹配", dispatch:"执行", resume:"继续搬运"
};
const pose = axes.map((name, index) => {
  const line = document.createElement("div");
  line.className = "axis";
  const output = document.createElement("output");
  output.setAttribute("aria-label",name + " 当前值");
  const unit = document.createElement("span");
  unit.textContent = index < 3 ? "mm" : "°";
  const value = document.createTextNode("—");
  output.append(value,unit);
  for (const sign of ["-", "+"]) {
    const btn = document.createElement("button");
    btn.dataset.key = name.toLowerCase() + sign;
    btn.textContent = name + (sign === "-" ? "−" : "+");
    line.append(btn);
    if (sign === "-") line.append(output);
  }
  el("controls").append(line);
  return value;
});

let connected = false;
let frozen = false;
let previousEvents = "";
let lastContact = 0;
let current = null;
const panel = document.querySelector(".live");
const keys = [...document.querySelectorAll("[data-key]")];

function notify(online, stopped, model) {
  connected = online;
  frozen = stopped;
  panel.classList.toggle("lost",!online);
  if (!online || stopped) releaseJog();
  el("fine").disabled = !online || stopped;
  el("connection").textContent = online ? "本地连接" : "连接中断";
  el("notice").textContent = !online ? "等待本机仿真服务。" : stopped ?
    "已停止。重置后可重新操作。" : "手动按键优先，停止后需重置场景。";
  for (const btn of keys) btn.disabled = !online || (stopped && btn.dataset.key !== "reset");
  el("words").disabled = el("send").disabled = !online || stopped || !model;
  el("words").placeholder = model ? "例如，把橙色物块放进紫色托盘" : "手动模式未加载语言模型";
  el("help").textContent = model ? "执行中可改口，夹起后可更换托盘。停止键独立于模型。" :
    "可直接观察三个视角并点击右侧按键。X 向右，Y 向上，Z 垂直离开桌面。";
}

async function send(command) {
  if (!connected || (frozen && command.key !== "reset")) return false;
  try {
    const response = await fetch("/input",{method:"POST",headers:{"Content-Type":"application/json"},
                                          body:JSON.stringify(command),signal:AbortSignal.timeout(1800)});
    if (!response.ok) throw Error("input");
    return true;
  } catch {
    el("notice").textContent = "输入未确认，请检查实时画面。";
    return false;
  }
}
// A hold is a sequence of short, acknowledged steps. No server-side
// continuous motion remains active if the browser loses focus or closes.
let jog=null;
function releaseJog() {
  if (!jog) return;
  clearTimeout(jog.timer);
  jog.button.classList.remove("pressed");
  jog=null;
}
el("fine").addEventListener("change",() => {
  releaseJog();
  el("stride").textContent=el("fine").checked ? "每步 5 mm 或 1°，可长按" : "每步 15 mm 或 5°";
});
for (const btn of keys) {
  const directional = btn.closest(".axis");
  btn.addEventListener("click",event => {
    if (directional && el("fine").checked) {
      if (event.detail===0) send({jog:btn.dataset.key});
      return;
    }
    releaseJog();
    send({key:btn.dataset.key});
  });
  if (directional) {
    btn.addEventListener("pointerdown",event => {
      if (!el("fine").checked || !event.isPrimary || event.button!==0 || btn.disabled) return;
      releaseJog();
      const held = jog={button:btn};
      const repeat=async delay => {
        if (jog!==held) return;
        const accepted=await send({jog:btn.dataset.key});
        if (jog!==held) return;
        if (!accepted) {releaseJog();return;}
        held.timer=setTimeout(()=>repeat(125),delay);
      };
      btn.classList.add("pressed");
      repeat(330);
    });
    btn.addEventListener("pointerleave",()=>{if (jog?.button===btn) releaseJog();});
    btn.addEventListener("contextmenu",event=>{if (el("fine").checked) event.preventDefault();});
  }
}
for(const name of ["blur","pointerup","pointercancel"]) window.addEventListener(name,releaseJog);
document.addEventListener("visibilitychange",releaseJog);
document.addEventListener("keydown",e => {
  if (e.key === "Escape" && !e.repeat) {
    e.preventDefault();
    releaseJog();
    send({key:"stop"});
  }
});
el("language").addEventListener("submit",async event => {
  event.preventDefault();
  releaseJog();
  const text = el("words").value.trim();
  if (text && await send({text})) el("words").value="";
});

function markers() {
  const ctx = el("markers").getContext("2d");
  ctx.clearRect(0,0,480,360);
  if (!current || !el("show").checked) return;
  ctx.fillStyle="#111621";
  ctx.strokeStyle="#fff";
  ctx.textAlign="center";
  ctx.textBaseline="middle";
  ctx.font="bold 19px system-ui";
  const occupied=[];
  for (const [key,region] of Object.entries(current.regions)) {
    const [left,top,w] = region.box;
    const mid=left+w/2,y=Math.max(14,top-17);
    // Two tags may be vertically aligned after an item lands in a tray.
    const x=[0,-33,33,-66,66,-99,99].map(dx=>mid+dx).find(
      u=>u>=15 && u<=465 && occupied.every(([a,b])=>Math.abs(a-u)>30 || Math.abs(b-y)>26)
    ) ?? mid;
    occupied.push([x,y]);
    if (x!==mid) {
      ctx.beginPath();
      ctx.moveTo(x,y+12);
      ctx.lineTo(mid,top+3);
      ctx.stroke();
    }
    ctx.beginPath();
    ctx.roundRect(x-14,y-13,28,25,5);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle="#fff";
    ctx.fillText(key,x,y);
    ctx.fillStyle="#111621";
  }
}
el("show").addEventListener("change",markers);

function update(frame) {
  if (!connected || frozen!==frame.stopped || current?.model!==frame.model)
    notify(true,frame.stopped,frame.model);
  current=frame;
  lastContact=performance.now();
  for (const key of ["overhead","front","wrist"]) el(key).src="data:image/jpeg;base64,"+frame[key];
  markers();
  el("phase").textContent = labels[frame.phase] || frame.phase;
  el("model").textContent=frame.model ? "Qwen "+frame.model.toUpperCase() : "手动";
  el("turn").textContent=frame.latency===null ? "推理 —" : "推理 "+frame.latency+" ms";
  el("generation").textContent="指令版本 "+frame.epoch;
  el("sequence").textContent="帧 "+frame.seq;
  el("hz").textContent=frame.hz.toFixed(1)+" Hz";
  el("gap").textContent=frame.gap.toFixed(1)+" mm";
  el("ack").textContent=frame.input_ms===null ? "最近输入 —" : "最近输入到轮询 "+frame.input_ms+" ms";
  pose.forEach((node,i) => node.nodeValue=frame.pose[i].toFixed(1));
  const delta=JSON.stringify(frame.events);
  if (previousEvents!==delta && frame.events.length) {
    const lines=frame.events.map(([tick,kind,detail]) => {
      const row=document.createElement("li");
      const time=document.createElement("time");
      time.textContent="#"+tick;
      const action=document.createElement("b");
      action.textContent=labels[kind] || kind;
      const label=document.createElement("span");
      label.textContent=kind==="user" ? detail : (labels[detail] || detail);
      row.append(time,action,label);
      return row;
    });
    el("events").replaceChildren(...lines);
  } else if (previousEvents!==delta) {
    el("events").textContent="等候操作";
  }
  previousEvents=delta;
}

async function pull() {
  const t=performance.now();
  let wait=50;
  try {
    const resp=await fetch("/frame",{cache:"no-store",signal:AbortSignal.timeout(1400)});
    if (!resp.ok) throw Error("no frame");
    const frame=await resp.json();
    if (frame.seq!==current?.seq || !connected) update(frame);
    else if (performance.now()-lastContact>1500) throw Error("stalled");
  } catch {
    notify(false,true,null);
    wait=450;
  }
  setTimeout(pull,Math.max(12,wait-(performance.now()-t)));
}
notify(false,true,null);
pull();
