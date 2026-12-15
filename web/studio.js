import {openAnnotator, renderOverlay, uid, copyGeometry} from './annotator.js';

const $ = id => document.getElementById(id);
const stages = ['项目资料','分区动线','设计方案','草图确认','校审出图'];
const stageIndex = {intake:0,annotate:1,proposals:2,selected:3,sketch:3,approved:4,checked:4,delivered:4};
const taskName = {recognize:'识别底图与需求',auto_zone:'生成分区与动线',plan:'生成方向单与方案',revise:'根据反馈修订方案',sketch:'生成方案草图',cad:'绘制并复核 CAD',partition:'绘制并复核隔墙详图'};
const exampleBrief = '将这个单层空间设计为小型设计工作室，需要入口接待区、四人协作区和相对安静的会谈区。保留现有外围护结构，关注访客和工作人员动线。';
const defaults={projects:[],capabilities:{}};
let studio=defaults, project=null, step=0, locked=false, notice='', pendingName='',pendingBrief='';
let comparison=[], approvedOptionDeletes=new Set();
const taskBusy = () => project?.task?.status === 'running';
const escape = value => String(value ?? '').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const idUrl = () => '/api/studio/'+encodeURIComponent(project.id);
const field=(label,id,value='',rows=0,placeholder='') => '<label class="field">'+escape(label)+(rows?'<textarea id="'+id+'" rows="'+rows+'" placeholder="'+escape(placeholder)+'">'+escape(value)+'</textarea>':'<input id="'+id+'" value="'+escape(value)+'" placeholder="'+escape(placeholder)+'">')+'</label>';
const button=(label,act,style='secondary',extra='') => '<button type="button" class="'+style+'" data-act="'+act+'" '+extra+'>'+escape(label)+'</button>';
const header=(title,copy)=>'<h2 id="stageTitle">'+title+'</h2><p class="sub">'+copy+'</p>';
const safeUrl=url=>(typeof url==='string' && url.startsWith('/') && !url.startsWith('//') && !url.includes('\\'))?escape(url):'';
const options=()=>project?.options||[];
const selected=()=>options().find(o=>o.id===project?.selected_id);
const base=()=>project?.files?.find(f=>f.id===project.base_id);
const validStep=()=>project?.cad_url||project?.sketch_confirmed?4:project?.sketch_url||selected()?3:options().length?2:base()?1:0;
const annotation=()=>project?.annotations||{zones:[],routes:[],outlines:[],calibration:null};
function modal(title,html){$('dialogTitle').textContent=title;$('dialogBody').innerHTML=html;if(!$('dialog').open)$('dialog').showModal();}
function close(){if($('dialog').open)$('dialog').close();}
function alertText(message){notice=message||'';$('notice').textContent=notice;$('notice').hidden=!notice;}
function remember(){try{if(project){localStorage.setItem('studioProject',project.id);history.replaceState(null,'','#project='+encodeURIComponent(project.id));}else localStorage.removeItem('studioProject');}catch{}}
async function request(path,options={}){const r=await fetch(path,{cache:'no-store',...options});if(r.status===401){location.replace('/login.html?next='+encodeURIComponent(location.pathname+location.hash));throw Error('请重新登录。');}let data;try{data=await r.json();}catch{throw Error('无法连接项目服务，请重新打开工作台。');}if(!r.ok)throw Error(data.error||'请求未完成，请刷新重试。');return data;}
const json=(path,data)=>request(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function indicate(){const busy=locked||taskBusy();$('progress').textContent=taskBusy()?'正在'+(taskName[project.task.action]||'处理项目')+'，完成后会显示结果。':'正在保存项目…';$('progress').hidden=!busy;
  for(const el of document.querySelectorAll('#form button,#dialogBody button,#steps button,#newProject,#projectList,#legend button')){if(busy&&!el.disabled){el.dataset.tempDisabled='true';el.disabled=true;}else if(!busy&&el.dataset.tempDisabled){el.disabled=false;delete el.dataset.tempDisabled;}}
}
async function run(fn){if(locked||taskBusy())return;draft();locked=true;alertText('');indicate();try{await fn();}catch(e){alertText(e.message||String(e));if($('dialog').open){$('dialogBody').querySelector('.screen-errors')?.remove();const error=document.createElement('p');error.className='screen-errors';error.setAttribute('role','alert');error.textContent=e.message||String(e);$('dialogBody').prepend(error);}}finally{locked=false;render();}}
async function poll(){while(taskBusy()){indicate();await sleep(1000);project=await request(idUrl());}if(project?.task?.status==='failed')throw Error(project.task.error||'任务未完成，可查看资料后重试。');}
async function action(name,payload={}){if(!project)throw Error('请先创建或选择项目。');project=await json(idUrl()+'/action',{...payload,action:name,rev:project.rev});if(taskBusy())await poll();remember();return project;}
function draft(){if($('titleEntry'))pendingName=$('titleEntry').value.trim();if($('briefEntry'))pendingBrief=$('briefEntry').value;}
async function ensureProject(){draft();if(!project){project=await json('/api/studio',{name:pendingName||'未命名平面项目',brief:pendingBrief});remember();}else if($('briefEntry')&&project.brief!==pendingBrief)await action('save_brief',{brief:pendingBrief});}
async function upload(file,role){if(!file)return;project=await request(idUrl()+'/upload',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Revision':String(project.rev),'X-File-Role':role,'X-File-Name':encodeURIComponent(file.name)},body:file});remember();}
function makeSample(dark=false){const c=document.createElement('canvas');c.width=1200;c.height=730;const ctx=c.getContext('2d');const wall=dark?'#d9e6df':'#384c53',dim=dark?'#e1c082':'#6e5e48';
 ctx.fillStyle=dark?'#1b323e':'#f8faf6';ctx.fillRect(0,0,1200,730);
 if(dark){for(let g=0;g<2;g++){ctx.beginPath();const pitch=g?105:21;ctx.strokeStyle=g?'#34515a':'#28434d';ctx.lineWidth=g?1:.75;for(let i=0;i<1200;i+=pitch){ctx.moveTo(i,0);ctx.lineTo(i,730);}for(let i=0;i<730;i+=pitch){ctx.moveTo(0,i);ctx.lineTo(1200,i);}ctx.stroke();}}
 const line=(x,y,u,v,color=wall,weight=2)=>{ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=weight;ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.stroke();};
 const text=(s,x,y,size=17,col=dim)=>{ctx.fillStyle=col;ctx.font=size+'px Consolas, "Microsoft YaHei",sans-serif';ctx.textAlign='center';ctx.fillText(s,x,y);};
 // 75 pixels per metre; the clear horizontal reference is 10 000 mm.
 const x=250,y=160,right=1000,b=535,t=14;
 for(const [a,d,w,h] of [[x-t,y-t,750+2*t,t],[x-t,y,t,375],[right,y,t,375],[x-t,b,90+t,t],[x+185,b,565+t,t]]){ctx.fillStyle=wall;ctx.fillRect(a,d,w,h);}
 // Window openings are existing conditions in the illustrative source.
 for(const [a,w] of [[352,152],[730,168]]){ctx.fillStyle=dark?'#19313b':'#f8faf6';ctx.fillRect(a,y-t,w,t);for(const v of [0,6,13])line(a,y-t+v,a+w,y-t+v,wall,1.4);}
 line(x+90,b,x+90,b-95,dim,3);ctx.beginPath();ctx.strokeStyle=dim;ctx.lineWidth=1.5;ctx.arc(x+90,b,95,-Math.PI/2,0);ctx.stroke();
 for(const [a,d] of [[x,y],[right-22,y],[x,y+180],[right-22,y+180],[right-22,b-22]]){ctx.fillStyle=dark?'#91a9a6':'#8d9b99';ctx.fillRect(a,d,22,22);ctx.strokeStyle=wall;ctx.strokeRect(a,d,22,22);}
 function dimH(x1,x2,yy,ref,label){line(x1,yy,x2,yy,dim,1);for(const i of [x1,x2]){line(i,ref,i,yy-9,dim,1);line(i-4,yy+5,i+4,yy-5,dim,2);}text(label,(x1+x2)/2,yy-6);}
 dimH(x,right,100,y-t-6,'10000');line(185,y,185,b,dim,1);for(const v of [y,b]){line(177,v,x-22,v,dim,1);line(181,v+5,189,v-5,dim,2);}ctx.save();ctx.translate(177,(y+b)/2);ctx.rotate(-Math.PI/2);text('5000',0,0);ctx.restore();
 text('工作室原始平面',625,345,24,wall);text('50.00 m²',625,375,17,dark?'#a1b4b6':'#667c7b');
 line(880,661,1012,661,dim,2);line(880,655,880,665,dim,2);line(1012,655,1012,665,dim,2);text('单位 mm',944,646,15);
 return c;}
function drawBoard(){const host=$('board'),f=base(),a=annotation(),sketch=(step>=3&&project?.sketch_url);host.replaceChildren();$('boardTitle').textContent=sketch?'方案草图':f?'项目底图':'示例底图';$('boardMeta').textContent=sketch?'意向审阅':f?(f.width&&f.height?f.width+' × '+f.height+' px':'项目资料'):'10 000 × 5 000 mm';let leg='';
 if(sketch){const im=new Image();im.alt='当前选中方案的草图';im.src=project.sketch_url;host.append(im);leg=project.sketch_confirmed?'草图已确认':'等待确认布局意向';}
 else if(f?.preview_url){const box=document.createElement('div');box.className='overlay-host';host.append(box);const opt=selected();const overlay=step>=2&&opt?optionGeometry(opt):a;
 renderOverlay(box,{imageUrl:f.preview_url,annotations:overlay});leg=f.name+' · '+(overlay.zones||[]).length+' 个分区';}
 else if(f){host.innerHTML='<p style="color:white;padding:16px">已保存源文件，等待可标注的预览底图。</p>';leg=f.name;}
 else{const c=makeSample(true);c.className='sample';host.append(c);const tag=document.createElement('span');tag.className='board-label';tag.textContent='底图示例 · 工作室';host.append(tag);leg='示例底图 · 单层工作室';}
 $('legend').innerHTML='<span>'+escape(leg)+'</span>'+(f?(f.url?'<a href="'+safeUrl(f.url)+'" target="_blank" rel="noopener">查看原件</a>':''):button('使用这张底图','sample','quiet'));}
function fieldDrop(){return '<label class="drop" id="dropzone" tabindex="0" role="button"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5"/></svg><strong>'+ (base()?'选择新底图':'选择或拖入项目底图')+'</strong><small>图像、PDF 或 CAD 文件</small><input id="baseFile" class="sr-file" type="file" accept=".png,.jpg,.jpeg,.webp,.pdf,.dwg,.dxf"></label>';}
function fileRows(list){return '<ul class="file-list">'+list.map(f=>'<li><a href="'+safeUrl(f.url)+'" target="_blank" rel="noopener">'+escape(f.name)+'</a></li>').join('')+'</ul>';}
function intake(){const p=project;return header('项目资料','选择原始平面图，并写下你希望空间满足的需求。')+(!p?field('项目名称','titleEntry',pendingName,0,'例如：望江路设计工作室'):'')+fieldDrop()+ (base()?'<p class="subtle">'+escape(base().name)+'</p>':'')+field('设计需求','briefEntry',p?.brief??pendingBrief,3,'用途、使用人数、所需空间、尺寸及保留条件…')+
 '<div class="ref-row"><span class="subtle">参考资料</span><span>'+((p?.files||[]).length?button('管理资料','manageFiles','quiet'):'')+button('添加文件','references','quiet')+'</span></div><input type="file" id="refFiles" accept=".txt,.md,.docx,.pdf,.png,.jpg,.jpeg,.webp,.dwg,.dxf" multiple hidden>'+fileRows((p?.files||[]).filter(f=>f.role==='reference'))+
 '<div class="btns">'+button('分析需求','recognize','primary')+button('保存并标注','toAnnotations','secondary')+'</div><p class="subtle" style="margin-top:10px">可先填写文字需求。点击分析会使用本机已登录的 Codex 整理需求和资料。</p>'+(p?.recognition?'<details class="soft" open><summary>需求分析结果</summary><div class="panel-text panel-scroll">'+escape(contentText(p.recognition))+'</div></details>':'');}
function contentText(v){return v==null?'':typeof v==='string'?v:typeof v==='number'?String(v):Array.isArray(v)?v.map(contentText).join('\n'):Object.entries(v).map(([k,val])=>k+' · '+contentText(val)).join('\n');}
function annotate(){const a=annotation();return header('功能分区与动线','在底图上圈出功能区、标记人流动线，并选取已知尺寸完成校准。')+
 '<div class="soft">功能分区 '+(a.zones||[]).length+' 处　·　动线 '+(a.routes||[]).length+' 条<br>尺寸校准　'+(a.calibration?escape(a.calibration.mm)+' mm':'待标记')+'</div><div class="btns">'+button('编辑底图标注','annotate','primary')+button('AI 自动生成','auto','secondary')+'</div>'+
 '<hr class="section-line">'+button('生成方向单与方案','plan','primary wide')+'<div class="btns">'+button('手动编制方案','manual','quiet')+button('返回项目资料','back0','quiet')+'</div>';}
function proposal(){const opts=options();return header('平面设计方案','先核对方向单，再比较功能布局、动线及生图提示词。')+
 (project.direction?'<details class="soft" open><summary>平面设计方向单</summary><div class="panel-text panel-scroll">'+escape(project.direction)+'</div></details>'+button('编辑方向单','direction','quiet'):'')+
 '<div class="btns">'+button(opts.length?'比较与修改方案（'+opts.length+'）':'编制方案',opts.length?'compare':'manual','primary')+(selected()?button('继续草图设计','back3'):'')+'</div><div class="btns">'+button('我不满意，提交修改意见','feedback','quiet')+button('重新生成方案','plan','quiet')+'</div>'+(selected()?'<p class="soft">已选择　'+escape(selected().title)+'</p>':'');}
function sketch(){const s=selected();return header('方案草图','核对当前方案及提示词，点击开始生成草图。')+'<div class="soft"><b>'+escape(s?.title||'待选择方案')+'</b><div class="panel-text panel-scroll">'+escape(s?.description||'')+'</div></div>'+
 '<details><summary>当前生图提示词</summary><div class="panel-text">'+escape(s?.prompt||'')+'</div></details>'+
 '<div class="btns">'+button('开始生成草图','sketch','primary')+button('修改方案或提示词','compare')+'</div>'+
 (project.sketch_url?'<hr class="section-line"><div class="btns">'+button('根据这张草图继续 CAD','approve','primary')+button('提出修改意见','feedback')+'</div>':'')+
 '<div class="btns">'+button('导入已有草图','importSketch','quiet')+'</div><input type="file" id="sketchFile" accept="image/png,image/jpeg,image/webp" hidden>';}
function checkRows(){return '<ul class="checks">'+(project?.checks||[]).map(item=>'<li>'+escape(typeof item==='string'?item:[{fail:'有冲突',review:'待核实',pass:'通过'}[item.status],item.title||item.name||item.label||item.id,item.message||item.detail||item.reason].filter(Boolean).join(' · '))+'</li>').join('')+'</ul>';}
function delivery(){return header('校审与 CAD 出图','核对已确认草图、底图比例、空间几何与制图依据，再绘制当前项目。')+
 '<p class="soft">'+escape(selected()?.title||'当前方案')+' · '+(project.sketch_confirmed?'草图已确认':'草图待确认')+'</p>'+checkRows()+
 '<div class="btns">'+button('运行出图检查','check','secondary')+(selected()?.entry&&project.checks?.length?button('查看入口检查位置','entryMap'):'')+button('确认绘制 CAD','cad','primary')+'</div>'+
 (project.cad_url?'<div class="btns">'+(project.cad_bundle_url?'<a class="primary" href="'+safeUrl(project.cad_bundle_url)+'" download>下载图纸与底图</a>':'')+'<a class="secondary" href="'+safeUrl(project.cad_url)+'" download>下载项目 DWG</a></div>':'')+'<div class="btns">'+button('返回底图校准','back1','quiet')+button('查看草图','back3','quiet')+'</div>';}
function render(){const max=validStep();$('subtitle').textContent=project?project.name:'导入底图与需求，从空间分区开始你的设计。';$('projectMeta').textContent=project?'我的项目 · 修订 '+project.rev:'我的工作区';
 $('steps').innerHTML=stages.map((s,i)=>'<button class="step '+(i===step?'active':'')+'" type="button" data-step="'+i+'" '+(i>max?'disabled':'')+(i===step?' aria-current="step"':'')+'><span class="step-num">0'+(i+1)+'</span>'+s+'</button>').join('');
 $('form').innerHTML=[intake,annotate,proposal,sketch,delivery][step]();drawBoard();const feedback=project?.feedback||[];
 if(project)$('form').insertAdjacentHTML('beforeend','<hr class="section-line"><div class="btns">'+button('直墙单门洞试绘','partitionDetail','secondary')+'</div>');
 $('extras').innerHTML=(project?.change_plan?'<details class="extras-card" open><summary>本轮修改计划</summary><div class="panel-text">'+escape(contentText(project.change_plan))+'</div></details>':'')+(feedback.length?'<details class="extras-card"><summary>设计反馈记录（'+feedback.length+'）</summary><div class="panel-text">'+escape(contentText(feedback))+'</div></details>':'');indicate();bindForm();}
function bindForm(){const f=$('baseFile'),drop=$('dropzone');if(f){f.onchange=()=>{if(f.files[0])run(async()=>{await ensureProject();await upload(f.files[0],'base');});};drop.onkeydown=e=>{if(e.target===drop&&[' ','Enter'].includes(e.key)){e.preventDefault();f.click();}};drop.ondragover=e=>{e.preventDefault();drop.classList.add('dragover');};drop.ondragleave=()=>drop.classList.remove('dragover');drop.ondrop=e=>{e.preventDefault();drop.classList.remove('dragover');if(e.dataTransfer.files[0])run(async()=>{await ensureProject();await upload(e.dataTransfer.files[0],'base');});};}
 $('extras').insertAdjacentHTML('beforeend',(project?.direction?'<div class="btns">'+button('下载方向单与提示词','downloadDirection','secondary')+'</div>':'')+modelHint());if($('refFiles'))$('refFiles').onchange=e=>{const files=[...e.target.files];if(files.length)run(async()=>{await ensureProject();for(const file of files)await upload(file,'reference');});};
 if($('sketchFile'))$('sketchFile').onchange=e=>{const f=e.target.files[0];if(f)run(async()=>{await upload(f,'sketch');step=3;});};}

async function sampleBase(){
 if(base())throw Error('请在新项目中载入示例底图。');
 draft();if(!project){pendingName=pendingName||'工作室设计示例';pendingBrief=pendingBrief||exampleBrief;if($('titleEntry'))$('titleEntry').value=pendingName;if($('briefEntry'))$('briefEntry').value=pendingBrief;}
 await ensureProject();const canvas=makeSample();const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
 await upload(new File([blob],'工作室原始平面.png',{type:'image/png'}),'base');
 const norm=(x,y)=>[x/1200,y/730];
 await action('save_annotations',{annotations:{zones:[],routes:[],outlines:[{id:uid(),name:'现状室内边界',points:[norm(250,160),norm(1000,160),norm(1000,535),norm(250,535)]}],calibration:{points:[norm(250,160),norm(1000,160)],mm:10000},imageSize:{width:1200,height:730}},approved_delete_ids:[]});
 step=0;alertText('示例底图已载入，10 000 mm 参照尺寸已记录。');}
function requireBase(){if(!base())throw Error('请先上传项目底图，或载入示例底图。');}
function canAI(image=false){const cap=studio.capabilities?.providers?.codex||studio.capabilities||{};if(cap[image?'image':'text']===false)throw Error(cap.reason||'请检查主机的 Codex 配置。');}
async function mark(auto=false){requireBase();const f=base();if(!f.preview_url)throw Error('当前底图没有可标注的平面预览，请上传 PNG 或 PDF 底图。');close();
 const gen=async()=>{canAI();await action('auto_zone');return project.suggested_annotations||project.task?.result?.annotations||project.annotations;};
 const a=copyGeometry(annotation());if(auto){const proposals=await gen();for(const k of ['zones','routes','outlines']){a[k]??=[];for(const row of proposals[k]||[])if(!a[k].some(i=>i.id===row.id))a[k].push({...row,id:row.id||uid()});}}
 const result=await openAnnotator({imageUrl:f.preview_url,annotations:a,onAuto:gen});
 if(result){await action('save_annotations',{annotations:result.annotations,approved_delete_ids:result.approvedDeletes});step=1;}}
function manualModal(){
 const text=project.direction||project.brief||'';
 modal('编制平面设计方案',field('平面设计方向单','mDirection',text,4,'功能、空间关系、动线、固定条件和尺寸依据')+field('方案名称','mTitle','',0,'例如：临窗协作区')+field('方案说明','mDescription','',4,'说明空间布局与主要取舍')+field('草图生成提示词','mPrompt','',3,'描述已确认的分区、视角和画面表达')+'<p class="subtle">本次底图圈画会随方案一起保存。</p><div class="btns">'+button('保存方向单与方案','saveManual','primary')+'</div>');
}
function optionGeometry(o){const a=annotation();return {...a,zones:o.zones??a.zones,routes:o.routes??a.routes,furniture:o.furniture||[],entry:o.entry};}
function compareModal(){
 const opts=options();if(!opts.length)return manualModal();
 comparison=copyGeometry(opts);approvedOptionDeletes=new Set();
 const html=opts.map((o,i)=>'<section class="option"><label class="option-head"><input type="radio" name="choose" value="'+i+'" '+((project.selected_id?o.id===project.selected_id:i===0)?'checked':'')+'><strong>'+escape(o.title||'方案 '+(i+1))+'</strong></label><div class="option-preview" id="optBoard'+i+'"></div><details '+(opts.length===1?'open':'')+'><summary>查看与编辑方案</summary>'+field('方案名称','optTitle'+i,o.title)+field('详细方案','optDesc'+i,o.description,4)+field('平面图生图提示词','optPrompt'+i,o.prompt,4)+button('调整方案落位','editOptionGeom'+i,'quiet')+'</details></section>').join('');
 modal('比较与选择方案','<p class="sub">若修改涉及布局，请同步调整方案落位，或提交意见重新生成方案。CAD 将按图上位置绘制。</p>'+html+'<div class="btns">'+button('采用选中方案','selectOption','primary')+button('我不满意','feedback','secondary')+'</div>');
 opts.forEach((_,i)=>previewOption(i));}
function previewOption(i){if(base()?.preview_url)renderOverlay($('optBoard'+i),{imageUrl:base().preview_url,annotations:optionGeometry(comparison[i])});}
async function editOption(i){const o=comparison[i];if(!o)return;
 const result=await openAnnotator({imageUrl:base().preview_url,annotations:optionGeometry(o),scope:'option',
   onEntryCheck:async state=>(await json(idUrl()+'/action',{action:'preview_entry',rev:project.rev,option:{...o,entry:state.entry,furniture:state.furniture}})).checks});
 if(result){o.zones=result.annotations.zones;o.routes=result.annotations.routes;o.furniture=result.annotations.furniture||[];if(result.annotations.entry)o.entry=result.annotations.entry;for(const id of result.approvedDeletes)approvedOptionDeletes.add(id);previewOption(i);}}
async function persistChoice(){const idx=Number(document.querySelector('input[name="choose"]:checked')?.value);if(!Number.isInteger(idx)||!options()[idx])throw Error('请选择要采用的方案。');
 const changed=comparison.map((o,i)=>({...o,title:$('optTitle'+i).value.trim(),description:$('optDesc'+i).value.trim(),prompt:$('optPrompt'+i).value.trim()}));if(changed.some(o=>!o.title||!o.description||!o.prompt))throw Error('请补全各方案的名称、说明与提示词。');const id=changed[idx].id;
 if(JSON.stringify(options())!==JSON.stringify(changed))await action('save_options',{options:changed,approved_delete_ids:[...approvedOptionDeletes]});if(project.selected_id!==id)await action('select',{selected_id:id});close();step=3;}
function openFeedbackChat(){
 const messages=project.conversation?.length?project.conversation:[...(project.feedback||[]).map(text=>({role:'user',text})),...(project.change_plan?[{role:'assistant',text:contentText(project.change_plan)}]:[])];
 const chat=messages.length?messages.map(m=>'<div class="message '+(m.role==='user'?'user':'assistant')+'"><b>'+(m.role==='user'?'你的意见':'修改计划')+'</b><p>'+escape(contentText(m.text))+'</p></div>').join(''):'<div class="message assistant"><b>设计助理</b><p>这轮方案中，哪些地方需要调整？可以具体指出房间、动线或家具，也可以说说希望保留什么。</p></div>';
 modal('讨论方案修改','<div class="conversation" role="log" aria-label="设计反馈与修改计划">'+chat+'</div>'+field('补充修改意见','feedbackEntry','',3,'例如：保留入口接待区，将会谈区调整到东侧。')+'<div class="btns">'+button('发送意见并修改','submitFeedback','primary')+button('比较当前方案','compare','secondary')+'</div>');
 const log=$('dialogBody').querySelector('.conversation');log.scrollTop=log.scrollHeight;
}
function downloadDirection(){
 const p=project;if(!p?.direction)return;
 const body=['# '+p.name+' · 平面设计方向单','','项目修订 '+p.rev,'',p.direction,'',...options().flatMap((o,i)=>['## 方案 '+(i+1)+'　'+o.title+(o.id===p.selected_id?'（已选）':''),'',o.description,'','### 平面图生图提示词','',o.prompt,'']),...(p.change_plan?['## 修改计划','',contentText(p.change_plan),'']:[])].join('\n');
 const blob=new Blob(['\uFEFF'+body],{type:'text/markdown;charset=utf-8'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=p.name.replace(/[<>:"/\\|?*]/g,'_')+'-平面设计方向单与提示词.md';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function filesModal(){const files=project.files||[];modal('管理项目资料','<p class="sub">勾选需要删除的资料。删除主底图可能使其关联设计成果失效。</p>'+files.map(f=>'<label class="option-head option"><input type="checkbox" data-remove="'+escape(f.id)+'"><span>'+escape(f.name)+'</span></label>').join('')+'<div class="btns">'+button('检查删除清单','reviewDelete')+'</div>');}
function reviewDelete(){const ids=[...document.querySelectorAll('[data-remove]:checked')].map(n=>n.dataset.remove);if(!ids.length)return;const rows=project.files.filter(f=>ids.includes(f.id));modal('确认删除所选资料','<p>将从当前项目删除以下 '+rows.length+' 项资料，请逐项核对。</p><ul class="file-list">'+rows.map(f=>'<li>'+escape(f.name)+'</li>').join('')+'</ul><div class="btns">'+button('确认删除 '+rows.length+' 项','applyDelete','primary')+button('取消','close')+'</div>');$('dialogBody').dataset.deleteIds=JSON.stringify(ids);}
const partitionFields=[
 ['length','墙体总长'],['thickness','两完成面之间墙厚'],['height','墙高'],
 ['offset','左墙端至洞口左边'],['opening_width','墙上洞口宽'],['opening_height','洞口高']
];
async function partitionDialog(){
 const card=await json(idUrl()+'/action',{action:'partition_card',rev:project.rev});
 const previous=project.partition;
 const spec=previous?.spec||card;
 const links=previous?'<div class="btns"><a class="secondary" download href="'+safeUrl(previous.dwg)+'">下载上次验证的 DWG</a><a class="secondary" download href="'+safeUrl(previous.report)+'">查看该版实量记录</a></div>':'';
 const inputs=partitionFields.map(([key,label])=>field(label+'（mm）','part-'+key,spec[key])).join('');
 modal('直墙单门洞试绘','<p class="sub">独立生成 W01 隔墙平面及 D01 洞口立面。以左端为原点、墙轴居中。首次打开显示演示值，实际使用时请填写项目尺寸和依据。</p>'+inputs+
   field('采用依据／图号与版本','part-source',spec.source)+
   '<div class="btns">'+button('生成并重开校验 DWG','drawPartition','primary')+'</div>'+links);
 $('dialogBody').dataset.cardRevision=card.revision;
}
function modelHint(){const providers=studio.capabilities?.providers;if(!providers)return '';
 return '<details class="extras-card"><summary>模型与绘图环境</summary><p class="subtle">需求分析、分区、方案与草图　Codex · '+(providers.codex.text?'已配置':'待配置')+'<br>CAD　AutoCAD 2025 简体中文版</p></details>';}
async function handle(act){
 if(act.startsWith('editOptionGeom'))return editOption(Number(act.replace('editOptionGeom','')));
 if(act.startsWith('back')){step=Number(act.slice(4));return;}
 switch(act){
 case 'partitionDetail':await partitionDialog();break;
 case 'drawPartition':{
   const spec={source:$('part-source').value.trim()};
   for(const [key] of partitionFields)spec[key]=Number($('part-'+key).value);
   await action('partition',{spec,card_revision:$('dialogBody').dataset.cardRevision});
   await partitionDialog();
   break;
 }
 case 'sample':await sampleBase();break;
 case 'references':$('refFiles').click();break;
 case 'recognize':{canAI();await ensureProject();await action('recognize');step=0;break;}
 case 'toAnnotations':await ensureProject();requireBase();step=1;break;
 case 'annotate':await mark();break;
 case 'auto':modal('AI 自动生成分区与动线','<p class="sub">基于当前底图与设计需求生成建议。在圈画面板中检查、修改，然后保存。</p><div class="btns">'+button('生成并审阅建议','confirmAuto','primary')+button('改为手动圈画','annotate')+'</div>');break;
 case 'confirmAuto':close();await mark(true);break;
 case 'plan':requireBase();canAI();close();await action('plan');step=2;compareModal();break;
 case 'direction':modal('修改平面设计方向单',field('方向单内容','directionEntry',project.direction,10)+'<div class="btns">'+button('保存方向单','saveDirection','primary')+'</div>');break;
 case 'saveDirection':{const direction=$('directionEntry').value.trim();if(!direction)throw Error('方向单不能为空。');await action('save_direction',{direction});close();step=2;break;}
 case 'manual':manualModal();break;
 case 'saveManual':{const direction=$('mDirection').value.trim(),title=$('mTitle').value.trim(),description=$('mDescription').value.trim(),prompt=$('mPrompt').value.trim();if(!direction||!title||!description||!prompt)throw Error('请填写方向单、方案名称、方案说明和生图提示词。');const a=annotation();await action('manual_plan',{direction,options:[{id:uid(),title,description,prompt,zones:a.zones||[],routes:a.routes||[],furniture:[]}]});step=2;compareModal();break;}
 case 'compare':compareModal();break;
 case 'selectOption':await persistChoice();break;
 case 'feedback':openFeedbackChat();break;
 case 'downloadDirection':downloadDirection();break;
 case 'submitFeedback':{const feedback=$('feedbackEntry').value.trim();if(!feedback)throw Error('请先写下需要调整的地方。');canAI();await action('revise',{feedback});step=2;openFeedbackChat();break;}
 case 'sketch':canAI(true);await action('sketch');step=3;break;
 case 'importSketch':$('sketchFile').click();break;
 case 'approve':modal('确认草图布局意向','<p>将采用这张草图作为后续平面绘制的设计意向。图纸尺寸依据来自底图校准与已确认分区。</p><div class="btns">'+button('确认草图，进入校审','confirmApprove','primary')+button('继续修改','close')+'</div>');break;
 case 'confirmApprove':await action('approve_sketch');close();step=4;break;
 case 'check':await action('check');step=4;break;
 case 'entryMap':{const rows=project.checks.filter(r=>r.name?.startsWith('入口 · '));modal('入口通行检查','<div id="entryBoard"></div><p class="soft">'+rows.map(r=>escape(r.detail)).join('<br>')+'</p>');renderOverlay($('entryBoard'),{imageUrl:base().preview_url,annotations:{...optionGeometry(selected()),entryChecks:rows}});break;}
 case 'cad':modal('确认绘制项目 CAD','<p>使用当前项目的底图、方案和尺寸依据，由工作室主机上的 AutoCAD 2025 绘制并检查 DWG。</p><div class="btns">'+button('开始 CAD 绘制','exportCad','primary')+button('返回核对','close')+'</div>');break;
 case 'exportCad':close();await action('cad');step=4;break;
 case 'manageFiles':filesModal();break;
 case 'reviewDelete':reviewDelete();break;
 case 'applyDelete':{const ids=JSON.parse($('dialogBody').dataset.deleteIds);await action('delete_files',{ids,approved_delete_ids:ids});close();step=Math.min(step,validStep());break;}
 case 'close':close();break;
 }
}
document.addEventListener('click',e=>{const nav=e.target.closest('[data-step]');if(nav&&!locked&&!taskBusy()){draft();step=Number(nav.dataset.step);render();return;}
 const b=e.target.closest('[data-act]');if(!b||b.disabled)return;const act=b.dataset.act;
 if(act==='references'||act==='importSketch'){(act==='references'?$('refFiles'):$('sketchFile')).click();return;}
 void run(()=>handle(act));});
$('closeDialog').onclick=close;
$('newProject').onclick=()=>{draft();modal('新建项目',field('项目名称','newName','',0,'输入项目名称')+field('初始设计需求','newBrief','',3)+'<div class="btns"><button id="createProject" class="primary">创建项目</button></div>');$('createProject').onclick=()=>run(async()=>{const name=$('newName').value.trim();if(!name)throw Error('请填写项目名称。');project=await json('/api/studio',{name,brief:$('newBrief').value});remember();pendingName='';pendingBrief='';step=0;close();});};
$('projectList').onclick=()=>run(async()=>{draft();studio=await request('/api/studio');const list=studio.projects||[];
 modal('项目档案',list.length?list.map(p=>'<button type="button" class="record" data-project="'+escape(p.id)+'"><strong>'+escape(p.name)+'</strong><small>'+escape(stages[stageIndex[p.stage]||0])+'</small></button>').join(''):'<p class="sub">还没有已保存的项目，创建项目或上传底图即可开始。</p>');
 for(const b of $('dialogBody').querySelectorAll('[data-project]'))b.onclick=()=>run(async()=>{project=await request('/api/studio/'+encodeURIComponent(b.dataset.project));remember();step=Math.min(stageIndex[project.stage]||0,validStep());close();if(taskBusy())await poll();});});
async function boot(){render();try{studio=await request('/api/studio');let id=new URLSearchParams(location.hash.slice(1)).get('project');if(!id){try{id=localStorage.getItem('studioProject');}catch{}}
 if(id&&(studio.projects||[]).some(p=>p.id===id)){project=await request('/api/studio/'+encodeURIComponent(id));remember();step=Math.min(stageIndex[project.stage]||0,validStep());if(taskBusy())await poll();if(project.task?.status==='failed')alertText(project.task.error);}
 }catch(e){alertText(e.message);}finally{render();}}
boot();
