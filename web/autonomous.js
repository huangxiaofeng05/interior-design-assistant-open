const $=id=>document.getElementById(id);
let project=null,workflow=null,stream=null,submitting=false;
const labels={INGEST_PARSE:'正在解析底图',PLAN_GENERATE:'正在生成候选布局',HARD_VALIDATE:'正在校验并自动修正',SCORE_RANK:'正在对比方案',SKETCH_RENDER:'正在生成意向草图',HUMAN_GATE_1:'请审核草图',CAD_DEEPEN:'正在深化施工图',DWG_REOPEN_VERIFY:'正在重开核验图纸',HUMAN_GATE_2:'请终审施工图',DELIVERED:'已审核交付',FAILED:'当前阶段未完成'};
async function request(url,options={}){const r=await fetch(url,{cache:'no-store',...options});if(r.status===401){location.href='/login.html?next='+encodeURIComponent(location.pathname+location.hash);throw Error('请登录');}const data=await r.json();if(!r.ok)throw Error(data.error||'操作失败');return data;}
const post=(url,data)=>request(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
function error(text){$('notice').hidden=!text;$('notice').textContent=text;}
async function act(fn){if(submitting)return;submitting=true;error('');render();try{await fn();}catch(e){error(e.message);}finally{submitting=false;render();}}
async function list(){const data=await request('/api/studio');$('projects').replaceChildren(new Option('新建项目',''),...data.projects.map(p=>new Option(p.name,p.id)));if(project)$('projects').value=project.id;}
async function load(id){stream?.close();$('tasteNote').value='';$('feedback').value='';$('roomRender').value='';$('base').value='';project=await request('/api/studio/'+id);$('name').value=project.name;$('brief').value=project.brief;$('fileInfo').textContent=project.files.find(f=>f.id===project.base_id)?.name||'请上传底图';history.replaceState(null,'','#project='+id);$('legacy').href='/legacy.html#project='+id;const effect=project.files.filter(x=>x.role==='render').at(-1);$('renderInfo').textContent=effect?'本次对照 '+effect.name+'，上传新图后改用最新一张。':'随平面和草图提交给当前设计模型复核，仅对照可见部分。';await refresh();watch();}
async function refresh(){workflow=await request('/projects/'+project.id+'/status');render();}
function watch(){stream?.close();if(!project||!workflow?.busy)return;stream=new EventSource('/projects/'+project.id+'/stream');stream.onmessage=e=>{workflow=JSON.parse(e.data);render();if(!workflow.busy)stream.close();};stream.onerror=()=>{stream.close();setTimeout(async()=>{try{await refresh();watch();}catch(e){error(e.message);}},2000);};}
function rows(el,items){el.replaceChildren(...items.map(text=>{const li=document.createElement('li');li.textContent=text;return li;}));}

const directorActions = {
  recommend:'推荐方案', revise:'正在返修', escalate:'需修改后重审',
  ready_for_review:'待终审', blocked:'暂不能通过', delivered:'已交付'
};
const priorities = {must:'必须满足', prefer:'偏好', verify:'待核实'};
const checkStates = {met:'已满足', unmet:'未满足', unknown:'待核实'};
const joinParts = (...items) => items.filter(Boolean).join(' · ');
const scoreLabel = score => Number.isFinite(score) ? `${Math.round(score * 100) / 100} 分` : '';

// The brief and model results are untrusted content. Keep these values as plain text.
function directorRow(title, lines, warn=false) {
  const li = document.createElement('li');
  if (warn) li.className = 'director-issue';
  const heading = document.createElement('strong');
  heading.textContent = title;
  li.append(heading);
  for (const line of lines.filter(Boolean)) {
    const p = document.createElement('p');
    p.textContent = line;
    li.append(p);
  }
  return li;
}

// Older reports store count mismatches only in differences.
const isPlanFallback = item=>item.kind==='fallback' || reportText(item.differences).length>0;

function renderPlanMatches(plans, notes) {
  const section = document.createElement('section');
  section.className='plan-matches';
  const items=reportList(plans.items);
  const dimensions=['beds','baths'].filter(key=>reportCount(plans.wanted?.[key]) && plans.wanted[key]>0);
  const requested=dimensions.map(key=>plans.wanted[key]+(key==='beds'?' 卧':' 卫')).join(' ');
  const priority=requested && reportCount(plans.matching_count) && reportCount(plans.matched_count);
  const heading=document.createElement('strong');
  heading.textContent=joinParts('相似住宅户型',priority && '优先匹配 '+requested);
  section.append(heading);
  const info=document.createElement('p');
  info.textContent=plans.warning || (items.length
    ? joinParts(reportCount(plans.available) && '比对 '+plans.available.toLocaleString('zh-CN')+' 套',
        plans.outline && '平面轮廓',plans.strips && plans.strips+' 处图面线段',
        plans.entry_comparison && '末位为入口同侧对照')
    : '未找到有足够相似依据的户型。');
  section.append(info);
  if (priority && !plans.warning) {
    const tally=document.createElement('p');
    tally.className='plan-tally';
    const extra=items.filter(isPlanFallback).length;
    const result=plans.matching_count
      ? '库中 '+plans.matching_count.toLocaleString('zh-CN')+' 套符合数量要求，本次选出 '+plans.matched_count+' 套。'
      : '库中暂无数量匹配的户型。';
    tally.textContent=result+(extra ? '另列 '+extra+' 套仅作图形参考，不计入方案引用。' : '')
      +'厅数未参与匹配，需看图核对。';
    section.append(tally);
  }
  if (!items.length) return section;
  const legend=document.createElement('p');
  legend.className='plan-legend';
  for (const [label,color] of [['卧室','#b5cdc8'],['起居','#d8e7d4'],['厨房','#e6c48d'],['卫浴','#9ac7de'],['入口','#ce6034']]) {
    const entry=document.createElement('span');
    entry.style.setProperty('--swatch',color);
    entry.textContent=label;
    legend.append(entry);
  }
  section.append(legend);
  const list=document.createElement('ul');
  for (const c of items) {
    const differences=reportText(c.differences);
    const fallback=isPlanFallback(c);
    const note=!fallback && notes.get(c.id);
    const item=directorRow(joinParts(c.id,c.beds+' 卧 '+c.baths+' 卫'),[
      joinParts('布局分 '+c.match,c.shape != null && '轮廓 '+c.shape,'墙线 '+c.wall,c.rotation && '逆时针'+c.rotation+'°'),
      differences.length && '与需求不同 · '+differences.map(d=>d==='beds'?'卧室数':d==='baths'?'卫生间数':d).join('、'),
      c.observation, c.lesson,
      note && '本案应用 · '+note.application,note && '仍须核对 · '+note.check
    ]);
    if (fallback || c.kind==='matched') {
      const label=document.createElement('span');
      label.className=fallback ? 'plan-fallback' : 'plan-matched';
      label.textContent=fallback ? '仅作图形参考' : '数量匹配';
      item.firstChild.append(label);
    }
    if (c.preview) {
      const img=document.createElement('img');
      img.alt=c.id+' 分区简图';
      img.src='data:image/png;base64,'+c.preview;
      item.firstChild.after(img);
    }
    list.append(item);
  }
  const credit=document.createElement('p');
  credit.textContent=(plans.scope||'')+' 布局分只作相对比较。';
  const source=document.createElement('a');
  source.href='https://github.com/m-agour/ResPlan';
  source.textContent='ResPlan 作者团队 · 数据重绘 ↗';
  const licence=document.createElement('a');
  licence.href='https://creativecommons.org/licenses/by/4.0/';
  licence.textContent='CC BY 4.0 ↗';
  for (const el of [source,licence]) {
    el.target='_blank';
    el.rel='noreferrer noopener';
  }
  section.append(list,credit,source,licence);
  return section;
}

function renderMethods(report) {
  let panel = $('directorMethods');
  const methods=reportList(report?.methods);
  if (!methods.length) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel = document.createElement('details');
    panel.id = 'directorMethods';
    $('director').append(panel);
  }
  const title = document.createElement('summary');
  title.textContent = joinParts('案例策略与复核', methods.length+' 项');
  const list = document.createElement('ul');
  const trial = report.trial;
  for (const m of methods) {
    const note = reportList(report.notes).find(n=>n.id===m.id);
    const item=directorRow(joinParts(m.title,m.status),[
      m.project, m.problem && '案例背景 · '+m.problem, m.method && '原做法 · '+m.method,m.result,
      m.evidence && '来源依据 · '+m.evidence,
      m.supplement && '另一个待核线索 · '+m.supplement.note,
      m.reason && '本案条件 · '+m.reason, m.apply && '建议 · '+m.apply, m.cost && '代价 · '+m.cost, m.check && '复查 · '+m.check,
      note && '规划师提议 · '+note.application, note && '核对条件 · '+note.check,
      m.id==='WORK-01' && trial?.reason
    ],m.status==='禁止照搬');
    for (const row of reportList(report.comparisons)) {
      const measure=reportList(row.measurements).find(v=>v.id===m.id);
      if (!measure?.measurement) continue;
      const check=document.createElement('p');
      check.className='method-check';
      const label=document.createElement('b');
      const verdict=['可参考','待核实','有冲突'].includes(measure.verdict) && measure.verdict;
      label.textContent=joinParts(row.candidate,row.chosen && '当前展示',row.relation!=='当前方案' && row.relation,verdict);
      if (verdict) check.dataset.verdict=verdict;
      check.append(label,measure.measurement);
      item.append(check);
    }
    for(const [url,label] of [[m.url,'来源 ↗'],[m.related,'案例分析 ↗'],[m.supplement?.url,'订阅线索 ↗']]) {
      if (!url) continue;
      let target;
      try { target=new URL(url); } catch { continue; }
      if (target.protocol!=='https:' || !['www.archdaily.com','github.com','www.home-designing.com'].includes(target.host)
          || target.username || target.password) continue;
      const link=document.createElement('a');
      link.href=target.href;
      link.target='_blank';
      link.rel='noreferrer noopener';
      link.textContent=label;
      item.append(link);
    }
    if (/^\d{4}-\d{2}-\d{2}$/.test(m.verified_on)) {
      const date=document.createElement('small');
      date.textContent='资料查阅于 '+m.verified_on;
      item.append(date);
    }
    list.append(item);
  }
  panel.replaceChildren(title,list);
}

function renderRetrieval(panel, retrieval) {
  if (!['hybrid','lexical'].includes(retrieval?.mode)) return;
  const {mode, model, indexed, dimension, reason, semantic_hits, reranked, rerank_warning} = retrieval;
  const hybrid = mode === 'hybrid';
  const strip = document.createElement('section');
  strip.className = 'retrieval-status';
  strip.dataset.mode = mode;
  const title = document.createElement('strong');
  title.textContent = hybrid
    ? joinParts('本地关键词与语义混合检索', reportCount(semantic_hits) && '语义命中 '+semantic_hits+' 条')
    : '本次仅用关键词检索';
  const detail = document.createElement('p');
  detail.textContent = hybrid
    ? joinParts(typeof model==='string' && model, reportCount(dimension) && dimension>0 && dimension+' 维',
        reportCount(indexed) && '已索引 '+indexed.toLocaleString('zh-CN')+' 条资料',
        reportCount(reranked) && reranked>0 && '已重排 '+reranked+' 条候选')
    : (typeof reason==='string' && reason.trim()) || '本次未启用语义检索。';
  strip.append(title,detail);
  if (hybrid && typeof rerank_warning==='string' && rerank_warning.trim()) {
    const warning = document.createElement('p');
    warning.className = 'retrieval-warning';
    warning.textContent = rerank_warning;
    strip.append(warning);
  }
  panel.append(strip);
}

function renderReferenceMatch(item, card, mode) {
  const via = mode==='lexical' ? '关键词' : card.via;
  const score = card.semantic_score;
  if (!['关键词','语义','关键词与语义'].includes(via)) return;
  const match = document.createElement('div');
  match.className = 'retrieval-match';
  const label = document.createElement('span');
  label.textContent = via+'命中';
  match.append(label);
  if (via!=='关键词' && Number.isFinite(score) && Math.abs(score)<=1) {
    const similarity = document.createElement('small');
    similarity.textContent = '余弦相似度 '+score.toFixed(3);
    match.append(similarity);
  }
  item.firstChild.after(match);
}

function renderLocalSources(panel, manuals, items, lessons) {
  const value = v=>typeof v==='string' ? v.trim() : '';
  const line = (parent, text, cls='')=>{
    if (!text) return;
    const p=document.createElement('p');
    p.className=cls;
    p.textContent=text;
    parent.append(p);
  };
  const section = title=>{
    const box=document.createElement('section');
    box.className='local-sources';
    const heading=document.createElement('strong');
    heading.textContent=title;
    box.append(heading);
    panel.append(box);
    return box;
  };
  if (manuals && typeof manuals==='object' && !Array.isArray(manuals)) {
    const {files,indexed,duplicate_files,duplicate_chunks,superseded,conflicts,mode}=manuals;
    const box=section(joinParts('本地教材与规范',items.length+' 条匹配'));
    box.classList.add('manual-sources');
    const scopes=reportText(manuals.roles).join('、');
    line(box,joinParts(reportCount(files) && files+' 份文件',
      reportCount(indexed) && '已索引 '+indexed.toLocaleString('zh-CN')+' 段',
      mode==='hybrid' ? '混合检索' : mode==='lexical' && '关键词检索',scopes));
    const alerts=joinParts(reportCount(duplicate_files) && duplicate_files>0 && '重复文件 '+duplicate_files+' 份',
      reportCount(duplicate_chunks) && duplicate_chunks>0 && '重复段落 '+duplicate_chunks+' 条',
      reportCount(superseded) && superseded>0 && '已跳过旧版 '+superseded+' 份',
      reportCount(conflicts) && conflicts>0 && '资料冲突 '+conflicts+' 项');
    line(box,[alerts,...reportText(manuals.warnings)].filter(Boolean).join('\n'),'manual-alert');
    if (!items.length && indexed>0) line(box,'本次未找到匹配段落。');
    for (const item of items) {
      const row=document.createElement('article');
      const source=value(item.source).split(/[\\/]/).pop();
      const title=value(item.title);
      const via=['关键词','语义','关键词与语义'].includes(item.via) && item.via;
      const roles=reportText(item.roles).join('、');
      const heading=value(item.heading);
      const subtitle=title!==source && title!==source.replace(/\.[^.]+$/,'') && title!==heading && title;
      line(row,joinParts(heading,subtitle) || title || '资料摘录','local-title');
      line(row,joinParts(source,reportCount(item.page) && item.page>0 && '第 '+item.page+' 页',
        reportCount(item.line) && item.line>0 && '第 '+item.line+(item.kind==='DOCX' ? ' 段或表格行' : ' 行'),
        value(item.version) && '版本 '+item.version,value(item.id)),'manual-position');
      const condition=value(item.condition);
      const text=value(item.text);
      const suffix=' | '+condition;
      line(row,condition && text.endsWith(suffix) ? text.slice(0,-suffix.length) : text,'manual-quote');
      const dims=reportText(item.dimensions);
      if (dims.length) line(row,'尺寸摘录 · '+dims.join('、'),'manual-dimensions');
      if (condition) line(row,'适用条件 · '+condition);
      line(row,joinParts(roles!==scopes && roles,via && via+'命中',value(item.policy)));
      box.append(row);
    }
    if (items.length>2) {
      const more=document.createElement('button');
      more.type='button';
      more.className='manual-toggle';
      const remainder=Array.from(box.querySelectorAll('article')).slice(1);
      const expand=show=>{
        remainder.forEach(row=>{row.hidden=!show;});
        more.setAttribute('aria-expanded',String(show));
        more.textContent=show ? '收起其余摘录' : '再看 '+remainder.length+' 条摘录';
      };
      more.onclick=()=>expand(remainder[0].hidden);
      expand(false);
      remainder[0].before(more);
    }
    line(box,'摘录仅供复核。将资料放入「知识库投递」，下次调研时自动同步。','manual-foot');
  }
  if (lessons.length) {
    const box=section(joinParts('同账号终审项目经验',lessons.length+' 条'));
    box.classList.add('project-lessons');
    for (const lesson of lessons) {
      const row=document.createElement('article');
      line(row,joinParts(value(lesson.title)||value(lesson.topic),reportCount(lesson.projects) && lesson.projects>0 &&
        lesson.projects+' 个项目'),'local-title');
      line(row,value(lesson.method)||value(lesson.practice),'manual-quote');
      if (value(lesson.evidence)) line(row,'终审依据 · '+value(lesson.evidence));
      if (value(lesson.check)) line(row,'本案复核 · '+value(lesson.check));
      box.append(row);
    }
  }
}

function renderImageShelf(panel, shelf, pictures) {
  if (!shelf || typeof shelf!=='object' || Array.isArray(shelf)) return;
  const text = value=>typeof value==='string' ? value.trim() : '';
  const add = (parent, tag, label, cls='')=>{
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=label;
    parent.append(el);
    return el;
  };
  const box=document.createElement('section');
  box.className='image-shelf';
  const head=add(box,'div','','shelf-head');
  add(head,'strong',joinParts('图片参考',pictures.length+' 张匹配'));
  const {files,indexed,duplicates,mode,model,public:publicCount}=shelf;
  add(box,'p',joinParts(reportCount(files) && '本地 '+files+' 个文件',
    reportCount(publicCount) && publicCount>0 && '公共样本 '+publicCount+' 张',
    reportCount(indexed) && '已索引 '+indexed.toLocaleString('zh-CN')+' 张',
    reportCount(duplicates) && duplicates>0 && '重复 '+duplicates+' 张'));
  add(box,'p',mode==='clip' ? joinParts('图文检索',text(model)) : mode==='lexical' ? '标签检索' : '');
  const warnings=reportText(shelf.warnings);
  const validScore=item=>Number.isFinite(item.score) && Math.abs(item.score)<=1;
  if (warnings.length) add(box,'p',warnings.join('\n'),'shelf-warning');
  if (!pictures.length && indexed>0) add(box,'p','本次未找到可用的参考图。');
  if (pictures.length) {
    const grid=add(box,'div','','shelf-grid');
    grid.id='referencePictureList';
    const toggle=add(head,'button','','shelf-toggle');
    toggle.type='button';
    toggle.setAttribute('aria-controls',grid.id);
    const expand=show=>{
      grid.hidden=!show;
      toggle.setAttribute('aria-expanded',String(show));
      toggle.textContent=show ? '收起参考图' : '展开参考图';
    };
    toggle.onclick=()=>expand(grid.hidden);
    expand(pictures.length===1);
    for (const item of pictures) {
      const card=add(grid,'article','');
      const title=text(item.title)||text(item.id)||'参考图片';
      const figure=add(card,'div','','shelf-figure');
      const raw=item.preview;
      const missing=()=>{figure.textContent='缩略图不可用';};
      // Never load a file path or an external URL from the reference report.
      if (typeof raw==='string' && raw.length<=1500000 && /^\/9j\/[A-Za-z0-9+/]*={0,2}$/.test(raw)) {
        const image=document.createElement('img');
        image.alt=title;
        image.addEventListener('error',missing,{once:true});
        image.src='data:image/jpeg;base64,'+raw;
        figure.append(image);
      } else missing();
      const via=['以图找图','文字找图','图文匹配','标签匹配'].includes(item.via) && item.via;
      const score=validScore(item) && '匹配值 '+item.score.toFixed(3);
      add(card,'p',joinParts(text(item.category),via,score),'shelf-meta');
      add(card,'strong',title);
      const source=text(item.source).split(/[\\/]/).pop();
      const id=text(item.public_id)||text(item.id);
      add(card,'p',joinParts(source && '来源 · '+source,!title.includes(id) && id),'shelf-source');
      const compact=title.replace(/\s/g,'');
      const tags=reportText(item.tags).filter(t=>!compact.includes(t.replace(/\s/g,'')));
      if (tags.length) add(card,'p',tags.join('、'),'shelf-tags');
      if (text(item.lesson)) add(card,'p','可借鉴 · '+text(item.lesson),'shelf-lesson');
      if (text(item.check)) add(card,'p','本案复核 · '+text(item.check),'shelf-check');
      if (text(item.policy)) add(card,'p',text(item.policy),'shelf-policy');
    }
  }
  const scope=pictures.some(validScore) ? '匹配值用于比较相关性，尺寸和施工条件须另核。' : '';
  add(box,'p',scope+'将允许工作台共享的图片放入「知识库投递/图片案例」，下次调研时自动同步。','shelf-foot');
  panel.append(box);
}

function renderDrawingReferences(panel, atlas, drawings, transfers, expanded) {
  const text=v=>typeof v==='string' ? v.trim() : '';
  const add=(parent,tag,label='',cls='')=>{
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=label;
    parent.append(el);
    return el;
  };
  const entry=(parent,key,title)=>{
    const row=add(parent,'details');
    row.dataset.reference=key;
    row.open=expanded.has(key);
    add(row,'summary',title);
    return row;
  };
  const line=(row,label,value,cls='')=>{
    if (text(value)) add(row,'p',joinParts(label,text(value)),cls);
  };
  const targets=new Map();
  if (drawings.length || ['lexical','hybrid'].includes(atlas?.mode) || text(atlas?.warning)) {
    const box=add(panel,'section','','local-sources drawing-guides');
    const groups=reportList(atlas.groups).filter(g=>text(g.code) && text(g.name));
    const names=new Map(groups.map(g=>[g.code,g.name]));
    add(box,'strong',joinParts('工程图册',drawings.length+' 张绘图卡匹配'));
    line(box,'',joinParts(reportCount(atlas.total) && '共 '+atlas.total+' 张卡',
      atlas.mode==='hybrid' ? '关键词与语义混合检索' : atlas.mode==='lexical' && '关键词检索'));
    line(box,'',atlas.warning,'manual-alert');
    if (!drawings.length) line(box,'','本次未找到匹配的绘图卡。');
    line(box,'',atlas.scope);
    if (groups.length) {
      const index=entry(box,'groups','查看全部 '+groups.length+' 个图组');
      const grid=add(index,'div','','drawing-groups');
      for (const g of groups) add(grid,'span',joinParts(text(g.code)+' '+text(g.name),reportCount(g.count) && g.count+' 张'));
    }
    for (const c of drawings) {
      const id=text(c.id);
      const row=entry(box,'card-'+id,joinParts(id,text(c.title)));
      if (id) targets.set(id,row);
      line(row,'',joinParts(text(names.get(c.group)),reportText(c.matched).join('、')),'manual-position');
      line(row,'适用情况',c.when);
      for (const [label,values] of [['所需资料',c.inputs],['绘制步骤',c.steps],['校核要点',c.checks]]) {
        const lines=reportText(values);
        if (!lines.length) continue;
        add(row,'p',label,'local-title');
        const list=add(row,'ol');
        for (const value of lines) add(list,'li',value);
      }
      line(row,'关联图组',reportText(c.links).map(k=>names.get(k)||k).join('、'));
      line(row,'暂停条件与处置',c.stop,'manual-alert');
      const refs=reportList(c.refs);
      if (refs.length) add(row,'p','依据与适用范围','local-title');
      for (const ref of refs) {
        const source=add(row,'div','','drawing-source');
        const label=joinParts(text(ref.id),text(ref.title)) || '查看出处';
        let url;
        try { url=new URL(text(ref.url)); } catch { /* Keep the citation readable without a link. */ }
        if (url && ['http:','https:'].includes(url.protocol) && !url.username && !url.password) {
          const link=add(source,'a',label+' ↗');
          link.href=url.href;
          link.target='_blank';
          link.rel='noreferrer noopener';
        } else add(source,'p',label);
        line(source,'',ref.locator,'manual-quote');
        line(source,'',ref.scope);
      }
    }
  }
  if (!transfers.length) return;
  const box=add(panel,'section','','local-sources drawing-guides case-transfers');
  add(box,'strong',joinParts('案例迁移',transfers.length+' 项'));
  for (const t of transfers) {
    const row=entry(box,'case-'+text(t.id),joinParts(text(t.category),text(t.id)) || '参考做法');
    line(row,'',reportText(t.topics).join('、'),'manual-position');
    line(row,'本案做法',t.method,'manual-quote');
    line(row,'方案对照',t.contrast);
    line(row,'本案复核',t.check,'manual-dimensions');
    const colors=reportText(t.palette).filter(c=>/^#[0-9a-f]{6}$/i.test(c));
    if (colors.length) {
      const palette=add(row,'div','','drawing-colors');
      for (const color of colors) add(palette,'span',color).style.setProperty('--swatch',color);
    }
    line(row,'适用限制',t.limit,'manual-alert');
    const cards=reportText(t.cards);
    if (cards.length) {
      const links=add(row,'div','','drawing-links');
      add(links,'span','关联绘图卡');
      for (const key of cards) {
        const target=targets.get(key);
        if (!target) { add(links,'span',key); continue; }
        const button=add(links,'button',key);
        button.type='button';
        button.setAttribute('aria-label','展开 '+target.firstChild.textContent);
        button.onclick=()=>{
          target.open=true;
          target.firstChild.focus();
          target.scrollIntoView({block:'start'});
        };
      }
    }
  }
}

function renderReferences(report) {
  renderMethods(report);
  let panel = $('directorReferences');
  if (!report) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel = document.createElement('details');
    panel.id = 'directorReferences';
    $('director').append(panel);
  }
  const summary = document.createElement('summary');
  const cards = report.cards || [];
  const excluded=new Set(reportList(report.plans?.items).filter(isPlanFallback).map(p=>p.id));
  const notes = new Map(reportList(report.notes).filter(n=>!excluded.has(n.id)).map(n => [n.id,n]));
  const count=report.plans?.items?.length;
  const items=reportList(report.manuals?.items).filter(v=>typeof v.text==='string' && v.text.trim());
  const lessons=reportList(report.lessons).filter(v=>reportText([v.method,v.practice]).length);
  const pictures=reportList(report.visual_library?.items).filter(v=>reportText([v.id,v.title]).length);
  const drawings=reportList(report.atlas?.items).filter(v=>reportText([v.id,v.title]).length);
  const transfers=reportList(report.transfers).filter(v=>reportText([v.method,v.check,v.contrast]).length);
  const expanded=new Set(Array.from(report.atlas || transfers.length
    ? panel.querySelectorAll('details[data-reference][open]') : [],d=>d.dataset.reference));
  summary.textContent = joinParts('设计调研', (cards.length || !(items.length || lessons.length || pictures.length || report.atlas?.mode || drawings.length || transfers.length)) && cards.length+' 条资料',
    drawings.length && drawings.length+' 张绘图卡',
    transfers.length && transfers.length+' 项案例迁移',
    pictures.length && pictures.length+' 张参考图',
    items.length && items.length+' 条教材摘录',
    lessons.length && lessons.length+' 条终审经验', count && count+' 套户型', notes.size && '提议引用 '+notes.size+' 条');
  const status = document.createElement('p');
  status.textContent = joinParts(report.mode, ...Object.entries(report.updates || {}).map(([topic,state]) => topic+' '+state),
    report.warning, report.unmatched?.length && '本次未选出相关资料 · '+report.unmatched.join('、'));
  const list = document.createElement('ul');
  const sources = new Set(['www.archdaily.com','www.home-designing.com','www.ikea.com','www.mohurd.gov.cn','www.bilibili.com']);
  for (const card of cards) {
    const note = notes.get(card.id);
    const item = directorRow(joinParts(card.kind,card.title),[
      note && '本案应用 · '+note.application, note && '仍须核对 · '+note.check,
      card.note, card.excerpt && '…'+card.excerpt+'…', joinParts(card.policy, card.recorded+' 入库')
    ]);
    renderReferenceMatch(item,card,report.retrieval?.mode);
    for (const [href,label] of [[card.url,'查看出处 ↗'],[card.related,'阅读分析 ↗']]) {
      if (!href) continue;
      let url;
      try { url = new URL(href); } catch { continue; }
      if (url.protocol !== 'https:' || !sources.has(url.host) || url.username || url.password) continue;
      const a = document.createElement('a');
      a.href=url.href;
      a.target='_blank';
      a.rel='noreferrer noopener';
      a.textContent=label;
      item.append(a);
    }
    list.append(item);
  }
  panel.replaceChildren(summary,status);
  renderRetrieval(panel,report.retrieval);
  renderDrawingReferences(panel,report.atlas,drawings,transfers,expanded);
  renderImageShelf(panel,report.visual_library,pictures);
  renderLocalSources(panel,report.manuals,items,lessons);
  if (report.plans) panel.append(renderPlanMatches(report.plans,notes));
  panel.append(list);
}

function renderSpaceOptions(report) {
  let panel=$('spaceOptions');
  if (!report) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel=document.createElement('details');
    panel.id='spaceOptions';
    $('director').append(panel);
  }
  const title=document.createElement('summary');
  title.textContent=joinParts('布局优化对照', report.rows.length+' 套备选');
  const intro=document.createElement('p');
  intro.textContent=joinParts(report.original && '原方案 '+report.original, '局部试排 '+report.checks+' 次');
  const list=document.createElement('ul');
  for (const row of report.rows) {
    const li=directorRow(joinParts(row.candidate,row.title,row.selected && '当前展示'),[row.moved.length ? '位置变化 '+row.moved.join('、') : '与原方案位置相同']);
    for (const m of row.measurements) {
      const line=document.createElement('p');
      const value=document.createElement('b');
      value.textContent=m.before+' → '+m.after+' '+m.unit;
      line.className='option-measure';
      if (m.after<m.before) line.classList.add('reduced');
      line.append(joinParts(m.room,m.item!==m.room && m.item,m.label),value);
      li.append(line);
    }
    list.append(li);
  }
  const notes=document.createElement('p');
  notes.textContent=report.log.join('\n');
  const scope=document.createElement('p');
  scope.textContent='空地含通行区。餐组外廓含退椅范围。中心线距离不能替代通道净宽。柜前变化不增加容量，开门和使用范围待核。';
  panel.replaceChildren(title,intro,list,notes,scope);
}

function renderZoning(report) {
  let panel=$('roomZoning');
  if (!report) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel=document.createElement('details');
    panel.id='roomZoning';
    $('director').append(panel);
  }
  const title=document.createElement('summary');
  title.textContent=joinParts('家庭与功能分区', report.rows.length+' 套方案');
  const lead=document.createElement('p');
  lead.textContent=report.targets.join(' · ');
  const list=document.createElement('ul');
  for (const row of report.rows) {
    const lines=row.functions.map(r=>joinParts(r.room, r.uses.join('＋'), r.area+' ㎡',
      r.windows.length && '邻窗 '+r.windows.join('、')));
    const distances=row.paths.map(r=>joinParts('入口至长辈床所在区',r.room,
      Number.isFinite(r.mm) ? (r.mm/1000).toFixed(2)+' m' : '缺少对应路径'));
    const li=directorRow(joinParts(row.candidate,row.selected && '当前展示',row.usage),[
      ...lines,...distances,row.notes.join('')]);
    list.append(li);
  }
  const details=document.createElement('p');
  const {protected:retained,unknown,partition}=report.walls;
  details.textContent=joinParts('保留现状墙','标记承重 '+retained.length+' 段','结构待核 '+unknown.length+' 段',
    partition.length && '隔墙待研究 '+partition.join('、'));
  const note=document.createElement('p');
  note.textContent=['房间用途按家具推定。路线量至房间落点，另核床侧通行、门窗与隔音。',...report.notes].join('\n');
  panel.replaceChildren(title,lead,list,details,note);
}

function visualReview(record) {
  const card=document.createElement('section');
  card.className='aestheticReview';
  const add=(el,text,cls='')=>{
    const line=document.createElement(el);
    line.className=cls;
    line.textContent=text;
    card.append(line);
  };
  const rounds=reportList(record.rounds);
  add('strong',joinParts('审美复核',rounds.length && '采纳 '+rounds.filter(r=>r.accepted).length+' / '+rounds.length+' 项调整'));
  for(const line of reportText(record.notes)) add('p',line);
  for(const round of rounds) {
    add('p',joinParts(round.accepted?'采纳':'保留上版',round.change,round.reason),round.accepted?'adopted':'reverted');
    add('p',['审美','氛围'].map(k=>k+' '+round.before[k]+' → '+round.after[k]).join('　'));
  }
  for(const [label,line] of Object.entries(record.current.facts)) add('p',joinParts(label,line));
  return card;
}

function renderConcepts(report) {
  let panel=$('conceptBoards');
  if (!report) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel=document.createElement('details');
    panel.id='conceptBoards';
    $('director').append(panel);
  }
  const title=document.createElement('summary');
  title.textContent=joinParts('空间概念与材料',report.distinct+' 种空间关系');
  const list=document.createElement('ul');
  for (const row of report.rows) {
    const item=directorRow(joinParts(row.candidate,row.title,row.selected && '当前展示',
      row.blocked && '需返修',scoreLabel(row.total)),[row.location,row.look],row.blocked);
    if (row.palette.length) {
      const colors=document.createElement('div');
      colors.className='conceptColors';
      for(const m of row.palette) {
        const swatch=document.createElement('span');
        if (/^#[0-9a-f]{6}$/i.test(m.color)) swatch.style.backgroundColor=m.color;
        if (Number.isFinite(m.weight)) swatch.style.flexGrow=m.weight;
        swatch.title=m.name+' '+m.weight+'%';
        colors.append(swatch);
      }
      item.append(colors);
    }
    const details=document.createElement('details');
    const name=document.createElement('summary');
    name.textContent=row.aesthetic?'查看审美复核、色板与案例':'查看色板、案例与复核依据';
    details.append(name);
    if (row.aesthetic?.current?.facts) details.append(visualReview(row.aesthetic));
    const dims=Object.entries(row.dimensions||{}).map(([k,v])=>k+' '+v).join(' · ');
    const lines=[row.rooms.length && '适用分区 '+row.rooms.join('、'),
      ...row.palette.map(m=>joinParts(m.id,m.name,m.weight+'%',m.maintenance)),
      ...row.sources.map(c=>joinParts(c.id,c.status,c.application)),...row.checks,
      dims && '专业分项（满分 10） '+dims];
    for(const line of lines.filter(Boolean)) {
      const p=document.createElement('p');
      p.textContent=line;
      details.append(p);
    }
    const costs=document.createElement('p');
    costs.textContent=row.cost;
    item.append(costs,details);
    list.append(item);
  }
  const scope=document.createElement('p');
  scope.textContent=report.scope;
  panel.replaceChildren(title,list,scope);
}

const reportList=v=>Array.isArray(v) ? v.filter(Boolean) : [];
const reportText=v=>reportList(v).filter(s=>typeof s==='string' && s.trim());
const reportCount=n=>Number.isInteger(n) && n>=0;
const reportLength=n=>Number.isFinite(n) && n>=0 ? (n/1000).toFixed(2)+' m' : '';
const reportRatio=(n,d)=>reportCount(n) && reportCount(d) && d>0 && n<=d ? n+'/'+d : '';

function renderPartitionStudy(data,selected) {
  const status={unverified:'墙体属性待核',restricted:'保留现状墙',simulated:'已做隔墙推演',infeasible:'暂无可行改动'};
  const panel=$('remodelPartition');
  panel.hidden=!data;
  if (!data) return;
  const eligible=reportText(data.eligible);
  const label=Object.hasOwn(status,data.status) ? status[data.status] : '隔墙条件待核';
  $('remodelWallStatus').textContent=joinParts('墙体核对',selected,label);
  $('remodelWallCounts').textContent=joinParts(
    reportCount(data.total) && '共 '+data.total+' 段',
    Array.isArray(data.protected) && '保护 '+data.protected.length+' 段',
    Array.isArray(data.unknown) && '待核 '+data.unknown.length+' 段',
    eligible.length && '可推演 '+eligible.join('、'));
  const trials=reportList(data.trials);
  $('remodelWallBasis').textContent=reportText(data.reasons).join('\n') ||
    (trials.length ? '仅比较隔墙改动的影响。待审方案仍保留原墙。' : '保留原墙。');
  $('remodelTrials').replaceChildren(...trials.map(t=>{
    const pass=t.status==='pass';
    const comparison=(name,a,b)=>[a,b].every(n=>Number.isFinite(n) && n>=0) && name+' '+a+' → '+b+' mm';
    return directorRow(joinParts(t.wall_id,t.opening_id,t.action,pass?'试算通过':t.status==='blocked'?'未通过':'待核'),
      [comparison('开口跨度',t.before_mm,t.after_mm),comparison('试算直行宽度',t.before_route_mm,t.after_route_mm),
       t.reason],!pass);
  }));
}

const planSvg=value=>typeof value==='string' && /^data:image\/svg\+xml;base64,[a-z\d+/]+=*$/i.test(value);
const coordinate=v=>Number.isFinite(v) && Math.abs(v)<=1e9;
const validPoint=p=>Array.isArray(p) && p.length===2 && p.every(coordinate);
function diagramBounds(diagram) {
  const box=diagram?.view_box;
  if (Array.isArray(box) && box.length===4 && box.every(coordinate) && box[2]>0 && box[3]>0 && planSvg(diagram.base))
    return box;
}

function showRemodelRoutes(row) {
  const plan=$('remodelPlan'), modes=$('remodelModes'), map=$('remodelRouteMap');
  const image=$('remodelRouteBase'), lines=$('remodelRouteLine'), legend=$('remodelLegend');
  const candidate=workflow.spatial?.candidates?.find(c=>c.id===row.candidate);
  const src=candidate?.use_review?.preview;
  const diagram=candidate?.scene_review?.diagram, box=diagramBounds(diagram);
  const modesList=[];
  plan.hidden=true;
  plan.removeAttribute('src');
  map.setAttribute('hidden','');
  image.removeAttribute('href');
  lines.replaceChildren();
  legend.textContent='';
  if (box) {
    const [left,top,width,height]=box;
    const paths=row.metrics?.elder_paths;
    for (const route of reportList(row.elder_routes)) {
      const points=route.polyline;
      const length=paths?.[route.id];
      if (!measured(length) || !Array.isArray(points) || points.length<2 || !points.every(p=>validPoint(p)
        && left<=p[0] && p[0]<=left+width && top<=-p[1] && -p[1]<=top+height)) continue;
      const actual=points.slice(1).reduce((sum,[x,y],i)=>sum+Math.hypot(x-points[i][0],y-points[i][1]),0);
      if (Math.abs(actual-length)>.501) continue;
      modesList.push({name:'长辈路线 '+route.id,length,points:points.map(([x,y])=>[x,-y])});
    }
    modesList.sort((a,b)=>b.length-a.length);
    if (modesList.length) {
      map.setAttribute('viewBox',box.join(' '));
      ['x','y','width','height'].forEach((key,i)=>image.setAttribute(key,box[i]));
      image.setAttribute('href',diagram.base);
    }
  }
  if (planSvg(src)) {
    plan.alt=row.candidate+' 家具使用侧和到达路线';
    plan.src=src;
    modesList.push({name:'全部使用侧'});
  }

  function draw(tag,attrs) {
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    lines.append(node);
  }
  function show(mode) {
    for (const b of modes.children) b.setAttribute('aria-pressed',String(b.textContent===mode.name));
    plan.hidden=Boolean(mode.points);
    map.toggleAttribute('hidden',!mode.points);
    if (!mode.points) {
      legend.textContent='蓝线通往家具使用侧。绿色为通过，红色为受阻，黄色为退椅或待核范围。';
      return;
    }
    const unit=box[2]/360, path=mode.points.join(' ');
    map.setAttribute('aria-label',row.candidate+' '+mode.name+' · '+mode.length+' mm');
    lines.replaceChildren();
    for (const [stroke,width] of [['white',6],['#155ea2',3.5]])
      draw('polyline',{points:path,fill:'none',stroke,'stroke-width':width*unit,'stroke-linejoin':'round'});
    const [x,y]=mode.points[0], [cx,cy]=mode.points.at(-1);
    draw('circle',{cx:x,cy:y,r:6*unit,stroke:'white','stroke-width':2*unit,fill:'#155ea2'});
    draw('rect',{x:cx-6*unit,y:cy-6*unit,width:12*unit,height:12*unit,rx:2*unit,
      fill:'#b54614',stroke:'white','stroke-width':2*unit});
    legend.textContent='蓝色圆点为入口，橙色方块为床侧落点。图示路线长约 '+mode.length+' mm。';
  }
  modes.hidden=modesList.length<2;
  modes.replaceChildren(...modesList.map(mode=>{
    const button=document.createElement('button');
    button.type='button';
    button.textContent=mode.name;
    button.onclick=()=>show(mode);
    return button;
  }));
  if (modesList.length) show(modesList[0]);
}

function showRemodelCase(row,base) {
  const checks=reportList(row.findings);
  const level={risk:'需改善',unknown:'待核',ok:'已核对'};
  const kind=c=>Object.hasOwn(level,c.level) ? c.level : 'unknown';
  const priority=c=>Object.keys(level).indexOf(kind(c));
  checks.sort((a,b)=>priority(a)-priority(b));
  $('remodelCandidate').textContent=joinParts('正在比较 '+row.candidate,row.tier,
    reportCount(row.issues) && row.issues>0 && row.issues+' 项硬冲突');
  const changes=reportText(row.changes);
  const delta=row.elder_delta_mm;
  if (base && base!==row.candidate && Number.isFinite(delta))
    changes.push('长辈到床侧'+(delta ? '比 '+base+(delta>0?' 多走 ':' 少走 ')+Math.abs(delta)+' mm。' : '与 '+base+' 距离相同。'));
  $('remodelChanges').textContent=changes.join('\n');
  showRemodelRoutes(row);
  const scenes=row.scenes;
  $('remodelScene').textContent=joinParts(
    reportCount(scenes?.staggered) && scenes.staggered>0 && '需错峰 '+scenes.staggered+' 项',
    reportCount(scenes?.conflict) && scenes.conflict>0 && '双人冲突 '+scenes.conflict+' 项',
    reportCount(scenes?.unknown) && scenes.unknown>0 && '场景待核 '+scenes.unknown+' 项',
    reportCount(row.use?.risks) && row.use.risks>0 && '开口预警 '+row.use.risks+' 处');
  $('remodelFindings').replaceChildren(...checks.map(c=>
    directorRow(joinParts(level[kind(c)],c.label,reportText(c.objects).join('、')),[c.detail],kind(c)==='risk')));
}

function renderRemodel(report,chosen) {
  const panel=$('remodelReview');
  const options=reportList(report?.rows).filter(r=>typeof r.candidate==='string' && r.candidate);
  const revision=JSON.stringify([project?.id,workflow?.revision,chosen]);
  if (panel.dataset.revision!==revision || !report) {
    panel.open=false;
    delete panel.dataset.preview;
    panel.dataset.revision=revision;
  }
  const notes=reportText(report?.notes);
  panel.hidden=!options.length && !report?.partition && !notes.length;
  if (panel.hidden) return;
  const selected=options.find(r=>r.candidate===chosen) || options.find(r=>r.selected);
  $('remodelTitle').textContent=joinParts('户型诊断与改造对比',options.length && options.length+' 套方案');
  $('remodelIntent').textContent=joinParts(...reportText(report.targets));
  const search=joinParts(reportCount(report.rounds) && report.rounds>0 && '复核 '+report.rounds+' 轮',
    reportCount(report.combinations) && report.combinations>0 && '比较 '+report.combinations+' 种组合',
    reportCount(report.reviews) && report.reviews>0 && '复测 '+report.reviews+' 次');
  $('remodelNotes').textContent=[search,...notes].filter(Boolean).join('\n');
  const reason=String(workflow.director?.decision?.reason || '');
  $('remodelTradeoffs').textContent=reportText(report.tradeoffs).filter(s=>!reason.includes(s)).join('\n');
  renderPartitionStudy(report.partition,selected?.candidate);
  $('remodelTable').hidden=$('remodelCase').hidden=$('remodelLimits').hidden=$('remodelBasis').hidden=!options.length;
  if (!options.length) return;

  // Preview changes are local. The actual recommendation and both gates stay bound to the original decision.
  $('remodelBasis').textContent=joinParts(selected && '当前草图 '+selected.candidate,
    options.length>1 && '点列头切换预览，改动相对首套试排');
  const headers=$('remodelChoices'), metrics=$('remodelMetrics');
  const corner=document.createElement('th');
  corner.scope='col';
  corner.textContent='方案';
  headers.replaceChildren(corner);
  metrics.replaceChildren();
  const choices=options.map((r,i)=>{
    const th=document.createElement('th');
    th.scope='col';
    const button=document.createElement('button');
    button.type='button';
    button.value=r.candidate;
    button.setAttribute('aria-controls','remodelCase');
    const tier=document.createElement('span');
    tier.textContent=r.tier || '试排';
    button.append(r.candidate,tier);
    button.onclick=()=>preview(i);
    th.append(button);
    headers.append(th);
    return button;
  });
  function metric(label,format) {
    const values=options.map(r=>format(r,r.metrics||{}));
    if (!values.some(Boolean)) return;
    const row=metrics.insertRow();
    const th=document.createElement('th');
    th.scope='row';
    th.textContent=label;
    row.append(th);
    for (const value of values) row.insertCell().textContent=value || '待核';
  }
  const zones=together=>together===true?'同区':together===false?'分开':'';
  const count=v=>reportCount(v) ? String(v) : '';
  const grade=n=>Number.isFinite(n) ? String(Math.round(n*100)/100) : '';
  metric('综合分',r=>r.issues>0 ? '需修改' : grade(r.total));
  metric('几何分',r=>grade(r.geometry));
  metric('家庭适配分',r=>grade(r.score));
  metric('依据覆盖',r=>Number.isFinite(r.coverage) && r.coverage>=0 && r.coverage<=1 ? Math.round(r.coverage*100)+'%' : '');
  metric('长辈到床侧',(_,m)=>reportLength(m.elder_mm));
  metric('儿童床桌',(_,m)=>zones(m.study));
  metric('办公与客餐',(_,m)=>typeof m.work==='boolean' ? zones(!m.work) : '');
  metric('客餐关系',(_,m)=>zones(m.together));
  metric('邻窗床桌',(_,m)=>reportRatio(m.glazing,m.daylight_total) || count(m.glazing));
  metric('外窗线索',(_,m)=>reportRatio(m.daylight,m.daylight_total) || count(m.daylight));
  metric('睡区穿行',(_,m)=>reportCount(m.sleep_crossings) ? m.sleep_crossings+' 次' : '');
  metric('同时可行',r=>reportRatio(r.scenes?.clear,r.scenes?.total));
  metric('到位通过',r=>reportRatio(r.use?.passed,r.use?.total));
  $('remodelLimits').textContent=[
    options.some(r=>reportCount(r.metrics?.daylight) || reportCount(r.metrics?.glazing)) &&
      '按床桌所在分区的邻窗线索计数。外窗线索还需与外轮廓吻合，实际采光待核。',
    options.some(r=>reportLength(r.metrics?.elder_mm)) && '长辈路线从入口量至床侧，取最长值。'
  ].filter(Boolean).join('');
  function preview(index) {
    const row=options[index];
    panel.dataset.preview=row.candidate;
    choices.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    for (const line of metrics.rows)
      Array.from(line.cells).forEach((c,i)=>c.classList.toggle('previewed',i===index+1));
    showRemodelCase(row,report.baseline_id);
    const selector=$('useCandidate');
    if (selector.value!==row.candidate && Array.from(selector.options).some(o=>o.value===row.candidate)) {
      selector.value=row.candidate;
      selector.onchange();
    }
  }
  const current=options.find(r=>r.candidate===panel.dataset.preview) || selected || options[0];
  preview(options.indexOf(current));
}

$('useCandidate').addEventListener('change',e=>{
  if (!$('remodelReview').hidden)
    Array.from($('remodelChoices').querySelectorAll('button')).find(b=>b.value===e.target.value)?.click();
});

const nonnegative=n=>Number.isFinite(n) && n>=0;
const widthText=n=>nonnegative(n) ? Number(n.toFixed(3))+' mm' : '待核';

// Show multiple cabinets only when their joint trial is evidenced in this report.
function renderStorageMap(diagram,items) {
  const map=$('storageMap'), image=$('storageBase'), zoom=$('storageZoom');
  const overlay=$('storageOverlay');
  const box=diagramBounds(diagram);
  map.setAttribute('hidden','');
  $('storageControls').hidden=true;
  image.removeAttribute('href');
  overlay.replaceChildren();
  zoom.onclick=null;
  if (!box || !items.length) return false;
  const [left,top,width,height]=box;
  const shapes=items.flatMap(s=>[s.operation,s.polygon]);
  if (!shapes.every(poly=>Array.isArray(poly) && poly.length>=3 &&
      poly.every(p=>validPoint(p) && p[0]>=left && p[0]<=left+width && -p[1]>=top && -p[1]<=top+height))) return false;

  ['x','y','width','height'].forEach((key,i)=>image.setAttribute(key,box[i]));
  image.setAttribute('href',diagram.base);
  for (const [index,poly] of shapes.entries()) {
    const node=document.createElementNS('http://www.w3.org/2000/svg','polygon');
    node.setAttribute('class',index%2?'body':'operation');
    node.setAttribute('points',poly.map(([x,y])=>[x,-y]).join(' '));
    overlay.append(node);
  }
  map.setAttribute('aria-label',joinParts('试放柜体与操作面',...items.map(s=>joinParts(s.room_id,widthText(s.width_mm)))));
  map.removeAttribute('hidden');
  $('storageControls').hidden=false;

  // Keep the same drawing scale on both axes when centering a close-up near an edge.
  const all=shapes.flat();
  const x=all.map(p=>p[0]),y=all.map(p=>-p[1]);
  const extent=v=>Math.max(...v)-Math.min(...v);
  const scale=Math.min(1,Math.max(.25,1.7*extent(x)/width,1.7*extent(y)/height));
  const start=(v,lo,size)=>Math.min(lo+size*(1-scale),Math.max(lo,(Math.min(...v)+Math.max(...v)-size*scale)/2));
  const detail=[start(x,left,width),start(y,top,height),width*scale,height*scale];
  zoom.hidden=scale===1;
  function setView(close) {
    map.setAttribute('viewBox',(close ? detail : box).join(' '));
    zoom.textContent=close?'查看全图':'放大柜位';
    zoom.onclick=()=>setView(!close);
  }
  setView(false);
  return true;
}

function renderOptimizationStudies(report,selected,reset) {
  const storage=report?.storage,wet=report?.wet;
  const samples=reportList(report?.suggestions).filter(s=>measured(s.width_mm) && measured(s.depth_mm));
  const picker=$('storageChoice');
  const previous=reset ? '' : picker.value;
  $('storageTitle').textContent=joinParts(selected,'收纳柜宽');
  const widths=[];
  for (const [title,value,optional] of [['已布置',storage?.installed_mm],['可用',storage?.usable_mm],
                                ['目标',storage?.target_mm,true],['缺口',storage?.gap_mm,true]]) {
    if (!nonnegative(value) && optional) continue;
    const item=document.createElement('div');
    const label=document.createElement('dt'),amount=document.createElement('dd');
    label.textContent=title;
    amount.textContent=widthText(value);
    item.append(label,amount);
    widths.push(item);
  }
  $('storageWidths').replaceChildren(...widths);
  $('storageItems').replaceChildren(...reportList(storage?.items).map(s=>
    directorRow(joinParts(s.room_id,s.id,widthText(s.width_mm),
      s.status==='pass'?'可用':s.status==='blocked'?'受阻':'待核'),[s.reason],s.status==='blocked')));
  $('storageNotes').textContent=reportText(storage?.notes).join('\n');
  const diagram=workflow.spatial?.candidates?.find(c=>c.id===selected)?.scene_review?.diagram;
  const options=samples.map((s,i)=>new Option(joinParts('单项 '+(i+1),s.room_id,
    Number(s.width_mm.toFixed(1))+' × '+widthText(s.depth_mm)),String(i)));
  const trial=report.combination;
  const ids=reportText(trial?.room_ids);
  const combined=ids.length>1 && new Set(ids).size===ids.length;
  const group=ids.map(id=>samples.find(s=>s.room_id===id));
  $('storageCombination').hidden=!combined;
  if (combined) {
    const rooms=ids.join('、');
    $('storageTogether').textContent=joinParts('合并试放复测',rooms);
    $('storageEstimate').textContent=joinParts('试放新增 '+widthText(trial.total_mm),
      '合计可用 '+widthText(trial.usable_mm),nonnegative(trial.gap_mm) && '预计缺口 '+widthText(trial.gap_mm));
    $('storageConditions').textContent=reportText(trial.notes).join('\n');
    options.unshift(new Option(joinParts('合并试放',rooms),'combined'));
  }
  picker.replaceChildren(...options);
  $('storageTrials').hidden=!options.length;
  picker.onchange=()=>{
    const many=picker.value==='combined';
    const items=many ? group : [samples[picker.value]];
    const mapped=renderStorageMap(diagram,items.every(Boolean) ? items : []);
    const activities=reportList((many ? trial : items[0])?.activities);
    const clear=activities.filter(a=>a.status==='clear').length;
    const distances=activities.map(a=>a.minimum_mm);
    const result=activities.length && joinParts('一人用柜、另一人到位',
      '同时通过 '+clear+'/'+activities.length+' 项',distances.every(nonnegative) &&
        '最小中心距 '+widthText(Math.min(...distances)));
    $('storageReason').textContent=[!many && items[0]?.reason,result,!mapped &&
      '平面叠图依据不足，位置待核。'].filter(Boolean).join('\n');
  };
  if (options.some(o=>o.value===previous)) picker.value=previous;
  picker.onchange();

  const rooms=reportList(wet?.rooms);
  $('wetTitle').textContent=joinParts(selected,'厨卫复核',
    wet?.status==='unknown' || !rooms.length ? '用途或设施待核' :
    joinParts(reportCount(wet.risks) && wet.risks+' 项风险',reportCount(wet.unknown) && wet.unknown+' 项待核'));
  $('wetNotes').textContent=reportText(wet?.notes).join('\n');
  $('wetChecks').replaceChildren(...rooms.flatMap(room=>{
    const label=joinParts(room.room_id,room.kind==='kitchen'?'厨房':room.kind==='bathroom'?'卫生间':'用途待核');
    return reportList(room.checks).map(c=>directorRow(
      joinParts(label,c.label,c.status==='pass'?'通过':c.status==='risk'?'需改善':'待核'),[c.detail],c.status==='risk'));
  }));
}

function renderOptimization(report,chosen) {
  const panel=$('optimizationReview'),selected=chosen || report?.selected;
  const rows=reportList(report?.rows).filter(r=>typeof r.candidate==='string' && r.candidate);
  const active=rows.find(r=>r.candidate===selected);
  const version=JSON.stringify([project?.id,workflow?.revision,selected]);
  const reset=version!==panel.dataset.version || !report;
  if (reset) {
    panel.open=false;
    panel.dataset.version=version;
    delete panel.dataset.preview;
  }
  panel.hidden=!active || (report.selected && selected!==report.selected);
  if (panel.hidden) return;
  $('optimizationTitle').textContent=joinParts('主动空间优化',selected,
    reportCount(active.accepted) && (active.accepted?'采纳 '+active.accepted+' 次':'保留原试排'));
  renderOptimizationStudies(report,selected,reset);
  const choices=$('optimizationChoices');
  choices.hidden=rows.length<2;
  choices.replaceChildren(...rows.map(r=>{
    const button=document.createElement('button');
    button.type='button';
    button.textContent=joinParts(r.candidate,r===active && '当前草图');
    button.value=r.candidate;
    button.setAttribute('aria-controls','optimizationCase');
    button.onclick=()=>show(r);
    return button;
  }));
  function show(row) {
    panel.dataset.preview=row.candidate;
    const current=row===active;
    for (const b of choices.children) b.setAttribute('aria-pressed',String(b.value===row.candidate));
    $('optimizationResult').textContent=joinParts(row.candidate,
      reportCount(row.attempts) && '试排 '+row.attempts+' 次',reportCount(row.accepted) && '采纳 '+row.accepted+' 次');
    const table=$('optimizationMetrics');
    table.replaceChildren();
    for (const [key,label,direction] of [
      ['elder_mm','长辈到床侧',-1],['pass_count','到位通过',1],['clear','同时可行',1],
      ['staggered','需错峰',-1],['conflict','双人冲突',-1],['delay_s','最长已测错峰',-1],
      ['wet_risks','厨卫已测风险',-1],['work_mm','洗切炒路线',-1]]) {
      const values=[row.before?.[key],row.after?.[key]];
      const length=key.endsWith('_mm');
      const known=length || key==='delay_s' ? nonnegative : reportCount;
      if (!values.some(known)) continue;
      const line=table.insertRow();
      const name=document.createElement('th');
      name.scope='row';
      name.textContent=label;
      line.append(name);
      for (const n of values) line.insertCell().textContent=!known(n)?'待核':
        length?widthText(n):key==='delay_s'?Number(n.toFixed(3))+' 秒':n+' 项';
      if (values.every(known) && values[0]!==values[1])
        line.className=(values[1]-values[0])*direction>0?'gain':'loss';
    }
    $('optimizationTable').hidden=!table.rows.length;
    $('optimizationMoves').replaceChildren(...reportList(row.moves).map(m=>
      directorRow(joinParts(m.id,adjustmentLabel(m)),[m.reason])));
    $('optimizationNotes').textContent=reportText(row.notes).join('\n');
    $('storageStudy').hidden=!current || !report.storage;
    $('wetStudy').hidden=!current || !report.wet;
    $('optimizationScope').textContent=current ? reportText(report.notes).join('\n') :
      '正在预览 '+row.candidate+'。切回当前草图 '+selected+' 可查看该方案的专项复核。';
  }
  show(rows.find(r=>r.candidate===panel.dataset.preview) || active);
}

// Cabinet projections use the section solver's left/bottom origin, in mm.
// The plan overlay uses only the selected candidate's already-rendered base.
const joineryText=v=>typeof v==='string' ? v.trim() : '';
const cabinetSource=c=>c.source==='placed'?'已布置':c.source==='trial'?'试放':'来源待核';
const joineryMark=s=>s==='pass'?'通过':s==='risk'?'需改善':'待核';
const joineryNumber=n=>Number(n.toFixed(2));
const cabinetDim=n=>measured(n)&&coordinate(n)?joineryNumber(n)+' mm':'待核';

function cabinetFigure(c,diagram) {
  const svg=$('joineryImage'),view=$('joineryView'),legend=$('joineryLegend');
  const w=c.width_mm,h=c.height_mm;
  const solid=n=>measured(n) && coordinate(n);
  const inside=(x,length,limit)=>nonnegative(x) && solid(length) && x+length<=limit+.001;
  const boards=reportList(c.panels),bays=reportList(c.bays);
  const valid=[w,h].every(solid) && c.status!=='blocked' && !reportList(c.errors).length &&
    boards.length>0 && bays.length>0 &&
    boards.every(p=>inside(p.x_mm,p.width_mm,w) && inside(p.z_mm,p.height_mm,h)) &&
    bays.every(b=>inside(b.x_mm,b.width_mm,w) && reportList(b.sections).length>0 &&
      reportList(b.sections).every(s=>inside(s.z_mm,s.height_mm,h)));
  const box=diagramBounds(diagram);
  const polygon=c.polygon;
  const located=box && Array.isArray(polygon) && polygon.length===4 &&
    polygon.every(p=>validPoint(p) && p[0]>=box[0] && p[0]<=box[0]+box[2] &&
      -p[1]>=box[1] && -p[1]<=box[1]+box[3]);
  $('joinerySize').textContent='宽 '+cabinetDim(w)+'　高 '+cabinetDim(h)+'　深 '+cabinetDim(c.depth_mm);
  svg.replaceChildren();
  svg.setAttribute('hidden','');
  view.replaceChildren();
  view.onchange=null;
  if (valid) view.add(new Option('内部立面','elevation'));
  if (located) view.add(new Option('柜位平面','plan'));
  const back=c.back_panel;
  const sectioned=valid && back?.kind==='back' && inside(back.z_mm,back.height_mm,h) &&
    solid(c.depth_mm) && solid(c.net_depth_mm) && solid(back.depth_mm) && nonnegative(c.front_allowance_mm) &&
    Math.abs(c.net_depth_mm+back.depth_mm+c.front_allowance_mm-c.depth_mm)<.001 &&
    boards.filter(p=>['shelf','bottom','top'].includes(p.kind)).every(p=>solid(p.depth_mm) && p.depth_mm<=c.net_depth_mm+.001);
  if (sectioned) bays.forEach((b,i)=>view.add(new Option(joinParts('第 '+(i+1)+' 列中剖',joineryText(b.role)),String(i))));
  view.hidden=view.options.length<2;
  const add=(tag,attrs,text)=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
    if (text!==undefined) node.textContent=text;
    svg.append(node);
    return node;
  };
  const label=joinParts(joineryText(c.room_id),joineryText(c.id),cabinetSource(c));
  function draw() {
    svg.replaceChildren();
    svg.removeAttribute('hidden');
    if (view.value==='plan') {
      svg.setAttribute('viewBox',box.join(' '));
      svg.setAttribute('aria-label',label+' 柜位平面');
      add('image',{href:diagram.base,x:box[0],y:box[1],width:box[2],height:box[3],preserveAspectRatio:'none'});
      add('polygon',{class:'footprint',points:polygon.map(([x,y])=>[x,-y]).join(' ')});
      legend.textContent=joinParts('蓝色为当前柜位',label);
      return;
    }

    const cut=sectioned && bays[view.value];
    const span=cut ? c.depth_mm : w;
    const unit=Math.max(span/24,h/28), tick=unit*.22;
    svg.setAttribute('viewBox',[-3.7*unit,-3*unit,span+5*unit,h+5.5*unit].join(' '));
    svg.setAttribute('aria-label',joinParts(label,view.selectedOptions[0].text,$('joinerySize').textContent));
    const text=(x,y,content,size,cls,angle=0)=>add('text',{x,y,'font-size':size,
      class:cls,'text-anchor':'middle','dominant-baseline':'central',transform:'rotate('+angle+' '+x+' '+y+')'},content);
    const line=(x1,y1,x2,y2)=>add('line',{x1,y1,x2,y2});
    const slash=(x,y)=>line(x-tick,y+tick,x+tick,y-tick);
    function horizontal(x,width,y,start,sign,cls) {
      const end=x+width;
      for (const edge of [x,end]) {
        line(edge,start,edge,y+sign*unit*.36);
        slash(edge,y);
      }
      line(x,y,end,y);
      if (width>=unit*2.6 || sign<0)
        text(x+width/2,y+sign*unit*.96,joineryNumber(width),unit,cls);
    }
    let visibleBays=bays,visibleBoards=boards;
    if (cut) {
      const middle=cut.x_mm+cut.width_mm/2;
      visibleBays=[{...cut,x_mm:c.front_allowance_mm,width_mm:c.net_depth_mm}];
      visibleBoards=boards.filter(p=>['bottom','top','shelf','plinth'].includes(p.kind) &&
        p.x_mm<=middle && middle<=p.x_mm+p.width_mm)
        .map(p=>({...p,x_mm:c.front_allowance_mm,width_mm:p.depth_mm}));
      add('rect',{class:'back',x:span-back.depth_mm,y:h-back.z_mm-back.height_mm,width:back.depth_mm,height:back.height_mm});
      if (c.front_allowance_mm>0)
        add('rect',{class:'allowance',x:0,y:0,width:c.front_allowance_mm,height:h-back.z_mm});
    }
    for (const b of visibleBays) {
      const x=b.x_mm,width=b.width_mm;
      for (const section of b.sections) {
        const height=section.height_mm, y=h-section.z_mm-height;
        const role=joineryText(section.role) || joineryText(b.role) || '待核';
        add('rect',{x,y,width,height,class:'bay'});
        const size=Math.min(unit,width/(role.length+.45));
        const both=height>2.8*unit && width>=unit*2.6;
        if (size>=.8*unit && height>=1.35*unit) {
          text(x+width/2,y+height/2-(both ? .62*unit : 0),role,size,'function');
          if (both) text(x+width/2,y+height/2+.65*unit,joineryNumber(height),unit*.9,'clearance');
        } else if (height>=unit*1.2 && width>=unit*2.6) {
          text(x+width/2,y+height/2,joineryNumber(height),unit*.9,'clearance');
        }
      }
      horizontal(x,width,h+.7*unit,h+.15*unit,1,'net');
    }
    for (const p of visibleBoards) {
      add('rect',{class:p.kind==='plinth'?'board plinth':'board',
        x:p.x_mm,y:h-p.z_mm-p.height_mm,width:p.width_mm,height:p.height_mm});
    }
    horizontal(0,span,-unit,-unit*.2,-1,'total');
    for (const y of [0,h]) {
      line(-unit*.2,y,-unit*1.5,y);
      slash(-unit,y);
    }
    line(-unit,0,-unit,h);
    text(-unit*2.1,h/2,joineryNumber(h),unit,'total',-90);
    legend.textContent=cut?'左前右背 · 下方为净深，单位 mm。底座按前沿试排，退距待核。':
      '下方为分区净宽，格内为净高 · 单位 mm';
  }
  view.onchange=draw;
  if (valid) draw();
  else if (located) {
    draw();
    legend.textContent+='。立面尺寸或板件资料待核。';
  } else legend.textContent='柜位或板件尺寸依据不足，立面待核。';
  return valid;
}

function renderJoinery(report,chosen) {
  const panel=$('joineryReview'),picker=$('joineryChoice'),candidate=joineryText(report?.candidate);
  const cabinets=reportList(report?.cabinets).filter(c=>joineryText(c.id));
  const corners=reportList(report?.corners),wet=report?.wet;
  const version=JSON.stringify([project?.id,workflow?.revision,candidate]);
  const stale=!candidate || candidate!==chosen || !(cabinets.length || corners.length || wet || reportText(report.notes).length);
  const reset=stale || panel.dataset.version!==version;
  if (reset) {
    panel.open=false;
    $('joineryNodes').open=false;
    panel.dataset.version=version;
    picker.onchange=null;
    picker.replaceChildren();
    $('joineryImage').replaceChildren();
    $('joineryView').onchange=null;
    $('joineryView').replaceChildren();
  }
  panel.hidden=stale;
  if (stale) return;
  $('joineryTitle').textContent=joinParts('全屋定制与立面深化',candidate,cabinets.length && cabinets.length+' 组柜体');
  $('joineryStudy').hidden=!cabinets.length;
  const diagram=workflow.spatial?.candidates?.find(c=>c.id===candidate)?.scene_review?.diagram;
  const previous=picker.value;
  picker.replaceChildren(...cabinets.map((c,i)=>new Option(joinParts(joineryText(c.id),joineryText(c.room_id),
    cabinetSource(c),cabinetDim(c.width_mm)),String(i))));
  if (previous && cabinets[previous]) picker.value=previous;
  const show=()=>{
    const c=cabinets[picker.value];
    if (!c) return;
    const state=c.status==='blocked'?'数据冲突，暂缓深化':c.status==='specified'?'参数已指定':'概念试算';
    $('joineryState').textContent=joinParts(c.source==='trial'?'试放柜位，未纳入草图及正式出图':
      c.source==='placed'?'当前方案已布置':'柜位来源待核',state);
    $('joineryState').classList.toggle('trial',c.source!=='placed' || c.status==='blocked');
    const valid=cabinetFigure(c,diagram);
    const table=$('joineryBays'),body=table.tBodies[0];
    table.hidden=!valid;
    body.replaceChildren();
    if (valid) {
      const bays=reportList(c.bays).sort((a,b)=>a.x_mm-b.x_mm);
      for (const [index,b] of bays.entries()) {
        const tr=body.insertRow(),name=document.createElement('th');
        name.scope='row';
        name.textContent=joinParts(index+1,joineryText(b.role));
        tr.append(name);
        tr.insertCell().textContent=cabinetDim(b.width_mm);
        tr.insertCell().textContent=reportList(b.sections).sort((a,b)=>b.z_mm-a.z_mm)
          .map(s=>joinParts(joineryText(s.role),cabinetDim(s.height_mm))).join('\n');
      }
    }
    $('joineryBoard').textContent=joinParts('板厚 '+cabinetDim(c.board_mm),'背板 '+cabinetDim(c.back_mm),
      '底座 '+widthText(c.plinth_mm),'净深 '+cabinetDim(c.net_depth_mm),
      nonnegative(c.front_allowance_mm) && '前部预留 '+widthText(c.front_allowance_mm),
      nonnegative(c.opening_extension_mm) ? '开合外伸 '+widthText(c.opening_extension_mm) : '开合外伸待核');
    $('joineryVolume').textContent=valid && nonnegative(c.net_litres)?
      '分格净空合计约 '+Number(c.net_litres.toFixed(1))+' L，实际可放物品受五金和开合限制。':'';
    for (const [key,label,items] of [['Errors','需修正',c.errors],['Assumptions','试算假设',c.assumptions],['Pending','待核',c.pending]]) {
      const content=reportText(items);
      $('joinery'+key).textContent=content.length?label+' · '+content.join('\n'):'';
    }
    const nodes=reportList(c.nodes);
    $('joineryNodes').hidden=!nodes.length;
    $('joineryNodeTitle').textContent=joinParts('构造节点说明',nodes.length+' 项');
    $('joineryDetails').replaceChildren(...nodes.map(n=>directorRow(
      joinParts(joineryText(n.id),joineryText(n.title)),[joineryText(n.detail)])));
  };
  picker.onchange=show;
  show();
  $('joineryCorners').hidden=!corners.length;
  $('joineryPairs').replaceChildren(...corners.map(r=>directorRow(
    joinParts(reportText(r.ids).join(' 与 '),joineryMark(r.status)),[joineryText(r.detail)],r.status==='risk')));
  $('joineryWet').hidden=!wet;
  $('joineryWetTitle').textContent=joinParts('厨房设备与卫浴干湿分区',
    wet?.status==='unknown'?'资料待核':joinParts(reportCount(wet?.risks)&&wet.risks+' 项风险',
      reportCount(wet?.unknown)&&wet.unknown+' 项待核'));
  $('joineryWetNotes').textContent=reportText(wet?.notes).join('\n');
  $('joineryChecks').replaceChildren(...reportList(wet?.rooms).flatMap(room=>{
    const label=joinParts(joineryText(room.room_id),room.kind==='kitchen'?'厨房':room.kind==='bathroom'?'卫生间':'用途待核');
    return reportList(room.checks).map(c=>directorRow(
      joinParts(label,joineryText(c.label),joineryMark(c.status)),[joineryText(c.detail)],c.status==='risk'));
  }));
  $('joineryNotes').textContent=reportText(report.notes).join('\n');
}

const architectureStatus=new Map([
  ['reviewed','有评审记录'], ['local','本地核对'], ['waiting','待分析'], ['unavailable','技能文件不可用']
]);
function renderArchitecture(report,decision) {
  const panel=$('architectureReview'), list=$('architectureSkills');
  const hashes=[workflow?.locked_layout_hash,decision?.layout_hash].filter(Boolean);
  const current=joineryText(report?.candidate) && report.candidate===decision?.candidate_id
    && joineryText(report.layout_hash) && hashes.length && hashes.every(h=>h===report.layout_hash);
  const skills=current ? reportList(report.skills).filter(s=>
    joineryText(s.id) && joineryText(s.title) && architectureStatus.has(s.status)) : [];
  const version=skills.length ? JSON.stringify([project.id,workflow.revision,report.candidate,report.layout_hash]) : '';
  if (version!==panel.dataset.version) {
    panel.open=false;
    panel.dataset.version=version;
    list.replaceChildren();
  }
  panel.hidden=!skills.length;
  $('architectureTitle').textContent=joinParts('建筑设计技能',skills.length && report.candidate,skills.length && skills.length+' 项');
  if (!skills.length) return;
  const expanded=new Set([...list.querySelectorAll('details[open]')].map(el=>el.dataset.skill));
  list.replaceChildren(...skills.map(s=>{
    const detail=document.createElement('details');
    detail.dataset.skill=s.id;
    detail.open=expanded.has(s.id);
    const title=document.createElement('summary');
    title.textContent=s.title;
    const status=document.createElement('span');
    status.textContent=architectureStatus.get(s.status);
    if (['waiting','unavailable'].includes(s.status)) status.className='pending';
    title.append(status);
    const summary=document.createElement('p');
    summary.textContent=joineryText(s.summary);
    const source=document.createElement('p');
    source.textContent=joinParts(joineryText(s.stage),s.id);
    const findings=document.createElement('ul');
    for (const f of reportList(s.findings)) {
      const evidence=joineryText(f.evidence), action=joineryText(f.action);
      if (!evidence && !action) continue;
      const level=['确定','推测','无法判断'].includes(f.level) ? f.level : '无法判断';
      const priority=['P0','P1','P2','P3'].includes(f.priority) ? f.priority : '';
      findings.append(directorRow(joinParts(priority,level,joineryText(f.target)),[
        evidence && '依据 · '+evidence,action && '建议 · '+action
      ],priority==='P0' || priority==='P1'));
    }
    detail.append(title,summary,source,findings);
    return detail;
  }));
}

// All geometry comes from the selected candidate, in mm. Plan Y and elevation Z
// increase upwards. Keep the source SVG isolated in an image element.
const coordinationKinds=new Map([
  ['light',['灯具','●','#c17b00']], ['switch',['开关','◆','#7940a8']],
  ['socket',['插座','■','#177965']], ['water',['给水','●','#1267b1']],
  ['drain',['排水','◆','#b94f31']], ['other',['其他','■','#5e6b75']]
]);
const coordMM=n=>nonnegative(n)&&coordinate(n)?joineryNumber(n)+' mm':'待核';
const coordPolygon=p=>Array.isArray(p) && p.length>=3 && p.every(validPoint);
const coordPair=p=>validPoint(p)?p.map(joineryNumber).join(', ')+' mm':'待核';
const coordKind=p=>coordinationKinds.has(p.kind)?p.kind:'other';
const coordSource=p=>p.source==='card'?'原卡点位':p.source==='trial'?'概念试排':'来源待核';

function coordinationFigure({diagram,rooms,room,ceilings,floors,face,points,selected}) {
  const svg=$('coordinationImage'),legend=$('coordinationLegend');
  svg.replaceChildren();
  svg.setAttribute('hidden','');
  legend.replaceChildren();
  function draw(tag,attrs,parent=svg) {
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    parent.append(node);
    return node;
  }
  const validSize=n=>measured(n)&&coordinate(n);
  const polygon=(poly,cls)=>draw('polygon',{class:cls,points:poly.map(([x,y])=>[x,-y]).join(' ')});
  const line=([x1,y1],[x2,y2],cls)=>draw('line',{x1,y1:-y1,x2,y2:-y2,class:cls});
  const notes=[],places=new Map();
  let box,unit;
  if (face) {
    const {length_mm:w,height_mm:h}=face;
    if (![w,h].every(validSize)) {
      legend.textContent='展开面宽度或高度待核，暂不绘制。';
      return;
    }
    unit=Math.max(w,h)/310;
    const pad=unit*22;
    box=[-pad,-h-pad,w+pad*2,h+pad*2];
    const inside=([x,z])=>x>=0 && x<=w && z>=0 && z<=h;
    const spans=reportList(face.wall_spans_mm).filter(s=>validPoint(s) && s[0]>=0 && s[0]<s[1] && s[1]<=w);
    const partial=face.source!=='wall' || Array.isArray(face.wall_spans_mm);
    draw('rect',{x:0,y:-h,width:w,height:h,class:partial?'room boundary':'room'});
    for (const [start,end] of spans)
      draw('rect',{x:start,y:-h,width:end-start,height:h,class:'wall-span'});
    if (spans.length) notes.push('青色实线区有墙体依据');
    if (partial && spans.reduce((sum,[a,b])=>sum+b-a,0)<w) notes.push('虚线区墙体待核');
    draw('text',{x:w/2,y:unit*15,'font-size':unit*12}).textContent=coordMM(w);
    draw('text',{transform:'translate('+(-unit*7)+' '+(-h/2)+') rotate(-90)','font-size':unit*12}).textContent=coordMM(h);
    for (const o of reportList(face.openings)) {
      const {x_mm:x,width_mm:width,sill_mm:sill,height_mm:height}=o;
      if (coordinate(x) && nonnegative(sill) && validSize(width) && validSize(height) &&
          inside([x,sill]) && inside([x+width,sill+height])) {
        draw('rect',{x,y:-sill-height,width,height,class:'opening'});
      } else notes.push((joineryText(o.id)||'洞口')+' 洞口尺寸或标高待核，未绘制');
    }
    for (const p of reportList(face.points)) {
      const xy=[p.x_mm,p.z_mm];
      if (validPoint(xy) && inside(xy)) places.set(p.id,xy);
      else notes.push((joineryText(p.id)||'点位')+' 定位或标高待核，未绘制');
    }
    for (const seam of reportList(face.seams))
      if (validPointPair(seam) && seam.every(inside)) line(...seam,'seam');
  } else {
    const base=diagramBounds(diagram);
    const outlines=rooms.filter(r=>coordPolygon(r.polygon));
    const focus=outlines.find(r=>r.id===room);
    const vertices=(focus?[focus]:outlines).flatMap(r=>r.polygon);
    box=base;
    if ((!base || focus) && vertices.length) {
      let left=Infinity,right=-Infinity,bottom=Infinity,top=-Infinity;
      for (const [x,y] of vertices) {
        left=Math.min(left,x); right=Math.max(right,x);
        bottom=Math.min(bottom,y); top=Math.max(top,y);
      }
      const pad=Math.max(right-left,top-bottom)*.06;
      if (pad>0) box=[left-pad,-top-pad,right-left+2*pad,top-bottom+2*pad];
    }
    if (!box) {
      legend.textContent='缺少有效的场景底图和分区轮廓，暂不绘制。';
      return;
    }
    unit=Math.max(box[2],box[3])/310;
    if (base) draw('image',{x:base[0],y:base[1],width:base[2],height:base[3],href:diagram.base,
      preserveAspectRatio:'none',opacity:.73});
    else {
      for (const r of outlines) polygon(r.polygon,'room');
      notes.push('仅显示分区轮廓');
    }
    const inside=([x,y])=>x>=box[0] && x<=box[0]+box[2] && -y>=box[1] && -y<=box[1]+box[3];
    for (const c of ceilings) {
      if (coordPolygon(c.outline) && c.outline.every(inside)) polygon(c.outline,'ceiling');
      if (coordPolygon(c.step_outline) && c.step_outline.every(inside)) polygon(c.step_outline,'step-line');
    }
    for (const f of floors) {
      for (const seam of reportList(f.seams))
        if (validPointPair(seam) && seam.every(inside)) line(...seam,'seam');
      if (validPoint(f.origin_mm) && inside(f.origin_mm)) {
        const [cx,y]=f.origin_mm;
        draw('circle',{cx,cy:-y,r:unit*3,fill:'#b94f31',stroke:'white',class:'origin'});
      }
    }
    if (ceilings.length) notes.push('金色虚线为顶面范围');
    if (svg.querySelector('.step-line')) notes.push('金色实线为跌级内缘');
    if (floors.length) notes.push(svg.querySelector('.origin')?'青线为地缝，红点为排版原点':'青线为地缝');
    for (const p of points) if (validPoint(p.xy_mm) && inside(p.xy_mm)) places.set(p.id,p.xy_mm);
    if (points.length>places.size) notes.push('部分点位坐标待核，未绘制');
    for (const p of points) {
      if (p.kind!=='switch' || !places.has(p.id)) continue;
      for (const id of reportText(p.links))
        if (places.has(id) && (p===selected || id===selected?.id) && points.some(q=>q.id===id && q.kind==='light'))
          line(places.get(p.id),places.get(id),'relation');
    }
    if (svg.querySelector('.relation')) notes.push('蓝色虚线表示控制关系');
  }
  function validPointPair(pair) {
    return Array.isArray(pair) && pair.length===2 && pair.every(validPoint);
  }
  const seen=new Set();
  let highlight;
  for (const p of points) {
    if (!places.has(p.id)) continue;
    const [x,y]=places.get(p.id);
    const kind=coordKind(p),[name,shape,fill]=coordinationKinds.get(kind);
    const g=draw('g',{class:'marker',transform:'translate('+x+' '+(-y)+') scale('+unit+')'});
    const picker=$('coordinationPoint');
    g.onclick=()=>{ picker.value=p.id; picker.dispatchEvent(new Event('change')); };
    draw('title',{},g).textContent=joinParts(p.id,name,joineryText(p.label));
    draw('circle',{r:10,fill:'transparent'},g);
    if (p===selected) {
      highlight=g;
      draw('circle',{class:'highlight',r:8},g);
    }
    const attrs={fill,class:'symbol'};
    if (shape==='●') draw('circle',{...attrs,r:5.5},g);
    else if (shape==='◆') draw('path',{...attrs,d:'M0 -7 L7 0 0 7 -7 0Z'},g);
    else draw('rect',{...attrs,x:-5,y:-5,width:10,height:10},g);
    if (!seen.has(kind)) {
      const tag=document.createElement('span'),icon=document.createElement('b');
      icon.style.color=fill;
      icon.textContent=shape;
      tag.append(icon,name);
      legend.append(tag);
      seen.add(kind);
    }
  }
  if (highlight) {
    svg.append(highlight);
    notes.unshift('蓝圈为所选点位');
  }
  if (!notes.length && !seen.size) notes.push(face?'展开面尺寸以毫米计':'当前图层暂无可绘制点位');
  legend.append(notes.join(' · '));
  svg.setAttribute('viewBox',box.join(' '));
  svg.removeAttribute('hidden');
}

function renderCoordination(report,chosen) {
  const panel=$('coordinationReview'),mode=$('coordinationMode'),room=$('coordinationRoom');
  const face=$('coordinationFace'),picker=$('coordinationPoint'),svg=$('coordinationImage');
  const projection=$('coordinationProjection');
  const candidate=joineryText(report?.candidate);
  const stale=!candidate || candidate!==chosen;
  const version=JSON.stringify([project?.id,workflow?.revision,candidate]);
  if (stale || panel.dataset.version!==version) {
    panel.open=false;
    $('coordinationChecks').open=false;
    panel.dataset.version=version;
    for (const select of [mode,room,face,picker]) {
      select.onchange=null;
      select.replaceChildren();
    }
    svg.replaceChildren();
    projection.onclick=null;
    $('coordinationIssues').replaceChildren();
  }
  panel.hidden=stale;
  if (stale) return;
  const diagram=reportList(workflow.spatial?.candidates).find(c=>c.id===candidate)?.scene_review?.diagram;
  const opts=report.options||{};
  const rooms=reportList(report.rooms),all=reportList(report.points).filter(p=>joineryText(p.id));
  const idCount=new Map();
  for (const p of all) idCount.set(p.id,(idCount.get(p.id)||0)+1);
  const points=all.filter(p=>idCount.get(p.id)===1);
  const ceilings=opts.ceiling===false?[]:reportList(report.ceiling);
  const floors=opts.floor===false?[]:reportList(report.floors);
  const faces=opts.elevations===false && !opts.walls?[]:reportList(report.elevations).filter(f=>joineryText(f.id));
  const lights=points.filter(p=>p.kind==='light' && opts.lighting!==false);
  const power=points.filter(p=>['switch','socket','other'].includes(coordKind(p)) && opts.power!==false);
  const wet=points.filter(p=>['water','drain'].includes(p.kind) && opts.plumbing!==false);
  const views=[
    ['ceiling','顶面照明',ceilings.length || lights.length || opts.ceiling || opts.lighting],
    ['power','开关插座',power.length || opts.power],
    ['plumbing','给排水',wet.length || opts.plumbing],
    ['floor','地面铺装',floors.length],
    ['elevations','逐面展开',faces.length]
  ].filter(([, ,available])=>available);
  const issues=reportList(report.issues),risk=issues.filter(i=>i.status==='risk').length;
  const notes=reportText(report.notes);
  panel.hidden=!views.length && !issues.length && !notes.length;
  $('coordinationTitle').textContent=joinParts('施工图专业联动',candidate,all.length && all.length+' 个点位');
  const counts=all.reduce((sum,p)=>{
    const key=coordSource(p);
    sum.set(key,(sum.get(key)||0)+1);
    return sum;
  },new Map());
  $('coordinationScope').textContent=joinParts(...[...counts].map(([k,v])=>k+' '+v+' 个'),
    points.length!==all.length && '重复编号未绘制','仅供校审，不能用于施工');
  $('coordinationChecks').hidden=!issues.length;
  $('coordinationIssueTitle').textContent=joinParts('跨专业疑点',risk+' 项风险',(issues.length-risk)+' 项待核');
  $('coordinationIssues').replaceChildren(...issues.map(i=>directorRow(
    joinParts(joineryMark(i.status),reportText(i.objects).join('、')),[joineryText(i.detail)||joineryText(i.code)],i.status==='risk')));
  $('coordinationBasis').hidden=!notes.length;
  $('coordinationNotes').textContent=notes.join('\n');
  $('coordinationStudy').hidden=!views.length;
  if (!views.length) return;
  function choices(select,items,previous=select.value) {
    select.replaceChildren(...items.map(([id,label])=>new Option(label,id)));
    if (items.some(([id])=>id===previous)) select.value=previous;
    select.parentElement.hidden=!items.length;
  }
  choices(mode,views);
  const roomNames=new Map(rooms.map(r=>[r.id,joineryText(r.name)]));
  const names=new Set([...rooms.map(r=>r.id),...[...points,...ceilings,...floors,...faces].map(r=>r.room_id)]);
  let previousPlan;
  function display(target={}) {
    if (target.mode) mode.value=target.mode;
    const elevation=mode.value==='elevations';
    const ids=elevation?new Set(faces.map(f=>f.room_id)):names;
    const roomOptions=[...ids].filter(joineryText).map(id=>[id,joinParts(id,roomNames.get(id))]);
    if (!elevation) roomOptions.unshift(['','全屋']);
    choices(room,roomOptions,target.room);
    if (!elevation) previousPlan={mode:mode.value,room:room.value};
    const inRoom=v=>!room.value || v.room_id===room.value;
    const available=elevation?faces.filter(inRoom):[];
    choices(face,available.map(f=>[f.id,joinParts(f.id,'宽 '+cabinetDim(f.length_mm),f.source==='wall'?'墙面':'分区边界')]),target.face);
    const wall=available.find(f=>f.id===face.value);
    const c=mode.value==='ceiling'?ceilings.filter(inRoom):[];
    const f=mode.value==='floor'?floors.filter(inRoom):[];
    let visible=[];
    if (mode.value==='ceiling') visible=lights.concat(lights.length?power.filter(p=>p.kind==='switch'):[]).filter(inRoom);
    if (mode.value==='power') visible=power.filter(inRoom);
    if (mode.value==='plumbing') visible=wet.filter(inRoom);
    if (wall) {
      const markers=new Set(reportList(wall.points).map(p=>p.id));
      visible=points.filter(p=>markers.has(p.id));
    }
    choices(picker,visible.map(p=>[p.id,joinParts(p.id,joineryText(p.label)||coordinationKinds.get(coordKind(p))[0],joineryText(p.room_id))]));
    const selected=visible.find(p=>p.id===picker.value);
    const viewTitle=joinParts(mode.selectedOptions[0].textContent,room.value,face.value);
    svg.setAttribute('aria-label',joinParts(viewTitle,picker.value));
    coordinationFigure({diagram,rooms,room:room.value,ceilings:c,floors:f,face:wall,points:visible,selected});
    let summary='';
    if (wall) summary=joinParts(wall.source==='wall'?'对应墙段 '+reportText(wall.wall_ids).join('、'):'分区边界，墙体待核',
      '宽 '+cabinetDim(wall.length_mm),'试算高 '+cabinetDim(wall.height_mm),
      validPoint(wall.tile_mm) && wall.tile_mm.every(measured) && wall.seams?.length && '墙砖 '+wall.tile_mm.join(' × ')+' mm',
      '展开方向 ('+coordPair(wall.a)+') → ('+coordPair(wall.b)+')');
    if (mode.value==='plumbing' && !wet.length) {
      const missing=issues.filter(i=>['wet_unknown','water_missing','drain_missing'].includes(i.code));
      summary=[...new Set(missing.map(i=>joineryText(i.detail)))].join('\n')||'给排水点位待核。';
    }
    if (c.length) {
      const styles=new Set(c.map(r=>joinParts(joineryText(r.style),'下吊 '+coordMM(r.drop_mm))));
      summary=joinParts(c.length+' 处分区顶面',...styles);
    }
    if (f.length) {
      const area=f.every(r=>nonnegative(r.area_m2) && coordinate(r.area_m2)) &&
        joineryNumber(f.reduce((total,r)=>total+r.area_m2,0));
      const sizes=new Set(f.map(r=>validPoint(r.tile_mm)&&r.tile_mm.every(measured)?r.tile_mm.join(' × ')+' mm':'规格待核'));
      const count=key=>f.every(r=>Number.isSafeInteger(r[key]) && r[key]>=0) && f.reduce((sum,r)=>sum+r[key],0);
      const full=count('full_count'),cut=count('cut_count');
      summary=joinParts(f.length+' 处分区铺装',area?'面积 '+area+' m²':'面积待核',...sizes,
        full!==false && cut!==false && '试排整块 '+full+'、切块 '+cut,
        f.length===1 && '排版原点 '+coordPair(f[0].origin_mm),
        f.length===1 && '最小边条 '+coordMM(f[0].min_edge_mm));
    }
    $('coordinationSummary').textContent=joinParts(summary,visible.length && visible.length+' 个关联点位') || '本分区暂无该专业数据。';
    $('coordinationDetail').hidden=!selected;
    projection.hidden=true;
    projection.onclick=null;
    if (!selected) return;
    const mark=reportList(wall?.points).find(p=>p.id===selected.id);
    const related=issues.filter(i=>reportText(i.objects).includes(selected.id));
    const links=reportText(selected.links);
    const controls=points.filter(p=>p.kind==='switch' && reportText(p.links).includes(selected.id)).map(p=>p.id);
    $('coordinationSource').textContent=joinParts(selected.id,coordSource(selected),joineryMark(selected.status));
    $('coordinationLocation').textContent=wall?
      joinParts('距展开起点 '+coordMM(mark.x_mm),'标高 '+coordMM(mark.z_mm)):
      joinParts('平面坐标 '+coordPair(selected.xy_mm),'标高 '+coordMM(selected.height_mm));
    $('coordinationLinks').textContent=joinParts(
      links.length && (selected.kind==='switch'?'控制 ':'关联 ')+links.join('、'),
      controls.length && '控制开关 '+controls.join('、'));
    $('coordinationPending').textContent=related.map(i=>joinParts(joineryMark(i.status),joineryText(i.detail)||joineryText(i.code))).join('\n');
    const linked=faces.find(e=>e.id===selected.elevation_id && e.room_id===selected.room_id &&
      reportList(e.points).some(p=>p.id===selected.id));
    if (wall) {
      const home=wet.includes(selected)?'plumbing':lights.includes(selected)?'ceiling':'power';
      const back=previousPlan && (previousPlan.mode===home ||
        (previousPlan.mode==='ceiling' && selected.kind==='switch' && lights.length));
      const destination=back?previousPlan.mode:home;
      const plan=views.find(([key])=>key===destination);
      if (!plan) return;
      const location=back && !previousPlan.room?'':selected.room_id;
      projection.textContent='查看'+plan[1]+'平面';
      projection.onclick=()=>display({mode:destination,room:location});
    } else if (linked) {
      projection.textContent='查看 '+linked.id+' 展开面';
      projection.onclick=()=>display({mode:'elevations',room:linked.room_id,face:linked.id});
    }
    projection.hidden=!projection.onclick;
  }
  mode.onchange=room.onchange=face.onchange=picker.onchange=()=>display();
  display();
}

// The dispatch comes from the current workflow, independently of the model's task list.
// Only enable links to the workbench's own visible reports.
const dispatchTargets = new Map([
  ['planning','spatialChecks'], ['concepts','conceptBoards'], ['remodel','remodelReview'],
  ['optimization','optimizationReview'], ['joinery','joineryReview'],
  ['coordination','coordinationReview']
]);
const dispatchModes = new Map([
  ['base','基础任务'], ['explicit','明确委托'], ['auto','总监安排'], ['excluded','暂不执行']
]);

function renderDispatch(report, director) {
  let panel=$('dispatchReview');
  const tasks=reportList(report?.tasks).filter(t=>joineryText(t.name));
  const summary=joineryText(report?.summary), budget=joineryText(report?.budget);
  const constraints=reportText(report?.constraints);
  if (!tasks.length && !summary && !budget && !constraints.length) {
    panel?.remove();
    return;
  }
  if (!panel) {
    panel=document.createElement('details');
    panel.id='dispatchReview';
    panel.innerHTML=`
      <summary id="dispatchTitle"></summary>
      <p id="dispatchSummary"></p>
      <dl id="dispatchLimits"></dl>
      <ul id="dispatchTasks"></ul>`;
  }
  if (panel.dataset.project!==project.id) {
    panel.open=false;
    panel.dataset.project=project.id;
  }
  // During planning the dispatch may be available before the full director review.
  if (director) {
    if (panel.parentNode!==$('director')) $('directorFix').after(panel);
  } else if (panel.nextElementSibling!==$('director')) $('director').before(panel);

  const included=tasks.filter(t=>t.mode!=='excluded');
  const excluded=tasks.filter(t=>t.mode==='excluded');
  $('dispatchTitle').textContent=joinParts('本次任务分工',
    included.length>0 && '安排 '+included.length+' 项',
    excluded.length>0 && '暂不执行 '+excluded.length+' 项');
  $('dispatchSummary').textContent=summary;
  const limits=$('dispatchLimits');
  limits.replaceChildren();
  for (const [label,value] of [['保留条件',constraints.join('、')], ['预算',budget.replace(/^预算[：:]?\s*/,'')]]) {
    if (!value) continue;
    const dt=document.createElement('dt'), dd=document.createElement('dd');
    dt.textContent=label;
    dd.textContent=value;
    limits.append(dt,dd);
  }
  $('dispatchTasks').replaceChildren(...[...included,...excluded].map(t=>{
    const name=joineryText(t.name), reason=joineryText(t.reason), detail=joineryText(t.detail);
    const mode=dispatchModes.get(t.mode);
    const item=directorRow(name,[reason,detail!==reason && detail]);
    const status=document.createElement('span');
    status.textContent=joineryText(t.status);
    const title=item.firstElementChild;
    if (mode && (t.mode!=='excluded' || !status.textContent)) {
      const tag=document.createElement('small');
      tag.textContent=mode;
      title.append(tag);
    }
    if (mode) item.dataset.mode=t.mode;
    if (status.textContent && (t.mode==='excluded' || status.textContent!==mode)) title.append(status);
    if (/需修改|缺少|待核|失败|未完成|暂无/.test(status.textContent)) item.classList.add('dispatchPending');
    const target=dispatchTargets.has(t.key) && $(dispatchTargets.get(t.key));
    if (director && t.mode!=='excluded' && target && !target.closest('[hidden]')) {
      const link=document.createElement('button');
      link.type='button';
      link.textContent='查看详情';
      link.setAttribute('aria-label','查看'+name+'详情');
      link.setAttribute('aria-controls',target.id);
      link.onclick=()=>{
        target.open=true;
        target.querySelector('summary')?.focus({preventScroll:true});
        target.scrollIntoView({block:'start'});
      };
      (item.querySelector('p:last-child') || item).append(link);
    }
    return item;
  }));
}

// Bind trial findings to the approved-for-review snapshot and each preview's own geometry.
function matchedPlanReview(report,comparison) {
  const decision=workflow?.director?.decision;
  const locked=[workflow?.locked_layout_hash,decision?.layout_hash,workflow?.sketch_package?.bound_layout_hash].filter(Boolean);
  const hash=joineryText(report?.layout_hash), key=joineryText(report?.selected);
  const rows=reportList(comparison?.rows);
  const plans=reportList(report?.plans);
  const bound=plans.filter(p=>{
    if (!joineryText(p.id) || !joineryText(p.layout_hash) || plans.filter(q=>q.id===p.id).length!==1) return false;
    const matches=rows.filter(r=>r.id===p.id);
    if (rows.length && (matches.length!==1 || matches[0].layout_hash!==p.layout_hash)) return false;
    return p.id===key ? hash===p.layout_hash : matches.length===1;
  });
  const selected=bound.find(p=>p.id===key);
  if (!selected || !hash || !locked.length || locked.some(h=>h!==hash) ||
      decision?.candidate_id!==key || (rows.length && comparison.selected!==key) ||
      (comparison?.layout_hash && comparison.layout_hash!==hash)) return;
  const scope=JSON.stringify([project.id,workflow.revision,workflow.project_revision,key,hash]);
  return {bound,rows,key,selected,scope};
}

function renderHomeReview(report,comparison) {
  let panel=$('homeReview');
  const matched=matchedPlanReview(report,comparison);
  if (!matched) {
    panel?.remove();
    return;
  }
  const {bound,rows,key,selected,scope}=matched;
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='homeReview';
    panel.dataset.scope=scope;
  }
  if (panel.nextElementSibling!==$('designer')) $('designer').before(panel);
  const add=(parent,tag,id,text)=>{
    const el=document.createElement(tag);
    if (id) el.id=id;
    el.textContent=joineryText(text);
    parent.append(el);
    return el;
  };
  panel.replaceChildren();
  const title=add(panel,'summary','homeTitle');
  add(panel,'p','homeSummary',report.summary);
  const menu=add(panel,'div','homeChoices');
  menu.hidden=bound.length<2 && rows.length<2;
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','查看全屋重构与场景复核');
  const body=add(panel,'section','homeDetail');
  body.setAttribute('aria-live','polite');
  for (const plan of bound) {
    const b=add(menu,'button','',joinParts(plan.id,plan===selected && '当前草图'));
    b.type='button';
    b.value=plan.id;
    b.setAttribute('aria-controls','homeDetail planDetail');
    b.onclick=()=>Array.from($('planChoices')?.children || []).find(c=>c.value===plan.id)?.click();
  }
  function checks(section,id,label,review) {
    const list=reportList(review?.checks), memo=joineryText(review?.summary);
    if (!list.length && !memo && !joineryText(review?.basis)) return;
    const box=add(section,'section',id);
    add(box,'h3','',label);
    add(box,'p','',memo);
    const ul=add(box,'ul',id==='homeStudy'?'homeChecks':'homeHouseholdChecks');
    for (const check of list) {
      const head=joineryText(check.title) || joineryText(check.id) || '状态待核';
      const row=add(ul,'li');
      row.dataset.status=['pass','risk'].includes(check.status) ? check.status : 'unknown';
      const line=add(row,'div');
      add(line,'strong','',head);
      const timing=id==='homeHousehold' && check.status==='risk';
      const mark=timing && check.mode==='staggered' ? '需错峰'
        : timing && check.mode==='unresolved' ? '错峰未解' : joineryMark(check.status);
      add(line,'b','',mark);
      const dims=joinParts(nonnegative(check.actual_mm) && '试算 '+coordMM(check.actual_mm),
        nonnegative(check.target_mm) && '目标 '+coordMM(check.target_mm));
      const ids=reportText(check.items).filter(item=>!head.includes(item));
      add(row,'p','',joinParts(ids.join('、'),dims)).className='home-meta';
      add(row,'p','',check.detail);
    }
    add(box,'p','',review.basis).className='home-meta';
  }
  function scenes(plan) {
    if (!plan.before && !plan.after) return;
    const table=add(body,'table','homeScenes');
    table.setAttribute('aria-label','重构前后双人活动复核');
    const head=table.createTHead().insertRow();
    const names={total:'总计',clear:'同时通过',staggered:'需错峰',conflict:'冲突',unknown:'待核'};
    for (const text of ['双人活动',...Object.values(names)]) add(head,'th','',text).scope='col';
    const entries=table.createTBody();
    for (const [label,counts] of [['调整前',plan.before],['复核后',plan.after]]) {
      const row=entries.insertRow();
      add(row,'th','',label).scope='row';
      const valid=Object.keys(names).every(k=>reportCount(counts?.[k])) &&
        counts.total===counts.clear+counts.staggered+counts.conflict+counts.unknown;
      for (const k of Object.keys(names)) {
        const cell=add(row,'td','',valid ? String(counts[k]) : '待核');
        if (valid && k==='conflict' && counts[k]) cell.className='home-risk';
      }
    }
  }
  return (id=key)=>{
    const plan=bound.find(p=>p.id===id);
    panel.dataset.preview=id;
    body.replaceChildren();
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===id));
    const trials=reportList(plan?.trials);
    const adopted=trials.filter(t=>t.status==='adopted').length;
    title.textContent=joinParts('全屋重构与场景复核',id,adopted && '采纳 '+adopted+' 项',
      !plan && '无匹配记录');
    if (!plan) {
      add(body,'p','homeScope','该版平面没有匹配的复核记录，请切回 '+key+' 查看当前草图。');
      return;
    }
    add(body,'p','homeScope',joinParts(id!==key && '仅预览 '+id+'，审核方案仍为 '+key+'。',
      joineryText(plan.summary)));
    scenes(plan);
    const grid=add(body,'div','homeEvidence');
    checks(grid,'homeStudy','书桌椅分状态复核',plan.study);
    checks(grid,'homeHousehold','三人同时活动与错峰安排',plan.household);
    if (!trials.length) return;
    const box=add(body,'section','homeActions');
    add(box,'h3','',joinParts('总监重构建议','采纳 '+adopted+' / '+trials.length+' 项'));
    const list=add(box,'ul','homeTrials');
    for (const trial of trials) {
      const row=add(list,'li');
      row.dataset.status=['adopted','rejected'].includes(trial.status) ? trial.status : 'unknown';
      const line=add(row,'div');
      add(line,'strong','',trial.title);
      add(line,'b','',trial.status==='adopted'?'已采纳':trial.status==='rejected'?'未采纳':'待核');
      add(row,'p','',joinParts(joineryText(trial.goal),reportText(trial.items).join('、'))).className='home-meta';
      add(row,'p','',trial.reason);
    }
  };
}

// Use the same preview as plan comparison. Keep approval and draft inputs untouched.
function renderLayoutSearch(report,comparison) {
  let panel=$('layoutSearch');
  const matched=matchedPlanReview(report,comparison);
  if (!matched) {
    panel?.remove();
    return;
  }
  const {bound,rows,key,scope}=matched;
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='layoutSearch';
    panel.dataset.scope=scope;
  }
  const next=$('homeReview') || $('designer');
  if (panel.nextElementSibling!==next) next.before(panel);
  const add=(parent,tag,text,cls)=>{
    const el=document.createElement(tag);
    if (cls) el.className=cls;
    el.textContent=joineryText(text);
    parent.append(el);
    return el;
  };
  const states=new Map([['adopted','已采用新布局'],['retained','保留原布局'],['skipped','未重排']]);
  const kinds=new Map([['turn','旋转换向'],['wall','换墙'],['regroup','组合重排'],
                       ['swap','跨房互换'],['combined','多房组合']]);
  const dimensions=[
    ['gap_mm','床柜净距总缺口','mm'],['free_m2','连续空地','m²'],
    ['comfort','舒适度','分'],['space','空间利用','分'],['day','全天使用','分']
  ];
  const valid=(value,unit)=>nonnegative(value) && (unit!=='分' || value<=100);
  const factor=unit=>unit==='m²'?1000:100;
  const number=(n,unit)=>String(Math.round(n*factor(unit))/factor(unit));
  const measure=(value,unit)=>valid(value,unit) ? number(value,unit)+' '+unit : '待核';
  const changes=impact=>joinParts(reportCount(impact?.items) && '调整 '+impact.items+' 件家具',
    reportCount(impact?.rooms) && '涉及 '+impact.rooms+' 个房间',
    reportCount(impact?.turns) && impact.turns && '转向 '+impact.turns+' 件',
    reportCount(impact?.transfers) && impact.transfers && '跨房 '+impact.transfers+' 件');
  panel.replaceChildren();
  const title=add(panel,'summary');
  const menu=add(panel,'div');
  menu.id='layoutSearchChoices';
  menu.hidden=rows.length<2;
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','同步预览全局重排与平面方案');
  const body=add(panel,'section');
  body.id='layoutSearchDetail';
  body.setAttribute('aria-live','polite');
  for (const p of bound) {
    const b=add(menu,'button',joinParts(p.id,p.id===key && '当前草图'));
    b.type='button';
    b.value=p.id;
    b.setAttribute('aria-controls','layoutSearchDetail planDetail');
    b.onclick=()=>Array.from($('planChoices')?.children || []).find(c=>c.value===p.id)?.click();
  }

  function results(parent,plan) {
    const table=add(parent,'table');
    table.setAttribute('aria-label','全局重排前后变化');
    const headers=table.createTHead().insertRow();
    for (const label of ['检查项','重排前','最终摆位','变化']) add(headers,'th',label).scope='col';
    const rows=table.createTBody();
    for (const [k,label,unit] of dimensions) {
      const a=plan.before?.[k],b=plan.after?.[k];
      const row=rows.insertRow();
      row.dataset.metric=k;
      add(row,'th',label).scope='row';
      add(row,'td',measure(a,unit));
      const result=add(row,'td',measure(b,unit));
      if (k==='gap_mm' && nonnegative(b) && b>0) result.className='ls-alert';
      const delta=add(row,'td','待核');
      if (valid(a,unit) && valid(b,unit)) {
        const diff=Math.round(b*factor(unit))-Math.round(a*factor(unit));
        delta.textContent=diff===0?'持平':(diff>0?'+':'−')+number(Math.abs(diff)/factor(unit),unit);
        if (diff!==0) delta.className=(k==='gap_mm' ? diff<0 : diff>0) ? 'ls-gain' : 'ls-alert';
      }
    }
    if (!nonnegative(plan.after?.gap_mm)) return;
    const note=add(parent,'p','净距缺口按各卧室可测床柜与试算目标的差额合计。','ls-note');
    const daily=matchedPlanReview(workflow?.director?.daily_review,comparison)?.bound.find(
      p=>p.id===plan.id && p.layout_hash===plan.layout_hash);
    if (!reportList(daily?.scenes).some(s=>s.id==='night')) return;
    const jump=add(note,'button','查看各卧室净距');
    jump.type='button';
    jump.setAttribute('aria-controls','dailyDetail');
    jump.onclick=()=>{
      const choice=Array.from($('dailyChoices')?.children || []).find(b=>b.value===plan.id);
      if (!choice) return;
      $('dailyReview').open=true;
      choice.click();
      const target=$('dailyDetail').querySelector('[data-section="scene-night"]');
      if (!target) return;
      target.open=true;
      target.querySelector('summary').focus({preventScroll:true});
      target.scrollIntoView({block:'nearest'});
    };
  }

  function impact(parent,plan) {
    const summary=joineryText(plan.impact?.summary) || changes(plan.impact);
    const after=rows.find(r=>r.id===plan.id && r.layout_hash===plan.layout_hash)?.preview;
    if (!summary && !planSvg(after)) return;
    const box=add(parent,'div',null,'ls-impact');
    if (planSvg(after)) {
      const preview=add(box,'div',null,'ls-preview');
      const image=add(preview,'img');
      const views=[['最终摆位',after]];
      if (plan.status==='adopted' && planSvg(plan.previous)) views.unshift(['重排前',plan.previous]);
      if (views.length===1) {
        image.alt=plan.id+' 最终摆位';
        image.src=after;
      } else {
        const toggle=add(preview,'div');
        toggle.setAttribute('role','group');
        toggle.setAttribute('aria-label',plan.id+' 重排前后图');
        for (const [label,src] of views) {
          const button=add(toggle,'button',label);
          button.type='button';
          button.onclick=()=>{
            image.alt=plan.id+' '+label;
            image.src=src;
            for (const other of toggle.children) other.setAttribute('aria-pressed',String(other===button));
          };
        }
        toggle.lastChild.click();
      }
    }
    if (summary) {
      const note=add(box,'div',null,'ls-load');
      add(note,'strong','调整工作量');
      add(note,'p',summary);
    }
  }

  function record(plan) {
    const moves=reportList(plan.changes);
    if (moves.length) {
      const box=add(body,'details',null,'ls-moves');
      add(box,'summary','查看家具调整明细 · '+moves.length+' 件');
      const ul=add(box,'ul');
      for (const m of moves) {
        const a=joineryText(m.from_room),b=joineryText(m.to_room);
        const turn=Number.isFinite(m.angle) && m.angle && '旋转 '+number(m.angle)+'°';
        const shift=[['X',m.dx_mm],['Y',m.dy_mm]].filter(([,n])=>Number.isFinite(n) && n)
          .map(([axis,n])=>axis+' '+(n>0?'+':'')+number(n)+' mm').join('，');
        const li=add(ul,'li');
        add(li,'strong',joinParts(joineryText(m.title),m.id!==m.title && joineryText(m.id)));
        add(li,'p',joinParts(a && b && a!==b ? a+' → '+b : b || a,turn,shift));
      }
      add(box,'p','位移按图面定位点计算，向右、向上为正。','ls-note');
    }
    const trials=reportList(plan.trials);
    if (!trials.length) return;
    const details=add(body,'details',null,'ls-trials');
    add(details,'summary','查看试排取舍 · '+trials.length+' 组');
    const ul=add(details,'ul');
    for (const t of trials.sort((a,b)=>Number(b.adopted===true)-Number(a.adopted===true))) {
      const li=add(ul,'li');
      const label=kinds.get(t.kind);
      const header=add(li,'div');
      add(header,'strong',joinParts(label,joineryText(t.title)!==label && joineryText(t.title)));
      const adopted=t.adopted===true;
      add(header,'b',adopted?'已采用':t.adopted===false?'未采用':'待核',adopted?'ls-gain':'');
      const reason=joineryText(t.reason),prefix=joineryText(t.title)+'。';
      add(li,'p',reason.startsWith(prefix) ? reason.slice(prefix.length) : reason);
      if (t.metrics) {
        const notes=dimensions.filter(([k,,unit])=>valid(t.metrics[k],unit))
          .map(([k,name,unit])=>name+' '+measure(t.metrics[k],unit));
        add(li,'p',joinParts(...notes),'ls-note');
      }
      const cost=nonnegative(t.impact?.cost) && '移位费 '+number(t.impact.cost)+' 元';
      add(li,'p',joinParts(changes(t.impact),cost) || joineryText(t.impact?.summary),'ls-note');
    }
  }

  return (id=key)=>{
    const plan=bound.find(p=>p.id===id);
    const state=states.get(plan?.status);
    const attempts=reportCount(plan?.attempted) && '复核 '+plan.attempted+' 组';
    panel.dataset.preview=id;
    title.textContent=joinParts('全局布局重排',id,state || '无匹配记录');
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===id));
    body.replaceChildren();
    if (!plan || !state) {
      add(body,'p','该平面缺少匹配的重排记录。请切回 '+key+' 查看当前草图。');
      return;
    }
    if (id!==key) add(body,'p','仅预览 '+id+'，审核方案仍为 '+key+'。','ls-note');
    const head=add(body,'div',null,'ls-outcome');
    add(head,'strong',joinParts(reportCount(plan.generated) && '生成 '+plan.generated+' 组',attempts));
    add(head,'p',joineryText(plan.reason) || (id===key && joineryText(report.summary)));
    if (plan.before || plan.after) results(head,plan);
    impact(body,plan);
    record(plan);
  };
}

// Kept independent of editing and approval controls for offline replay.
function renderPortfolio(panel,portfolio,bound,key,onPreview) {
  const text=x=>typeof x==='string' ? x.trim() : '';
  const rows=x=>Array.isArray(x) ? x.filter(r=>r && typeof r==='object') : [];
  const parts=(...values)=>values.filter(Boolean).join(' · ');
  const count=n=>Number.isInteger(n) && n>=0;
  const valid=n=>Number.isFinite(n) && n>=0 && n<=100;
  const score=n=>valid(n) ? +n.toFixed(2)+' 分' : '待核';
  const all=rows(portfolio?.plans);
  const plans=[];
  for (const plan of all) {
    const match=rows(bound).filter(p=>p.id===plan.id && text(p.layout_hash));
    if (match.length!==1 || !text(plan.id) || all.filter(p=>p.id===plan.id).length!==1 ||
        (plan.layout_hash && plan.layout_hash!==match[0].layout_hash)) continue;
    const entries=rows(plan.entries).filter(e=>text(e.id).startsWith(plan.id+'-') &&
      rows(plan.entries).filter(other=>other.id===e.id).length===1);
    if (entries.length || rows(plan.rejected).length)
      plans.push({...plan,entries,base:match[0].base_preview,options:rows(match[0].options)});
  }
  panel.replaceChildren();
  if (!plans.length || !rows(bound).some(p=>p.id===key)) return;
  const winner=plans.flatMap(p=>p.entries).find(e=>e.id===portfolio.selected && e.eligible===true);
  const first=plans.find(p=>p.entries.includes(winner)) || plans.find(p=>p.id===key) || plans[0];
  const add=(parent,tag,id,value)=>{
    const node=document.createElement(tag);
    if (id) node.id=id;
    node.textContent=text(value);
    parent.append(node);
    return node;
  };
  const group=(parent,id,label)=>{
    const menu=add(parent,'div',id);
    menu.setAttribute('role','group');
    menu.setAttribute('aria-label',label);
    return menu;
  };
  const button=(parent,id,label,target,click)=>{
    const b=add(parent,'button','',label);
    b.type='button';
    b.value=id;
    b.setAttribute('aria-controls',target);
    b.onclick=click;
    return b;
  };
  const mark=(group,id)=>{
    for (const b of group.children) b.setAttribute('aria-pressed',String(b.value===id));
  };
  const image=(parent,id,label,src)=>{
    const fig=add(parent,'figure');
    add(fig,'figcaption','',label);
    const unavailable=()=>add(fig,'p','','暂无可核对的图示');
    if (!/^data:image\/svg\+xml;base64,[a-z\d+/]+=*$/i.test(text(src))) return unavailable();
    const img=add(fig,'img',id);
    img.loading='lazy';
    img.alt=label;
    img.onerror=()=>{img.remove();unavailable();};
    img.src=src;
  };
  add(panel,'summary','bundleTitle',parts('多目标组合比选',plans.length+' 套平面',
    winner ? '推荐 '+winner.id : '暂无可推荐组合'));
  if (winner || !portfolio.selected) add(panel,'p','bundleSummary',portfolio.summary);
  add(panel,'p','bundleScope','草图审核对象仍为 '+key+'。切换组合只供比较，试放不会写入正式图纸。');
  const menu=group(panel,'bundlePlans','切换组合对应的平面');
  const body=add(panel,'section','bundleBody');
  // A recommended combination can be near the end of a long, scrollable list.
  const reveal=()=>{
    const active=body.querySelector('#bundleChoices [aria-pressed=true]');
    if (!active || !panel.open) return;
    const box=active.parentElement, area=box.getBoundingClientRect(), item=active.getBoundingClientRect();
    if (item.top<area.top || item.bottom>area.bottom) box.scrollTop+=item.top-area.top-6;
  };
  panel.ontoggle=reveal;
  for (const plan of plans) button(menu,plan.id,parts(plan.id,plan.id===key && '当前草图',
    plan.entries.includes(winner) && '含推荐组合'),'bundleBody',()=>{
      if (onPreview) onPreview(plan.id);
      else show(plan.id);
    });
  function show(id=first.id) {
    const plan=plans.find(p=>p.id===id);
    panel.dataset.preview=id;
    delete panel.dataset.entry;
    mark(menu,id);
    body.replaceChildren();
    if (!plan) {
      add(body,'p','','该平面暂无同版组合记录，请切换平面。');
      return;
    }
    const rejected=rows(plan.rejected);
    const entries=plan.entries;
    const original=entries.find(e=>e.id===id+'-00');
    add(body,'p','bundleCounts',parts('正在比较 '+id,count(plan.checked) && '复核 '+plan.checked+' 组',
      '可查看 '+entries.length+' 项',rejected.length>0 && '排除 '+rejected.length+' 组',
      count(plan.omitted) && plan.omitted>0 && '本轮未试算 '+plan.omitted+' 组'));
    const items=group(body,'bundleChoices','查看平面上的组合与取舍');
    const detail=add(body,'section','bundleDetail');
    detail.setAttribute('aria-live','polite');
    function pick(entry) {
      panel.dataset.entry=entry.id;
      mark(items,entry.id);
      detail.replaceChildren();
      const active=entry.eligible===true;
      const status=entry===winner ? '跨平面推荐' : !active ? '不参与推荐' :
        entry.frontier===true ? '各有优势' : '';
      add(detail,'strong','bundleHeading',parts(entry.id,text(entry.title),score(entry.score),status));
      const reason=text(entry.reason);
      const note=text(entry.summary).replace(/^多目标得分 [\d.]+，新增 \d+ 件家具。/,'');
      add(detail,'p','bundleReason',reason || (!active && '条件未满足，暂不推荐。'));
      add(detail,'p','bundleNote',reason && note.endsWith(reason) ? note.slice(0,-reason.length) : note);
      const cost=Number.isFinite(entry.cost) && entry.cost>=0 ? '试算增购费 '+entry.cost+' 元' : '增购费用待核';
      const itemNames=Array.isArray(entry.items) ? entry.items.map(text).filter(Boolean).join('、') : '';
      add(detail,'p','bundleImpact',parts(count(entry.added) && '新增 '+entry.added+' 件',cost,itemNames));
      if (active && count(entry.added) && entry.added>0 && entry!==original && /^C\d+-\d{2}$/.test(entry.id) &&
          text(entry.instruction)==='采用组合 '+entry.id) {
        add(detail,'p','bundleInstruction','如需采用，请在草图修改意见中单独填写「'+entry.instruction+'」，提交后复核新草图。');
      }
      const figures=add(detail,'div','bundleFigures');
      image(figures,'bundleBase',id+' 原方案',plan.base);
      if (entry!==original) {
        image(figures,'bundleTrial',entry.id+' 组合预览',entry.preview);
        if (rows(entry.marks).length) {
          const legend=add(detail,'div','bundleLegend');
          add(legend,'span','','本项家具');
          add(legend,'span','','操作或退椅范围');
          if (entry.marks.some(m=>m?.route?.polyline?.length)) add(legend,'span','','入口至使用侧');
        }
      }
      const options=Array.isArray(entry.option_ids) ? entry.option_ids.map(optionId=>
        plan.options.find(option=>option.id===optionId)).filter(Boolean) : [];
      if (options.length) {
        const limits=add(detail,'details','bundleSizes');
        const labels=options.map(o=>{
          const size=rows(o.placements)[0]?.size_mm;
          const dims=Number.isFinite(size?.width) && Number.isFinite(size.depth) &&
            size.width+' × '+size.depth+' mm';
          return parts(text(o.title),dims);
        });
        add(limits,'summary','',labels.join('　＋　'));
        options.forEach((o,i)=>{
          add(limits,'strong','',labels[i]);
          add(limits,'p','',text(o.detail)+text(o.tradeoff));
        });
      }
      const table=add(detail,'table','bundleMetrics');
      add(table,'caption','','分项对照 · 按本轮需求加权');
      const head=add(add(table,'thead'),'tr');
      for (const label of ['指标','权重','原方案','本项']) add(head,'th','',label).scope='col';
      const tb=add(table,'tbody');
      for (const metric of rows(entry.metrics)) {
        const row=add(tb,'tr');
        const before=rows(original?.metrics).find(m=>text(m.key) && m.key===metric.key);
        const weight=Number.isFinite(metric.weight) && metric.weight>=0 && metric.weight<=1 ?
          +(100*metric.weight).toFixed(1)+'%' : '待核';
        add(row,'th','',text(metric.title)||text(metric.key)).scope='row';
        add(row,'td','',weight);
        add(row,'td','',score(before?.score));
        const value=add(row,'td','',score(metric.score));
        if (valid(metric.score) && valid(before?.score) && metric.score!==before.score) {
          const up=metric.score>before.score;
          value.prepend(up?'↑ ':'↓ ');
          value.className=up?'bundle-gain':'bundle-loss';
        }
        if (text(metric.detail)) add(add(tb,'tr'),'td','',metric.detail).colSpan=4;
      }
      table.hidden=!tb.rows.length;
    }
    for (const entry of entries) {
      const label=entry===winner ? '推荐' : entry.eligible!==true ? '条件未满足' : score(entry.score);
      const b=button(items,entry.id,parts(entry.id,label),'bundleDetail',()=>pick(entry));
      add(b,'span','',entry.title);
    }
    const best=entries.filter(e=>e.eligible===true && valid(e.score)).sort((a,b)=>b.score-a.score)[0];
    if (entries.length) pick(entries.includes(winner) ? winner : best || original || entries[0]);
    reveal();
    if (rejected.length) {
      const box=add(body,'details','bundleRejected');
      add(box,'summary','','查看排除原因 · '+rejected.length+' 组');
      const list=add(box,'ul');
      for (const row of rejected) {
        const li=add(list,'li');
        add(li,'strong','',row.title);
        add(li,'p','',row.reason);
      }
    }
  }
  return show;
}

// Each borrowing study is an illustration only. Forward plan changes to the read-only comparison controls.
function renderFlexReview(report,comparison) {
  let panel=$('flexReview');
  let bundles=$('bundleReview');
  const matched=matchedPlanReview(report,comparison);
  if (!matched) {
    panel?.remove();
    bundles?.remove();
    return;
  }
  const {bound,rows,key,scope}=matched;
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='flexReview';
    panel.dataset.scope=scope;
  }
  const next=$('layoutSearch') || $('homeReview') || $('designer');
  if (panel.nextElementSibling!==next) next.before(panel);
  if (!bundles || bundles.dataset.scope!==scope) {
    bundles?.remove();
    bundles=document.createElement('details');
    bundles.id='bundleReview';
    bundles.dataset.scope=scope;
  }
  const portfolio=renderPortfolio(bundles,report.portfolio,bound,key,rows.length ? id=>{
    Array.from($('planChoices')?.children || []).find(b=>b.value===id)?.click();
  } : null);
  if (!portfolio) bundles.remove();
  else if (bundles.nextElementSibling!==panel) panel.before(bundles);
  let firstPreview=true;
  const add=(parent,tag,id,text)=>{
    const node=document.createElement(tag);
    if (id) node.id=id;
    node.textContent=joineryText(text);
    parent.append(node);
    return node;
  };
  const group=(parent,id,label)=>{
    const menu=add(parent,'div',id);
    menu.setAttribute('role','group');
    menu.setAttribute('aria-label',label);
    return menu;
  };
  const button=(menu,label,value,controls,show)=>{
    const b=add(menu,'button','',label);
    b.type='button';
    b.value=value;
    b.setAttribute('aria-controls',controls);
    b.onclick=show;
    return b;
  };
  const mark=(menu,active)=>{
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===active));
  };
  const kinds=new Map([['work','办公'],['storage','收纳'],['shared','共享']]);
  const state=status=>status==='pass'?'图面检查通过':status==='risk'?'需改善':'待核';
  const ids=row=>reportText(row?.items).join('、');
  panel.replaceChildren();
  const title=add(panel,'summary','flexTitle');
  const intro=add(panel,'p','flexSummary',report.summary);
  const plans=group(panel,'flexChoices','切换空间借用的平面方案');
  plans.hidden=rows.length<2;
  for (const p of bound) {
    button(plans,joinParts(p.id,p.id===key && '当前草图'),p.id,'flexDetail planDetail',()=>{
      Array.from($('planChoices')?.children || []).find(b=>b.value===p.id)?.click();
    });
  }
  const body=add(panel,'section','flexDetail');
  body.setAttribute('aria-live','polite');
  function image(parent,id,caption,source) {
    const figure=add(parent,'figure');
    add(figure,'figcaption','',caption);
    const unavailable=()=>add(figure,'p','','暂无可用图示');
    if (!planSvg(source)) {
      unavailable();
      return;
    }
    const img=add(figure,'img',id);
    img.alt=caption;
    img.loading='lazy';
    img.onerror=()=>{img.remove();unavailable();};
    img.src=source;
  }
  function list(parent,id,label,entries,checked=false) {
    if (!entries.length) return;
    const detail=add(parent,'details',id);
    add(detail,'summary','',joinParts(label,entries.length+' 项'));
    const ul=add(detail,'ul');
    for (const entry of entries) {
      const li=add(ul,'li');
      add(li,'strong','',joinParts(joineryText(entry.title),checked && joineryMark(entry.status)));
      add(li,'p','',joinParts(joineryText(entry.detail),ids(entry)));
      if (checked && entry.status==='risk') li.className='flex-risk';
    }
  }
  return (id=key)=>{
    portfolio?.(firstPreview && id===key ? undefined : id);
    firstPreview=false;
    const plan=bound.find(p=>p.id===id);
    const options=reportList(plan?.options).filter(t=>joineryText(t.id) && kinds.has(t.kind));
    panel.dataset.preview=id;
    title.textContent=joinParts('功能分区与空间借用',id,plan ? options.length+' 个试放方向' : '无匹配记录');
    intro.hidden=id!==key;
    mark(plans,id);
    body.replaceChildren();
    if (!plan) {
      add(body,'p','flexScope','本版平面没有匹配的试放记录，请切回 '+key+' 查看当前草图。');
      return;
    }
    add(body,'p','flexScope',joinParts(id!==key && '仅预览 '+id+'，审核对象仍为 '+key+'。',
      '辅助试放不写入正式平面。图面检查仅限所列项目，不能据此改墙或直接出图。'));
    if (intro.hidden || !intro.textContent.includes(joineryText(plan.summary)))
      add(body,'p','flexIntro',plan.summary);
    const priority=reportText(plan.priorities);
    if (priority.length) add(body,'p','flexPriorities','优先考虑 · '+priority.join('、'));
    list(body,'flexZones','功能分区',reportList(plan.zones));
    list(body,'flexExcluded','查看未采用的试放',reportList(plan.excluded).map(t=>({
      title:t.title,detail:t.reason,items:t.items
    })));
    if (options.length) {
      const choices=group(body,'flexOptions','选择辅助试放方向');
      const block=add(body,'div','flexOption');
      const base=planSvg(plan.base_preview) ? plan.base_preview : rows.find(p=>p.id===id)?.preview;
      const show=option=>{
        panel.dataset.option=option.id;
        mark(choices,option.id);
        block.replaceChildren();
        add(block,'strong','flexOptionTitle',joinParts(joineryText(option.title)||kinds.get(option.kind),
          joineryText(option.room_id),ids(option)));
        add(block,'p','flexOptionNote',option.detail);
        const views=group(block,'flexViews','切换对照方式');
        const figures=add(block,'div','flexFigures');
        image(figures,'flexBase',id+' 原方案',base);
        image(figures,'flexPreview',kinds.get(option.kind)+'试放 · 仅作对照',option.preview);
        if (planSvg(option.preview)) {
          const legend=add(block,'div','flexLegend');
          add(legend,'span','',option.kind==='shared'?'复用桌椅':'新增家具');
          add(legend,'span','',option.kind==='shared'?'退椅区':'操作区');
          if (option.kind!=='shared') add(legend,'span','','入口至使用侧');
        }
        views.hidden=!planSvg(base) || !planSvg(option.preview);
        const choose=mode=>{figures.dataset.view=mode;mark(views,mode);};
        for (const [mode,label] of [['both','并排对照'],['base','原方案'],['trial','试放图']])
          button(views,label,mode,'flexFigures',()=>choose(mode));
        choose('both');
        const metrics=add(block,'dl','flexMetrics');
        for (const m of reportList(option.metrics)) {
          if (!joineryText(m.title) && !joineryText(m.detail)) continue;
          add(metrics,'dt','',m.title);
          add(metrics,'dd','',m.detail);
        }
        if (joineryText(option.tradeoff)) add(block,'p','flexTradeoff','取舍 · '+option.tradeoff);
      };
      for (const option of options) {
        const b=button(choices,joineryText(option.title)||kinds.get(option.kind),option.id,'flexOption',()=>show(option));
        b.dataset.status=['pass','risk'].includes(option.status) ? option.status : 'unknown';
        add(b,'span','',state(option.status));
      }
      show(options[0]);
    } else {
      delete panel.dataset.option;
      add(body,'p','flexEmpty','本方案暂无空间借用试放图。');
    }
    const partition=plan.partition;
    const box=add(body,'section','flexPartition');
    add(box,'strong','',joinParts('隔墙证据',partition?.status==='pass'?'已核对':
      partition?.status==='risk'?'存在限制':partition?.status==='skipped'?'保留现状':'待核'));
    add(box,'p','',joineryText(partition?.summary) || '缺少可核对的隔墙依据，保留原状。');
    list(box,'flexWallChecks','查看隔墙核对明细',reportList(partition?.checks),true);
  };
}

// A rejected landing may have better local measurements. Keep it visibly separate from the draft.
function renderRouteStudy(report,comparison) {
  let panel=$('routeStudy');
  const match=matchedPlanReview(report,comparison);
  if (!match) {
    panel?.remove();
    return;
  }
  const {bound,rows,key,scope}=match;
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='routeStudy';
    panel.dataset.scope=scope;
  }
  const next=$('bundleReview') || $('flexReview') || $('layoutSearch') || $('homeReview') || $('designer');
  if (panel.nextElementSibling!==next) next.before(panel);
  const add=(parent,tag,text,cls)=>{
    const node=document.createElement(tag);
    if (cls) node.className=cls;
    node.textContent=joineryText(text);
    parent.append(node);
    return node;
  };
  const group=(parent,label)=>{
    const node=add(parent,'div');
    node.setAttribute('role','group');
    node.setAttribute('aria-label',label);
    return node;
  };
  const button=(parent,label,click)=>{
    const node=add(parent,'button',label);
    node.type='button';
    node.onclick=click;
    return node;
  };
  const dimensions=[['clearance_mm','床柜净距','mm'],['gap_mm','目标缺口','mm'],
    ['width_mm','路径最窄处','mm'],['free_m2','连续空地合计','m²'],
    ['geometry','几何评分','分'],['day','全天体验','分']];
  const states=new Map([['adopted','已采用'],['retained','保留原案'],['skipped','未调整']]);
  const value=(n,unit)=>nonnegative(n) && coordinate(n) && (unit!=='分' || n<=100)
    ? Number(n.toFixed(unit==='m²'?3:2))+' '+unit : '待核';
  const point=p=>Array.isArray(p) && p.length===2 && p.every(coordinate)
    ? '('+p.map(joineryNumber).join(', ')+')' : '';
  panel.replaceChildren();
  const title=add(panel,'summary');
  const menu=group(panel,'切换动线与空间推演方案');
  menu.id='routeChoices';
  menu.hidden=rows.length<2;
  const body=add(panel,'section');
  body.id='routeDetail';
  body.setAttribute('aria-live','polite');
  for (const p of bound) {
    const b=button(menu,joinParts(p.id,p.id===key && '当前草图'),()=>
      Array.from($('planChoices')?.children || []).find(c=>c.value===p.id)?.click());
    b.value=p.id;
    b.setAttribute('aria-controls','routeDetail planDetail');
  }

  function diagram(parent,plan,afterLabel) {
    const views=[['原路线',plan.previous],[afterLabel,plan.preview]].filter(([,src])=>planSvg(src));
    if (!views.length) return;
    const figure=add(parent,'figure');
    const image=add(figure,'img');
    image.loading='lazy';
    if (plan.route) add(figure,'figcaption','蓝线为进房路线，绿虚线为到家具使用侧的路径。');
    if (views.length===1) {
      image.src=views[0][1];
      image.alt=plan.id+' '+views[0][0];
      add(figure,'strong',views[0][0]);
      return;
    }
    const controls=group(figure,'切换路线图');
    for (const [label,src] of views) {
      const b=button(controls,label,()=>{
        image.alt=plan.id+' '+label;
        image.src=src;
        for (const option of controls.children) option.setAttribute('aria-pressed',String(option===b));
      });
    }
    (plan.status==='adopted'?controls.lastChild:controls.firstChild).click();
  }

  function compare(parent,plan,afterLabel) {
    const measured=plan.after ? [plan.before,plan.after] : [plan.before];
    const table=add(parent,'table');
    table.setAttribute('aria-label','动线推演试算对照');
    const head=table.createTHead().insertRow();
    const headers=plan.after?['检查项','原方案',afterLabel]:['检查项','原方案'];
    for (const label of headers) add(head,'th',label).scope='col';
    const entries=table.createTBody();
    for (const [code,name,unit] of dimensions) {
      if (measured.every(d=>d?.[code]==null)) continue;
      const row=entries.insertRow();
      row.dataset.metric=code;
      add(row,'th',name).scope='row';
      for (const data of measured) {
        const cell=add(row,'td',value(data?.[code],unit));
        if (code==='gap_mm' && nonnegative(data?.[code]) && data[code]>0) cell.className='rs-warning';
      }
    }
    if (!entries.rows.length) table.remove();
    const target=plan.before?.target_mm;
    if (nonnegative(target)) add(parent,'p','床柜净距试算目标 '+coordMM(target)+'。缺口仅指本次复核的床与柜。','rs-note');
  }

  function evidence(plan) {
    const trials=reportList(plan.trials);
    if (trials.length) {
      const detail=add(body,'details',null,'rs-trials');
      add(detail,'summary','试排取舍 · '+trials.length+' 项');
      const list=add(detail,'ul');
      const shown=trials.filter(t=>planSvg(plan.preview) && t.title===plan.title && t.metrics && plan.after &&
        dimensions.every(([code])=>t.metrics[code]===plan.after[code]));
      for (const [index,trial] of trials.entries()) {
        const item=add(list,'li');
        const accepted=plan.status==='adopted' && trial.adopted===true;
        if (accepted) item.classList.add('rs-chosen');
        const label=accepted?'已采用':'未采用';
        add(item,'strong',joinParts((index+1)+' · '+label,joineryText(trial.title)));
        const info=joinParts(shown.length===1 && shown[0]===trial && '上方对照图',joineryText(trial.source));
        if (info) add(item,'p',info,'rs-note');
        const prefix=joineryText(trial.title)+'，',reason=joineryText(trial.reason);
        add(item,'p',reason.startsWith(prefix)?reason.slice(prefix.length):reason);
        const metrics=dimensions.filter(([k])=>nonnegative(trial.metrics?.[k]))
          .map(([k,label,unit])=>label+' '+value(trial.metrics[k],unit));
        if (metrics.length) add(item,'p',joinParts(...metrics),'rs-note');
      }
    }
    if (joineryText(plan.sizing)) add(body,'p','家具规格 · '+plan.sizing,'rs-evidence');
    const partition=plan.partition;
    const checks=reportList(partition?.checks);
    if (joineryText(partition?.summary)) add(body,'p','隔墙推演 · '+partition.summary,'rs-evidence');
    if (checks.length) {
      const detail=add(body,'details',null,'rs-partitions');
      add(detail,'summary','隔墙核验依据 · '+checks.length+' 项');
      const list=add(detail,'ul');
      for (const c of checks) {
        const item=add(list,'li');
        add(item,'strong',joinParts(joineryText(c.title)||joineryText(c.id),joineryMark(c.status)));
        add(item,'p',c.detail);
      }
    }
  }

  return (id=key)=>{
    const plan=bound.find(p=>p.id===id);
    const status=states.get(plan?.status);
    panel.dataset.preview=id;
    title.textContent=joinParts('动线与空间推演',id,status || '无匹配记录');
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===id));
    body.replaceChildren();
    if (!status) {
      add(body,'p','该方案没有匹配的推演记录。请切回 '+key+' 查看当前草图。');
      return;
    }
    if (id!==key) add(body,'p','仅预览 '+id+'，审核方案仍为 '+key+'。','rs-note');
    const adopted=plan.status==='adopted';
    const hasTrial=plan.status!=='skipped' && !!(plan.after || planSvg(plan.preview) || plan.attempted>0);
    const label=adopted?'采用方案':'未采用试排';
    const guard=add(body,'p',joinParts(status,reportCount(plan.attempted) && '复核 '+plan.attempted+' 次',
      !adopted && hasTrial && '试排仅供对照，不可送审'),'rs-status');
    guard.classList.toggle('rs-caution',!adopted && hasTrial);
    add(body,'p',joineryText(plan.reason) || (id===key && joineryText(report.summary)));
    if (plan.before || plan.after || planSvg(plan.preview) || planSvg(plan.previous)) {
      const grid=add(body,'div',null,'rs-grid');
      diagram(grid,plan,label);
      const info=add(grid,'div');
      const r=plan.route;
      if (r) {
        const via=reportText(r.via);
        add(info,'strong',joinParts(joineryText(r.id),via.length && '经 '+via.join(' → '),
          nonnegative(r.target_mm) && '路径目标净宽 '+coordMM(r.target_mm)));
        const from=point(r.from_mm),to=point(r.to_mm);
        if (from && to && from!==to) {
          add(info,'p','落点变化（mm）　'+from+' → '+to,'rs-note');
          const shift=Math.hypot(r.to_mm[0]-r.from_mm[0],r.to_mm[1]-r.from_mm[1]);
          add(info,'p','新落点距原落点约 '+Math.round(shift)+' mm。','rs-note');
        }
      }
      if (plan.before || plan.after) compare(info,plan,label);
    }
    evidence(plan);
  };
}

// Motion reports are read-only evidence. Their coordinates are already in SVG space.
const motionParts=[
  ['chair','座椅','#156852'],['occupant','人椅占位','#aa5713'],['sweep','整段占位','#a5311d'],
  ['leaf','开启位置','#975239'],['person','另一人','#075fa1']
];
const motionStates=new Map([['clear','试算通过'],['conditional','需满足条件'],['conflict','存在冲突'],['unknown','待核']]);
const motionLabel=status=>motionStates.get(status) || '待核';

function motionClipReady(clip) {
  const shape=(p,n)=>Array.isArray(p) && p.length>=n && p.every(validPoint);
  return diagramBounds(clip) && Array.isArray(clip.frames) && clip.frames.length>0 &&
    clip.frames.every(f=>f && motionParts.every(([k])=>{
      const v=f[k];
      if (v==null || (Array.isArray(v) && !v.length)) return true;
      if (k==='person') return validPoint(v) && measured(clip.radius_mm) && coordinate(clip.radius_mm);
      return shape(v,k==='leaf'?2:3);
    }) && motionParts.some(([k])=>f[k]?.length));
}

function renderMotionReview(report,comparison,preview) {
  let panel=$('motionReview');
  panel?.stopClip?.();
  const match=matchedPlanReview(report,comparison);
  if (!match) {
    panel?.remove();
    return;
  }
  const {bound,key,scope}=match;
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='motionReview';
    panel.dataset.scope=scope;
    panel.ontoggle=()=>{if (!panel.open) panel.stopClip?.();};
  }
  const next=$('routeStudy') || $('flexReview') || $('layoutSearch') || $('homeReview') || $('designer');
  if (panel.nextElementSibling!==next) next.before(panel);
  const add=(parent,tag,text,cls)=>{
    const node=document.createElement(tag);
    if (cls) node.className=cls;
    node.textContent=joineryText(text);
    parent.append(node);
    return node;
  };
  const button=(parent,label,run)=>{
    const b=add(parent,'button',label);
    b.type='button';
    b.onclick=run;
    return b;
  };
  const badge=(parent,status)=>{
    const tag=add(parent,'b',motionLabel(status),'mr-state');
    tag.dataset.status=motionStates.has(status)?status:'unknown';
  };
  panel.replaceChildren();
  const title=add(panel,'summary');
  const menu=add(panel,'div',null,'mr-buttons');
  menu.id='motionChoices';
  menu.hidden=bound.length<2;
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','切换动态使用复核方案');
  for (const p of bound) {
    const b=button(menu,joinParts(p.id,p.id===key && '当前草图'),()=>{
      if (preview) preview(p.id);
      else Array.from($('planChoices')?.children || []).find(c=>c.value===p.id)?.click();
    });
    b.value=p.id;
    b.setAttribute('aria-controls',preview?'motionDetail':'motionDetail planDetail');
  }
  const body=add(panel,'section');
  body.id='motionDetail';

  function playClip(root,clip,initial) {
    const frames=clip.frames,full=clip.view_box;
    const focus=diagramBounds({view_box:clip.focus_box,base:clip.base});
    const figure=add(root,'figure');
    const draw=(parent,tag,attrs)=>{
      const el=document.createElementNS('http://www.w3.org/2000/svg',tag);
      for (const [name,value] of Object.entries(attrs)) el.setAttribute(name,value);
      parent.append(el);
      return el;
    };
    const map=draw(figure,'svg',{role:'img','stroke-linejoin':'round','stroke-linecap':'round'});
    const [x,y,width,height]=full;
    // Treat the supplied drawing as a passive image, never page markup.
    const base=draw(map,'image',{x,y,width,height,preserveAspectRatio:'none',href:clip.base});
    const route=Array.isArray(clip.path) && clip.path.length>=2 && clip.path.every(validPoint);
    if (route) draw(map,'polyline',{points:clip.path.join(' '),stroke:'#075fa1',fill:'none',
      'stroke-width':2,'stroke-dasharray':'6 5','vector-effect':'non-scaling-stroke'});
    const overlay=draw(map,'g',{'stroke-width':1.8});
    const side=add(root,'section',null,'mr-controls');
    const intro=add(side,'div',null,'mr-line');
    badge(intro,clip.status);
    if (clip.assumed) add(intro,'b',clip.kind==='opening'?'开启参数为假设':'桌椅参数为假设','mr-assumed');
    const step=add(side,'p',null,'mr-step');
    step.setAttribute('aria-live','polite');
    const track=add(side,'input');
    track.type='range';
    track.min=0;
    track.max=frames.length-1;
    track.step=1;
    track.setAttribute('aria-label','切换动作阶段');
    track.hidden=frames.length===1;
    const keys=add(side,'div',null,'mr-buttons');
    keys.hidden=track.hidden;
    const back=button(keys,'上一步',()=>seek(index-1));
    const play=button(keys,'播放',()=>{
      if (timer) return stop();
      if (index===frames.length-1) show(0);
      play.textContent='暂停';
      timer=setInterval(()=>{
        if (!panel.isConnected || !panel.open || !root.isConnected) return stop();
        show(index+1);
        if (index===frames.length-1) stop();
      },600);
    });
    const forward=button(keys,'下一步',()=>seek(index+1));
    const phases=new Map();
    for (const [i,f] of frames.entries()) {
      const name=joineryText(f.label);
      if (name) {
        if (!phases.has(name)) phases.set(name,[]);
        phases.get(name).push(i);
      }
    }
    const shortcuts=add(side,'div',null,'mr-phases');
    shortcuts.hidden=phases.size<2 || phases.size>8;
    if (!shortcuts.hidden) {
      for (const [name,ids] of phases) {
        // Show the pulled chair late in the rise, using the supplied action timestamps.
        let target=ids[0]===0 ? 0 : ids[Math.floor(ids.length/2)];
        const a=frames[ids[0]].t_s,b=frames[ids.at(-1)+1]?.t_s;
        if (name==='起身退椅' && nonnegative(a) && nonnegative(b) && b>a) {
          const at=a+(b-a)*.75;
          target=ids.reduce((best,i)=>Math.abs(frames[i].t_s-at)<Math.abs(frames[best].t_s-at)?i:best,target);
        }
        const k=button(shortcuts,name,()=>seek(target));
        k.value=name;
      }
    }
    const legend=add(side,'div',null,'mr-legend');
    for (const [k,label,color] of motionParts) {
      if (!frames.some(f=>f[k]?.length)) continue;
      const item=add(legend,'span',label,k==='sweep'?'mr-sweep':'');
      item.style.setProperty('--ink',color);
    }
    if (route) add(legend,'span','行走路线','mr-path');
    const offscreen=add(side,'p','另一人在局部范围外，可切换全屋查看。','mr-note');
    add(side,'p',clip.detail);
    if (clip.kind==='seat')
      add(side,'p','按关键帧播放。图中显示瞬时位置，通行判断按整段占位。','mr-note');
    let index=0,timer,box=full;
    function stop() {
      clearInterval(timer);
      timer=null;
      play.textContent=index===frames.length-1?'重播':'播放';
    }
    function show(i) {
      index=i;
      track.value=i;
      const f=frames[i];
      const label=joinParts((i+1)+' / '+frames.length,joineryText(f.label),nonnegative(f.t_s) && f.t_s+' 秒');
      step.textContent=label;
      for (const key of shortcuts.children)
        key.setAttribute('aria-pressed',String(key.value===joineryText(f.label)));
      map.setAttribute('aria-label',joinParts(joineryText(clip.title),label));
      track.setAttribute('aria-valuetext',label);
      back.disabled=!i;
      forward.disabled=i===frames.length-1;
      offscreen.hidden=true;
      overlay.replaceChildren();
      for (const [k,,ink] of motionParts) {
        const p=f[k];
        if (!p?.length) continue;
        const style={stroke:ink,fill:ink,'fill-opacity':k==='chair' ? .38 : .22,'vector-effect':'non-scaling-stroke'};
        if (k==='sweep') Object.assign(style,{fill:'none','stroke-dasharray':'4 4','stroke-width':1.5});
        if (k==='person') {
          const [cx,cy]=p;
          draw(overlay,'circle',{...style,cx,cy,r:clip.radius_mm});
          draw(overlay,'circle',{cx,cy,r:clip.radius_mm*.2,fill:ink});
          offscreen.hidden=box===full || (cx>=box[0] && cy>=box[1] && cx<=box[0]+box[2] && cy<=box[1]+box[3]);
        } else {
          draw(overlay,p.length===2?'polyline':'polygon',{...style,points:p.join(' ')});
        }
      }
    }
    const seek=i=>{show(i);stop();};
    track.oninput=()=>seek(track.valueAsNumber);
    panel.stopClip=stop;
    if (nonnegative(initial?.time) && frames.every(f=>nonnegative(f.t_s))) {
      index=frames.reduce((best,f,i)=>Math.abs(f.t_s-initial.time)<Math.abs(frames[best].t_s-initial.time)?i:best,0);
    }
    if (focus) {
      const views=add(figure,'div',null,'mr-buttons');
      for (const [label,view] of [[clip.kind==='opening'?'开启局部':'桌椅局部',focus],['全屋',full]]) {
        const b=button(views,label,()=>{
          box=view;
          map.setAttribute('viewBox',box.join(' '));
          for (const opt of views.children) opt.setAttribute('aria-pressed',String(opt===b));
          show(index);
        });
      }
      ((initial?.wide ?? route)?views.lastChild:views.firstChild).click();
    } else {
      map.setAttribute('viewBox',full.join(' '));
      show(index);
    }
    stop();
    base.addEventListener('error',()=>{
      stop();
      root.replaceChildren();
      add(root,'p','本段底图无法读取，保留文字复核记录。');
    });
    return ()=>({time:frames[index].t_s,wide:box===full});
  }

  function clips(plan) {
    const all=reportList(plan.clips);
    const available=all.filter(motionClipReady);
    if (!available.length) {
      add(body,'p',all.length?'缺少完整图面或动作帧，暂不播放。':'本方案暂无可回放的动作。','mr-note');
      return;
    }
    const picker=add(body,'select');
    picker.setAttribute('aria-label','切换动作场景');
    for (const [i,c] of available.entries()) {
      const name=joineryText(c.title) || joineryText(c.id) || '场景 '+(i+1);
      const label=joinParts(name,motionLabel(c.status),c.assumed && '假设试算');
      picker.append(new Option(label,String(i)));
    }
    const modes=add(body,'div',null,'mr-buttons mr-modes');
    const player=add(body,'div',null,'mr-player');
    let current;
    function select(i,initial) {
      panel.stopClip?.();
      picker.selectedIndex=i;
      const clip=available[i];
      modes.replaceChildren();
      const base=joineryText(clip.id).replace(/-delay$/,'');
      const a=available.findIndex(c=>c.id===base && measured(c.delay_s));
      const b=available.findIndex(c=>c.id===base+'-delay' && measured(c.delay_s));
      modes.hidden=a<0 || b<0 || available[a].delay_s!==available[b].delay_s;
      if (!modes.hidden) {
        for (const [id,label] of [[a,'同时开始'],[b,'晚 '+clip.delay_s+' 秒出发']]) {
          const k=button(modes,label,()=>select(id,current()));
          k.setAttribute('aria-pressed',String(id===i));
        }
      }
      player.replaceChildren();
      current=playClip(player,clip,initial);
    }
    picker.onchange=()=>select(picker.selectedIndex);
    const priority=available.find(c=>c.status==='conflict') || available.find(c=>c.status==='conditional');
    select(priority?available.indexOf(priority):0);
    if (all.length!==available.length)
      add(body,'p','部分场景缺少完整图面或动作帧，已隐藏对应回放。','mr-note');
  }

  function rows(plan,field,name) {
    const list=reportList(plan[field]);
    if (!list.length) return;
    const trials=field==='trials';
    const box=add(body,'details');
    box.dataset.section=field;
    const issues=list.filter(c=>c.status==='conflict').length;
    const pending=list.filter(c=>!motionStates.has(c.status) || c.status==='unknown').length;
    add(box,'summary',joinParts(name,list.length+' 项',!trials && issues && issues+' 项冲突',
      !trials && pending && pending+' 项待核'));
    const ul=add(box,'ul');
    for (const [i,row] of list.entries()) {
      const item=add(ul,'li');
      const head=add(item,'div',null,'mr-line');
      if (trials) add(head,'b',row.adopted===true?'已采用':'未采用');
      else badge(head,row.status);
      const label=joineryText(row.title) || joineryText(row.id) || '第 '+(i+1)+' 项';
      add(head,'strong',label);
      const ids=reportText(row.items).filter(k=>!label.includes(k));
      if (ids.length) add(item,'p',ids.join('、'),'mr-note');
      add(item,'p',trials?row.reason:row.detail);
    }
  }

  return (id=key)=>{
    panel.stopClip?.();
    panel.stopClip=null;
    const plan=bound.find(p=>p.id===id);
    panel.dataset.preview=id;
    title.textContent=joinParts('动态使用复核',id,plan?motionLabel(plan.status):'无匹配记录');
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===id));
    body.replaceChildren();
    if (!plan) {
      add(body,'p','该方案没有匹配的动态复核记录。请切回 '+key+' 查看当前草图。');
      return;
    }
    if (id!==key) add(body,'p','仅预览 '+id+'，审核方案仍为 '+key+'。','mr-note');
    const stats=add(body,'div',null,'mr-stats');
    const counts=reportCount(plan.tested) && reportCount(plan.total) && plan.tested<=plan.total;
    const score=counts && plan.tested>0 && nonnegative(plan.score) && plan.score<=100;
    add(stats,'strong','动态舒适度试算　'+(score?scoreLabel(plan.score):'待核'));
    add(stats,'span',counts?'已试算 '+plan.tested+' / '+plan.total+' 项':'试算范围待核');
    if (plan.assumed) add(stats,'b','含假设参数','mr-assumed');
    add(body,'p',plan.summary);
    for (const c of reportList(plan.checks).filter(c=>joineryText(c.detail) &&
        (c.status==='conflict' || (nonnegative(c.margin_mm) && c.margin_mm<10))))
      add(body,'p',joinParts(joineryText(c.title),c.detail),'mr-issue');
    add(body,'p','仅对具备条件的项目计分。动态试算不会自动解除原有静态冲突。','mr-note');
    clips(plan);
    rows(plan,'checks','动作与通行');
    rows(plan,'openings','房门与柜体开启');
    rows(plan,'trials','试排取舍');
  };
}

// Previewing an alternative must never change the sketch sent for approval.
function renderPlanComparison(report,home,search,flex,study,motion) {
  let panel=$('planComparison');
  const options=reportList(report?.rows).filter(r=>typeof r.id==='string' && r.id.trim());
  if (!options.length) {
    panel?.remove();
    renderHomeReview(home,report)?.();
    renderLayoutSearch(search,report)?.();
    renderFlexReview(flex,report)?.();
    renderRouteStudy(study,report)?.();
    renderMotionReview(motion,report)?.();
    return;
  }
  const selected=options.find(r=>r.id===report.selected);
  const scope=JSON.stringify([project.id,workflow.revision,workflow.project_revision,selected?.id,selected?.layout_hash]);
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='planComparison';
    panel.dataset.scope=scope;
    $('designer').before(panel);
  }
  const initial=options.find(r=>r.id===panel.dataset.preview) || selected || options[0];
  const add=(parent,tag,id,text)=>{
    const e=document.createElement(tag);
    if (id) e.id=id;
    if (typeof text==='string') e.textContent=text;
    parent.append(e);
    return e;
  };
  const dimensions={comfort:'舒适度',space:'空间利用',storage:'收纳',daylight:'采光',circulation:'动线'};
  const value=n=>scoreLabel(n) || '待核';
  const weight=n=>Number.isFinite(n) && n>=0 && n<=100 ? n+'%' : '';
  panel.replaceChildren();
  const title=add(panel,'summary','',joinParts('平面方案比选',options.length+' 套',
    selected && '当前草图 '+selected.id,selected && '综合决策 '+value(selected.total)));
  add(title,'span','', '查看五维对比');
  add(panel,'p','planSummary',report.summary);
  const menu=add(panel,'div','planChoices');
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','切换平面预览');
  const body=add(panel,'section','planDetail');
  body.setAttribute('aria-live','polite');
  const showHome=renderHomeReview(home,report);
  const showSearch=renderLayoutSearch(search,report);
  const showFlex=renderFlexReview(flex,report);
  const showStudy=renderRouteStudy(study,report);
  const showMotionReview=renderMotionReview(motion,report);
  const show=row=>{
    panel.dataset.preview=row.id;
    showHome?.(row.id);
    showSearch?.(row.id);
    showFlex?.(row.id);
    showStudy?.(row.id);
    showMotionReview?.(row.id);
    for (const choice of menu.children) choice.setAttribute('aria-pressed',String(choice.value===row.id));
    body.replaceChildren();
    add(body,'p','planScope',joinParts('正在预览 '+row.id,
      selected ? '切换预览不会改变审核中的草图 '+selected.id+'。' : '仅供对比，切换预览不会改变审核对象。'));
    const grid=add(body,'div','planGrid');
    const figure=add(grid,'div','planFigure');
    const fallback=()=>figure.replaceChildren('方案 '+row.id+' 暂无可用平面图');
    if (planSvg(row.preview) || (typeof row.preview==='string' && /^data:image\/(png|jpeg|webp);base64,[a-z\d+/]+=*$/i.test(row.preview))) {
      const image=add(figure,'img','planPreview');
      image.alt='方案 '+row.id+' 平面预览';
      image.loading='lazy';
      image.onerror=fallback;
      image.src=row.preview;
    } else fallback();
    const metrics=add(grid,'div','planMetrics');
    for (const [key,label] of Object.entries(dimensions)) {
      const metric=row.metrics?.[key];
      const entry=add(metrics,'div');
      entry.dataset.metric=key;
      const measured=Number.isFinite(metric?.score) && metric.score>=0 && metric.score<=100;
      entry.classList.toggle('pending',!measured);
      add(entry,'strong','',label);
      add(entry,'span','',weight(report.weights?.[key]));
      const track=add(entry,'span');
      track.className='plan-track';
      if (measured) track.style.setProperty('--score',metric.score+'%');
      add(entry,'b','',measured ? value(metric.score) : '待核');
      add(entry,'p','',metric?.evidence);
    }
    add(body,'p','planReason',joinParts('方案 '+row.id,typeof row.reason==='string' && row.reason));
    if (typeof row.repair==='string' && row.repair.trim()) add(body,'p','planRepair','自动返修 · '+row.repair);
  };
  for (const row of options) {
    const button=add(menu,'button');
    button.type='button';
    button.value=row.id;
    button.setAttribute('aria-controls','planDetail');
    button.onclick=()=>show(row);
    add(button,'strong','',joinParts(row.id,row===selected ? '当前草图' : row.eligible===true && '备选',
      row.eligible===false && '未参评'));
    if (row.eligible!==false || Number.isFinite(row.total) || Number.isFinite(row.score)) {
      add(button,'span','','综合决策 '+value(row.total));
      add(button,'span','','五维 '+value(row.score));
    } else add(button,'span','','查看原因');
  }
  show(initial);
}

// Previewing a daily routine only changes the evidence shown in this panel.
function renderDailyReview(report,decision) {
  let panel=$('dailyReview');
  const plans=reportList(report?.plans).filter(p=>joineryText(p.id) && reportList(p.scenes).length);
  const selected=plans.find(p=>p.id===report.selected);
  const hash=selected?.layout_hash || report?.layout_hash;
  if (!selected || (decision?.candidate_id && selected.id!==decision.candidate_id) ||
      (hash && [report?.layout_hash,decision?.layout_hash,workflow?.locked_layout_hash].some(h=>h && h!==hash))) {
    panel?.remove();
    return;
  }
  const scope=JSON.stringify([project?.id,workflow?.revision,workflow?.project_revision,selected.id,hash]);
  if (!panel || panel.dataset.scope!==scope) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='dailyReview';
    panel.dataset.scope=scope;
    $('remodelReview').before(panel);
  }
  const add=(parent,tag,text)=>{
    const el=document.createElement(tag);
    el.textContent=joineryText(text);
    parent.append(el);
    return el;
  };
  const score=n=>nonnegative(n) && n<=100 ? scoreLabel(n) : '待核';
  const states=new Map([['adopted','已调整'],['retained','保留原布局'],['skipped','未调整']]);
  const initial=plans.find(p=>p.id===panel.dataset.preview) || selected;
  const expanded=Array.from(panel.querySelectorAll('details[open]'),d=>d.dataset.section);
  panel.replaceChildren();
  const risks=selected.scenes.filter(s=>s?.status==='risk').length;
  add(panel,'summary',joinParts('全天使用复核',selected.id,risks && risks+' 个场景需改善',
    states.get(selected.repair?.status)));
  const menu=add(panel,'div');
  menu.id='dailyChoices';
  menu.hidden=plans.length<2;
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','切换全天复核方案');
  const body=add(panel,'section');
  body.id='dailyDetail';
  body.setAttribute('aria-live','polite');
  function show(plan,open=[]) {
    panel.dataset.preview=plan.id;
    for (const b of menu.children) b.setAttribute('aria-pressed',String(b.value===plan.id));
    body.replaceChildren();
    if (plan!==selected) add(body,'p','仅预览 '+plan.id+'，审核方案仍为 '+selected.id+'。');
    const row=add(body,'div');
    row.className='daily-score';
    add(row,'strong',joinParts('场景评分 '+score(plan.score),joineryText(plan.summary)));
    const preview=Array.from($('planChoices')?.children || []).find(b=>b.value===plan.id);
    if (preview) {
      const button=add(row,'button','查看 '+plan.id+' 平面');
      button.type='button';
      button.setAttribute('aria-controls','planComparison');
      button.onclick=()=>{
        $('planComparison').open=true;
        preview.click();
        preview.focus({preventScroll:true});
        $('planComparison').scrollIntoView({block:'nearest'});
      };
    }
    const repair=plan.repair;
    if (states.has(repair?.status)) {
      const box=add(body,'div');
      box.className='daily-repair';
      const adopted=repair.status==='adopted';
      add(box,'strong',joinParts(states.get(repair.status),
        reportCount(repair.attempted) && repair.attempted>0 && '试排 '+repair.attempted+' 次',
        adopted && score(repair.before_score)+' → '+score(repair.after_score)));
      add(box,'p',repair.reason);
      if (adopted) for (const change of reportList(repair.changes)) {
        const move=adjustmentLabel({before_mm:[0,0],after_mm:[change.dx_mm,change.dy_mm]});
        add(box,'p',joinParts(joineryText(change.title),
          change.title!==change.id && joineryText(change.id),move));
      }
      const trials=reportList(repair.trials);
      if (trials.length) {
        const more=add(box,'details');
        more.dataset.section='trials';
        more.open=open.includes('trials');
        add(more,'summary','查看试排取舍');
        const list=add(more,'ul');
        for (const t of trials) list.append(directorRow(joinParts(t.adopted===true?'采用':'未采用',
          joineryText(t.summary),nonnegative(t.score) && score(t.score)),[joineryText(t.reason)]));
      }
    }
    for (const [i,scene] of reportList(plan.scenes).entries()) {
      const section=add(body,'details');
      section.dataset.section='scene-'+(joineryText(scene.id) || i);
      section.open=open.includes(section.dataset.section);
      const heading=add(section,'summary');
      add(heading,'span',joinParts(joineryText(scene.period),joineryText(scene.title) || '场景 '+(i+1)));
      const mark=add(heading,'b',scene.applicable===false?'未纳入':joineryMark(scene.status));
      mark.className=scene.applicable===false?'omitted':
        scene.status==='pass'?'clear':scene.status==='risk'?'risk':'unknown';
      add(section,'p',scene.detail);
      const list=add(section,'ul');
      for (const check of reportList(scene.checks)) {
        const title=joineryText(check.title) || joineryText(check.id), detail=joineryText(check.detail);
        const dims=joinParts(nonnegative(check.actual_mm) && '试算 '+coordMM(check.actual_mm),
          nonnegative(check.target_mm) && '目标 '+coordMM(check.target_mm),
          measured(check.gap_mm) && '还差 '+coordMM(check.gap_mm));
        const ids=reportText(check.items).filter(id=>!title.includes(id) && !detail.includes(id));
        const item=directorRow(joinParts(title,
          check.applicable===false?'不适用':joineryMark(check.status)),
          [detail,dims,ids.join('、')],check.status==='risk');
        if (nonnegative(check.gap_mm) && nonnegative(check.actual_mm) && measured(check.target_mm)) {
          const track=add(item,'div');
          track.className='daily-track';
          track.setAttribute('aria-hidden','true');
          track.style.setProperty('--fill',Math.min(1,check.actual_mm/check.target_mm)*100+'%');
        }
        list.append(item);
      }
    }
    if (joineryText(plan.basis)) add(body,'p',plan.basis).className='daily-basis';
    const notes=reportList(plan.coordination?.checks);
    const summary=joineryText(plan.coordination?.summary);
    if (notes.length || summary) {
      const extra=add(body,'details');
      extra.dataset.section='coordination';
      extra.open=open.includes('coordination');
      const title=add(extra,'summary','窗前与机电复查');
      const count=notes.length && notes.length+' 组提示';
      add(title,'b',joinParts(count,'不计入场景评分')).className=notes.some(n=>n.status==='risk')?'risk':
        notes.length?'unknown':'omitted';
      add(extra,'p',summary);
      const list=add(extra,'ul');
      for (const note of notes) {
        const label=joineryText(note.title) || joineryText(note.id), status=joineryMark(note.status);
        list.append(directorRow(joinParts(label,!label.endsWith(status) && status),
          [joineryText(note.detail),reportText(note.items).join('、')],note.status==='risk'));
      }
    }
  }
  for (const plan of plans) {
    const button=add(menu,'button',joinParts(plan.id,plan===selected && '当前草图'));
    button.type='button';
    button.value=plan.id;
    button.setAttribute('aria-controls',body.id);
    button.onclick=()=>show(plan);
  }
  show(initial,expanded);
}

function renderDirector(director, atGate) {
  const box = $('director');
  box.hidden = !director;
  renderReferences(director?.references);
  renderConcepts(director?.concepts);
  renderSpaceOptions(director?.space_options);
  renderZoning(director?.zoning);
  renderRemodel(director?.remodel,director?.decision?.candidate_id);
  renderDailyReview(director?.daily_review,director?.decision);
  renderOptimization(director?.optimization,director?.decision?.candidate_id);
  renderJoinery(director?.joinery,director?.decision?.candidate_id);
  renderCoordination(director?.coordination,director?.decision?.candidate_id);
  renderArchitecture(director?.architecture,director?.decision);
  if (!director) return false;
  if (box.dataset.project !== project.id) {
    box.querySelectorAll('details').forEach(item => { item.open = false; });
    box.dataset.project = project.id;
  }
  const {objective, strategies=[], tasks=[], requirements=[], decision} = director;
  const checks = new Map((decision?.checks || []).map(c => [c.requirement_id, c]));
  const mandatory = requirements.filter(r => r.priority === 'must');
  const unresolved = mandatory.filter(r => checks.get(r.id)?.status !== 'met');
  const blocked = ['escalate','blocked','revise'].includes(decision?.action)
    || (atGate && (!decision || unresolved.length > 0));
  const action = blocked && atGate ? '需修改后重审' : directorActions[decision?.action];
  box.classList.toggle('is-blocked', blocked);
  $('directorVerdict').textContent = joinParts(action, decision?.candidate_id, scoreLabel(decision?.score));
  $('directorReason').textContent = decision?.reason || objective || '';
  const first = unresolved[0];
  const correction = checks.get(first?.id);
  $('directorFix').textContent = blocked && first
    ? joinParts(first.text, correction?.owner, correction?.fix || '请补充说明或调整要求后提交修改意见。')
    : '';

  $('directorChecks').hidden = !requirements.length;
  const metCount = mandatory.length - unresolved.length;
  $('directorCheckTitle').textContent = joinParts('需求核对', mandatory.length && decision
    ? `必选项已响应 ${metCount}/${mandatory.length}` : `${requirements.length} 项`);
  const issues = new Set(unresolved);
  const sorted = [...unresolved, ...requirements.filter(r => !issues.has(r))];
  $('directorEvidence').replaceChildren(...sorted.map(r => {
    const check = checks.get(r.id);
    const state = check?.status === 'met' && r.proof === 'drawing'
      ? (['ready_for_review','delivered'].includes(decision?.action) ? '图纸已回读' : '已安排出图')
      : decision ? checkStates[check?.status] || '待核实' : '';
    const priority = priorities[r.priority];
    return directorRow(joinParts(r.id, priority, state === priority ? '' : state), [
      r.text, r.source && r.source !== r.text && `原文「${r.source}」`,
      r.acceptance && `验收要求 · ${r.acceptance}`,
      check?.evidence && `核对依据 · ${check.evidence}`,
      check?.fix && joinParts('修改建议', check.owner, check.fix)
    ], Boolean(decision && issues.has(r)));
  }));

  const options = decision?.alternatives || [];
  const scoring = decision?.scoring;
  $('directorOptions').hidden = !options.length && !scoring;
  const dims = Object.entries(decision?.dimensions || {}).sort((a,b) => a[1]-b[1]);
  const percent=v=>Math.round(v<=1 ? v*100 : v);
  const household=Number.isFinite(scoring?.household) && Number.isFinite(scoring?.household_weight);
  const spatial=Number.isFinite(scoring?.spatial) && Number.isFinite(scoring?.spatial_weight);
  const geometryWeight=Number.isFinite(scoring?.geometry_weight) ? percent(scoring.geometry_weight)
    : 70-(household ? percent(scoring.household_weight) : 0)-(spatial ? percent(scoring.spatial_weight) : 0);
  $('directorScores').textContent = scoring ? [
    joinParts('几何 ' + scoring.geometry + ' × '+geometryWeight+'%', '专业 ' + scoring.professional + ' × 30%',
      spatial && '五维 '+scoring.spatial+' × '+percent(scoring.spatial_weight)+'%',
      household && '家庭适配 '+scoring.household+' × '+percent(scoring.household_weight)+'%',
      scoring.penalty && '调整扣 ' + scoring.penalty + ' 分'),
    dims.length && '专业单项满分 10 分，' + dims.map(([name,n]) => name + ' ' + n).join('、'),
    scoring.professional < scoring.professional_target && dims.length
      ? '专业分低于优化目标 ' + scoring.professional_target + ' 分，建议重点关注' + dims[0][0] + '。' : ''
  ].filter(Boolean).join('\n') : '';
  $('directorAlternatives').replaceChildren(...options.map(option =>
    directorRow(joinParts(option.candidate_id, scoreLabel(option.score)), [option.reason])));
  const extraObjective = decision?.reason ? objective : '';
  $('directorWork').hidden = !(extraObjective || strategies.length || tasks.length);
  $('directorObjective').textContent = extraObjective || '';
  rows($('directorStrategies'), strategies);
  $('directorTasks').replaceChildren(...tasks.map(t =>
    directorRow(joinParts(t.id, t.owner, t.status), [t.task, t.acceptance && `验收要求 · ${t.acceptance}`])));
  return blocked;
}
const scanSides={top:'上',bottom:'下',left:'左',right:'右'};
const measured=v=>Number.isFinite(v) && v>0;
const estimate=v=>measured(v) ? v.toLocaleString('zh-CN') : '待核';

function renderChains(chains) {
  const list=Array.isArray(chains) ? chains.filter(c=>c && Object.hasOwn(scanSides,c.side)) : [];
  $('chainReview').hidden=!list.length;
  let pending=0;
  $('chainEvidence').replaceChildren(...list.map(c=>{
    const values=Array.isArray(c.segments) ? c.segments.map(s=>s?.value_mm) : [];
    const total=c.total_mm, sum=c.sum_mm, difference=c.difference_mm;
    const complete=values.length && values.every(measured) && measured(total) && measured(sum) &&
      Number.isFinite(difference) && Math.abs(sum-values.reduce((a,b)=>a+b,0))<.01 &&
      Math.abs(sum-total-difference)<.01;
    const closed=complete && c.status==='closed' && difference===0;
    const mismatch=complete && c.status==='mismatch' && difference!==0;
    if (!closed) pending++;
    const result=closed ? '图示相符' : mismatch
      ? '差额 '+(difference>0?'+':'')+difference+' mm' : '待核';
    return directorRow(joinParts(scanSides[c.side]+'侧','总标注 '+estimate(total),result),[
      values.length ? values.map(estimate).join(' + ') : '未读到分段尺寸',
      closed || mismatch ? '分段合计 '+estimate(sum) : '依据不全，暂不计算差额'
    ],!closed);
  }));
  const cautions=[];
  for (const [a,b] of [['top','bottom'],['left','right']]) {
    const [x,y]=[a,b].map(side=>list.find(c=>c.side===side)?.total_mm);
    if (measured(x) && measured(y) && x!==y)
      cautions.push(scanSides[a]+scanSides[b]+'总标注相差 '+estimate(Math.abs(x-y))+' mm');
  }
  $('chainCaution').textContent=cautions.join('，');
  $('chainSummary').textContent=joinParts('分段尺寸核对',pending ? pending+' 侧待核' :
    cautions.length ? '对边总标注待核' : list.length+' 侧分段与总标注相符');
}

function adjustmentLabel(move) {
  const {before_mm:a,after_mm:b,before_angle:oldAngle,after_angle:newAngle,before_room,after_room}=move;
  const point=p=>Array.isArray(p) && p.length===2 && p.every(Number.isFinite);
  const parts=[];
  if (before_room && after_room && before_room!==after_room) parts.push(before_room+' → '+after_room);
  if (point(a) && point(b)) {
    const [x,y]=b.map((value,i)=>Math.round(value-a[i]));
    if (x || y) parts.push('定位点约向'+[
      x && (x>0?'右':'左')+Math.abs(x)+' mm',y && (y>0?'上':'下')+Math.abs(y)+' mm'
    ].filter(Boolean).join('、向'));
  }
  if (Number.isFinite(oldAngle) && Number.isFinite(newAngle) && oldAngle!==newAngle)
    parts.push('朝向 '+oldAngle+'° → '+newAngle+'°');
  return parts.join('，');
}

function showUseCandidate(candidate) {
  const {before,after,moves,checks}=candidate.use_review;
  const {preview,previous}=candidate.use_review;
  const validMap=value=>typeof value==='string' && value.startsWith('data:image/svg+xml;base64,');
  const map=$('useMap');
  map.hidden=!validMap(preview);
  if (!map.hidden) {
    let initial=false;
    const swap=$('useSwap');
    const change=()=>{
      $('useDiagram').src=initial ? previous : preview;
      $('useDiagram').alt=(initial?'调整前':'当前方案')+'家具操作区与蓝色到位路径';
      swap.textContent=initial?'查看优化后':'对比优化前';
    };
    swap.hidden=!validMap(previous);
    swap.onclick=()=>{ initial=!initial;change(); };
    change();
  }
  const count=v=>Number.isInteger(v) && v>=0;
  const ratio=record=>count(record?.passed) && count(record?.total) && record.total>0 && record.passed<=record.total
    ? '符合 '+record.passed+'/'+record.total : '待核';
  $('useSummary').textContent=joinParts('家具使用空间',candidate.id,ratio(after));
  $('useComparison').replaceChildren(...[before,after].map((record,index)=>{
    const card=document.createElement('div');
    const score=document.createElement('strong');
    score.textContent=ratio(record);
    const risk=count(record?.risks) ? record.risks+' 处' : '待核';
    card.append(index ? '优化后' : '优化前',score,'开口预警 '+risk);
    return card;
  }));
  const changes=new Map();
  for (const move of Array.isArray(moves) ? moves.filter(Boolean) : []) {
    const shift=adjustmentLabel(move);
    const key=JSON.stringify([shift,move.reason]);
    if (!changes.has(key)) changes.set(key,{ids:[],shift,reason:move.reason});
    if (move.id) changes.get(key).ids.push(move.id);
  }
  $('useMoves').replaceChildren(...Array.from(changes.values(),m=>
    directorRow(joinParts('自动调整',m.ids.join('、')),[m.reason,m.shift])));
  const evidence=Array.isArray(checks) ? checks.filter(Boolean) : [];
  evidence.sort((a,b)=>Number(a.status==='pass')-Number(b.status==='pass'));
  $('useChecks').replaceChildren(...evidence.map(check=>{
    const result=check.status==='pass' ? '符合' : check.status==='blocked' ? '受阻' : '待核';
    return directorRow(joinParts(check.id,check.label,check.level==='required'?'必选':'建议',result),[
      joinParts(check.side && '局部 '+check.side,
        measured(check.depth_mm) ? '操作进深 '+estimate(check.depth_mm)+' mm' : '操作进深待核',
        measured(check.approach_mm) ? '路径直径 '+estimate(check.approach_mm)+' mm' : '路径直径待核'),
      check.reason
    ],check.status!=='pass');
  }));
}

function actorPosition(actor,time) {
  const path=actor.polyline;
  if (actor.stationary || time<=0) return path[0];
  let left=time*actor.speed_mm_s;
  for (let i=1;i<path.length;i++) {
    const a=path[i-1],b=path[i];
    const length=Math.hypot(b[0]-a[0],b[1]-a[1]);
    if (left<length) return a.map((v,j)=>v+(b[j]-v)*left/length);
    left-=length;
  }
  return path.at(-1);
}

function showMotion(diagram,checks) {
  const panel=$('sceneMotion'),selector=$('motionCase'),range=$('motionRange');
  const previous=selector.value;
  panel.hidden=true;
  selector.onchange=range.oninput=$('motionNearest').onclick=null;
  for (const id of ['motionCase','motionModes','motionLines','motionDots']) $(id).replaceChildren();
  $('motionBase').removeAttribute('href');
  const box=diagramBounds(diagram);
  if (!box) return;
  const validActors=list=>Array.isArray(list) && list.length===2 && list.every(a=>
    measured(a?.diameter_mm) && (a.stationary===true || (a.stationary===false && measured(a.speed_mm_s))) &&
    Array.isArray(a.polyline) && a.polyline.length && a.polyline.every(validPoint));
  const validTime=r=>nonnegative(r?.time_s) && measured(r.duration_s) && r.time_s<=r.duration_s &&
    nonnegative(r.minimum_mm);
  const scenes=checks.filter(c=>validActors(c.motion?.actors) && validTime(c.motion.baseline) &&
    measured(c.required_mm));
  if (!scenes.length) return;
  panel.hidden=false;
  $('motionMap').setAttribute('viewBox',box.join(' '));
  ['x','y','width','height'].forEach((key,i)=>$('motionBase').setAttribute(key,box[i]));
  // Keep the untrusted SVG in image mode. Never import its markup into the page.
  $('motionBase').setAttribute('href',diagram.base);
  const unit=box[2]/360,ink=['#075e9a','#bb4c14'];
  const point=([x,y])=>[x,-y];
  const mm=value=>Number(value.toFixed(1))+' mm';
  function draw(layer,tag,values,text='') {
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for (const [key,value] of Object.entries(values)) node.setAttribute(key,value);
    node.textContent=text;
    layer.append(node);
  }
  function display(mode,check) {
    const {actors,report,delays}=mode;
    const lines=$('motionLines'),dots=$('motionDots');
    lines.replaceChildren();
    const extensions=Array.isArray(check.motion.extensions) ? check.motion.extensions : [];
    for (const polygon of extensions) {
      if (Array.isArray(polygon) && polygon.length>=3 && polygon.every(validPoint))
        draw(lines,'polygon',{points:polygon.map(point).join(' '),fill:'#e2a236','fill-opacity':.45,
          stroke:'#92540c','stroke-width':1.3*unit});
    }
    actors.forEach((actor,i)=>{
      const path=actor.polyline.map(point);
      if (!actor.stationary) draw(lines,'polyline',{points:path.join(' '),stroke:ink[i],
        fill:'none','stroke-width':3*unit,'stroke-linejoin':'round',
        'stroke-dasharray':i ? [6*unit,4*unit].join(' ') : 'none'});
      for (const [cx,cy] of [path[0],path.at(-1)]) {
        draw(lines,'circle',{cx,cy,r:4*unit,stroke:ink[i],fill:'white','stroke-width':2*unit});
      }
    });
    const legend=actors.map((actor,i)=>joinParts((i?'B 橙色':'A 蓝色')+
      (actor.stationary?'停留':i?'虚线':'实线'),delays[i]>0 && '延后约 '+delays[i].toFixed(3)+' 秒'));
    $('motionHint').textContent=joinParts(...legend,'最近点 '+report.time_s.toFixed(2)+' 秒',
      lines.querySelector('polygon') && '黄色为柜门外伸区');
    range.max=report.duration_s;
    function seek(time) {
      range.value=time;
      $('motionClock').textContent=time.toFixed(2)+' / '+report.duration_s.toFixed(2)+' 秒';
      const points=actors.map((actor,i)=>point(actorPosition(actor,time-delays[i])));
      const distance=Math.hypot(points[0][0]-points[1][0],points[0][1]-points[1][1]);
      const overlap=distance+1e-6<check.required_mm;
      $('motionMeasure').textContent=joinParts('当前中心距 '+mm(distance),'要求 '+mm(check.required_mm),
        overlap && '间距不足');
      $('motionMeasure').classList.toggle('director-issue',overlap);
      dots.replaceChildren();
      draw(dots,'polyline',{points:points.join(' '),stroke:overlap?'#b53222':'#344c4f',
        'stroke-width':1.5*unit,'stroke-dasharray':3*unit});
      points.forEach(([cx,cy],i)=>{
        const r=actors[i].diameter_mm/2;
        draw(dots,'circle',{cx,cy,r,stroke:ink[i],fill:ink[i],'fill-opacity':.45,'stroke-width':2*unit});
        const clamp=(n,axis)=>Math.min(box[axis]+box[axis+2]-10*unit,Math.max(box[axis]+10*unit,n));
        const x=clamp(cx,0),y=clamp(cy+(i?1:-1)*(r+11*unit),1);
        draw(dots,'circle',{cx:x,cy:y,r:9*unit,stroke:'white',fill:ink[i],'stroke-width':unit});
        draw(dots,'text',{x,y,fill:'white','text-anchor':'middle','dominant-baseline':'central',
          'font-size':12*unit,'font-weight':700},i?'B':'A');
      });
    }
    range.oninput=()=>seek(range.valueAsNumber);
    $('motionNearest').onclick=()=>seek(report.time_s);
    seek(report.time_s);
  }
  selector.replaceChildren(...scenes.map(c=>new Option(joinParts(c.label || c.id,
    c.motion.detour?'绕行对比':c.status==='staggered'?'错峰对比':''),c.id)));
  const initial=scenes.find(c=>c.id===previous) || scenes.find(c=>c.motion.detour) ||
    scenes.find(c=>c.status==='staggered') || scenes[0];
  selector.selectedIndex=scenes.indexOf(initial);
  selector.onchange=()=>{
    const check=scenes[selector.selectedIndex];
    const {actors,baseline,detour}=check.motion;
    const original=validTime(detour?.original) && validActors(detour.actors);
    const modes=[{name:original?'绕行后':'同时出发',actors,report:baseline,delays:[0,0]}];
    if (original) modes.push({name:'原路线',actors:detour.actors,report:detour.original,delays:[0,0]});
    if (check.status==='staggered' && validTime(check) && Array.isArray(check.delay_s) &&
        check.delay_s.length===2 && check.delay_s.every(nonnegative) && check.delay_s.some(measured))
      modes.push({name:'错峰出发',actors,report:check,delays:check.delay_s});
    const group=$('motionModes');
    group.hidden=modes.length===1;
    group.replaceChildren(...modes.map(mode=>{
      const button=document.createElement('button');
      button.type='button';
      button.textContent=joinParts(mode.name,mm(mode.report.minimum_mm));
      button.onclick=()=>{
        for (const b of group.children) b.setAttribute('aria-pressed',String(b===button));
        display(mode,check);
      };
      return button;
    }));
    group.firstElementChild.click();
  };
  selector.onchange();
}

function showSceneCandidate({id,scene_review:review,use_review:use}) {
  const {before,after,transfer}=review;
  const checks=Array.isArray(review.checks) ? review.checks.filter(Boolean) : [];
  const labels={conflict:'存在冲突',unknown:'待核',staggered:'需错峰',clear:'同时可行'};
  const status=c=>{
    if (!Object.hasOwn(labels,c.status)) return 'unknown';
    return c.status==='clear' && Array.isArray(c.delay_s) && c.delay_s.some(measured)
      ? 'staggered' : c.status;
  };
  const ratio=v=>Number.isInteger(v?.clear) && Number.isInteger(v.total) &&
    v.total>0 && v.clear>=0 && v.clear<=v.total ? v.clear+'/'+v.total : '';
  const count=key=>checks.length ? checks.filter(c=>status(c)===key).length :
    Number.isInteger(after?.[key]) && after[key]>0 && after[key]<=after.total && after[key];
  const current=checks.length ? count('clear')+'/'+checks.length : ratio(after);
  const issues=['conflict','unknown','staggered'].map(key=>count(key) && count(key)+' 项'+labels[key]);
  $('sceneSummary').textContent=joinParts('多人场景',id,current && '同时可行 '+current,
    ...issues);
  $('sceneComparison').textContent=ratio(before) ? '同时可行　优化前 '+ratio(before)+
    (current ? ' → 优化后 '+current : '') : '';
  const moves=Array.isArray(use?.moves) ? use.moves : [];
  const items=Array.isArray(transfer?.items) ? transfer.items.filter(Boolean).map(item=>{
    const move=moves.find(m=>m?.id===item && m.before_room && m.after_room && m.before_room!==m.after_room);
    return move ? joinParts(item,move.label,move.before_room+' → '+move.after_room) : item;
  }).join('、') : '';
  $('sceneTransfer').replaceChildren();
  if (transfer?.from_candidate || items || transfer?.reason) {
    $('sceneTransfer').append(directorRow(joinParts('跨方案调整',
      transfer.from_candidate && '参考 '+transfer.from_candidate),[items,transfer.reason]));
  }
  const trialValue=(value,digits)=>{
    const rounded=Number(value.toFixed(digits));
    if (Math.abs(value-rounded)<1e-8) return String(rounded);
    if (value>0 && rounded===0) return '小于 '+10**(-digits);
    return '约 '+rounded;
  };
  const distance=(title,value)=>Number.isFinite(value) && value>=0 && title+' '+trialValue(value,1)+' mm';
  const point=value=>value==='outside' ? '户外' : typeof value==='string' && value;
  const route=actor=>{
    const start=point(actor?.start), end=point(actor?.end);
    if (!start && !end) return '';
    const path=actor.stationary ? '停留在'+(start || end) : start && end
      ? start+' → '+end : start ? '从'+start+'出发' : '前往'+end;
    return [actor.id,path].filter(Boolean).join(' ');
  };
  const order=Object.keys(labels);
  checks.sort((a,b)=>order.indexOf(status(a))-order.indexOf(status(b)));
  showMotion(review.diagram,checks);
  $('sceneChecks').replaceChildren(...checks.map(c=>{
    const state=status(c);
    const level=c.level==='required' ? '必选' : c.level==='advisory' ? '建议' : '';
    const delayed=state==='staggered';
    const routes=Array.isArray(c.actors) ? joinParts(...c.actors.map(route)) : '';
    const timing=delayed && Array.isArray(c.delay_s) && !/延后.*秒/.test(c.reason) ? c.delay_s.map((s,i)=>{
      const actor=Array.isArray(c.actor_ids) && c.actor_ids[i];
      return measured(s) && (actor ? actor+' ' : '第 '+(i+1)+' 人')+'延后 '+trialValue(s,3)+' 秒出发';
    }).filter(Boolean).join('，') : '';
    return directorRow(joinParts(c.label || c.id,level,labels[state]),[routes,c.reason,timing,
      joinParts(delayed && distance('同时出发最小间距',c.baseline?.minimum_mm),
        distance(delayed?'错峰后最小间距':'最小间距',c.minimum_mm),
        distance('要求',c.required_mm))],state!=='clear');
  }));
}

function renderCandidateReviews(candidates) {
  const hasUse=({use_review:r})=>r && (r.before || r.after || r.checks?.length || r.moves?.length);
  const hasScene=({scene_review:r})=>r && (r.before || r.after || r.checks?.length || r.transfer);
  const options=candidates.filter(c=>hasUse(c) || hasScene(c));
  const selector=$('useCandidate');
  const chosen=workflow.director?.decision?.candidate_id;
  const preferred=selector.value || chosen;
  selector.replaceChildren(...options.map(c=>new Option(joinParts(c.id,c.id===chosen && '当前草图'),c.id)));
  $('useSelector').hidden=options.length<2;
  if (options.length) selector.selectedIndex=Math.max(0,options.findIndex(c=>c.id===preferred));
  selector.onchange=()=>{
    const candidate=options[selector.selectedIndex];
    $('useReview').hidden=!candidate || !hasUse(candidate);
    $('sceneReview').hidden=!candidate || !hasScene(candidate);
    if (!$('useReview').hidden) showUseCandidate(candidate);
    if (!$('sceneReview').hidden) showSceneCandidate(candidate);
  };
  selector.onchange();
}

function renderRegistration(registration) {
  const rows=Array.isArray(registration?.openings) ? registration.openings.filter(Boolean) : [];
  $('registrationReview').hidden=!rows.length;
  if (!rows.length) return;
  const summary=registration.summary || {};
  const kinds={window:'窗',opening:'开口',junction:'虚拟接缝'};
  const statuses={conflict:'与标注有差异',unmatched:'未对应',partial:'部分对应',paired:'标注对应'};
  const count=status=>rows.filter(r=>r.status===status).length;
  $('registrationSummary').textContent=joinParts('门窗定位','标注对应 '+count('paired')+'/'+rows.length,
    count('conflict') && count('conflict')+' 处差异');
  $('registrationCounts').textContent=joinParts(
    Number.isInteger(summary.wall_pairs) && summary.wall_pairs+' 处两端均有邻墙依据',
    Number.isInteger(summary.wall_dimensions) && measured(summary.wall_total) &&
      '有分段标注的墙 '+summary.wall_dimensions+'/'+summary.wall_total,
    measured(summary.wall_conflicts) && summary.wall_conflicts+' 段墙体差异待核');
  const order=Object.keys(statuses);
  rows.sort((a,b)=>order.indexOf(a.status)-order.indexOf(b.status));
  const filter=$('registrationFilter');
  const selected=filter.value;
  const available=order.filter(count);
  $('registrationSelector').hidden=available.length<2;
  filter.replaceChildren(new Option('全部 '+rows.length+' 处',''),
    ...available.map(key=>new Option(statuses[key]+' '+count(key)+' 处',key)));
  if (available.length>1 && available.includes(selected)) filter.value=selected;
  const evidence=rows.map(r=>{
    const kind=Object.hasOwn(kinds,r.kind) ? kinds[r.kind] : '';
    const status=Object.hasOwn(statuses,r.status) ? statuses[r.status] : '待核';
    const side=Object.hasOwn(scanSides,r.side) && scanSides[r.side]+'侧'+
      (Number.isInteger(r.segment_index) && r.segment_index>0 ? '第 '+r.segment_index+' 段' : '');
    const walls=Array.isArray(r.wall_ids) && r.wall_ids.filter(Boolean).join('、');
    const {estimated_mm:span,dimension_mm:value,delta_mm:delta}=r;
    return directorRow(joinParts(r.id,kind,status),[
      joinParts(side,walls && '邻墙 '+walls,measured(r.wall_gap_mm) && '墙间估读 '+r.wall_gap_mm+' mm'),
      joinParts(measured(span) && '估读 '+span+' mm',measured(value) && '标注 '+value+' mm',
        measured(span) && measured(value) && Number.isFinite(delta) &&
        '差值 '+(delta>0?'+':'')+delta+' mm'),
      r.reason || (r.kind==='junction' && '虚拟接缝不能作为门洞依据。')],r.status!=='paired');
  });
  filter.onchange=()=>$('registrationEvidence').replaceChildren(...evidence.filter((_,i)=>
    !filter.value || rows[i].status===filter.value));
  filter.onchange();
}

function renderScan(scan,ready) {
  $('scanEvidence').hidden = !scan;
  if (!scan) return;
  const decision = {use:'采用本地候选',amend:'修正后采用',model:'模型独立描读'};
  const state = ready ? decision[scan.mode] || '等待复核' : '未通过复核';
  $('scanReview').textContent=joinParts('原图估读',state,scan.changes ? '修正 '+scan.changes+' 项' : '');
  $('scanDimensions').replaceChildren(...Object.entries(scanSides).map(([key,name])=>{
    const v=scan.readings?.find(r=>r.side===key)?.value_mm;
    const tag=document.createElement('span');
    tag.textContent=name+' '+(Number.isFinite(v) ? v.toLocaleString('zh-CN')+' mm' : '待核');
    return tag;
  }));
  const unresolved=scan.counts?.unresolved_spaces;
  $('scanCaution').textContent=joinParts(...(scan.issues || []).slice(0,3),
    unresolved ? '本地有 '+unresolved+' 处未确认连通' : '', '尺寸仅供初排');
  $('scanReason').textContent=scan.reason || '';
}
// The diagram is an inspection view. Its only input is this project's versioned base.
function dwellingDiagram(svg,elements,boundary,select) {
  const ns='http://www.w3.org/2000/svg';
  function shape(parent,tag,attrs) {
    const node=document.createElementNS(ns,tag);
    for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
    parent.append(node);
    return node;
  }
  // Keep equal scales. Display the model's positive Y axis upwards.
  const pts=boundary.concat(elements.flatMap(e=>e.points));
  const bounds=(points,i)=>points.reduce(([lo,hi],p)=>[Math.min(lo,p[i]),Math.max(hi,p[i])],[Infinity,-Infinity]);
  const [x0,x1]=bounds(pts,0),[y0,y1]=bounds(pts,1);
  const span=Math.max(1,x1-x0,y1-y0);
  const pad=span*.065;
  svg.setAttribute('viewBox',[x0-pad,-y1-pad,x1-x0+pad*2,y1-y0+pad*2].join(' '));
  const coordinates=points=>points.map(([x,y])=>x+','+(-y)).join(' ');
  if (boundary.length>=3) shape(svg,'polygon',{points:coordinates(boundary),class:'dwellingShell'});
  const nodes=new Map();
  const layers={room:0,wall:1,opening:2,door:2,window:2};
  const labels=[];
  for (const e of [...elements].sort((a,b)=>layers[a.kind]-layers[b.kind])) {
    const room=e.kind==='room';
    const g=shape(svg,'g',{'data-kind':e.kind});
    const points=coordinates(e.points);
    shape(g,'title',{}).textContent=joinParts(e.id,e.name);
    shape(g,room?'polygon':'polyline',{points,class:'dwellingInk'});
    if (!room) shape(g,'polyline',{points,class:'dwellingHit'});
    g.onclick=()=>select(e.id);
    const [l,r]=bounds(e.points,0),[b,t]=bounds(e.points,1);
    const x=(l+r)/2,y=-(b+t)/2;
    nodes.set(e.id,{g,x,y});
    if (room && e.id.length<=8) labels.push({id:e.id,x,y});
  }
  const caption=shape(svg,'g',{class:'dwellingLabels','font-size':span*.036});
  for (const label of labels) {
    label.node=shape(caption,'text',{x:label.x,y:label.y});
    label.node.textContent=label.id;
  }
  const mark=shape(caption,'text',{class:'dwellingMark'});
  let previous;
  return id=>{
    previous?.g.classList.remove('selected');
    previous=nodes.get(id);
    const {g,x,y}=previous;
    g.classList.add('selected');
    for (const label of labels) {
      label.node.style.display=(Math.abs(label.x-x)<span*.11 && Math.abs(label.y-y)<span*.045) ? 'none' : '';
    }
    mark.textContent=id.length>8?id.slice(0,7)+'…':id;
    const dx=span*.011*mark.textContent.length;
    mark.setAttribute('x',Math.max(x0+dx-pad*.8, Math.min(x,x1-dx+pad*.8)));
    mark.setAttribute('y',y);
  };
}

function renderDwelling(data) {
  const kinds={room:'分区',wall:'墙体',window:'窗',opening:'开口',door:'门'};
  const pair=p=>Array.isArray(p) && p.length===2 && p.every(v=>Number.isFinite(v) && Math.abs(v)<1e9);
  const elements=reportList(data?.elements).filter(e=>joineryText(e.id) && Object.hasOwn(kinds,e.kind)
      && Array.isArray(e.points) && e.points.length>=(e.kind==='room'?3:2) && e.points.every(pair));
  const version=joineryText(data?.version);
  let panel=$('dwellingReview');
  if (!elements.length || !version || !project) {
    panel?.remove();
    return;
  }
  const key=JSON.stringify([project.id,workflow.revision,version]);
  if (panel?.dataset.key===key) return;
  panel?.remove();
  panel=document.createElement('details');
  panel.id='dwellingReview';
  panel.dataset.key=key;
  panel.innerHTML=`
    <summary id="dwellingTitle">统一户型模型 <span id="dwellingCounts"></span></summary>
    <div class="dwellingBody">
      <p id="dwellingSource"></p><p id="dwellingSummary"></p><ul id="dwellingChanges"></ul>
      <div id="dwellingStage">
        <div>
          <svg id="dwellingPlan" role="img" aria-label="户型编号图，点选图形或按编号查看构件"></svg>
          <p class="dwellingLegend"><span>墙线</span><span>门与开口</span><span>窗</span><span>选中</span></p>
        </div>
        <div>
          <label for="dwellingSelect">点选图形或按编号查看</label>
          <select id="dwellingSelect" aria-controls="dwellingDetail"></select>
          <div id="dwellingDetail" aria-live="polite"></div>
        </div>
      </div>
      <div id="dwellingDimensions"></div>
      <details id="dwellingChecks"><summary></summary><ul></ul></details>
      <p id="dwellingTip">图中按毫米等比例定位，墙线仅示意位置。可在草图修改意见里补充尺寸，重新校审。例如“净高 2765 毫米，GL01 窗台高 995 毫米，GL01 窗高 1420 毫米”。</p>
    </div>`;
  $('designer').before(panel);
  const count=data.counts||{};
  const issues=reportList(data.issues).filter(item=>joineryText(item.message));
  const review=issues.filter(i=>i.level!=='info');
  $('dwellingCounts').textContent=joinParts(
    measured(count.walls) && count.walls+' 段墙',Number.isInteger(count.openings) && count.openings+' 处开口',
    measured(count.rooms) && count.rooms+' 个分区',review.length && review.length+' 项待核');
  $('dwellingSource').textContent=joinParts('模型版本 '+version.replace(/^sha256:/,'').slice(0,12),joineryText(data.source),
    measured(data.height_mm)?joinParts('净高 '+data.height_mm+' mm',joineryText(data.height_source)):
      joineryText(data.height_source)||'净高待核');
  $('dwellingSource').title=version;
  $('dwellingSummary').textContent=joineryText(data.summary);
  const updates=reportText(data.changes);
  if (updates.length) rows($('dwellingChanges'),['本版修改 · '+updates.join('、')]);

  const picker=$('dwellingSelect'), index=new Map(elements.map(e=>[e.id,e]));
  for (const [kind,label] of Object.entries(kinds)) {
    const group=document.createElement('optgroup');
    group.label=label;
    for (const el of elements.filter(e=>e.kind===kind)) {
      group.append(new Option(joinParts(el.id,joineryText(el.name)||label),el.id));
    }
    if (group.children.length) picker.append(group);
  }
  const mark=dwellingDiagram($('dwellingPlan'),elements,reportList(data.boundary).filter(pair),select);
  function select(id) {
    const element=index.get(id);
    if (!element) return;
    picker.value=id;
    mark(id);
    const details=$('dwellingDetail');
    const items=document.createElement('ul');
    const related=review.filter(i=>reportText(i.ids).includes(id));
    rows(items,reportText(element.details).filter(line=>!related.some(i=>i.message===line)));
    details.replaceChildren(items);
    const source=document.createElement('p');
    source.textContent=joineryText(element.source);
    details.append(source);
    for (const issue of related) {
      const note=document.createElement('p');
      note.className='dwellingFlag';
      note.textContent=issue.message;
      details.append(note);
    }
  }
  picker.onchange=()=>select(picker.value);
  const rank={conflict:0,check:1,info:2};
  issues.sort((a,b)=>(rank[a.level]??1)-(rank[b.level]??1));
  const linked=i=>reportText(i.ids).filter(id=>index.has(id));
  const edited=updates.map(line=>line.match(/^([A-Za-z][A-Za-z0-9_-]*\d)/)?.[1]).find(id=>index.has(id));
  select(edited || review.length && issues.flatMap(linked)[0] || elements.find(e=>e.kind==='window')?.id || elements[0].id);
  for (const d of reportList(data.dimensions)) {
    const mm=reportList(d.values_mm).filter(measured);
    const entry=document.createElement('div');
    const heading=document.createElement('strong');
    const basis=document.createElement('p');
    heading.textContent=joinParts(joineryText(d.name),joineryText(d.status));
    const diff=measured(d.difference_mm)?'相差 '+d.difference_mm+' mm':'';
    basis.textContent=joinParts(joineryText(d.basis) || (mm.length && mm.join(' / ')+' mm'),diff);
    entry.append(heading,basis);
    $('dwellingDimensions').append(entry);
  }
  const check=$('dwellingChecks');
  check.hidden=!issues.length;
  check.querySelector('summary').textContent=joinParts('核对记录 '+issues.length+' 项','点编号在图中定位');
  for (const i of issues) {
    const li=document.createElement('li');
    const tag=document.createElement('strong');
    tag.textContent=i.level==='conflict'?'有差异':i.level==='info'?'说明':'待核';
    if (i.level!=='info') tag.className='dwellingFlag';
    li.append(tag,' ',i.message);
    for (const id of linked(i)) {
      const link=document.createElement('button');
      link.type='button';
      link.textContent=id;
      link.setAttribute('aria-label','定位 '+id);
      link.onclick=()=>{
        select(id);
        picker.focus({preventScroll:true});
        $('dwellingStage').scrollIntoView({block:'start'});
      };
      li.append(link);
    }
    check.querySelector('ul').append(li);
  }
}

function renderSpatial(data, pack) {
  $('emptyPreview').textContent='设计正在推进，生成后会在这里显示草图。';
  $('spatial').hidden = !data;
  if (!data) return;
  const revision=JSON.stringify([project.id,workflow.revision,workflow.director?.decision?.candidate_id]);
  if ($('spatial').dataset.revision!==revision) {
    $('spatial').dataset.revision=revision;
    $('useCandidate').replaceChildren();
    $('motionCase').replaceChildren();
    $('registrationFilter').replaceChildren();
    for (const id of ['useReview','sceneReview','registrationReview','chainReview']) $(id).open=false;
  }
  renderChains(data.local_scan?.chains);
  renderRegistration(data.local_scan?.registration);
  renderCandidateReviews(data.candidates);
  renderScan(data.local_scan,data.ready);
  const blocked = !data.ready || Boolean(pack?.escalated_conflict);
  $('spatial').classList.toggle('is-blocked', blocked);
  $('spatialResult').textContent = !data.ready ? '待补底图' : blocked ? '需要调整' :
    data.archived ? '已记录交付经验' : data.candidates.length ? '已校审' : '已核对底图';
  $('spatialSummary').textContent = data.ready
    ? joinParts(data.walls+' 段墙体', data.openings+' 处开口', data.rooms+' 个分区')
    : '重读后仍缺少布局依据。请在下方补充底图信息，系统会重新识别。';
  $('spatialBasis').textContent = joinParts('识图 '+data.attempts+' 次',
    data.strips ? '粗线对应 '+data.matched+'/'+data.strips+' 段' : '',
    data.knowledge_count == null ? '' : '命中 '+data.knowledge_count+' 条知识库记录',
    data.knowledge_count == null ? '' : '参考 '+data.case_count+' 个同账号交付案例',
    typeof data.concept === 'string' ? data.concept : '');
  const a=$('overlayLink');
  a.hidden = $('spatialLegend').hidden = !data.overlay_url;
  if (data.overlay_url) a.href=data.overlay_url;
  else a.removeAttribute('href');
  rows($('spatialSources'),data.sources);
  rows($('spatialOptions'),[...data.notes,...data.candidates.flatMap(c=>[joinParts(c.id,
    '家具落位 '+c.placed+'/'+(c.placed+c.unplaced), '动线 '+c.routes+'/'+(c.routes+c.missing_routes),
    c.issues ? c.issues+' 项冲突' : '无硬冲突', c.reason),
    ...(c.allocation_notes || []),
    ...(c.opening_risks || []).map(hint=>'开口待核 · '+hint),
    ...(c.widths || []).map(w=>joinParts(w.id+' 至 '+w.to_room,
      Number.isFinite(w.indoor_mm) ? '室内 '+w.indoor_mm+' mm' : '室内待核',
      w.opening_id+' 图示开口 '+w.opening_mm+' mm，门扇净宽待核'))])]);
  rows($('spatialHistory'),data.repairs.map(r=>joinParts('第 '+r.revision+' 版',r.candidate_id,
    '第 '+r.turn+' 轮返修', r.hints.join('，'))));
  if (!data.ready && workflow.state==='HUMAN_GATE_1') {
    $('decisionTitle').textContent='请补充底图信息';
    $('reviewTitle').textContent='底图核对';
    $('emptyPreview').textContent='底图信息不足，未生成草图。';
    $('emptyPreview').hidden=Boolean(pack?.plan_url);
  }
}
// The register is read-only. Expanding a group never changes the drawing scope.
function renderDrawingAtlas(director, readback) {
  let panel=$('drawingAtlas');
  const index=director?.drawing_atlas, decision=director?.decision;
  const sheets=reportList(index?.sheets).filter(s=>joineryText(s.id) && joineryText(s.title));
  const hash=index?.layout_hash;
  if (!sheets.length || !hash || hash!==workflow?.locked_layout_hash ||
      hash!==decision?.layout_hash || index.candidate!==decision?.candidate_id) {
    panel?.remove();
    return false;
  }
  const final=['HUMAN_GATE_2','DELIVERED'].includes(workflow.state);
  const verified=final && readback?.verified===true && readback.layout_hash===hash &&
    readback.hash && readback.hash===decision.atlas_hash && readback.pages===sheets.length &&
    readback.entities===index.entities && readback.dimensions===index.dimensions;
  const key=JSON.stringify([project?.id,hash,decision.atlas_hash,workflow.state]);
  if (!panel || panel.dataset.key!==key) {
    panel?.remove();
    panel=document.createElement('details');
    panel.id='drawingAtlas';
    panel.dataset.key=key;
    $('director').before(panel);
  }
  // Status polling must not interrupt an active search or change its open sections.
  const rendered=JSON.stringify([Boolean(verified),index]);
  if(panel.atlasRendered===rendered) return Boolean(verified);
  const expanded=new Set(Array.from(panel.querySelectorAll('details[open]'),el=>el.dataset.group));
  panel.replaceChildren();
  const add=(parent,tag,text,cls)=>{
    const node=document.createElement(tag);
    if(cls) node.className=cls;
    if(text) node.textContent=text;
    parent.append(node);
    return node;
  };
  const section=(name,label,total)=>{
    const body=add(panel,'details');
    body.dataset.group=name;
    body.open=expanded.has(name);
    const header=add(body,'summary',label);
    add(header,'span',total);
    return body;
  };
  const count=n=>Number.isSafeInteger(n) && n>=0?n.toLocaleString('zh-CN'):'待核';
  const summary=add(panel,'summary','室内工程图册');
  add(summary,'span',joinParts(index.candidate,count(sheets.length)+' 张',index.format));
  add(panel,'p',verified?'DWG 与 PDF 已回读，本版仅供校审，禁止施工或下单。':
      final?'图册回读记录与当前版本不符，请重新核对。':'本册仅供校审，禁止用于施工或下单。','atlas-notice');
  add(panel,'p',joinParts(count(index.dimensions)+' 道原生尺寸',count(index.entities)+' 个其他图元'),'atlas-totals');
  const check=index.crosscheck;
  const byObject=new Map();
  const known=new Set(sheets.map(s=>s.id));
  const record=(object,id)=>{
    const name=joineryText(object).toUpperCase();
    if(!name || !known.has(id)) return;
    if(!byObject.has(name)) byObject.set(name,new Set());
    byObject.get(name).add(id);
  };
  for(const [object,ids] of Object.entries(check?.objects||{})) {
    for(const id of reportText(ids)) record(object,id);
  }
  if(check) add(panel,'p',joinParts('家具设备 '+count(check.furniture),'洞口 '+count(check.openings),
    '点位 '+count(check.points),'立面 '+count(check.faces),'跨图引用 '+count(check.references)),'atlas-stats');
  const search=add(panel,'input',null,'atlas-search');
  search.type='search';
  search.autocomplete='off';
  const result=add(panel,'p',null,'atlas-result');
  result.setAttribute('role','status');
  const labels=new Map(Object.entries({G:'总说明与复核',A:'结构与洞口',P:'家具与定位',F:'地面铺装',
    C:'天花布置',E:'照明与电气',W:'给排水',M:'暖通',EL:'室内立面',D:'局部放大',J:'定制柜体',S:'明细表'}));
  const groups=new Map();
  for(const [i,sheet] of sheets.entries()){
    const group=sheet.id.split('-')[0];
    if(!groups.has(group))groups.set(group,[]);
    groups.get(group).push([sheet,i+1]);
  }
  const sections=[];
  for(const [code,group] of groups){
    const body=section(code,code+'   '+(labels.get(code)||'图纸'),group.length+' 张');
    const list=add(body,'ul');
    const rows=[];
    sections.push({body,rows,total:body.querySelector('summary span')});
    for(const [sheet,page] of group) {
      const row=add(list,'li',null,'atlas-sheet');
      add(row,'b',sheet.id);
      add(row,'span',sheet.title);
      const scale=Number.isFinite(sheet.scale) && sheet.scale>1?'1∶'+sheet.scale:'不按比例';
      add(row,'small',joinParts('第 '+page+' 页',scale));
      const sources=new Map();
      for(const pair of reportList(sheet.refs)){
        if(!Array.isArray(pair)) continue;
        const [source,object]=pair;
        if(!known.has(source) || !joineryText(object)) continue;
        if(!sources.has(source)) sources.set(source,new Set());
        sources.get(source).add(object);
        if(!check?.objects) {
          record(object,source);
          record(object,sheet.id);
        }
      }
      if(sources.size) {
        const refs=Array.from(sources,([id,objects])=>id+'（'+[...objects].join('、')+'）');
        add(row,'small','来源 '+refs.join(' · '),'atlas-sources');
      }
      rows.push({row,id:sheet.id,sources,title:sheet.title.toUpperCase()});
    }
  }
  search.placeholder=byObject.size?'搜索图号、图名或对象 ID':'搜索图号或图名';
  search.setAttribute('aria-label',search.placeholder);
  let prior=null;
  search.addEventListener('input',()=>{
    const query=search.value.trim().toUpperCase();
    if(query && !prior) prior=new Set(sections.filter(s=>s.body.open).map(s=>s.body));
    // Prefer an exact object ID so that K1 does not return K10.
    const linked=byObject.get(query);
    const direct=known.has(query);
    let matches=0;
    for(const {body,rows,total} of sections){
      let visible=0;
      for(const {id,row,sources,title} of rows){
        const hit=!query || (linked ? linked.has(id) :
          direct ? id===query || sources.has(query) : id.toUpperCase().includes(query) || title.includes(query));
        row.hidden=!hit;
        if(hit) visible++;
      }
      matches+=visible;
      body.hidden=!visible;
      if(query) body.open=Boolean(visible);
      else if(prior) body.open=prior.has(body);
      total.textContent=visible+' 张';
    }
    if(!query) prior=null;
    result.textContent=!query?'':!matches?'未找到相关图纸，请核对图号或名称。':
      joinParts(linked?'对象 '+query:direct?'图号 '+query+' 及引用图':'搜索结果',matches+' 张');
  });
  const issues=new Map();
  for (const item of reportList(index.diagnostics)) {
    const kind=joineryText(item.kind)||'其他';
    if(!issues.has(kind))issues.set(kind,[]);
    issues.get(kind).push(item);
  }
  if(issues.size) {
    const body=section('issues','待核资料与风险',issues.size+' 类');
    for(const [kind,entries] of issues) {
      const group=add(body,'details');
      group.dataset.group='issues-'+kind;
      group.open=expanded.has(group.dataset.group);
      add(group,'summary',joinParts(kind,entries.length+' 项'));
      const list=add(group,'ul');
      for(const item of entries) {
        const row=add(list,'li',joineryText(item.reason)||'待核');
        add(row,'small',reportText(item.objects).join('、'));
      }
    }
  }
  panel.atlasRendered=rendered;
  return Boolean(verified);
}

function renderDrawingReport(report,gate2) {
  const atlasVerified=renderDrawingAtlas(workflow?.director,report?.drawing_atlas);
  const retry=$('retryTool'), key='cad_draw_coordination';
  const projectId=project?.id||'';
  if (retry.dataset.project!==projectId) {
    retry.dataset.project=projectId;
    retry.selectedIndex=0;
  }
  const result=report?.coordination, plan=workflow?.director?.coordination;
  const active=plan?.candidate && plan.candidate===workflow?.director?.decision?.candidate_id;
  const option=Array.from(retry.options).find(o=>o.value===key);
  if (gate2 && (result || active)) {
    if (!option) retry.add(new Option('专业联动校审图',key));
  } else option?.remove();

  const lines=[];
  if (report) {
    const count=n=>Number.isSafeInteger(n) && n>=0?n:'待核';
    const scope=reportText(report.drawing_scope);
    lines.push('机器核验 · '+(report.error_count===0?'通过':count(report.error_count)+' 项错误'));
    for (const error of reportList(report.errors)) if (joineryText(error.message)) lines.push(error.message);
    if (scope.length) lines.push('本次出图范围 · '+scope.join('、'));
    if (atlasVerified) lines.push('工程图册已回读 '+report.drawing_atlas.pages+' 页，仅供校审，禁止用于施工或下单。');
    if (result && (gate2 || workflow.state==='DELIVERED')) {
      const sheets=Array.isArray(result.sheets)?result.sheets.length:'待核';
      const pages=count(result.pdf?.pages ?? report.pdf?.pages);
      lines.push(joinParts('专业联动校审图',sheets+' 张图纸','已核对 '+count(result.checked)+' 个图元',
        count(result.mismatches)+' 项不符','校审册 PDF '+pages+' 页'));
      lines.push('试排结果仅供校审，不能用于施工。');
    }
  }
  $('verification').textContent=lines.join('\n');
  $('delivery').dataset.atlasVerified=String(atlasVerified);
}

function renderDelivery(delivery) {
  const box=$('delivery');
  box.replaceChildren();
  const downloads=new Map(Object.entries({pdf:'下载联动校审册 PDF',atlas_pdf:'下载工程图册 PDF',
    atlas_dwg:'下载工程图册 DWG',atlas_dxf:'下载图册回读 DXF',atlas_index:'下载图册校核清单 JSON'}));
  for (const [name,url] of Object.entries(delivery||{})) {
    if (name.startsWith('atlas_') && box.dataset.atlasVerified!=='true') continue;
    if (typeof url!=='string' || !url || !URL.canParse(url,location.href) ||
        new URL(url,location.href).origin!==location.origin) continue;
    const link=document.createElement('a');
    link.href=url;
    link.textContent=downloads.get(name)||'下载 '+name.toUpperCase();
    box.append(link);
  }
}

// Read-only views always refer to the server's sketch, never a pending local file.
const syncDesignerPreview=(()=>{
  const open=document.createElement('button'), dialog=document.createElement('dialog');
  open.id='designerPreview';
  open.type='button';
  open.className='secondary';
  open.textContent='查看平面与三维对照';
  open.setAttribute('aria-haspopup','dialog');
  $('designerTools').prepend(open);
  dialog.id='designerComparison';
  dialog.setAttribute('aria-labelledby','comparisonTitle');
  dialog.innerHTML=`
    <div class="comparisonBar">
      <button type="button" id="comparisonBack" hidden>返回对照</button>
      <h2 id="comparisonTitle">平面与三维对照</h2>
      <button type="button" id="comparisonZoom" hidden>原尺寸</button>
      <button type="button" id="comparisonClose" autofocus>关闭</button>
    </div>
    <div class="comparisonBody">
      <p id="comparisonStatus" role="status"></p>
      <button type="button" id="comparisonRetry" hidden>重新加载</button>
      <div id="comparisonResult" hidden>
        <div class="comparisonBar">
          <div><strong id="comparisonMeta"></strong><div id="comparisonSource"></div></div>
          <button type="button" id="comparisonOverlay" aria-pressed="false">原图叠合</button>
        </div>
        <div id="comparisonViews"></div>
        <section id="comparisonWarnings"><h3>需核实</h3><ul></ul></section>
        <section id="comparisonNotes"><h3>图纸说明与复核依据</h3><ul></ul></section>
      </div>
    </div>
    <div id="comparisonSingle" hidden></div>`;
  document.body.append(dialog);
  const result=$('comparisonResult'), views=$('comparisonViews'), single=$('comparisonSingle');
  const overlay=$('comparisonOverlay'), back=$('comparisonBack'), zoom=$('comparisonZoom');
  const status=$('comparisonStatus'), retry=$('comparisonRetry');
  let controller, selected;

  function expand(button) {
    selected=button;
    dialog.classList.toggle('expanded',!!button);
    single.hidden=back.hidden=zoom.hidden=!button;
    single.replaceChildren();
    $('comparisonTitle').textContent=button ? button.querySelector('img').alt : '平面与三维对照';
    if (button) {
      single.classList.remove('actual');
      zoom.textContent='原尺寸';
      single.append(button.querySelector('img').cloneNode());
      back.focus();
    }
  }
  zoom.onclick=()=>{ zoom.textContent=single.classList.toggle('actual') ? '适合窗口' : '原尺寸'; };
  back.onclick=()=>{
    const previous=selected;
    expand(null);
    previous.focus();
  };
  dialog.oncancel=e=>{
    if (selected) { e.preventDefault(); back.click(); }
  };
  function clear() {
    controller?.abort();
    expand(null);
    views.replaceChildren();
    overlay.onclick=null;
    result.hidden=retry.hidden=true;
    status.textContent='';
  }
  dialog.onclose=()=>{ if (!dialog.open) clear(); };
  $('comparisonClose').onclick=()=>dialog.close();

  async function loadViews() {
    if (open.disabled) return;
    clear();
    controller=new AbortController();
    const {signal}=controller, {version,candidate}=workflow.designer;
    if (!dialog.open) dialog.showModal();
    status.textContent='正在生成本版平面和三维视图，首次加载可能需要一些时间…';
    try {
      const data=await request('/api/projects/'+project.id+'/designer-preview?version='+encodeURIComponent(version),{signal});
      if (signal.aborted || !dialog.open) return;
      if (data?.version!==version || (candidate && data.candidate!==candidate)) {
        throw Error('对照图与当前草图不符，请刷新工作台后重试。');
      }
      const pictures={};
      await Promise.all(['plan2d','overlay','view3d'].map(async key=>{
        const src=data.images?.[key];
        if (typeof src!=='string' || !src.startsWith('data:image/png;base64,')) return;
        const image=new Image();
        image.src=src;
        try { await image.decode(); pictures[key]=image; } catch { /* Show any remaining views. */ }
      }));
      if (signal.aborted || !dialog.open) return;
      if (!pictures.plan2d) throw Error('本版平面图无法显示，请重新加载。');
      const valid=n=>Number.isSafeInteger(n) && n>=0;
      const counts=data.counts||{};
      $('comparisonMeta').textContent=joinParts('第 '+workflow.revision+' 版',joineryText(data.candidate),
        valid(data.count) && data.count+' 件家具及设备',
        data.height>0 && Number.isFinite(data.height) && (data.estimated?'估读层高 ':'层高 ')+data.height+' mm');
      $('comparisonSource').textContent=joinParts('本版只读快照，不含未回传的调整',
        valid(counts.source_walls) && '底图墙段 '+counts.source_walls,
        valid(counts.source_openings) && '开口 '+counts.source_openings,
        valid(counts.unlinked) && '未匹配开口 '+counts.unlinked);

      function addView(image,title) {
        const button=document.createElement('button'), caption=document.createElement('span');
        button.type='button';
        button.onclick=()=>expand(button);
        views.append(button);
        function show(img,label) {
          img.alt=label;
          caption.textContent=label+'　↗ 全屏';
          button.replaceChildren(caption,img);
        }
        show(image,title);
        return show;
      }
      const showPlan=addView(pictures.plan2d,'家具平面');
      if (pictures.view3d) addView(pictures.view3d,'三维视图');
      overlay.hidden=!pictures.overlay;
      overlay.setAttribute('aria-pressed','false');
      overlay.onclick=()=>{
        const active=overlay.getAttribute('aria-pressed')==='false';
        overlay.setAttribute('aria-pressed',String(active));
        if (active) showPlan(pictures.overlay,'原图叠合');
        else showPlan(pictures.plan2d,'家具平面');
      };
      const lines=values=>Array.isArray(values) ? values.map(joineryText).filter(Boolean) : [];
      const warnings=lines(data.warnings);
      if (data.estimated) warnings.unshift('层高采用估算值，三维比例待现场复尺。');
      if (!pictures.view3d) warnings.push('三维视图暂不可用，可下载设计器查看。');
      if (!pictures.overlay && data.images.overlay) warnings.push('原图叠合加载失败。');
      for (const [section,items] of [[$('comparisonWarnings'),warnings],[$('comparisonNotes'),lines(data.notes)]]) {
        rows(section.querySelector('ul'),items);
        section.hidden=!items.length;
      }
      status.textContent='';
      result.hidden=false;
    } catch (e) {
      if (signal.aborted || !dialog.open) return;
      status.textContent=e.message||'对照图加载失败。';
      retry.hidden=false;
    }
  }
  open.onclick=retry.onclick=loadViews;
  return (key,busy)=>{
    open.disabled=busy || !key;
    if (dialog.open && (open.disabled || key!==$('designer').dataset.key)) {
      dialog.close();
      clear();
    }
  };
})();

// Check the current sketch in place. The proposal and its token are disposable:
// applying one always delegates the actual changes to the server for review.
const syncDesignerCheck=(()=>{
  const tools=document.createElement('div');
  tools.innerHTML=`
    <div class="designer-actions">
      <button type="button" id="designerCheck" class="secondary" aria-controls="designerAdvice">自动检查与避让</button>
    </div>
    <p id="designerCheckStatus" role="status"></p>
    <section id="designerAdvice" aria-labelledby="designerRoute" hidden>
      <div class="designer-heading">
        <strong id="designerRoute"></strong>
        <button type="button" class="quiet" id="designerDismiss">关闭检查</button>
      </div>
      <p id="designerWidth"></p>
      <ul id="designerMoves"></ul>
      <ul id="designerNotes"></ul>
      <p id="designerMep"></p>
      <ul id="designerMepNotes"></ul>
      <div id="designerProposal" hidden>
        <p>建议尚未应用。应用后，当前设计模型会复审家具布局并重绘草图，仍由你审核。</p>
        <button type="button" class="secondary" id="designerApply">应用避让并复核</button>
      </div>
    </section>`;
  const preview=$('designerPreview');
  preview.before(tools);
  tools.firstElementChild.prepend(preview);
  const check=$('designerCheck'), status=$('designerCheckStatus'), advice=$('designerAdvice');
  const apply=$('designerApply'), proposal=$('designerProposal');
  let key='', controller, token;

  function clear(){
    controller?.abort();
    controller=null;
    token=null;
    advice.hidden=proposal.hidden=true;
    status.textContent='';
    for(const el of advice.querySelectorAll('strong,ul,#designerWidth,#designerMep')) el.replaceChildren();
  }
  function describe(data){
    const mm=n=>Math.round(n*100)/100+' mm';
    const width=n=>Number.isFinite(n) && n>=0;
    const {before_mm:before,after_mm:after,target_mm:target}=data;
    const gain=width(before) && width(after) && after>before;
    const windowMove=data.route==='' && before===null && after===null && target===null;
    const moves=Array.isArray(data.moves)?data.moves:[];
    const usable=moves.length && moves.every(m=>joineryText(m?.id) &&
      Number.isFinite(m.dx_mm) && Number.isFinite(m.dy_mm) && (m.dx_mm || m.dy_mm));
    token=data.available===true && (gain || windowMove) && usable && joineryText(data.token);
    const windowOnly=token && windowMove;
    $('designerRoute').textContent=joinParts(windowOnly?'窗前遮挡':joineryText(data.route) || '通道检查',
      token?'建议避让':'保留原位');
    $('designerWidth').textContent=windowOnly?'':joinParts(
      width(before)?'当前净宽 '+mm(before):'当前净宽待核',
      token && '调整后 '+mm(after)+'（增加 '+mm(after-before)+'）',
      width(target) && '目标 '+mm(target));
    rows($('designerMoves'),token ? moves.map(m=>joinParts(
      joineryText(m.label),m.id,
      m.dx_mm && (m.dx_mm>0?'向右 ':'向左 ')+mm(Math.abs(m.dx_mm)),
      m.dy_mm && (m.dy_mm>0?'向上 ':'向下 ')+mm(Math.abs(m.dy_mm)))) : []);
    rows($('designerNotes'),reportText(data.notes));
    const count=n=>Number.isSafeInteger(n) && n>=0?n+' 个':'待核';
    const title=document.createElement('span');
    title.textContent='第 '+workflow.revision+' 版机电点位';
    $('designerMep').replaceChildren(title,joinParts('卡片已定位 '+count(data.mep?.confirmed),
      '试排建议 '+count(data.mep?.suggestions)));
    rows($('designerMepNotes'),[token?'机电摘要对应避让后的试排方案。':'机电摘要对应当前方案。',
      ...reportText(data.mep?.notes)]);
    proposal.hidden=!token;
    advice.hidden=false;
  }
  check.onclick=async()=>{
    if(check.disabled) return;
    clear();
    controller=new AbortController();
    const {signal}=controller, {version}=workflow.designer;
    check.disabled=true;
    $('designerError').textContent='';
    status.textContent='正在检查通道和机电点位…';
    try {
      const url='/api/projects/'+project.id+'/designer-check?version='+encodeURIComponent(version);
      const data=await request(url,{signal});
      if(signal.aborted) return;
      if(data?.version!==version || typeof data.available!=='boolean') {
        throw Error('检查结果与本版草图不符，请刷新后重试。');
      }
      describe(data);
      status.textContent='';
    } catch(e) {
      if(!signal.aborted) status.textContent=e.message || '检查失败，请重试。';
    } finally {
      if(!signal.aborted) {
        controller=null;
        check.disabled=Boolean(submitting || workflow.busy);
      }
    }
  };
  $('designerDismiss').onclick=()=>{clear();check.focus();};
  apply.onclick=()=>designerAction(async(version,current)=>{
    if(!token || current!==key || $('designerFile').files.length) return;
    const payload={version,token};
    clear();
    await send('gate1/optimize',payload);
  });
  return (current,busy,hasFile)=>{
    if(key!==current || hasFile || workflow?.busy) clear();
    key=current;
    check.disabled=busy || !key || hasFile || !!controller;
    apply.disabled=busy || !key || hasFile;
  };
})();

// The designer runs in a separate, downloaded file. Only a plan explicitly
// selected for this project and sketch revision can be sent to the reviewer.
function renderDesigner(data,busy) {
  const panel=$('designer'), input=$('designerFile');
  const visible=typeof data?.available==='boolean';
  const version=visible && data.available && joineryText(data.version);
  const key=version ? JSON.stringify([project.id,workflow.project_revision,workflow.revision,version]) : '';
  syncDesignerPreview(key,busy);
  if (key!==panel.dataset.key) {
    panel.dataset.key=key;
    input.value='';
    $('designerError').textContent='';
  }
  panel.hidden=!visible;
  $('designerSummary').textContent=visible ? joinParts(joineryText(data.candidate),
    Number.isSafeInteger(data.count) && data.count>=0 && data.count+' 件家具及设备') : '';
  $('designerFeedback').textContent=visible ? joineryText(data.feedback) : '';
  $('designerReason').textContent=visible && !version ? joineryText(data.reason) || '本版暂时无法试摆。' : '';
  $('designerTools').hidden=!version;
  const file=input.files[0];
  syncDesignerCheck(key,busy,!!file);
  $('designerSelection').hidden=!file;
  $('designerFilename').textContent=file ? '待回传 · '+file.name : '';
  for (const id of ['designerFile','designerDownload','designerChoose','designerImport','designerClear']) {
    $(id).disabled=busy || !version;
  }
  if (file) {
    $('approve').disabled=true;
    $('reject').disabled=true;
  }
  $('designerPending').hidden=!file;
}

const designerPending=document.createElement('p');
designerPending.id='designerPending';
designerPending.className='soft';
designerPending.hidden=true;
designerPending.textContent='家具试摆文件尚未提交，请先回传复核或移除文件。';
$('approve').parentElement.before(designerPending);
$('designerChoose').onclick=()=>$('designerFile').click();
$('designerFile').onchange=()=>{
  $('designerError').textContent='';
  render();
};
$('designerClear').onclick=()=>{
  $('designerFile').value='';
  $('designerFile').onchange();
  $('designerChoose').focus();
};

function designerAction(run) {
  return act(async()=>{
    const key=$('designer').dataset.key;
    if (!key) return;
    $('designerError').textContent='';
    try {
      await run(workflow.designer.version,key);
    } catch(e) {
      if ($('designer').dataset.key===key) $('designerError').textContent=e.message;
      else throw e;
    }
  });
}
$('designerDownload').onclick=()=>designerAction(async(version,key)=>{
  const url='/api/projects/'+project.id+'/designer?version='+encodeURIComponent(version);
  const response=await fetch(url,{cache:'no-store'});
  if (!response.ok) {
    const problem=await response.json().catch(()=>null);
    throw Error(problem?.error || '设计器下载失败，请刷新项目后重试。');
  }
  const file=await response.blob();
  if (!file.size || !/^(application\/octet-stream|text\/html)\b/i.test(file.type)) {
    throw Error('未收到设计器文件，请刷新项目后重试。');
  }
  if ($('designer').dataset.key!==key) return;
  const link=document.createElement('a');
  link.href=URL.createObjectURL(file);
  link.download=project.name+'-第'+workflow.revision+'版-交互设计器.html';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
});
$('designerImport').onclick=()=>designerAction(async(version,key)=>{
  const file=$('designerFile').files[0];
  if (!file || !/\.json$/i.test(file.name)) throw Error('请选取设计器导出的 .json 方案文件。');
  if (file.size>4*1024*1024) throw Error('方案文件超过 4 MB，请检查是否选错了文件。');
  const text=await file.text();
  let plan;
  try {plan=JSON.parse(text);} catch {throw Error('无法读取 JSON，请重新导出方案文件。');}
  if (!plan || typeof plan!=='object' || Array.isArray(plan)) throw Error('请选择完整的设计器方案文件。');
  if ($('designer').dataset.key!==key) throw Error('当前草图已更新，请下载新版本后调整。');
  await send('gate1/designer',{version,plan});
});

function render(){const s=workflow?.state||'NOT_STARTED',busy=Boolean(workflow?.busy||submitting),gate1=s==='HUMAN_GATE_1',gate2=s==='HUMAN_GATE_2',intake=s==='NOT_STARTED';$('intake').hidden=!intake;$('review').hidden=intake;$('details').hidden=intake;$('progress').hidden=!busy;$('progress').textContent=labels[s]||'正在提交项目…';$('reviewTitle').textContent=gate2||s==='DELIVERED'?'施工图终审':'草图审核';$('decisionTitle').textContent=labels[s]||'设计进度';$('revision').textContent=workflow?'第 '+workflow.revision+' 版':'';document.querySelectorAll('#steps .step').forEach((n,i)=>{n.removeAttribute('aria-current');if(i===(intake?0:(gate2||s==='DELIVERED'?2:1)))n.setAttribute('aria-current','step');});
 const pack=workflow?.sketch_package;for(const name of ['sketch','plan']){const url=pack?.[name+'_url'];$(name).hidden=!url;if(url)$(name).src=url;}$('emptyPreview').hidden=Boolean(pack);rows($('tradeoffs'),pack?.human_review_brief||[]);$('conflicts').textContent=(workflow?.conflicts||[]).map(c=>joinParts(c.owner||'',c.hint||c.code)).join('\n');const report=workflow?.last_dwg_report;
 tasteField.hidden=!gate1||Boolean(pack?.diagnostic);
 showVisual(pack);
 renderSpatial(workflow?.spatial,pack);
 renderDwelling(workflow?.dwelling);
 renderPlanComparison(gate1 ? workflow.director?.plan_comparison : null,gate1 ? workflow.director?.home_review : null,
                      gate1 ? workflow.director?.layout_search : null,gate1 ? workflow.director?.flex_review : null,
                      gate1 ? workflow.director?.route_study : null,gate1 ? workflow.director?.motion_review : null);
 const blocked=renderDirector(workflow?.director,gate1||gate2)||workflow?.spatial?.ready===false;
 renderDispatch(workflow?.dispatch,workflow?.director);
 renderDrawingReport(report,gate2);
 rows($('pending'),(report?.pending_verify||workflow?.pending_verify||[]).map(p=>[p.parameter,p.message||p.reason,p.confirm_owner,({HUMAN_GATE_1:'草图审核前',HUMAN_GATE_2:'出图终审前'})[p.confirm_before_gate]||p.confirm_before_gate].filter(Boolean).join(' · ')));rows($('logs'),(workflow?.execution_log||[]).map(l=>l.detail));$('feedbackField').hidden=!(gate1||gate2);$('sheetField').hidden=!gate2;$('approve').hidden=$('reject').hidden=!(gate1||gate2);$('approve').textContent=gate1?'通过草图，开始深化':'通过终审，归档交付';$('resume').hidden=s!=='FAILED';$('approve').disabled=busy||blocked||(gate1&&(workflow?.conflicts?.length>0));for(const id of ['start','reject','resume','newProject','projects'])$(id).disabled=busy;
 renderDesigner(gate1 ? workflow.designer : null,busy);
 renderDelivery(gate2||s==='DELIVERED'?workflow?.delivery:null);
 if(workflow?.error)error(workflow.error);
}
// Optional material for the visual pass. It is never read as a base plan.
const renderField=document.createElement('label');
renderField.className='field';
renderField.innerHTML='本案效果图（可选）<input id="roomRender" type="file" accept=".png,.jpg,.jpeg,.webp"><small id="renderInfo">随平面和草图提交给当前设计模型复核，仅对照可见部分。</small><small>草图发现可修正的偏差时，默认最多重绘一次。可在需求中写“仅审图”关闭重绘。</small>';
$('start').before(renderField);
const tasteField=document.createElement('label');
tasteField.className='field';
tasteField.innerHTML='通过时想保留的个人偏好（可选）<input id="tasteNote" maxlength="200" placeholder="例如 喜欢暖原木，避免亮面"><small>通过和退回时明确表达的用材、配色倾向会在终审后按账号归纳。填“仅限本案”可关闭本案记录。</small>';
$('feedbackField').after(tasteField);
const visual=document.createElement('details');
visual.id='visualReview';
visual.hidden=true;
$('sketch').parentElement.before(visual);
let lastVisual;
function showRevisions(audit,append){
  const name=i=>i===0?'初稿':'返修稿 '+i;
  const panel=append(visual,'div','','visionRevision');
  append(panel,'strong','草图返修　·　提交审核的是'+name(audit.selected));
  for(const step of audit.rounds){
    const row=append(panel,'div','','visionRound');
    append(row,'b','第 '+step.number+' 轮　'+(step.accepted?'采用返修稿':'保留'+name(step.source)));
    append(row,'p',step.reason);
    const ids=[step.source,step.draft];
    const hasPair=ids.every(i=>audit.versions?.[i]);
    const controls=append(row,'div','','visionControls');
    const proof=append(row,'p');
    const panes=[];
    if(hasPair){
      const grid=append(row,'div','','visionPair');
      for(const i of ids){
        const column=append(grid,'div');
        append(column,'span',name(i)+(i===audit.selected?' · 选中':''));
        const viewport=append(column,'div','','visionCrop');
        const img=append(viewport,'img');
        img.src=audit.versions[i];img.alt=name(i);
        panes.push(img);
      }
    }
    function focus(edit,index){
      const [l,t,r,b]=edit?.box||[0,0,1000,1000];
      const scale=Math.min(5,580/Math.max(r-l,b-t));
      const z=Math.max(1,scale);
      const offset=center=>Math.min(0,Math.max(100*(1-z),50-z*center/10));
      for(const img of panes){
        img.style.transform='translate('+offset((l+r)/2)+'%,'+offset((t+b)/2)+'%) scale('+z+')';
      }
      [...controls.children].forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
      proof.textContent=edit?(step.evidence?.[index]||edit.directive):'对照两版全图。切换视图不影响提交审核的版本。';
    }
    const options=hasPair?[...step.edits,null]:step.edits;
    options.forEach((edit,i)=>{
      const button=append(controls,'button',edit?joinParts(edit.target==='whole'?'全图':edit.target,edit.title):'查看整图');
      button.type='button';button.onclick=()=>focus(edit,i);
    });
    focus(options[0],0);
    if(step.comparison.length){
      const details=append(row,'details');
      append(details,'summary','逐项比较　·　新稿布局'+step.layout);
      if(step.new_label)append(details,'p','本轮对照中，'+(step.new_label==='A'?'B':'A')+' 为'+name(step.source)+'，'+step.new_label+' 为'+name(step.draft)+'。');
      for(const item of step.comparison){
        const line=append(details,'div','','visionVerdict');
        const task=step.edits.find(t=>t.id===item.id);
        const label=task?joinParts(task.target,task.title):item.id;
        const better=['新稿','原稿'].includes(item.better)?item.better+'较好':item.better;
        append(line,'b',label+'　'+better);
        append(line,'span',item.evidence);
      }
    }
  }
  if(audit.stop&&audit.stop!==audit.rounds.at(-1)?.reason)append(panel,'p',audit.stop,'visionStats');
}
function showVisual(pack){
  const report=pack?.visual_review;
  visual.hidden=!report;
  if(!report){lastVisual=null;visual.replaceChildren();return;}
  const key=JSON.stringify([project.id,pack.sketch_url,pack.plan_url,report,pack.revision_review]);
  if(key===lastVisual)return;
  lastVisual=key;
  const lines=report.findings||[];
  const tagged=lines.filter(q=>q.level!=='观察').length;
  const append=(parent,el,txt,cls='')=>{
    const node=document.createElement(el);
    if(txt) node.textContent=txt;
    if(cls)node.className=cls;
    parent.append(node);
    return node;
  };
  visual.replaceChildren();
  visual.open=true;
  append(visual,'summary',report.status==='reviewed'?
    '视觉审图 · '+report.frames.length+' 张图 · '+tagged+' 项需复核':'视觉审图 · 仅完成本地检查');
  if(pack.revision_review)showRevisions(pack.revision_review,append);
  for(const text of report.notes)append(visual,'p',text,'visionWarn');
  if(report.hints?.length)append(visual,'p','本次参考的历史偏好　'+report.hints.map(h=>h.preference+'（'+h.projects+' 个已交付项目）').join('、'));
  const uploaded=project.files.filter(x=>x.role==='render').at(-1);
  const urls={plan:pack.plan_url,sketch:pack.sketch_url,render:uploaded?.preview_url};
  const labels=Object.fromEntries(report.frames.map(x=>[x.frame,x.name]));
  const menu=append(visual,'div','','visionTab');
  const figure=append(visual,'div','','visionImage'),picture=append(figure,'img');
  const mark=append(figure,'span','','visionBox');
  const info=append(visual,'p','','visionStats');
  const list=append(visual,'div','','visionFindings');
  function pick(frame,index){
    const data=report.frames.find(r=>r.frame===frame);
    const src=urls[frame];
    figure.hidden=!src;
    if(src){picture.src=src;picture.alt=labels[frame];}
    for(const tab of menu.children)tab.setAttribute('aria-pressed',String(tab.dataset.frame===frame));
    for(const [i,btn] of [...list.children].entries())btn.setAttribute('aria-pressed',String(i===index));
    info.textContent=data.name+'　'+data.width+' × '+data.height+' px　暗部 '+data.dark_pct+'%　亮部 '+data.bright_pct+'%';
    mark.hidden=index===undefined;
    if(index!==undefined){
      const [x,y,r,b]=lines[index].box;
      Object.assign(mark.style,{left:x/10+'%',top:y/10+'%',width:(r-x)/10+'%',height:(b-y)/10+'%'});
    }
  }
  for(const f of report.frames){
    const tab=append(menu,'button',f.name);
    tab.type='button';tab.dataset.frame=f.frame;
    tab.onclick=()=>pick(f.frame);
  }
  lines.forEach((q,i)=>{
    const btn=append(list,'button');
    btn.type='button';
    append(btn,'strong',joinParts(labels[q.frame],q.level,q.aspect,q.target!=='whole'&&q.target));
    append(btn,'span',q.evidence);
    append(btn,'span',q.advice,'visionAdvice');
    if(q.reference)append(btn,'span',joinParts('案例手法',q.reference.title,q.reference.comparison),'visionCase');
    btn.onclick=()=>{pick(q.frame,i);if(figure.getBoundingClientRect().top<0)menu.scrollIntoView({block:'start'});};
  });
  const i=lines.findIndex(q=>q.level!=='观察');
  if(i>=0)pick(lines[i].frame,i);
  else if(report.frames.length)pick(report.frames.some(q=>q.frame==='sketch')?'sketch':report.frames[0].frame);
  append(visual,'p','点击意见查看图上位置。明暗比例描述图像像素，现场照度与尺寸仍需核实。','visionStats');
}
$('start').onclick=()=>act(async()=>{if(!project){project=await post('/api/studio',{name:$('name').value||'新设计项目',brief:$('brief').value});}else if(project.brief!==$('brief').value){project=await post('/api/studio/'+project.id+'/action',{action:'save_brief',rev:workflow.project_revision,brief:$('brief').value});}
  for(const [field,role] of [['base','base'],['roomRender','render']]){
    const f=$(field).files[0];
    if(!f)continue;
    project=await request('/api/studio/'+project.id+'/upload',{method:'POST',headers:{
      'Content-Type':'application/octet-stream','X-Revision':String(project.rev),'X-File-Role':role,
      'X-File-Name':encodeURIComponent(f.name)},body:f});
    $(field).value='';
  }
  await load(project.id);await send('run');await list();
});
async function send(op,extra={}){
  const base=['gate1/designer','gate1/optimize'].includes(op)?'/api/projects/':'/projects/';
  await post(base+project.id+'/'+op,{rev:workflow.project_revision,revision:workflow.revision,...extra});
  await refresh();
  watch();
}
$('approve').onclick=()=>act(async()=>{
  const first=workflow.state==='HUMAN_GATE_1';
  const data={approved:true};
  if(first&&$('tasteNote').value.trim())data.feedback=$('tasteNote').value.trim();
  await send(first?'gate1/review':'gate2/review',data);
  $('tasteNote').value='';
});
$('reject').onclick=()=>act(async()=>{await send(workflow.state==='HUMAN_GATE_1'?'gate1/review':'gate2/review',{approved:false,feedback:$('feedback').value,retry_tools:[$('retryTool').value]});$('feedback').value='';$('tasteNote').value='';});
$('resume').onclick=()=>act(()=>send('run'));
$('projects').onchange=()=>{if($('projects').value)act(()=>load($('projects').value));else location.href='/autonomous.html';};$('newProject').onclick=()=>location.href='/autonomous.html';
act(async()=>{await list();const id=new URLSearchParams(location.hash.slice(1)).get('project');if(id){await load(id);$('projects').value=id;}else render();});
