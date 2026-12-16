const byId = id => document.getElementById(id);
const stage = byId("stage");
const plans = JSON.parse(byId("plans").textContent);
let plan = plans.initial;
const tokens = structuredClone(plan.motion_tokens);
let timing = plan.timing;
let current = 0;
let animation = null;
let groups = [];
let sceneParts = new Map();
const clamp = (v, lo=0, hi=1) => Math.min(hi, Math.max(lo, v));
const sans = 'system-ui, "PingFang SC", "Microsoft YaHei", sans-serif';
const skins = {
  "cinema-enterprise": {radius:16, title:"#38BDF8", body:"#E2E8F0", accent:"#38BDF8",
    header:"#111E33", paper:"#0F1829", border:"#334155"},
  "editorial-terracotta": {radius:10, title:"#9A431E", body:"#1F2937", accent:"#C56A3C",
    header:"#F3E9D8", paper:"#FAF6F0", border:"#D6C7B2"},
  "poster-impeccable": {radius:8, title:"#FFFFFF", body:"#111827", accent:"#CC8800",
    header:"#C55221", paper:"#FFFBF5", border:"#111827"},
  "bento-modern": {radius:18, title:"#0F172A", body:"#334155", accent:"#3B82F6",
    header:"#FFF5E6", paper:"#FFFFFF", border:"#E2E8F0"},
  classic:null
};
const query = new URLSearchParams(location.search);
const requested = query.get("theme");
let theme = Object.hasOwn(skins, requested) ? requested : plan.theme;
byId("theme").value = theme;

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
function classicCard(graphics, e, color) {
  const rgb = color.slice(1).match(/../g).map(s=>parseInt(s,16));
  const dark = rgb[0]*.299+rgb[1]*.587+rgb[2]*.114 > 145;
  const rect = svg(graphics,"rect",{x:e.x,y:e.y,width:e.w,height:e.h,rx:12,
    fill:dark?"#202124":"#fafafa",stroke:color,"stroke-width":2});
  const shadow = plan.shadow;
  const theta = shadow.angle_deg*Math.PI/180;
  const alpha = Math.round(shadow.opacity*255).toString(16).padStart(2,"0");
  rect.style.filter = "drop-shadow("+Math.cos(theta)*shadow.distance_px+"px "+
    Math.sin(theta)*shadow.distance_px+"px 2px "+shadow.color+alpha+")";
  return rect;
}
function gradient(graphics, id, coords, start, end) {
  const defs = svg(graphics,"defs",{});
  const paint = svg(defs,"linearGradient",{id,gradientUnits:"userSpaceOnUse",...coords});
  svg(paint,"stop",{offset:0,"stop-color":start});
  svg(paint,"stop",{offset:1,"stop-color":end});
  return "url(#"+id+")";
}
function themedCard(graphics, e, skin, heading) {
  const {x,y,w,h} = e;
  const box = {x,y,width:w,height:h,rx:skin.radius};
  let fill = heading ? skin.header : skin.paper;
  const cinema = theme === "cinema-enterprise";
  const poster = theme === "poster-impeccable";
  if (cinema) {
    fill = gradient(graphics,"surface-"+e.id,{x1:x,y1:y,x2:x+w,y2:y+h},
      fill, heading ? "#0B1322" : "#0A101D");
  }
  if (poster) svg(graphics,"rect",{...box,x:x+6,y:y+6,fill:skin.border});
  const rect = svg(graphics,"rect",{...box,fill,
    stroke:cinema && heading ? skin.accent : skin.border,
    "stroke-opacity":cinema && heading ? .45 : 1,"stroke-width":poster ? 3 : 1.5});
  if (cinema) {
    svg(graphics,"rect",{x:x+16,y:y+1,width:w-32,height:1,fill:"#E0F2FE",opacity:.58});
    if (heading) svg(graphics,"rect",{x:x+3,y:y+10,width:5,height:h-20,rx:2.5,fill:skin.accent});
    else svg(graphics,"rect",{x:x+w-26,y:y+8,width:14,height:3,rx:1.5,fill:skin.accent,opacity:.65});
  } else if (theme === "editorial-terracotta") {
    rect.style.filter = "drop-shadow(0px 3px 4px #68533B26)";
    const rule = heading ? {x:x+10,y:y+1,width:w-20,height:4} : {x:x+2,y:y+10,width:3,height:h-20};
    svg(graphics,"rect",{...rule,fill:skin.accent});
  } else if (theme === "bento-modern") {
    rect.style.filter = "drop-shadow(0px 2px 2px #243B5312) drop-shadow(0px 5px 5px #243B531C)";
    if (heading) {
      svg(graphics,"rect",{x:x+18,y:y+1,width:w-36,height:4,rx:2,fill:"#FAD4C0"});
      svg(graphics,"rect",{x:x+5,y:y+h/2-12,width:6,height:24,rx:3,fill:"#80A1C1"});
    }
  }
  return rect;
}
function flowPaint(graphics, e, coords, accent) {
  return theme === "cinema-enterprise"
    ? gradient(graphics,"flow-"+e.id,coords,accent,"#0C5CAB") : accent;
}
function drawCell(group, e, body, accent) {
  const graphics = svg(group, "g", {"data-layer":"graphics"});
  const skin = skins[theme];
  if (e.arrow) {
    const [[x1,y1],[x,y]] = e.arrow;
    const angle = Math.atan2(y-y1,x-x1);
    const paint = flowPaint(graphics,e,{x1,y1,x2:x,y2:y},accent);
    if (theme === "cinema-enterprise") {
      svg(graphics,"circle",{cx:x1,cy:y1,r:7,fill:accent,opacity:.18});
      svg(graphics,"circle",{cx:x1,cy:y1,r:3,fill:accent});
    }
    line(graphics,e.arrow,paint);
    const wing = offset => [x-11*Math.cos(angle+offset), y-11*Math.sin(angle+offset)];
    line(graphics,[wing(.55),[x,y],wing(-.55)],paint);
    return;
  }
  if (e.structure) {
    const [cx,cy,r] = e.structure;
    svg(graphics,"rect",{x:cx-r,y:cy-r,width:2*r,height:2*r,rx:r/5,fill:skin?.paper || "#242628",stroke:accent,"stroke-width":4});
    svg(graphics,"circle",{cx,cy,r:r*.56,fill:"none",stroke:accent,"stroke-width":3});
  }
  if (e.leader) line(graphics,e.leader,accent);
  const heading = e.role !== "body" || (skin && e.focused);
  const color = heading ? (skin?.title || accent) : body;
  const rect = skin ? themedCard(graphics,e,skin,heading) : classicCard(graphics,e,color);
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
    const width = (e.w-2*e.pad)*e.ratio;
    const fill = flowPaint(graphics,e,{x1:bar.x,y1:bar.y,x2:bar.x+width,y2:bar.y},accent);
    svg(graphics,"rect",{...bar,width,fill});
  }
  if (e.timeline_connector) line(graphics,e.timeline_connector,accent);
  if (e.milestone_dot) {
    const [cx,cy] = e.milestone_dot;
    if (theme === "cinema-enterprise") svg(graphics,"circle",{cx,cy,r:13,fill:accent,opacity:.20});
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
    if (!skin) {
      rect.setAttribute("stroke",accent);
      rect.setAttribute("stroke-width",5);
    }
    svg(graphics,"rect",{x:e.x,y:e.y,width:e.w,height:e.h,rx:skin?.radius || 12,fill:accent,opacity:.15});
  }
  if (e.verdict) {
    const pass = e.verdict === "pass";
    const cx = e.x+e.pad+18, cy = e.y+e.h/2, badge = pass ? "#207343" : "#af3636";
    svg(graphics,"circle",{cx,cy,r:18,fill:badge});
    if (pass) line(graphics,[[cx-9,cy],[cx-3,cy+6],[cx+9,cy-7]],"#fff");
    else {
      if (!skin) rect.setAttribute("stroke",badge);
      line(graphics,[[cx-7,cy-7],[cx+7,cy+7]],"#fff");
      line(graphics,[[cx-7,cy+7],[cx+7,cy-7]],"#fff");
    }
  }
  if (e.chapter_bar) {
    line(graphics,e.chapter_bar,accent);
    if (!skin) rect.setAttribute("rx",e.h/2);
  }
  const family = plan.font_roles[e.role === "body" ? "subtitle" : "emphasis"];
  const fallback = /Serif|衬线|宋体/i.test(family) ? "serif" : "sans-serif";
  const classicFamily = JSON.stringify(family.replace(/\.(otf|ttf|ttc)$/i,""))+", "+fallback;
  const themedFamily = theme === "editorial-terracotta" && heading
    ? '"Songti SC", "Noto Serif CJK SC", SimSun, serif' : sans;
  const text = svg(group,"g",{"data-layer":"text","data-slot-id":e.id,
    "font-size":e.size,fill:color,"font-weight":e.role === "body" ? 500 : 700,
    "font-family":skin ? themedFamily : classicFamily});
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
const platformSelect = byId("platform-target");
const platformToggle = byId("platform-ui");
platformToggle.checked = Boolean(platformSelect.value);
function defaultPlatform() {
  return plan.height > plan.width ? "douyin" : "landscape_standard";
}
function drawPlatformOverlay(overlay) {
  overlay.replaceChildren();
  const target = platformSelect.value || defaultPlatform();
  const {aspect:[aw, ah], regions} = platformGuides[target];
  byId("platform-aspect").textContent = platformToggle.checked && plan.width*ah !== plan.height*aw
    ? `当前画布与该平台的 ${aw}:${ah} 画幅不符` : "";
  for (const [name, [x, y, w, h]] of Object.entries(regions)) {
    if (!w || !h) continue;
    const attrs = name === "subtitle_band"
      ? {fill:"none",stroke:"#64df91","stroke-dasharray":"12 9","stroke-width":3}
      : {fill:name === "top_avoid" ? "#ff80aa" : "#ffd45a","fill-opacity":.22};
    svg(overlay, "rect", {"data-region":name, x:x*plan.width, y:y*plan.height,
      width:w*plan.width, height:h*plan.height, ...attrs});
  }
}
function mount() {
  stage.replaceChildren();
  sceneParts = new Map();
  stage.setAttribute("viewBox",[0,0,plan.width,plan.height].join(" "));
  stage.setAttribute("data-theme",theme);
  stage.setAttribute("data-view",query.get("view") || "both");
  const skin = skins[theme];
  const body = skin?.body || plan.palette[0], accent = skin?.accent || plan.palette.at(-1);
  const camera = svg(stage,"g",{id:"camera-layer"});
  if (typeof spatialScenes !== "undefined" && spatialScenes[plan.template_id]) {
    const scene = spatialLayout(plan);
    const graphics = svg(camera,"g",{"data-layer":"graphics",transform:scene.transform});
    graphics.innerHTML = scene.markup;
    for (const part of graphics.querySelectorAll("[data-scene-element]")) {
      const id = part.getAttribute("data-scene-element");
      if (!sceneParts.has(id)) sceneParts.set(id, []);
      sceneParts.get(id).push(part);
    }
    stage.setAttribute("data-anchors",JSON.stringify(scene.anchors));
    const layer = svg(camera,"g",{"data-layer":"text"});
    groups = plan.elements.map((e,i)=>{
      const b = scene.boxes[i];
      const g = svg(layer,"g",{"data-element":e.id,"data-slot-id":e.id});
      const accent = theme === "classic" ? plan.palette.at(-1) : skin.accent;
      const color = e.mono && theme !== "cinema-enterprise" ? accent : e.color;
      const t = svg(g,"text",{x:e.centered ? b.x+b.w/2 : b.x, y:b.y+b.size,
        "font-size":b.size,"font-weight":e.weight,fill:color,"letter-spacing":e.mono ? b.size*.16 : 0,
        "font-family":e.mono ? "ui-monospace, monospace" :
          theme==="editorial-terracotta" ? '"Songti SC", serif' : sans,
        "text-anchor":e.centered ? "middle" : "start"});
      const lines = b.lines || [e.text];
      lines.forEach((content, i) => {
        const line = lines.length === 1 ? t : svg(t, "tspan", {
          x:b.x, y:b.y+b.size*(1+i*1.32)
        });
        line.textContent = content;
        if (line.getComputedTextLength() > b.w) {
          line.setAttribute("textLength",b.w);
          line.setAttribute("lengthAdjust","spacingAndGlyphs");
        }
      });
      return g;
    });
  } else groups = plan.elements.map(e=>{
    const g = svg(camera,"g",{"data-element":e.id});
    drawCell(g,e,body,accent);
    return g;
  });
  const {x,y,w,h} = plan.safe_area;
  svg(stage,"rect",{id:"safe",x,y,width:w,height:h,fill:"none",stroke:"#ff504e",
    "stroke-dasharray":"12 9","stroke-width":3});
  drawPlatformOverlay(svg(stage,"g",{id:"platform-overlay","pointer-events":"none",visibility:"hidden"}));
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
    if (!("anchor" in e)) groups[i].children[0].setAttribute("transform", `translate(${depth} 0)`);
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
    const opacity = clamp(entering)*(1-clamp(leaving))*(1-focus*(1-dim.opacity));
    groups[i].setAttribute("opacity",opacity);
    for (const part of sceneParts.get(e.id) || []) part.setAttribute("opacity",opacity);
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
byId("theme").onchange = event=>{
  theme = event.target.value;
  mount();
  draw(current);
};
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
platformSelect.onchange = ()=>{
  platformToggle.checked = Boolean(platformSelect.value);
  drawPlatformOverlay(byId("platform-overlay"));
  draw(current);
};
platformToggle.onchange = ()=>{
  platformSelect.value = platformToggle.checked ? (platformSelect.value || defaultPlatform()) : "";
  platformSelect.onchange();
};
byId("checker").onchange = event=>document.body.classList.toggle("checker",event.target.checked);
byId("copy").onclick = async()=>{
  const json = JSON.stringify({template_id:plan.template_id,props:plan.template_props,motion_tokens:tokens,theme},null,2);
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
if (query.get("render")==="1") cleanFrame(0);
else draw(Math.min(...Object.values(timing).map(t=>t.exit_frame))-1);
