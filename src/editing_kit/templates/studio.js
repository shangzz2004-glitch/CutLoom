const byId = id => document.getElementById(id);
const stage = byId("stage");
const plans = JSON.parse(byId("plans").textContent);
let plan = plans.initial;
const tokens = structuredClone(plan.motion_tokens);
let timing = plan.timing;
let current = 0;
let animation = null;
let groups = [];
const clamp = (v, lo=0, hi=1) => Math.min(hi, Math.max(lo, v));

function svg(parent, tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  parent.appendChild(node);
  return node;
}
function curve(progress, [x1,y1,x2,y2]) {
  if (progress <= 0 || progress >= 1) return clamp(progress);
  const cubic = (t,a,b) => 3*(1-t)*(1-t)*t*a + 3*(1-t)*t*t*b + t*t*t;
  let lo = 0, hi = 1;
  for (let i=0; i<18; i++) {
    const mid = (lo+hi)/2;
    if (cubic(mid,x1,x2) < progress) lo = mid;
    else hi = mid;
  }
  return cubic((lo+hi)/2,y1,y2);
}
function line(parent, points, color) {
  return svg(parent, "polyline", {points:points.map(p=>p.join(",")).join(" "),
    fill:"none", stroke:color, "stroke-width":4, "stroke-linejoin":"round"});
}
function drawCell(group, e, body, accent) {
  const graphics = svg(group, "g", {"data-layer":"graphics"});
  if (e.arrow) {
    const [[x1,y1],[x,y]] = e.arrow;
    const angle = Math.atan2(y-y1,x-x1);
    line(graphics,e.arrow,accent);
    const wing = offset => [x-11*Math.cos(angle+offset), y-11*Math.sin(angle+offset)];
    line(graphics,[wing(.55),[x,y],wing(-.55)],accent);
    return;
  }
  if (e.structure) {
    const [cx,cy,r] = e.structure;
    svg(graphics,"rect",{x:cx-r,y:cy-r,width:2*r,height:2*r,rx:r/5,fill:"#242628",stroke:accent,"stroke-width":4});
    svg(graphics,"circle",{cx,cy,r:r*.56,fill:"none",stroke:accent,"stroke-width":3});
  }
  if (e.leader) line(graphics,e.leader,accent);
  const color = e.role === "body" ? body : accent;
  const rgb = color.slice(1).match(/../g).map(s=>parseInt(s,16));
  const dark = rgb[0]*.299+rgb[1]*.587+rgb[2]*.114 > 145;
  const rect = svg(graphics,"rect",{x:e.x,y:e.y,width:e.w,height:e.h,rx:12,
    fill:dark?"#202124":"#fafafa",stroke:color,"stroke-width":2});
  const shadow = plan.shadow;
  const theta = shadow.angle_deg*Math.PI/180;
  const alpha = Math.round(shadow.opacity*255).toString(16).padStart(2,"0");
  rect.style.filter = "drop-shadow("+Math.cos(theta)*shadow.distance_px+"px "+
    Math.sin(theta)*shadow.distance_px+"px 2px "+shadow.color+alpha+")";
  if (e.source_dot) {
    svg(graphics,"circle",{cx:e.x+e.pad+8,cy:e.y+e.h/2,r:6,fill:accent});
  }
  if (e.action_arrow) {
    const x = e.x+e.pad+6, y = e.y+e.h/2;
    line(graphics,[[x,y-8],[x+9,y],[x,y+8]],accent);
  }
  if (e.ratio !== undefined) {
    const bar = {x:e.x+e.pad,y:e.y+e.h-10,height:4,fill:accent};
    svg(graphics,"rect",{...bar,width:e.w-2*e.pad,opacity:.25});
    svg(graphics,"rect",{...bar,width:(e.w-2*e.pad)*e.ratio});
  }
  if (e.timeline_connector) line(graphics,e.timeline_connector,accent);
  if (e.milestone_dot) {
    const [cx,cy] = e.milestone_dot;
    svg(graphics,"circle",{cx,cy,r:e.last_node ? 9 : 6,fill:e.last_node ? accent : body});
  }
  if (e.quote_mark) {
    for (const dx of [0,9]) {
      const x = e.x+e.pad+dx, y = e.y+5;
      line(graphics,[[x+4,y],[x,y+5],[x,y+9]],accent);
    }
  }
  if (e.highlight_bar) {
    svg(graphics,"rect",{x:e.x+e.pad,y:e.y+5,width:e.w-2*e.pad,height:e.h-10,
      rx:8,fill:accent,opacity:.14});
  }
  if (e.axis_lines) e.axis_lines.forEach(points=>line(graphics,points,accent));
  if (e.focused) {
    rect.setAttribute("stroke",accent);
    rect.setAttribute("stroke-width",5);
    svg(graphics,"rect",{x:e.x,y:e.y,width:e.w,height:e.h,rx:12,fill:accent,opacity:.15});
  }
  if (e.verdict) {
    const pass = e.verdict === "pass";
    const cx = e.x+e.pad+18, cy = e.y+e.h/2, badge = pass ? "#207343" : "#af3636";
    svg(graphics,"circle",{cx,cy,r:18,fill:badge});
    if (pass) line(graphics,[[cx-9,cy],[cx-3,cy+6],[cx+9,cy-7]],"#fff");
    else {
      rect.setAttribute("stroke",badge);
      line(graphics,[[cx-7,cy-7],[cx+7,cy+7]],"#fff");
      line(graphics,[[cx-7,cy+7],[cx+7,cy-7]],"#fff");
    }
  }
  if (e.chapter_bar) {
    line(graphics,e.chapter_bar,accent);
    rect.setAttribute("rx",e.h/2);
  }
  const family = plan.font_roles[e.role === "body" ? "subtitle" : "emphasis"];
  const fallback = /Serif|衬线|宋体/i.test(family) ? "serif" : "sans-serif";
  const text = svg(group,"g",{"data-layer":"text","data-slot-id":e.id,
    "font-size":e.size,fill:color,"font-weight":e.role === "body" ? 500 : 700,
    "font-family":JSON.stringify(family.replace(/\.(otf|ttf|ttc)$/i,""))+", "+fallback});
  const lineHeight = e.size*1.32;
  const top = e.y + (e.h-e.lines.length*lineHeight)/2;
  const source = e.text.replace(/\r\n?/g,"\n");
  const term = e.highlight_term?.replace(/\r\n?/g,"\n");
  const mark = term ? source.indexOf(term) : -1;
  let offset = 0;
  e.lines.forEach((content,i)=>{
    const t = svg(text,"text",{x:e.centered ? e.x+e.w/2 : e.x+e.pad+(e.inset || 0),"text-anchor":e.centered ? "middle" : "start",y:top+i*lineHeight+e.size,"xml:space":"preserve"});
    t.textContent = content;
    const available = e.w-2*e.pad-(e.inset || 0);
    if (t.getComputedTextLength() > available) {
      t.setAttribute("lengthAdjust","spacingAndGlyphs");
      t.setAttribute("textLength",available);
    }
    if (mark >= 0 && content.length) {
      offset = source.indexOf(content,offset);
      const first = Math.max(0,mark-offset), last = Math.min(content.length,mark+term.length-offset);
      if (last > first) {
        const a = t.getStartPositionOfChar(first), b = t.getEndPositionOfChar(last-1);
        svg(graphics,"rect",{x:Math.min(a.x,b.x),y:top+i*lineHeight+e.size*.76,
          width:Math.abs(b.x-a.x),height:e.size*.28,rx:3,fill:accent,opacity:.38});
      }
      offset += content.length;
    }
  });
}
function mountPlatformOverlay() {
  const {width, height} = plan;
  const overlay = svg(stage,"g",{id:"platform-overlay","pointer-events":"none",visibility:"hidden"});
  function region(x, y, w, h, attrs) {
    svg(overlay,"rect",{x:x*width,y:y*height,width:w*width,height:h*height,...attrs});
  }
  const yellow = {fill:"#ffd45a","fill-opacity":.22};
  const safe = {fill:"none",stroke:"#64df91","stroke-dasharray":"12 9","stroke-width":3};
  if (height > width) {
    region(0,0,1,.08,{fill:"#ff80aa","fill-opacity":.22});
    region(.84,.42,.16,.40,yellow);
    region(0,.82,1,.18,yellow);
    region(.06,.57,.74,.21,safe);
  } else {
    region(0,0,1,.05,yellow);
    region(0,.95,1,.05,yellow);
    region(.04,.06,.92,.88,safe);
  }
}
function mount() {
  stage.replaceChildren();
  stage.setAttribute("viewBox",[0,0,plan.width,plan.height].join(" "));
  const body = plan.palette[0], accent = plan.palette.at(-1);
  const camera = svg(stage,"g",{id:"camera-layer"});
  groups = plan.elements.map(e=>{
    const g = svg(camera,"g",{"data-element":e.id});
    drawCell(g,e,body,accent);
    return g;
  });
  const {x,y,w,h} = plan.safe_area;
  svg(stage,"rect",{id:"safe",x,y,width:w,height:h,fill:"none",stroke:"#ff504e",
    "stroke-dasharray":"12 9","stroke-width":3});
  mountPlatformOverlay();
  byId("timeline").max = plan.frame_count-1;
}
function draw(frame) {
  current = clamp(frame,0,plan.frame_count-1);
  const rig = tokens.camera_rig;
  const active = rig?.enabled && byId("camera-rig").checked;
  const phase = active ? 2*Math.PI*current/(plan.fps*rig.idle_period_sec) : 0;
  const drift = active ? rig.idle_float_px*Math.sin(phase) : 0;
  const zoom = active ? 1+rig.drift_scale*current/Math.max(1,plan.frame_count-1) : 1;
  const x = (1-zoom)*plan.width/2, y = (1-zoom)*plan.height/2+drift;
  byId("camera-layer").setAttribute("transform", `translate(${x} ${y}) scale(${zoom})`);
  const depth = active ? drift*rig.parallax_depth : 0;
  const dim = tokens.dim_transition;
  plan.elements.forEach((e,i)=>{
    groups[i].children[0].setAttribute("transform", `translate(${depth} 0)`);
    const t = timing[e.id], age = current-t.appear_frame;
    const entering = age < 0 ? 0 : clamp(curve((age+1)/tokens.enter_frames,tokens.easing.enter));
    // Fade the spring displacement to zero by the end of the declared entrance.
    const slide = 12*(1-clamp(springValue(Math.max(0,age),plan.fps,tokens.spring),0,2))*(1-entering);
    const focus = t.dim_frame === undefined ? 0 :
      clamp(curve((current-t.dim_frame)/dim.duration_frames,tokens.easing.emphasis));
    const leaving = curve((current-t.exit_frame+1)/tokens.exit_frames,tokens.easing.exit);
    const scale = 1 + focus*(dim.scale-1);
    // Interpolate to the same centered and shifted rectangle checked by layout.py.
    const dx = e.dim_bounds ? focus*(e.dim_bounds.x - dim.scale*e.x) : 0;
    const dy = e.dim_bounds ? focus*(e.dim_bounds.y - dim.scale*e.y) : 0;
    groups[i].setAttribute("opacity",clamp(entering)*(1-clamp(leaving))*(1-focus*(1-dim.opacity)));
    groups[i].setAttribute("transform", "translate("+ dx+" "+
      (dy+slide)+") scale("+scale+")");
  });
  byId("safe").style.visibility = byId("bounds").checked ? "visible" : "hidden";
  byId("platform-overlay").style.visibility = byId("platform-ui").checked ? "visible" : "hidden";
  byId("timeline").value = Math.floor(current);
  byId("counter").textContent = Math.floor(current)+" / "+(plan.frame_count-1);
}
function pause() {
  cancelAnimationFrame(animation);
  animation = null;
  byId("play").textContent = "播放";
}
function cleanFrame(frame) {
  pause();
  document.body.classList.add("render");
  document.body.classList.remove("checker");
  draw(frame);
}
function frameAtSeconds(seconds) {
  const frame = seconds * plan.fps;
  const nearest = Math.round(frame);
  // Snap only round-trip arithmetic noise. Hosts may request real subframe times.
  const tolerance = Number.EPSILON * Math.max(1, Math.abs(frame));
  return Math.abs(frame-nearest) <= tolerance ? nearest : frame;
}
window.film = {
  get width(){return plan.width},get height(){return plan.height},get fps(){return plan.fps},
  get duration(){return plan.frame_count/plan.fps},get text_slots(){return plan.text_slots},
  frame(seconds){cleanFrame(frameAtSeconds(seconds))},seek(seconds){cleanFrame(frameAtSeconds(seconds))},
  renderFrame(frame){cleanFrame(frame)},ready:document.fonts.ready
};
function reschedule(candidate, stagger) {
  const updated = structuredClone(candidate.timing);
  let previous = 0;
  for (const [i,id] of candidate.element_ids.entries()) {
    const entry = updated[id];
    if (!entry.anchored) entry.appear_frame = i===0 ? 0 : previous+stagger;
    if (entry.appear_frame < previous) throw Error(id+" 起音倒挂，请减小错峰帧。");
    previous = entry.appear_frame;
  }
  let stable = previous+tokens.enter_frames;
  if (updated.premise && updated.conclusion) {
    updated.premise.dim_frame = updated.conclusion.appear_frame;
    stable = Math.max(stable,updated.premise.dim_frame+tokens.dim_transition.duration_frames);
  }
  const exit = updated[candidate.element_ids.at(-1)].exit_frame;
  if (exit-stable+1e-9 < tokens.min_read_sec*candidate.fps) throw Error("稳定阅读不足，请减小错峰帧。");
  return updated;
}
byId("variant").onchange = event=>{
  const candidate = plans[event.target.value];
  try {
    if (candidate.error) throw Error(candidate.error);
    timing = reschedule(candidate,tokens.stagger_frames);
    plan = candidate;
    byId("message").textContent = "";
    pause(); mount(); draw(current);
  } catch(error) {
    event.target.value = Object.keys(plans).find(k=>plans[k]===plan);
    byId("message").textContent = error.message;
  }
};
for (const key of ["mass","damping","stiffness","stagger"]) {
  const field = byId(key);
  if (key in springBounds) [field.min, field.max] = springBounds[key];
  field.value = key === "stagger" ? tokens.stagger_frames : tokens.spring[key];
  field.oninput = ()=>{
    const value = field.valueAsNumber;
    if (!field.validity.valid || !Number.isFinite(value)) return;
    try {
      if (key === "stagger") {
        timing = reschedule(plan,value);
        tokens.stagger_frames = value;
      } else tokens.spring[key] = value;
      byId("message").textContent = "";
      draw(current);
    } catch (error) {byId("message").textContent = error.message;}
  };
}
byId("play").onclick = ()=>{
  if (animation!==null) {pause();return;}
  const start = performance.now(), offset = current>=plan.frame_count-1 ? 0 : Math.floor(current);
  byId("play").textContent = "暂停";
  const tick = now=>{
    draw(offset+Math.floor((now-start)*plan.fps/1000));
    if (current>=plan.frame_count-1) pause();
    else animation=requestAnimationFrame(tick);
  };
  animation=requestAnimationFrame(tick);
};
byId("prev").onclick = ()=>{pause();draw(Math.floor(current)-1);};
byId("next").onclick = ()=>{pause();draw(Math.floor(current)+1);};
byId("timeline").oninput = event=>{pause();draw(Number(event.target.value));};
byId("camera-rig").onchange = ()=>draw(current);
byId("bounds").onchange = ()=>draw(current);
byId("platform-ui").onchange = ()=>draw(current);
byId("checker").onchange = event=>document.body.classList.toggle("checker",event.target.checked);
byId("copy").onclick = async()=>{
  const json = JSON.stringify({template_id:plan.template_id,props:plan.template_props,motion_tokens:tokens},null,2);
  try {
    await navigator.clipboard.writeText(json);
    byId("message").textContent = "已复制";
  } catch {
    const field = document.createElement("textarea");
    document.body.appendChild(field); field.value = json; field.select();
    const copied = document.execCommand("copy"); field.remove();
    byId("message").textContent = copied ? "已复制" : "浏览器未允许复制";
  }
};
mount();
if (new URLSearchParams(location.search).get("render")==="1") cleanFrame(0);
else draw(Math.min(...Object.values(timing).map(t=>t.exit_frame))-1);
