// Projected glass, metal and light in the 1920 × 1080 design frame.
const D2R = Math.PI/180;
const V = {
  add:(a,b)=>[a[0]+b[0],a[1]+b[1],a[2]+b[2]], sub:(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]],
  mul:(a,s)=>[a[0]*s,a[1]*s,a[2]*s], dot:(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],
  cross:(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]],
  norm:(a)=>{const l=Math.hypot(a[0],a[1],a[2])||1;return [a[0]/l,a[1]/l,a[2]/l]},
};
const f1 = n => (Math.round(n*10)/10).toString();
const ctr = pts => { const c=[0,0,0]; pts.forEach(p=>{c[0]+=p[0];c[1]+=p[1];c[2]+=p[2]}); return V.mul(c,1/pts.length); };
const pathOf = (pts, close=true) => pts.map((p,i)=>(i?'L':'M')+f1(p[0])+' '+f1(p[1])).join('')+(close?'Z':'');

function hex(h){h=h.replace('#','');return [parseInt(h.slice(0,2),16),parseInt(h.slice(2,4),16),parseInt(h.slice(4,6),16)]}
function mix(a,b,t){const A=hex(a),B=hex(b);t=Math.max(0,Math.min(1,t));
  return 'rgb('+A.map((v,i)=>Math.round(v+(B[i]-v)*t)).join(',')+')'}

function camera(o){
  const yw=o.yaw*D2R, pt=o.pitch*D2R, cyw=Math.cos(yw), syw=Math.sin(yw), cp=Math.cos(pt), sp=Math.sin(pt);
  const t=o.target, D=o.dist, f=o.f;
  const P = p => { const x=p[0]-t[0], y=p[1]-t[1], z=p[2]-t[2];
    const x1=x*cyw-z*syw, z1=x*syw+z*cyw, y2=y*cp+z1*sp, z2=-y*sp+z1*cp, zc=z2+D;
    return [o.cx+f*x1/zc, o.cy-f*y2/zc, zc]; };
  const U = (sx,sy,zc) => { const x1=(sx-o.cx)*zc/f, y2=-(sy-o.cy)*zc/f, z2=zc-D;
    const y=y2*cp-z2*sp, z1=y2*sp+z2*cp; return [x1*cyw+z1*syw+t[0], y+t[1], -x1*syw+z1*cyw+t[2]]; };
  const pos=[t[0]-D*cp*syw, t[1]+D*sp, t[2]-D*cp*cyw];
  const right=[cyw,0,-syw], fwd=[syw,0,cyw], toward=[-syw,0,-cyw];
  // key light: upper-left-front relative to the lens (same for every master)
  const L = V.norm(V.add(V.add(V.mul(right,-.62),[0,.72,0]),V.mul(toward,.36)));
  return {P,U,pos,right,fwd,toward,L,o};
}

/* ---------- geometry ---------- */
function rrect(w,d,r,seg=10){ const pts=[];
  const cs=[[w/2-r,d/2-r,0],[-w/2+r,d/2-r,90],[-w/2+r,-d/2+r,180],[w/2-r,-d/2+r,270]];
  for(const [cx,cz,a0] of cs) for(let i=0;i<=seg;i++){const a=(a0+90*i/seg)*D2R; pts.push([cx+r*Math.cos(a),cz+r*Math.sin(a)]);}
  return pts; }
function circle(r,n=120){ const pts=[]; for(let i=0;i<n;i++){const a=i/n*Math.PI*2; pts.push([r*Math.cos(a),r*Math.sin(a)]);} return pts; }
const atY = (pts2,y,ox=0,oz=0) => pts2.map(([x,z])=>[x+ox,y,z+oz]);

function prism(cap,e){ const n=cap.length, cap2=cap.map(p=>V.add(p,e));
  const c=ctr(cap), mid=V.add(c,V.mul(e,.5)); const sides=[];
  for(let i=0;i<n;i++){ const a=cap[i], b=cap[(i+1)%n]; const q=[a,b,cap2[(i+1)%n],cap2[i]];
    let nn=V.norm(V.cross(V.sub(b,a),e)); const fc=ctr(q); if(V.dot(nn,V.sub(fc,mid))<0) nn=V.mul(nn,-1);
    sides.push({q,n:nn,c:fc,i}); }
  return {cap,cap2,capN:V.norm(V.mul(e,-1)),capC:c,sides,e}; }

/* ---------- svg builder ---------- */
class Svg{
  constructor(id){this.id=id;this.d=[];this.b=[];this.k=0;this.cache={};}
  uid(p){return this.id+'-'+p+(this.k++)}
  stops(s){return s.map(x=>`<stop offset="${x[0]}" stop-color="${x[1]}" stop-opacity="${x[2]??1}"/>`).join('')}
  lin(s,a='x1="0" y1="0" x2="0" y2="1"'){const id=this.uid('l');this.d.push(`<linearGradient id="${id}" ${a}>${this.stops(s)}</linearGradient>`);return `url(#${id})`}
  rad(s,a=''){const id=this.uid('r');this.d.push(`<radialGradient id="${id}" ${a}>${this.stops(s)}</radialGradient>`);return `url(#${id})`}
  blur(sd){ if(this.cache['b'+sd]) return this.cache['b'+sd]; const id=this.uid('b');
    this.d.push(`<filter id="${id}" x="-60%" y="-60%" width="220%" height="220%" color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="${sd}"/></filter>`);
    return this.cache['b'+sd]=`url(#${id})`; }
  clip(d){const id=this.uid('c');this.d.push(`<clipPath id="${id}"><path d="${d}"/></clipPath>`);return `url(#${id})`}
  mask(inner){const id=this.uid('m');this.d.push(`<mask id="${id}" maskUnits="userSpaceOnUse" x="0" y="0" width="1920" height="1080">${inner}</mask>`);return `url(#${id})`}
  // Only renderer-owned element IDs enter the SVG. User copy stays in native slots.
  begin(id){this.add(`<g data-scene-element="${id}">`)}
  end(){this.add('</g>')}
  add(s){this.b.push(s)}
  html(){return `<defs>${this.d.join('')}</defs>${this.b.join('')}`}
}

/* ---------- shared renderers ---------- */
function drawSides(S,cam,pr,st){
  const vis=pr.sides.filter(s=>V.dot(s.n,V.sub(cam.pos,s.c))>0).sort((a,b)=>cam.P(b.c)[2]-cam.P(a.c)[2]);
  let union='';
  for(const s of vis){ const t=Math.max(0,V.dot(s.n,cam.L)); const col=mix(st.dark,st.lit,Math.pow(t,st.gamma||.9));
    const d=pathOf(s.q.map(cam.P)); union+=d;
    S.add(`<path d="${d}" fill="${col}" stroke="${col}" stroke-width=".9" stroke-linejoin="round"/>`); }
  if(union){
    // vertical falloff + refractive inner glow on the band
    S.add(`<path d="${union}" fill="${S.lin([[0,'#000',0],[1,'#000',st.falloff??.38]])}"/>`);
    if(st.inner) S.add(`<path d="${union}" fill="${S.lin(st.inner)}" style="mix-blend-mode:screen"/>`);
  }
  // bottom refractive edge
  if(st.bottom) for(const s of vis){ const a=cam.P(s.q[3]), b=cam.P(s.q[2]);
    S.add(`<line x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}" stroke="${st.bottom}" stroke-width="1.2" stroke-linecap="round"/>`); }
  return vis;
}
function capPath(cam,pr){return pathOf(pr.cap.map(cam.P))}
function drawRim(S,cam,vis,alpha,w=1.4){ // 1px specular bevel on visible cap edges, intensity by light
  for(const s of vis){ const t=Math.max(0,V.dot(s.n,cam.L)); const a=cam.P(s.q[0]), b=cam.P(s.q[1]);
    const op=alpha*(.28+.72*Math.pow(t,.8));
    S.add(`<line x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}" stroke="#fff" stroke-opacity="${op.toFixed(3)}" stroke-width="${w}" stroke-linecap="round"/>`); } }
function groundShadow(S,cam,pts3,{y=0,off=[0,0],blur=20,op=.5,scale=1}){
  const c=ctr(pts3); const p=pts3.map(q=>cam.P([c[0]+(q[0]-c[0])*scale+off[0], y, c[2]+(q[2]-c[2])*scale+off[1]]));
  S.add(`<path d="${pathOf(p)}" fill="#000" opacity="${op}" filter="${S.blur(blur)}"/>`); }
function background(S,glow,tint=.0){
  S.add(`<rect width="1920" height="1080" fill="${S.rad([[0,'#13213A'],[.38,'#0A1324'],[.75,'#050A14'],[1,'#02040A']],`gradientUnits="userSpaceOnUse" cx="${glow[0]}" cy="${glow[1]}" r="1250"`)}"/>`);
  S.add(`<rect width="1920" height="1080" fill="${S.rad([[0,'#38BDF8',.10+tint],[1,'#38BDF8',0]],`gradientUnits="userSpaceOnUse" cx="${glow[0]}" cy="${glow[1]-80}" r="620"`)}"/>`); }
function floorGrid(S,cam,{y=0,x0,x1,z0,z1,step,fade,fadeR,alpha=.16}){
  let d=''; for(let x=x0;x<=x1;x+=step){const a=cam.P([x,y,z0]),b=cam.P([x,y,z1]); d+=`M${f1(a[0])} ${f1(a[1])}L${f1(b[0])} ${f1(b[1])}`;}
  for(let z=z0;z<=z1;z+=step){const a=cam.P([x0,y,z]),b=cam.P([x1,y,z]); d+=`M${f1(a[0])} ${f1(a[1])}L${f1(b[0])} ${f1(b[1])}`;}
  const m=S.mask(`<rect width="1920" height="1080" fill="${S.rad([[0,'#fff'],[.55,'#fff',.55],[1,'#fff',0]],`gradientUnits="userSpaceOnUse" cx="${fade[0]}" cy="${fade[1]}" r="${fadeR}"`)}"/>`);
  S.add(`<g mask="${m}"><path d="${d}" stroke="#7DD3FC" stroke-opacity="${alpha}" stroke-width="1" fill="none"/></g>`); }
function finish(S,{vig=.72}={}){
  // cinematic vignette + film grain + precision crop marks / rulers
  S.add(`<rect width="1920" height="1080" fill="${S.rad([[0,'#000',0],[.62,'#000',.08],[1,'#000',vig]],`gradientUnits="userSpaceOnUse" cx="960" cy="560" r="1180"`)}"/>`);
  const g=S.uid('g'); S.d.push(`<filter id="${g}" x="0" y="0" width="100%" height="100%"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="7" stitchTiles="stitch"/><feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 .55 0"/></filter>`);
  S.add(`<rect width="1920" height="1080" filter="url(#${g})" opacity=".07" style="mix-blend-mode:overlay"/>`);
  let t=''; for(let x=120;x<=1800;x+=24){const big=(x-120)%240===0; t+=`M${x} ${1080-48}v${big?-12:-6}`;}
  S.add(`<path d="${t}" stroke="#94A3B8" stroke-opacity=".16" stroke-width="1"/>`);
  const c=(x,y,dx,dy)=>`M${x} ${y+dy*22}V${y}H${x+dx*22}`;
  S.add(`<path d="${c(96,54,1,1)+c(1824,54,-1,1)+c(96,1026,1,-1)+c(1824,1026,-1,-1)}" stroke="#BAE6FD" stroke-opacity=".28" stroke-width="1.2" fill="none"/>`); }
function glowLine(S,a,b,{w=2,col='#E0F6FF',op=.95,halo=.22,grad=null}){
  const d=`M${f1(a[0])} ${f1(a[1])}L${f1(b[0])} ${f1(b[1])}`; const st=grad||col;
  S.add(`<path d="${d}" stroke="${st}" stroke-width="${w*14}" stroke-opacity="${halo*.45}" filter="${S.blur(10)}" stroke-linecap="round"/>`);
  S.add(`<path d="${d}" stroke="${st}" stroke-width="${w*4}" stroke-opacity="${halo*1.2}" filter="${S.blur(2.5)}" stroke-linecap="round"/>`);
  S.add(`<path d="${d}" stroke="${st}" stroke-width="${w}" stroke-opacity="${op}" stroke-linecap="round"/>`); }
function ringAt(S,cam,c,r,y,{col='#7DD3FC',op=.9,w=1.4,glow=true,dash=null}){
  const d=pathOf(atY(circle(r,96),y,c[0],c[2]).map(cam.P));
  if(glow) S.add(`<path d="${d}" fill="none" stroke="${col}" stroke-width="${w*6}" stroke-opacity="${op*.35}" filter="${S.blur(5)}"/>`);
  S.add(`<path d="${d}" fill="none" stroke="${col}" stroke-width="${w}" stroke-opacity="${op}" ${dash?`stroke-dasharray="${dash}"`:''}/>`); return d; }
function pool(S,cam,c,r,y,col,op){
  const p=atY(circle(r,72),y,c[0],c[2]).map(cam.P); const xs=p.map(q=>q[0]), ys=p.map(q=>q[1]);
  const cx=(Math.min(...xs)+Math.max(...xs))/2, cy=(Math.min(...ys)+Math.max(...ys))/2;
  S.add(`<ellipse cx="${f1(cx)}" cy="${f1(cy)}" rx="${f1((Math.max(...xs)-Math.min(...xs))/2)}" ry="${f1((Math.max(...ys)-Math.min(...ys))/2)}" fill="${S.rad([[0,col,op],[.45,col,op*.35],[1,col,0]])}"/>`); }
function tablet(cam,center,w,h,t,tilt,r=22){
  // glass module that faces the lens: front face is the cap, thickness extrudes backwards
  const a=tilt*D2R, up=[0,1,0], n=V.add(V.mul(cam.toward,Math.cos(a)),V.mul(up,Math.sin(a))), u=V.add(V.mul(up,Math.cos(a)),V.mul(cam.fwd,Math.sin(a)));
  const cap=rrect(w,h,r,8).map(([x,y])=>V.add(V.add(center,V.mul(cam.right,x)),V.mul(u,y)));
  return prism(cap,V.mul(n,-t)); }
function bbox(pts){const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);return {x:Math.min(...xs),y:Math.min(...ys),X:Math.max(...xs),Y:Math.max(...ys)}}

/* =====================================================================
   01 · iso_glass_stack
   ===================================================================== */
function glassStack({layers}){
  const S=new Svg('s1'), A={};
  const cam=camera({yaw:38,pitch:25,dist:3000,f:2150,cx:720,cy:668,target:[0,330,0]});
  background(S,[740,660]);
  floorGrid(S,cam,{x0:-1800,x1:1800,z0:-1300,z1:1900,step:110,fade:[740,880],fadeR:840,alpha:.14});
  const H=48, count=layers.length;
  const LAY=layers.map((_, i) => ({w:560-84*i/(count-1), y:30+588*i/(count-1)}));
  const TONE=[
    {lit:'#1C2E46',dark:'#060B14',a:.13,rim:.48,bot:'rgba(125,211,252,.22)'},
    {lit:'#1E3858',dark:'#07101D',a:.17,rim:.58,bot:'rgba(125,211,252,.30)'},
    {lit:'#22486E',dark:'#091628',a:.22,rim:.70,bot:'rgba(125,211,252,.40)'},
    {lit:'#2B6690',dark:'#0B1E35',a:.30,rim:.92,bot:'rgba(186,230,253,.62)'},
  ];
  const prs=LAY.map(l=>prism(atY(rrect(l.w,l.w,58),l.y+H),[0,-H,0]));
  // ambient + contact shadow on the floor
  groundShadow(S,cam,prs[0].cap2,{off:[70,90],blur:70,op:.62,scale:1.12});
  groundShadow(S,cam,prs[0].cap2,{off:[14,20],blur:18,op:.78,scale:.99});
  pool(S,cam,[0,0,0],260,1,'#38BDF8',.20);
  const beam=(y0,y1,fade=false)=>{const a=cam.P([0,y0,0]),b=cam.P([0,y1,0]);
    const g=fade?S.lin([[0,'#E0F6FF',1],[1,'#38BDF8',0]],`gradientUnits="userSpaceOnUse" x1="0" y1="${f1(a[1])}" x2="0" y2="${f1(b[1])}"`):null;
    glowLine(S,a,b,{w:2.2,grad:g,halo:.28}); };
  beam(0,LAY[0].y);
  prs.forEach((pr,k)=>{
    S.begin(`layers-${k}-number`);
    const T=TONE[Math.round(3*k/(count-1))], top=LAY[k].y+H;
    const vis=drawSides(S,cam,pr,{lit:T.lit,dark:T.dark,bottom:T.bot,falloff:.32,
      inner:[[0,'#38BDF8',0],[.7,'#38BDF8',0],[1,'#7DD3FC',.10+k*.04]]});
    const d=capPath(cam,pr), clip=S.clip(d);
    S.add(`<path d="${d}" fill="#08101E" fill-opacity=".8"/>`);
    S.add(`<path d="${d}" fill="${S.lin([[0,'#BAE6FD',T.a+.06],[.45,'#38BDF8',T.a*.55],[1,'#0B1220',.5]],'x1="0" y1="0" x2="1" y2="1"')}"/>`);
    // wafer micro-grid + inset bevel
    let g=''; const w=LAY[k].w;
    for(let x=-w/2+48;x<w/2;x+=48){const a=cam.P([x,top,-w/2]),b=cam.P([x,top,w/2]); g+=`M${f1(a[0])} ${f1(a[1])}L${f1(b[0])} ${f1(b[1])}`;}
    for(let z=-w/2+48;z<w/2;z+=48){const a=cam.P([-w/2,top,z]),b=cam.P([w/2,top,z]); g+=`M${f1(a[0])} ${f1(a[1])}L${f1(b[0])} ${f1(b[1])}`;}
    S.add(`<g clip-path="${clip}"><path d="${g}" stroke="#BAE6FD" stroke-opacity="${.035+k*.012}" stroke-width="1" fill="none"/>`);
    // ambient occlusion from the wafer above
    if(k<count-1) groundShadow(S,cam,prs[k+1].cap2,{y:top,off:[22,30],blur:26,op:.55,scale:1.02});
    // diagonal specular sheen
    const bb=bbox(pr.cap.map(cam.P));
    S.add(`<rect x="${f1(bb.x)}" y="${f1(bb.y)}" width="${f1(bb.X-bb.x)}" height="${f1(bb.Y-bb.y)}" fill="${S.lin([[0,'#fff',0],[.30,'#fff',0],[.40,'#fff',.07+k*.02],[.52,'#fff',0],[1,'#fff',0]],'x1="0" y1="0" x2="1" y2=".7"')}"/></g>`);
    S.add(`<path d="${pathOf(atY(rrect(w-44,w-44,38),top).map(cam.P))}" fill="none" stroke="#BAE6FD" stroke-opacity="${.10+k*.05}" stroke-width="1"/>`);
    S.add(`<path d="${d}" fill="none" stroke="#fff" stroke-opacity=".10" stroke-width="1"/>`);
    drawRim(S,cam,vis,T.rim);
    // beam penetration rings
    ringAt(S,cam,[0,0,0],44,top+.5,{op:.55+k*.13,w:1.4});
    ringAt(S,cam,[0,0,0],108,top+.5,{op:.22+k*.06,w:1,glow:false,dash:'2 7'});
    const c=cam.P([0,top,0]);
    S.add(`<circle cx="${f1(c[0])}" cy="${f1(c[1])}" r="18" fill="#7DD3FC" opacity=".5" filter="${S.blur(8)}"/><circle cx="${f1(c[0])}" cy="${f1(c[1])}" r="3.2" fill="#F0FAFF"/>`);
    if(k<count-1) beam(top,LAY[k+1].y); else beam(top,top+190,true);
    // label anchor = right-most point of the top face
    S.end();
    const pp=pr.cap.map(cam.P); A['L'+(k+1)]=pp.reduce((m,p)=>p[0]>m[0]?p:m);
  });
  // precision leader lines → text column (labels spread to a min pitch, elbowed leaders)
  const TX=1300, NX=1262, GAP=150;
  const order=LAY.map((_,i)=>count-i);
  const ys=order.map(k=>A['L'+k][1]); const mean=ys.reduce((a,b)=>a+b)/count;
  const ly=ys.slice(); for(let i=1;i<count;i++) ly[i]=Math.max(ly[i],ly[i-1]+GAP);
  const sh=mean-ly.reduce((a,b)=>a+b)/count; for(let i=0;i<count;i++) ly[i]+=sh;
  order.forEach((k,i)=>{ const a=A['L'+k], hot=k===count, y=Math.abs(ly[i]-a[1])<3?a[1]:ly[i], ex=NX-70;
    S.begin(`layers-${k-1}-number`);
    S.add(`<path d="M${f1(a[0]+8)} ${f1(a[1])}H${f1(ex-Math.abs(y-a[1])*.6)}L${ex} ${f1(y)}H${NX}" fill="none" stroke="#BAE6FD" stroke-opacity="${hot?.72:.4}" stroke-width="1.1"/>`);
    S.add(`<circle cx="${f1(a[0])}" cy="${f1(a[1])}" r="5.5" fill="#070D19" stroke="#7DD3FC" stroke-width="1.4"/>`);
    S.add(`<circle cx="${NX}" cy="${f1(y)}" r="10" fill="#38BDF8" opacity="${hot?.6:.3}" filter="${S.blur(5)}"/><circle cx="${NX}" cy="${f1(y)}" r="3.8" fill="${hot?'#F0FAFF':'#7DD3FC'}"/>`);
    S.end();
    A['L'+k]={x:TX,y:y-50}; });
  finish(S); return {S,A};
}

/* =====================================================================
   02 · spatial_metric_pillars
   ===================================================================== */
function metricPillars({pillars}){
  const S=new Svg('s2'), A={};
  const cam=camera({yaw:-30,pitch:15,dist:3200,f:2300,cx:1210,cy:672,target:[0,260,0]});
  background(S,[1340,620],.02);
  // horizon haze
  const hz=cam.P([0,0,5200]);
  S.add(`<rect x="0" y="${f1(hz[1]-160)}" width="1920" height="320" fill="${S.lin([[0,'#38BDF8',0],[.5,'#38BDF8',.05],[1,'#38BDF8',0]])}"/>`);
  floorGrid(S,cam,{x0:-2400,x1:2400,z0:-1100,z1:3600,step:120,fade:[1240,840],fadeR:900,alpha:.15});
  const VAL=pillars.map(p=>p.value), maximum=Math.max(...VAL);
  const hero=pillars.findIndex(p=>p.highlight);
  const HMAX=700, W=Math.min(160, 640/(VAL.length-1));
  const P=VAL.map((v,i)=>({x:-600+i*1200/(VAL.length-1),z:0,h:HMAX*(v/maximum)}));
  const STY=[
    {lit:'#2A3950',dark:'#0A111D',top:['#43546E','#263349'],rim:.45},
    {lit:'#2E4562',dark:'#0B1424',top:['#4D6584','#2A3B55'],rim:.52},
    {lit:'#33557A',dark:'#0C192C',top:['#5A7B9F','#2F4766'],rim:.6},
    {lit:'#386894',dark:'#0D1F37',top:['#6B93BB','#35587D'],rim:.7},
  ];
  // light pool for the hero pillar
  S.begin(`pillar-${hero}-value`);
  pool(S,cam,[P[hero].x,0,P[hero].z],420,0,'#38BDF8',.30);
  S.end();
  const prs=P.map(p=>prism(atY(rrect(W,W,8,4),p.h,p.x,p.z),[0,-p.h,0]));
  // floor reflections (mirrored volumes, masked falloff)
  prs.forEach((pr,i)=>{ const hot=i===hero; const p=P[i];
    S.begin(`pillar-${i}-value`);
    const mir=prism(atY(rrect(W,W,8,4),-p.h,p.x,p.z),[0,p.h,0]);
    const b0=cam.P([p.x,0,p.z]), b1=cam.P([p.x,-p.h,p.z]);
    const m=S.mask(`<rect width="1920" height="1080" fill="${S.lin([[0,'#fff',hot?.34:.20],[.42,'#fff',0]],`gradientUnits="userSpaceOnUse" x1="0" y1="${f1(b0[1]-30)}" x2="0" y2="${f1(b1[1])}"`)}"/>`);
    const s=hot?{lit:'#7DD3FC',dark:'#0E4A6E'}:STY[Math.min(3,Math.floor(4*i/(VAL.length-1)))];
    let g=''; for(const sd of mir.sides){ if(V.dot(sd.n,V.sub(cam.pos,sd.c))<=0) continue;
      const t=Math.max(0,V.dot(sd.n,cam.L)); const col=mix(s.dark,s.lit,t); g+=`<path d="${pathOf(sd.q.map(cam.P))}" fill="${col}" stroke="${col}" stroke-width=".9"/>`; }
    S.add(`<g mask="${m}" filter="${S.blur(1.2)}">${g}</g>`);
    S.end();
  });
  // contact + ambient shadows
  prs.forEach((pr,i)=>{ S.begin(`pillar-${i}-value`); groundShadow(S,cam,pr.cap2,{y:0,off:[60,70],blur:34,op:.55,scale:1.25});
    groundShadow(S,cam,pr.cap2,{y:0,off:[6,8],blur:8,op:.75,scale:1.02}); S.end(); });
  // pillars (back → front)
  prs.forEach((pr,i)=>{ const p=P[i], hot=i===hero;
    S.begin(`pillar-${i}-value`);
    if(!hot){ const s=STY[Math.min(3,Math.floor(4*i/(VAL.length-1)))]; const vis=drawSides(S,cam,pr,{lit:s.lit,dark:s.dark,falloff:.42,gamma:1.1,bottom:'rgba(148,163,184,.10)'});
      const d=capPath(cam,pr); S.add(`<path d="${d}" fill="${S.lin([[0,s.top[0]],[1,s.top[1]]],'x1="0" y1="0" x2="1" y2="1"')}"/>`);
      S.add(`<path d="${d}" fill="none" stroke="#fff" stroke-opacity=".12" stroke-width="1"/>`); drawRim(S,cam,vis,s.rim);
    } else {
      // hero crystal: translucent ice volume, rising inner light, bright crown
      const top=cam.P([p.x,p.h,p.z]);
      S.add(`<ellipse cx="${f1(top[0])}" cy="${f1(top[1]+180)}" rx="260" ry="420" fill="${S.rad([[0,'#38BDF8',.20],[1,'#38BDF8',0]])}"/>`);
      const vis=drawSides(S,cam,pr,{lit:'#5CC6F2',dark:'#0C3A5A',gamma:.8,falloff:.10,bottom:'rgba(224,246,255,.8)',
        inner:[[0,'#E0F6FF',.55],[.18,'#7DD3FC',.18],[.65,'#38BDF8',.05],[1,'#38BDF8',.22]]});
      // vertical inner core streaks
      for(const fx of [-.18,.22]){ const a=cam.P([p.x+fx*W,p.h-6,p.z-W/2-0.5]), b=cam.P([p.x+fx*W,6,p.z-W/2-0.5]);
        S.add(`<line x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}" stroke="${S.lin([[0,'#fff',.7],[1,'#fff',0]],`gradientUnits="userSpaceOnUse" x1="0" y1="${f1(a[1])}" x2="0" y2="${f1(b[1])}"`)}" stroke-width="1.2"/>`); }
      const d=capPath(cam,pr);
      S.add(`<path d="${d}" fill="${S.lin([[0,'#FFFFFF'],[.5,'#BAE6FD'],[1,'#5CC6F2']],'x1="0" y1="0" x2="1" y2="1"')}"/>`);
      S.add(`<path d="${d}" fill="#E0F6FF" opacity=".9" filter="${S.blur(14)}" style="mix-blend-mode:screen"/>`);
      drawRim(S,cam,vis,1,1.6);
      // light shaft above crown
      const sh=cam.P([p.x,p.h+380,p.z]);
      S.add(`<path d="M${f1(top[0]-60)} ${f1(top[1])}L${f1(sh[0]-14)} ${f1(sh[1])}H${f1(sh[0]+14)}L${f1(top[0]+60)} ${f1(top[1])}Z" fill="${S.lin([[0,'#38BDF8',0],[1,'#7DD3FC',.16]])}" filter="${S.blur(10)}"/>`);
    }
    S.end();
    const tp=cam.P([p.x,p.h,p.z]); A['V'+(i+1)]={x:tp[0],y:tp[1]-(hot?96:74)};
    const fb=cam.P([p.x,0,p.z-W/2]); A['C'+(i+1)]={x:fb[0],y:fb[1]+38};
  });
  // floating frosted KPI module
  S.begin("kpi-label");
  const zc=2850, ctrW=cam.U(448,590,zc), w=584*zc/2300, h=360*zc/2300;
  const tb=tablet(cam,ctrW,w,h,14,5,28);
  groundShadow(S,cam,tb.cap,{y:0,off:[40,60],blur:60,op:.45,scale:1});
  const tvis=drawSides(S,cam,tb,{lit:'#4F6E91',dark:'#0B1424',falloff:.1,bottom:'rgba(125,211,252,.25)'});
  const fd=capPath(cam,tb), fbb=bbox(tb.cap.map(cam.P));
  S.add(`<path d="${fd}" fill="#0A1322" fill-opacity=".8"/>`);
  S.add(`<path d="${fd}" fill="${S.lin([[0,'#2A4565',.62],[.5,'#132238',.55],[1,'#0B1424',.75]],'x1="0" y1="0" x2=".6" y2="1"')}"/>`);
  S.add(`<g clip-path="${S.clip(fd)}"><rect x="${f1(fbb.x)}" y="${f1(fbb.y)}" width="${f1(fbb.X-fbb.x)}" height="${f1(fbb.Y-fbb.y)}" fill="${S.lin([[0,'#fff',0],[.25,'#fff',.07],[.33,'#fff',0]],'x1="0" y1="0" x2="1" y2=".5"')}"/>
    <ellipse cx="${f1(fbb.x+40)}" cy="${f1(fbb.y)}" rx="300" ry="160" fill="${S.rad([[0,'#7DD3FC',.18],[1,'#7DD3FC',0]])}"/></g>`);
  S.add(`<path d="${fd}" fill="none" stroke="#fff" stroke-opacity=".16" stroke-width="1"/>`);
  drawRim(S,cam,tvis,.85);
  // hairline divider inside card
  S.add(`<path d="M${f1(fbb.x+52)} ${f1(fbb.y+246)}H${f1(fbb.X-52)}" stroke="#94A3B8" stroke-opacity=".18" stroke-width="1"/>`);
  S.end();
  A.KPI={x:fbb.x+52,y:fbb.y+44};
  finish(S); return {S,A};
}

/* =====================================================================
   03 · spatial_hub_compass
   ===================================================================== */
const MARK_L=[[14,22.5],[14.4,20.6],[15.5,19.5],[17.6,19],[31.5,19],[26,45],[17.6,45],[15.5,44.5],[14.4,43.4],[14,41.5]];
const MARK_R=[[38,19],[46.4,19],[48.5,19.5],[49.6,20.6],[50,22.5],[50,41.5],[49.6,43.4],[48.5,44.5],[46.4,45],[32.5,45]];
function hubCompass(){
  const S=new Svg('s3'), A={};
  const cam=camera({yaw:0,pitch:33,dist:3000,f:2350,cx:960,cy:660,target:[0,120,0]});
  background(S,[960,640],.03);
  floorGrid(S,cam,{x0:-2000,x1:2000,z0:-1300,z1:2400,step:120,fade:[960,720],fadeR:980,alpha:.10});
  // floor survey rings
  for(const [r,op,dash] of [[700,.16,'3 9'],[880,.10,'1 12'],[1060,.07,null]]) ringAt(S,cam,[0,0,0],r,0,{op,w:1,glow:false,dash});
  const R=520, BT=44;
  const base=prism(atY(circle(R,160),BT),[0,-BT,0]);
  groundShadow(S,cam,base.cap2,{off:[50,80],blur:60,op:.7,scale:1.06});
  groundShadow(S,cam,base.cap2,{off:[8,12],blur:12,op:.8,scale:1.0});
  const bvis=drawSides(S,cam,base,{lit:'#5A6D88',dark:'#060A12',gamma:1.1,falloff:.4,bottom:'rgba(125,211,252,.28)',
    inner:[[0,'#fff',.0],[.15,'#BAE6FD',.10],[.3,'#fff',0]]});
  const bd=capPath(cam,base), bclip=S.clip(bd), bb=bbox(base.cap.map(cam.P));
  S.add(`<path d="${bd}" fill="${S.rad([[0,'#1E2D45'],[.65,'#111C30'],[1,'#0C1424']])}"/>`);
  // brushed-metal anisotropic sheen
  S.add(`<g clip-path="${bclip}"><rect x="${f1(bb.x)}" y="${f1(bb.y)}" width="${f1(bb.X-bb.x)}" height="${f1(bb.Y-bb.y)}" fill="${S.lin([[0,'#fff',0],[.28,'#fff',.05],[.36,'#fff',0],[.62,'#fff',0],[.72,'#BAE6FD',.04],[.8,'#fff',0]],'x1="0" y1="0" x2="1" y2="0"')}"/></g>`);
  // precision engraving: rings, ticks, axes
  for(const [r,op,dash] of [[500,.30,null],[456,.16,'2 6'],[360,.12,null],[250,.10,'1 8']]) ringAt(S,cam,[0,0,0],r,BT+.3,{op,w:1,glow:false,dash});
  let tk=''; for(let i=0;i<180;i++){ const a=i/180*Math.PI*2, big=i%15===0, r0=big?474:488, r1=big?512:504;
    const p0=cam.P([r0*Math.cos(a),BT+.3,r0*Math.sin(a)]), p1=cam.P([r1*Math.cos(a),BT+.3,r1*Math.sin(a)]);
    tk+=`M${f1(p0[0])} ${f1(p0[1])}L${f1(p1[0])} ${f1(p1[1])}`; }
  S.add(`<path d="${tk}" stroke="#BAE6FD" stroke-opacity=".34" stroke-width="1"/>`);
  let ax=''; for(const a of [45,135,225,315]){ const r=a*D2R; const p0=cam.P([240*Math.cos(r),BT+.3,240*Math.sin(r)]), p1=cam.P([456*Math.cos(r),BT+.3,456*Math.sin(r)]); ax+=`M${f1(p0[0])} ${f1(p0[1])}L${f1(p1[0])} ${f1(p1[1])}`; }
  S.add(`<path d="${ax}" stroke="#7DD3FC" stroke-opacity=".22" stroke-width="1" stroke-dasharray="4 6"/>`);
  S.add(`<path d="${bd}" fill="none" stroke="#fff" stroke-opacity=".12"/>`); drawRim(S,cam,bvis,1,1.8);

  // modules (facing the lens) — positioned in world, back pair higher & deeper
  const MODS=[{id:'M1',p:[-650,300,340],ang:135},{id:'M2',p:[650,300,340],ang:45},{id:'M3',p:[700,96,-210],ang:-35},{id:'M4',p:[-700,96,-210],ang:-145}];
  const MW=440, MH=228;
  const core={y0:110,h:48,r:190};
  const rail=(m,front)=>{ S.begin(`nodes-${Number(m.id.slice(1))-1}-number`); const ang=Math.atan2(m.p[2],m.p[0]);
    const p0=[core.r*Math.cos(ang),core.y0+core.h/2,core.r*Math.sin(ang)];
    const end=V.add(m.p,[-Math.sign(m.p[0])*MW/2,-MH/2+34,0]);
    const p1=V.add(p0,[Math.cos(ang)*170,90,Math.sin(ang)*170]), p2=V.add(end,[-Math.sign(m.p[0])*170,-30,0]);
    const pts=[]; for(let i=0;i<=60;i++){const t=i/60,u=1-t; pts.push(cam.P([0,1,2].map(j=>u*u*u*p0[j]+3*u*u*t*p1[j]+3*u*t*t*p2[j]+t*t*t*end[j])));}
    const d=pathOf(pts,false), a=pts[0], b=pts[60];
    const g=S.lin([[0,'#7DD3FC',.25],[.45,'#E0F6FF',.95],[1,'#7DD3FC',.75]],`gradientUnits="userSpaceOnUse" x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}"`);
    S.add(`<path d="${d}" fill="none" stroke="#38BDF8" stroke-width="22" stroke-opacity=".10" filter="${S.blur(9)}" stroke-linecap="round"/>`);
    S.add(`<path d="${d}" fill="none" stroke="${g}" stroke-width="5" stroke-opacity=".35" filter="${S.blur(2)}" stroke-linecap="round"/>`);
    S.add(`<path d="${d}" fill="none" stroke="${g}" stroke-width="${front?2:1.6}" stroke-linecap="round"/>`);
    for(const ti of [24,44]){const q=pts[ti]; S.add(`<circle cx="${f1(q[0])}" cy="${f1(q[1])}" r="11" fill="#38BDF8" opacity=".45" filter="${S.blur(5)}"/><circle cx="${f1(q[0])}" cy="${f1(q[1])}" r="2.8" fill="#F0FAFF"/>`);}
    S.add(`<circle cx="${f1(b[0])}" cy="${f1(b[1])}" r="5" fill="#070D19" stroke="#BAE6FD" stroke-width="1.5"/>`);
    S.end();
  };
  const drawMod=(m)=>{ const tb=tablet(cam,m.p,MW,MH,18,9,26);
    const gy=Math.hypot(m.p[0],m.p[2])<R?BT:0;
    groundShadow(S,cam,tb.cap.map(q=>[q[0],gy,q[2]]),{y:gy,off:[30,40],blur:34,op:.55,scale:1.05});
    return ()=>{
      S.begin(`nodes-${Number(m.id.slice(1))-1}-number`);
      const vis=drawSides(S,cam,tb,{lit:'#56789C',dark:'#0B1424',falloff:.1,bottom:'rgba(125,211,252,.3)'});
      const d=capPath(cam,tb), b=bbox(tb.cap.map(cam.P));
      S.add(`<path d="${d}" fill="#0A1322" fill-opacity=".86"/>`);
      S.add(`<path d="${d}" fill="${S.lin([[0,'#2B4767',.7],[.55,'#14243B',.55],[1,'#0C1526',.7]],'x1="0" y1="0" x2=".5" y2="1"')}"/>`);
      S.add(`<g clip-path="${S.clip(d)}"><rect x="${f1(b.x)}" y="${f1(b.y)}" width="${f1(b.X-b.x)}" height="${f1(b.Y-b.y)}" fill="${S.lin([[0,'#fff',0],[.3,'#fff',.06],[.38,'#fff',0]],'x1="0" y1="0" x2="1" y2=".6"')}"/></g>`);
      S.add(`<path d="${d}" fill="none" stroke="#fff" stroke-opacity=".14"/>`); drawRim(S,cam,vis,.9);
      const k=(b.X-b.x)/440; // text scale follows perspective
      S.add(`<path d="M${f1(b.x+34*k)} ${f1(b.y+44*k)}v${f1(146*k)}" stroke="#38BDF8" stroke-width="${f1(2.4*k)}" stroke-opacity=".9" stroke-linecap="round"/>`);
      S.end();
      A[m.id]={x:b.x+62*k,y:b.y+46*k,s:k};
    }; };
  const back=MODS.filter(m=>m.p[2]>0), fr=MODS.filter(m=>m.p[2]<0);
  const backDraw=back.map(drawMod);
  back.forEach(m=>rail(m,false)); backDraw.forEach(fn=>fn());

  S.begin("core-label");
  // core: floating optical disc
  pool(S,cam,[0,0,0],360,BT+.5,'#38BDF8',.42);
  groundShadow(S,cam,atY(circle(core.r,72),0),{y:BT+.5,off:[34,46],blur:28,op:.75,scale:1.04});
  const cpr=prism(atY(circle(core.r,140),core.y0+core.h),[0,-core.h,0]);
  // levitation column
  const c0=cam.P([0,BT,0]), c1=cam.P([0,core.y0,0]);
  S.add(`<path d="M${f1(c0[0]-130)} ${f1(c0[1])}L${f1(c1[0]-100)} ${f1(c1[1])}H${f1(c1[0]+100)}L${f1(c0[0]+130)} ${f1(c0[1])}Z" fill="${S.lin([[0,'#38BDF8',.16],[1,'#38BDF8',.02]])}" filter="${S.blur(12)}"/>`);
  const cvis=drawSides(S,cam,cpr,{lit:'#4AA3D4',dark:'#0A2238',gamma:.9,falloff:.25,bottom:'rgba(224,246,255,.85)',
    inner:[[0,'#BAE6FD',.25],[.5,'#38BDF8',.04],[1,'#7DD3FC',.30]]});
  const cd=capPath(cam,cpr), cbb=bbox(cpr.cap.map(cam.P)), ct=core.y0+core.h;
  S.add(`<path d="${cd}" fill="#071222"/>`);
  S.add(`<path d="${cd}" fill="${S.rad([[0,'#7DD3FC',.30],[.6,'#1B4A70',.35],[1,'#0B1220',.2]],'cx=".5" cy=".55" r=".6"')}"/>`);
  for(const [r,op,dash] of [[172,.55,null],[140,.25,'2 6'],[96,.18,null]]) ringAt(S,cam,[0,0,0],r,ct+.3,{op,w:1,glow:false,dash});
  // engraved CutLoom mark on the core
  const ms=3.1, M=pts=>pts.map(([x,y])=>cam.P([(x-32)*ms,ct+.4,-(y-32)*ms]));
  S.add(`<path d="${pathOf(M(MARK_L))}" fill="#38BDF8" fill-opacity=".22" stroke="#38BDF8" stroke-width="1.6"/>`);
  S.add(`<path d="${pathOf(M(MARK_R))}" fill="#F8FAFC" fill-opacity=".94"/>`);
  const sw=1.4; S.add(`<path d="${pathOf(M([[35.5+sw,12.5],[28.5+sw,51.5],[28.5-sw,51.5],[35.5-sw,12.5]]))}" fill="#7DD3FC"/>`);
  S.add(`<path d="${pathOf(M([[35.5,12.5],[28.5,51.5]]),false)}" stroke="#38BDF8" stroke-width="10" stroke-opacity=".35" filter="${S.blur(5)}"/>`);
  S.add(`<g clip-path="${S.clip(cd)}"><rect x="${f1(cbb.x)}" y="${f1(cbb.y)}" width="${f1(cbb.X-cbb.x)}" height="${f1(cbb.Y-cbb.y)}" fill="${S.lin([[0,'#fff',0],[.3,'#fff',0],[.4,'#fff',.12],[.5,'#fff',0]],'x1="0" y1="0" x2="1" y2=".55"')}"/></g>`);
  S.add(`<path d="${cd}" fill="none" stroke="#E0F6FF" stroke-opacity=".35" stroke-width="1"/>`); drawRim(S,cam,cvis,1,1.6);
  const tc=cam.P([0,ct,core.r]); A.CORE={x:tc[0],y:tc[1]-112};

  S.end();
  const frDraw=fr.map(drawMod);
  fr.forEach(m=>rail(m,true)); frDraw.forEach(fn=>fn());
  finish(S); return {S,A};
}

const spatialScenes = {iso_glass_stack:glassStack, spatial_metric_pillars:metricPillars,
  spatial_hub_compass:hubCompass};

function spatialLayout(plan) {
  const {S, A} = spatialScenes[plan.template_id](plan.template_props);
  const scale = Math.min(plan.width / 1920, plan.height / 1080);
  const left = (plan.width-1920*scale)/2, top = (plan.height-1080*scale)/2;
  const boxes = plan.elements.map(e => {
    const anchor = e.anchor ? A[e.anchor] : {x:0, y:0};
    const factor = (anchor.s || 1)*scale;
    const x = left+anchor.x*scale+e.dx*factor, y = top+anchor.y*scale+e.dy*factor;
    const w = e.width*factor;
    return {x:e.centered ? x-w/2 : x, y, w, h:e.size*1.32*factor, size:e.size*factor};
  });
  // A tall pillar at the left can share the subtitle's baseline. Wrap the copy
  // in the space before the chart while keeping its projected values in place.
  if (plan.template_id === "spatial_metric_pillars") {
    const index = plan.elements.findIndex(e => e.id === "subtitle");
    const subtitle = boxes[index];
    const values = boxes.filter((_, i) => /^V\d+$/.test(plan.elements[i].anchor));
    const overlaps = values.some(b => b.y < subtitle.y + subtitle.h &&
      b.y + b.h > subtitle.y && b.x < subtitle.x + subtitle.w);
    if (overlaps) {
      subtitle.w = Math.min(subtitle.w, ...values.map(b => b.x-subtitle.x-28*scale));
      const lines = [""];
      let used = 0;
      for (const char of plan.elements[index].text) {
        const advance = subtitle.size*(char.codePointAt(0) < 128 ? 0.74 : 1.05);
        if (used + advance > subtitle.w && lines.at(-1)) {
          lines.push("");
          used = 0;
        }
        lines[lines.length-1] += char;
        used += advance;
      }
      subtitle.lines = lines;
      subtitle.h = lines.length * subtitle.size * 1.32;
    }
  }
  return {markup:S.html(), boxes, anchors:A, transform:`translate(${left} ${top}) scale(${scale})`};
}
