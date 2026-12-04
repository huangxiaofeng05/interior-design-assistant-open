// The editor and CAD writer share the image's normalized coordinate system.
const ns = 'http://www.w3.org/2000/svg';
const groups = ['zones', 'routes', 'outlines','furniture'];
const words = {zones:'功能区',routes:'动线',outlines:'现状轮廓',furniture:'家具',calibration:'尺寸校准'};
const palette = {zones:'#236365', routes:'#b76327', outlines:'#485995', furniture:'#708444',calibration:'#a03367'};
Object.assign(words,{entry:'入口与直通道',fixed:'固定障碍',rect:'矩形家具'});
Object.assign(palette,{entry:'#25656e',fixed:'#81502b',rect:palette.furniture,fail:'#af3925',pass:'#187454',review:'#94611e'});
const empty = () => ({zones:[],routes:[],outlines:[],furniture:[],calibration:null});
const asDraft = value => Object.assign(empty(), copyGeometry(value || {}));
export function uid() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2,'0')).join('');
}
export function copyGeometry(value) {
  return JSON.parse(JSON.stringify(value));
}
const el = (tag, txt, cls) => {
  const node = document.createElement(tag);
  if (txt) node.textContent = txt;
  if (cls) node.className = cls;
  return node;
};
function btn(text, click) {
  const b = el('button',text);
  b.type = 'button'; b.onclick = click; return b;
}
function svg(tag, attrs) {
  const e = document.createElementNS(ns,tag);
  for (const [key,val] of Object.entries(attrs)) e.setAttribute(key,val);
  return e;
}
function installStyles() {
  if (document.getElementById('annotation-styles')) return;
  const style = el('style');
  style.id = 'annotation-styles';
  style.textContent = `
 .ae-dialog{width:min(1180px,96vw);max-height:92dvh;border:1px solid #c7d1c9;border-radius:14px;padding:0;background:#fafbf7;color:#193139;font:14px/1.45 "Microsoft YaHei",sans-serif;box-shadow:0 26px 100px #14232f44}
 .ae-dialog::backdrop{background:#15242f9c}.ae-dialog *{box-sizing:border-box}.ae-dialog header,.ae-dialog footer,.ae-tools,.ae-items>div,.ae-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
 .ae-dialog header,.ae-dialog footer{padding:14px 20px;justify-content:space-between;background:#fafbf7}.ae-dialog header{border-bottom:1px solid #d2d9d5}.ae-dialog footer{border-top:1px solid #d2d9d5;position:sticky;bottom:0;z-index:2}.ae-dialog h2{font-size:20px;margin:0;font-weight:650}.ae-dialog h3{font-size:14px;margin:4px 0}
 .ae-dialog button,.ae-dialog input{background:white;color:inherit;border:1px solid #b8c8c3;border-radius:6px;padding:8px 10px;font:inherit}.ae-dialog button{cursor:pointer}.ae-dialog button:disabled{opacity:.5;cursor:default}.ae-dialog button[aria-pressed="true"],.ae-dialog .ae-primary{background:#1d5356;border-color:#1d5356;color:white}
 .ae-body{display:grid;grid-template-columns:minmax(0,1fr) 270px;gap:16px;padding:16px}.ae-stage{min-width:0}.ae-side{background:white;border:1px solid #d7dfdb;border-radius:8px;padding:12px;align-self:start;max-height:56vh;overflow-y:auto}
 .ae-tools{margin-bottom:10px}.ae-hint{min-height:20px;margin:8px 0;color:#36585c}.ae-error{color:#983d2d}.ae-surface{position:relative;border:1px solid #c3cdca;background:#edf0ec;border-radius:7px;overflow:hidden;display:grid;place-items:center}
 .ae-surface svg{display:block;width:100%;height:clamp(290px,54vh,640px);user-select:none}.ae-stage .ae-surface svg{touch-action:none;cursor:crosshair}.ae-items{margin:8px 0}.ae-items>div{flex-wrap:nowrap;margin-bottom:7px}.ae-items input[type=checkbox]{flex:none;width:16px;height:16px}.ae-items input[type=text]{min-width:0;width:100%;padding:6px}.ae-items small{color:#69817d;white-space:nowrap}
 .ae-group{border:1px solid #d6dfda;border-radius:6px;padding:10px}.ae-group label{display:block;padding:4px}.ae-status{min-height:20px;color:#4c6760;margin:6px 0}.ae-error{color:#983d2d}.ae-mini{font-size:12px;color:#62736e}.ae-tools button,.ae-dialog .ae-actions button{font-size:13px}
 @media(max-width:740px){.ae-body{grid-template-columns:1fr;padding:9px}.ae-side{max-height:36vh}.ae-surface svg{height:38vh}.ae-dialog{width:98vw;max-height:96dvh}.ae-dialog header,.ae-dialog footer{padding:10px}}
 `;
  document.head.append(style);
}
function frame(host, url) {
  const root = svg('svg',{viewBox:'0 0 1000 700',role:'img','aria-label':'底图和标注','preserveAspectRatio':'xMidYMid meet'});
  const base = svg('image',{x:0,y:0,width:1000,height:700,href:url,preserveAspectRatio:'none'});
  const art = svg('g',{});
  root.append(base,art); host.replaceChildren(root);
  const img = new Image(); img.src = url;
  return {root,art,ready:img.decode().then(()=>{
    if(!img.naturalWidth || !img.naturalHeight) throw Error('底图预览无法打开。');
    root.setAttribute('viewBox',`0 0 ${img.naturalWidth} ${img.naturalHeight}`);
    base.setAttribute('width',img.naturalWidth);base.setAttribute('height',img.naturalHeight);
    return {width:img.naturalWidth,height:img.naturalHeight};
  })};
}
function paint(art,size,state,pending=[],mode='',selected=null) {
  art.replaceChildren();
  if (!size) return;
  const {width:w,height:h}=size;
  const unit=Math.max(w/1050,h/640);
  function shape(kind,points,name,opts={}) {
    if(!points?.length) return;
    const coords=points.map(([x,y])=>[x*w,y*h]);
    const closed=!opts.pending && ['zones','outlines','furniture','fixed'].includes(kind);
    const color=palette[kind];
    const p=svg(closed?'polygon':'polyline',{points:coords.map(c=>c.join(',')).join(' '),fill:closed?color:'none','fill-opacity':kind==='zones'?.15:.025,stroke:color,'stroke-width':opts.selected?4:2.5,'vector-effect':'non-scaling-stroke','stroke-linejoin':'round','stroke-linecap':'round'});
    if (kind==='calibration' || opts.pending) p.setAttribute('stroke-dasharray','5 4');
    art.append(p);
    if(kind==='routes' && coords.length>1 && !opts.pending) {
      const [a,b]=coords.slice(-2);
      const angle=Math.atan2(b[1]-a[1],b[0]-a[0]); const size=10*unit;
      art.append(svg('polyline',{points:[-.6,.6].map(v=>[b[0]-size*Math.cos(angle+v),b[1]-size*Math.sin(angle+v)]).reduce((a,v,i)=>i?[...a,b,v]:[v],[]).map(v=>v.join(',')).join(' '),fill:'none',stroke:color,'stroke-width':2,'vector-effect':'non-scaling-stroke'}));
    }
    if (opts.pending || opts.selected || kind==='calibration') coords.forEach(([cx,cy])=>art.append(svg('circle',{cx,cy,r:4*unit,fill:color,stroke:'white','stroke-width':unit})));
    if (!name) return;
    let x=coords[0][0], y=coords[0][1];
    if (kind==='zones'||kind==='furniture') {x=coords.reduce((s,c)=>s+c[0],0)/coords.length;y=coords.reduce((s,c)=>s+c[1],0)/coords.length;}
    const t=svg('text',{x,y:y-5*unit,fill:color,'font-size':15*unit,'font-family':'Microsoft YaHei,sans-serif','font-weight':650,'paint-order':'stroke','stroke':'white','stroke-width':3*unit,'text-anchor':kind==='zones'?'middle':'start'});
    t.textContent=name; art.append(t);
  }
  groups.forEach(k=>(state[k]||[]).forEach(i=>shape(k,i.points,i.name,{selected:i.id===selected})));
  if(state.entry){
    const [hinge,tip,side,end]=state.entry.points;
    shape('entry',[hinge,tip],'门铰 · 关闭门扇');
    shape('entry',[side,end],'通道尽端');
  }
  (state.fixed||state.entry?.fixed||[]).forEach(i=>shape('fixed',i.points,i.name));
  for(const row of state.entryChecks||[]) if(row.points?.length)
    shape(row.status,row.points,row.width_mm==null?'碰撞门位':'最窄截面 '+row.section_mm.toFixed(1)+' mm');
  if (state.calibration) shape('calibration',state.calibration.points,`${state.calibration.mm} mm`);
  if(mode) shape(mode,pending,'',{pending:true});
}
export function renderOverlay(host, {imageUrl, annotations}) {
  installStyles(); const wrap=el('div',null,'ae-surface');host.replaceChildren(wrap);
  if(!imageUrl) {wrap.textContent='请先上传底图';return;}
  const view=frame(wrap,imageUrl);
  view.ready.then(s=>paint(view.art,s,asDraft(annotations))).catch(()=>{wrap.textContent='无法显示底图预览';});
}
export function openAnnotator({imageUrl,annotations,onAuto,onEntryCheck,scope='base'}) {
  installStyles();
  const state=asDraft(annotations), approved=new Set(), checked=new Set();
  const optionScope=scope==='option';
  const editable=optionScope?['zones','routes','furniture','fixed']:['zones','routes','outlines'];
  state.fixed=state.entry?.fixed||[];
  function clearCheck(){state.entryChecks=[];report.textContent='';}
  let mode='zones', pending=[], size=null,editing=null,busy=false,resolve;
  const finished=new Promise(r=>resolve=r);
  const d=el('dialog',null,'ae-dialog'), header=el('header'), body=el('div',null,'ae-body'),side=el('aside',null,'ae-side');
  const stage=el('div',null,'ae-stage'), tools=el('div',null,'ae-tools'), surface=el('div',null,'ae-surface'),hint=el('p',null,'ae-hint'),foot=el('footer');
  const items=el('div',null,'ae-items'), status=el('p',null,'ae-status'),actions=el('div',null,'ae-actions');
  const msg=(s,e=false)=>{status.textContent=s;status.classList.toggle('ae-error',e);};
  const name=el('input');name.type='text';name.maxLength=60;name.placeholder='分区或动线名称';name.setAttribute('aria-label','标注名称');
  const ref=el('input');ref.type='number';ref.min='1';ref.max='1000000';ref.step='any';ref.placeholder='参照线实际长度（mm）';ref.setAttribute('aria-label','输入已知毫米尺寸');
  const inputs=el('div',null,'ae-actions');inputs.append(name,ref);
  const report=el('p',null,'ae-status');report.setAttribute('aria-live','polite');
  function dimensionInput(label,value){
    const wrapper=el('label',label+' '),input=el('input');
    input.type='number';input.min='0.01';input.step='any';input.style.width='88px';input.value=value??'';
    wrapper.append(input);inputs.append(wrapper);return input;
  }
  const target=dimensionInput('净宽目标 mm',state.entry?.target),thickness=dimensionInput('门扇厚 mm',state.entry?.thickness);
  function syncEntry(){
    if(!state.entry)return true;
    if(!(target.valueAsNumber>0 && thickness.valueAsNumber>0)){
      msg('请在「入口与直通道」中填写项目净宽目标和门扇厚度。',true);return false;
    }
    Object.assign(state.entry,{target:target.valueAsNumber,thickness:thickness.valueAsNumber,fixed:state.fixed});
    return true;
  }
  for(const input of [target,thickness])input.oninput=()=>{clearCheck();refresh();};
  function rectangle([a,b]){
    const [hinge,tip]=state.entry.points;
    const dx=(tip[0]-hinge[0])*size.width, dy=(tip[1]-hinge[1])*size.height;
    const factor=((b[0]-a[0])*size.width*dx+(b[1]-a[1])*size.height*dy)/(dx*dx+dy*dy);
    const x=factor*dx/size.width,y=factor*dy/size.height;
    return [a,[a[0]+x,a[1]+y],b,[b[0]-x,b[1]-y]];
  }
  const complete=btn('完成圈画',()=>{
    const boxMode=mode==='rect'||mode==='fixed';
    const count=mode==='entry'?4:boxMode||mode==='calibration'||mode==='routes'?2:3;
    if(pending.length<count) return msg(`请在底图上至少点选 ${count} 个位置。`,true);
    clearCheck();
    if(mode==='entry'){
      if(!(target.valueAsNumber>0 && thickness.valueAsNumber>0)) return msg('请输入项目净宽目标和门扇厚度。',true);
      state.entry={points:pending};syncEntry();pending=[];msg('已记录入口，请核对直通道内的家具与固定障碍。');
    } else if(boxMode){
      if(!state.entry)return msg('请先标记入口与直通道。',true);
      const pts=rectangle(pending),kind=mode==='rect'?'furniture':'fixed';
      if(pts.some(p=>p.some(v=>!Number.isFinite(v)||v<0||v>1))||pts.some((p,i)=>Math.hypot(p[0]-pts[(i+1)%4][0],p[1]-pts[(i+1)%4][1])<1e-6))
        return msg('请在底图范围内点选矩形的一对对角。',true);
      const title=name.value.trim()||words[mode]+(state[kind].length+1);
      if(editing)Object.assign(editing,{name:title,points:pts});
      else state[kind].push({id:uid(),name:title,points:pts});
      pending=[];editing=null;name.value='';msg('已保存矩形外廓。');
    } else if(mode==='calibration') {
      const mm=ref.valueAsNumber;
      if(!(mm>=1 && mm<=1000000)) return msg('请输入 1 至 1,000,000 之间有效的已知长度（mm）。',true);
      state.calibration={points:pending,mm};pending=[];msg('已记录参照线的实测尺寸。');
    } else {
      const title=name.value.trim() || (words[mode]+(state[mode].length+1));
      if(editing){Object.assign(editing,{points:pending,name:title});editing=null;}
      else state[mode].push({id:uid(),name:title,points:pending});
      pending=[]; name.value='';msg('已记录标注，可继续圈画。');
    }
    refresh();
  });
  const undo=btn('撤销一点',()=>{pending.pop();refresh();});
  const cancelPath=btn('取消本次',()=>{pending=[];editing=null;name.value='';msg('');refresh();});
  inputs.append(complete,undo,cancelPath);
  const modes=new Map();
  for(const k of (optionScope?[...editable,'entry','rect']:[...editable,'calibration'])) {
    const b=btn(words[k],()=>{if(pending.length||editing)return msg('请先完成或取消正在圈画的标注。',true);mode=k;msg('');refresh();});
    modes.set(k,b);tools.append(b);
  }
  if(!optionScope)tools.append(btn('撤销尺寸校准',()=>{
    if(pending.length||editing)return msg('请先完成当前标注。',true);
    state.calibration=null;ref.value='';msg('保存后，此底图需重新校准。');refresh();
  }));
  if(onEntryCheck)tools.append(btn('试算入口',async()=>{
    if(pending.length||!syncEntry())return msg('请先完成当前标注并填写入口尺寸。',true);
    busy=true;refresh();
    try{
      const rows=await onEntryCheck(state);state.entryChecks=rows;
      report.textContent=rows.map(r=>({pass:'通过',fail:'有冲突',review:'待核实'}[r.status])+' · '+r.detail).join('　');
    }catch(e){clearCheck();msg(e.message,true);}finally{busy=false;refresh();}
  }));
  if(onAuto) tools.append(btn('AI 自动生成',async ev=>{
    if(pending.length)return msg('请先完成当前标注。',true);
    const b=ev.currentTarget;busy=true;refresh();b.disabled=true; msg('正在分析底图与需求…');
    try{
      const result=await onAuto(copyGeometry(state));
      if(!result || !d.open) return;
      const incoming=result.annotations||result;
      let additions=0;
      for(const k of editable) for(const proposed of incoming[k]||[]){
        if(!Array.isArray(proposed.points)) continue;
        const duplicate=state[k].some(a=>a.name===proposed.name && JSON.stringify(a.points)===JSON.stringify(proposed.points));
        if(!duplicate){state[k].push({...proposed,id:uid()});additions++;}
      }
      msg(additions?`已加入 ${additions} 条建议，可编辑后采用。`:'已保留当前标注；没有新增建议。');
    }catch(e){msg(e.message||'生成失败，请重试。',true);}
    finally{busy=false;b.disabled=false;refresh();}
  }));
  const all=()=>editable.flatMap(k=>state[k].map(item=>({k,item})));
  const del=btn('删除所选',()=> {
    const targets=all().filter(({item})=>checked.has(item.id));
    if(!targets.length)return msg('先勾选要移除的标注。',true);
    const dialog=el('dialog',null,'ae-dialog'), box=el('div',null,'ae-group');
    box.append(el('h3','确认删除标注'),el('p','仅移除下面明确勾选的标注。底图保留。'));
    const allowed=[];
    for(const {item,k} of targets){const l=el('label'),c=el('input');c.type='checkbox';c.checked=true;l.append(c,document.createTextNode(' '+words[k]+' · '+item.name));box.append(l);allowed.push([c,k,item]);}
    box.append(btn('保留全部',()=>dialog.close()),btn('确认删除勾选项',()=>{
      for(const [c,k,item] of allowed) if(c.checked){state[k]=state[k].filter(v=>v.id!==item.id);checked.delete(item.id);approved.add(item.id);if(editing?.id===item.id){editing=null;pending=[];}}
      clearCheck();dialog.close();refresh();
    }));dialog.append(box);dialog.addEventListener('close',()=>dialog.remove());d.append(dialog);dialog.showModal();
  });
  const save=btn('保存圈画',()=>{if(pending.length)return msg('请先完成当前标注，或取消本次圈画。',true);if(!size)return msg('底图尚未就绪。',true);if(!syncEntry())return;resolve({annotations:{...state,imageSize:size},approvedDeletes:[...approved]});d.close();});
  save.className='ae-primary';
  header.append(el('h2',optionScope?'方案布局编辑':'分区与动线'),btn('关闭',()=>d.close()));foot.append(status,save);
  stage.append(tools,surface,hint,inputs,report);side.append(el('h3','图上标注'),items,actions);actions.append(del);body.append(stage,side);d.append(header,body,foot);
  document.body.append(d);d.addEventListener('close',()=>{resolve(null);d.remove();});d.showModal();
  const view=frame(surface,imageUrl);
  function refresh() {
    name.hidden=mode==='calibration'||mode==='entry'; ref.hidden=mode!=='calibration';
    target.parentNode.hidden=thickness.parentNode.hidden=mode!=='entry';
    tools.inert=inputs.inert=side.inert=busy;
    if(!pending.length && !editing) ref.value=state.calibration?.mm||ref.value;
    complete.textContent=mode==='calibration'?'保存尺寸':'完成圈画';save.disabled=busy;
    for(const [k,b] of modes) b.setAttribute('aria-pressed',String(k===mode));
    hint.textContent=(mode==='calibration'?'在底图上点选已知线段的两个端点，然后输入实际长度。':mode==='routes'?'从入口开始按顺序点选动线转折点。':'沿边界依次点选至少三个顶点，完成时自动闭合。')+(pending.length?' 已选 '+pending.length+' 点。':'');
    if(mode==='entry')hint.textContent='单扇内开 90°、两侧平行的直通道。依次点选门铰、关闭时的门端、通道尽端左右墙面。下一个点：'+(['门铰','关闭门端','尽端一侧','尽端另一侧','已选齐'][pending.length])+ '。请标全影响通行的物体。';
    if(mode==='rect'||mode==='fixed')hint.textContent='先标记入口，再点选与门洞方向对齐的矩形两对角。已选 '+pending.length+' 点。';
    undo.disabled=!pending.length;cancelPath.disabled=!pending.length&&!editing;items.replaceChildren();del.disabled=!checked.size;
    if(!all().length)items.append(el('p','尚未圈画','ae-mini'));
    for(const {k,item} of all()){
      const row=el('div'), c=el('input'), n=el('input');c.type='checkbox';c.checked=checked.has(item.id);c.setAttribute('aria-label','选择 '+item.name);
      c.onchange=()=>{if(c.checked)checked.add(item.id);else checked.delete(item.id);del.disabled=!checked.size;};
      n.type='text';n.value=item.name;n.maxLength=60;n.setAttribute('aria-label','修改标注名称');n.onchange=()=>{item.name=n.value.trim()||item.name;clearCheck();refresh();};
      const redraw=btn('重画',()=>{if(pending.length)return msg('请先结束当前圈画。',true);editing=item;mode=k;name.value=item.name;pending=[];msg('按新边界点选，完成后替换原有几何。');refresh();});
      row.append(c,el('small',words[k]),n,redraw);
      if(k==='furniture'&&state.entry)row.append(btn('矩形重画',()=>{
        if(pending.length)return msg('请先结束当前圈画。',true);
        editing=item;mode='rect';name.value=item.name;msg('点选新位置的一对对角。');refresh();
      }));
      items.append(row);
    }
    paint(view.art,size,state,pending,mode,editing?.id);
  }
  view.ready.then(s=>{size=s;refresh();}).catch(()=>msg('无法加载底图，请重新上传清晰的图像或 PDF。',true));
  view.root.addEventListener('click',e=>{
    if(!size||busy)return;
    const ctm=view.root.getScreenCTM();
    if(!ctm)return;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(ctm.inverse());
    const v=[p.x/size.width,p.y/size.height].map(n=>Math.round(n*1e6)/1e6);
    if(v.some(n=>n<0||n>1))return msg('请点在底图范围内。',true);
    if(mode==='entry'&&pending.length>=4 || ['rect','fixed'].includes(mode)&&pending.length>=2)return msg('点位已齐，请完成圈画或撤销一点。',true);
    if(mode==='calibration'&&pending.length===2)return msg('请保存尺寸，或撤销一点重新点选。',true);
    if(pending.length>=100)return msg('单条标注最多 100 个顶点。',true);
    if(pending.length && v.every((p,i)=>Math.abs(p-pending.at(-1)[i])<1e-5))return;
    pending.push(v);msg('');refresh();
  });
  refresh();return finished;
}
