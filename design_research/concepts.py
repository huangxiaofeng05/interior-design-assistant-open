"""Design directions derived from actual room relationships, with evidence for review only."""
from collections import defaultdict
import re

import layout_validator as lv
import space_assignment as sa
import space_planner as sp
from . import zoning as z
from .case_studies import DESK, ERRORS, catalog, windows
from .space_options import BED, SOFA

# The proportions describe visual emphasis. They are never purchase quantities.
FINISH={
    'M01':('暖白哑光墙面','#EEE8DB','先试擦洗和补漆效果'),
    'M02':('浅橡木纹饰面','#C8A678','核对封边、耐污与样板色差'),
    'M03':('苔绿色织物','#567463','优先可拆洗，先试褪色'),
    'M04':('灰米色低光墙面','#E3DFD5','复核屏幕反光与日照下的色差'),
    'M05':('烟熏木色桌面','#89694E','试写字触感并检查表面反光'),
    'M06':('深蓝灰织物','#425368','按清洁方式选择可替换面料'),
    'M07':('浅砂色墙面','#E8DDC7','用实际灯光复核颜色'),
    'M08':('赤陶色软装','#B65F42','小面积使用，优先可换洗面料')}
STYLES={
    'shared':('同室分时','让桌面和坐席沿用同一组底色，用可替换织物区分活动区。','M01 M02 M03'),
    'focus':('工作与会客分区','工作区以低光泽表面减少视觉干扰，客餐区保留连续背景。','M04 M05 M06'),
    'dining':('餐区自成一角','从客厅延续浅色背景，餐桌以小面积暖色强调聚餐位置。','M07 M02 M08'),
    'family':('学习回到房间','床和书桌用同一组浅色背景，区分阅读和休息时段的照明。','M01 M02 M06'),
    'social':('客餐共享','用连续的浅色背景连接餐桌与沙发，坐席以低饱和织物收边。','M01 M02 M03'),
    'plain':('保留原分区','先保留现有家具位置，用低光泽背景统一主要活动区。','M04 M02 M03')}
TOPICS={'kitchen':'开放(?:式)?厨房|开放餐厨|厨餐一体|开放厨',
        'loop':'洄游|回游|环形动线|环绕动线|绕行',
        'flex':'多功能房|一房多用|分时共享|多功能空间|兼书房',
        'partition':'隔墙|隔断|拆改|移墙|开墙'}
TRIGGER='设计概念|空间概念|创意方案|概念方案|概念设计|方案推演|创意推演|概念推演'


def request(brief, *, automatic=False):
    if not (brief.get('base_audit') or {}).get('ready'):
        return
    text='。'.join([*reversed(brief.get('feedback_constraints',[])),brief.get('text','')])
    clauses=re.split('[，。；,;！\n]',text)
    def enabled(pat):
        for line in clauses:
            match=re.search(pat,line)
            if match:
                return not re.search(r'(?:不做|不要|不用|无需|取消|禁止|不考虑|不想|不改|不拆|别).{0,6}$',line[:match.start()])
        return False
    topics=[k for k,pat in TOPICS.items() if enabled(pat)]
    from design_director.aesthetics import preferences, TRIGGER as visual_trigger
    visual=enabled(visual_trigger)
    if not automatic and not topics and not enabled(TRIGGER) and not visual:
        return
    # Only reference reviewed local cards selected by this project's retrieval.
    methods=((brief.get('research') or {}).get('references') or {}).get('methods',[])
    known={m['id'] for m in catalog()}
    sources={m['id']:m['status'] for m in methods if m.get('id') in known and
             m.get('status') in ('可比较','缺依据','禁止照搬')}
    single=bool(re.search('只(?:做|要|出|给|保留)(?:一|1)套',text))
    fixed=bool(re.search(r'(?:布局|家具|摆位)(?:位置)?(?:保持)?(?:原样|固定|不变|不动)|保留(?:现有|原有|原)布局|'
                         r'(?:禁止|不要|不能|不|别|勿)(?:移动|调整|改动|改变|挪动)(?:现有|原有)?(?:布局|家具)',text))
    return dict(topics=topics,sources=sources,single=single,fixed=fixed,visual=preferences(clauses,visual),
                compare=(automatic or enabled(TRIGGER)) and not (fixed or single or re.search('保留原分区|不调整分区|房间分配不变',text)),
                economical=bool(re.search('控制预算|低预算|省钱|节省成本|少改动|预算有限',text)))


def prepare(task,payload,info):
    if not info:
        return task,payload
    goals=['在既有门窗和墙体范围内比较共同活动、独立工作和分时使用，缺少相应家具时不要强加功能。']
    if info.get('single'):
        task='依据任务书与调研资料，只提交一套布局。\n'+task.partition('\n')[2]
    if info.get('fixed'):
        goals.append('保留已指定的布局和家具位置，仅分析现状，不移动已有家具。')
    if info.get('visual',{}).get('explicit'):
        goals.append('说明主要视觉焦点与客餐家具关系。偏好和禁用材料以用户原话为准，不补写照度、窗外景观或实际材质效果。')
    if info['compare']:
        goals.append('有条件时给出空间关系不同的备选。同一套平面换名称或配色不增加方案数量。')
    if 'loop' in info['topics']:
        goals.append('用已有房间连接核对回路，餐椅全部后拉后另核绕行。')
    if 'kitchen' in info['topics'] or 'partition' in info['topics']:
        goals.append('开放餐厨及隔墙调整仅作条件分析，原图缺资料时不得推断厨房位置或增设开口。')
    if info['economical']:
        goals.append('优先复用现有成品，区分可替换软装与需要定制的项目。')
    return task+'\n结合 concept_study 形成有明确落点的空间概念，保留原任务的风格、预算及限制。',dict(
        payload,concept_study=dict(directions=goals,case_status=info['sources']))


def _cycle(layout):
    """Return one simple cycle in the indoor graph, never a trip via outdoors."""
    env=layout['envelope']
    retained=[op for op in env['openings'] if op.get('action','retain')=='retain']
    _,graph=sa._network(dict(layout,envelope=dict(env,openings=retained)))
    valid={r['id'] for r in layout['rooms']}
    edges={rid:{n for n,_ in graph[rid] if n!=rid and n in valid} for rid in valid}
    parent={}
    for root in sorted(valid):
        if root in parent:
            continue
        parent[root]=None
        stack=[(root,iter(sorted(edges[root])))]
        active=[root]
        while stack:
            here,neighbors=stack[-1]
            nxt=next(neighbors,None)
            if nxt is None:
                stack.pop()
                active.pop()
            elif nxt not in parent:
                parent[nxt]=here
                active.append(nxt)
                stack.append((nxt,iter(sorted(edges[nxt]))))
            elif parent[here]!=nxt and nxt in active:
                return active[active.index(nxt):]+[nxt]
    return []


def _kitchen(layout):
    rooms={r['id'] for r in layout['rooms'] if r.get('kind') in ('kitchen','厨房') and
           r.get('status') in ('verified','measured','confirmed','user_provided')}
    if not rooms:
        return '缺少已核实的厨房位置。保留现状，待核烟道、设备、管线和项目限制。'
    dining={p.get('room_id') for p in layout['placements'] if p['category'] in sp._TABLE|SOFA}
    openings={op['id'] for op in layout['envelope']['openings'] if op.get('type')=='opening' and
              op.get('action','retain')=='retain' and sp.geometry.walkable(op)}
    shared=sorted(rooms & dining)
    links=sorted({c['opening_id'] for c in layout['connections'] if c['opening_id'] in openings and
                  any(a in rooms and b in dining for a,b in ((c['from_room'],c['to_room']),(c['to_room'],c['from_room'])))})
    if shared or links:
        return '可比较现有厨餐联系 '+'、'.join(shared+links)+'。只按现有开口试排，通风、设备与项目限制待核。'
    return '未找到已核实厨房与客餐区共享的分区或直接开口，保留原边界。'


def _partitions(layout):
    """Find two existing zones flanking an evidenced partition; never edit the envelope."""
    status=z.structure(layout)
    proposals=[]
    for w in layout['envelope']['walls']:
        if w['id'] not in status['partition'] or w.get('action','retain')!='retain':
            continue
        a,b=w['start'],w['end']
        ux,uy=lv._normalize(lv._sub(b,a))
        offset=(w.get('thickness_mm') or 0)/2+100
        sides=[]
        for sign in (1,-1):
            probes=[(a[0]+(b[0]-a[0])*f-sign*uy*offset,a[1]+(b[1]-a[1])*f+sign*ux*offset) for f in (.3,.5,.7)]
            ids=[r['id'] for r in layout['rooms'] if all(lv.point_in_polygon(p,r['polygon']) for p in probes)]
            if len(ids)==1:
                sides.append(ids[0])
        if len(set(sides))==2:
            proposals.append(w['id']+' 两侧 '+ ' 与 '.join(sides)+' 可比较原墙分隔和局部连通。先核现场与专业资料。')
    return proposals or [f"结构待核 {len(status['unknown'])} 段，未找到有来源且能对应两侧分区的隔墙，维持现状。"]


def _ring(layout):
    targets={p['target_clear_width_mm'] for p in layout.get('circulation',[])
             if sp._number(p.get('target_clear_width_mm')) and p['target_clear_width_mm']>0}
    width=(layout.get('constraints') or {}).get('min_passage_width_mm')
    basis='项目通行目标'
    if not (sp._number(width) and width>0):
        if len(targets)!=1:
            return ['缺少可复用的单一通行目标，未试算环桌路径。']
        width=next(iter(targets))
        basis='借用现有路径目标试算'
    rows=[]
    items=layout['placements']
    for p in items:
        if p['category'] not in sp._TABLE or not p.get('group_id'):
            continue
        group=[q for q in items if q.get('group_id')==p['group_id']]
        _,chairs=sp._dining(group)
        room=sp._room(layout,p)
        if not room or not chairs or not all(sp._number(q.get('pullback_mm')) and q['pullback_mm']>0
                                             and q.get('room_id')==p.get('room_id') for q in chairs):
            rows.append(p['id']+' 餐组缺少分区或完整退椅范围，无法核对绕行。')
            continue
        x,y,r,t=sp._bbox([v for q in group for v in sp._footprint(q)])
        def box(a,b,c,d):
            return [(a,b),(c,b),(c,d),(a,d)]
        strips=[box(x-width,y-width,r+width,y),box(x-width,t,r+width,t+width),
                box(x-width,y,x,t),box(r,y,r+width,t)]
        blocks=list(sp._obstacles(layout,[q for q in items if q not in group]))
        clear=all(sp._inside(s,room) and not any(sp._near(sp._bbox(s),bounds) and sp._collides(s,ob)
                                                for _,ob,bounds in blocks) for s in strips)
        result='四侧连续空带成立，另核转角与到达。' if clear else '未找到连续四侧空带。'
        rows.append(f"{p['id']} 退椅后按 {width:g} mm（{basis}）检查，"+result)
    return rows or ['缺少完整的同组餐桌椅，未试算环桌路径。']


def _relations(layout):
    rooms=defaultdict(set)
    for p in layout.get('placements',[]):
        role=z._role(p,['study','elder'])
        if role and p.get('room_id'):
            rooms[p['room_id']].add(role)
    def ids(*labels):
        return sorted(k for k,v in rooms.items() if v.intersection(labels))
    living,meal,desk,beds=ids('living'),ids('meal'),ids('desk','study'),ids('sleep','elder','child')
    shared=set(desk).intersection(living+meal)
    if shared:
        kind='shared'
    elif meal and living and not set(meal).intersection(living):
        kind='dining'
    elif set(desk).intersection(beds):
        kind='family'
    elif desk and (living or meal):
        kind='focus'
    elif meal and living:
        kind='social'
    else:
        kind='plain'
    return kind,dict(起居=living,用餐=meal,桌位=desk,睡眠=beds)


def _flex(layout):
    checks=defaultdict(list)
    for c in (layout.get('use_review') or {}).get('checks',[]):
        checks[c['id']].append(c['status'])
    def state(obj):
        statuses=checks[obj['id']]
        return '已核通行' if statuses and all(k=='pass' for k in statuses) else '使用受限' if 'blocked' in statuses else '待核'
    items=layout['placements']
    results=[]
    for d in items:
        if d['category'] not in DESK or not d.get('room_id'):
            continue
        for p in items:
            if p.get('room_id')!=d['room_id'] or p['category'] not in SOFA|BED:
                continue
            evening='休息' if p['category'] in BED else '会客'
            results.append(f"{d['room_id']} 日间办公或学习 {d['id']} {state(d)}，晚间{evening} {p['id']} {state(p)}。按原家具分时使用。")
    return results or ['未找到书桌与床或沙发同区的组合，暂不认定为多功能房。']


def _cost(layout,baseline,economical):
    items=layout['placements']
    cabinets=sum(bool(p.get('joinery')) for p in items)
    prefix='优先复用成品，软装可分批。' if economical else ''
    if not baseline:
        return prefix+'缺少同版首案，暂不比较搬移量。'
    before={p['id']:p for p in baseline.get('placements',[])}
    if set(before)!={p['id'] for p in items} or any(any(p.get(k)!=before[p['id']].get(k)
            for k in ('category','size_mm')) for p in items):
        return prefix+'各案家具清单或尺寸不同，需分别核价。'
    count=sum(p.get('room_id')!=before[p['id']].get('room_id') for p in items)
    return prefix+f"与首案相比 {count} 件家具换区，标有定制信息的家具 {cabinets} 件。缺少报价，未估总价。"


def _board(layout,info,baseline):
    kind,uses=_relations(layout)
    title,look,codes=STYLES[kind]
    located='，'.join(k+' '+'、'.join(v) for k,v in uses.items() if v)
    colors=[]
    from design_director.aesthetics import finishes
    codes,reason=finishes(codes.split(),info,layout)
    if reason:
        look=reason
    for code,weight in zip(codes,[60,30,10]):
        name,color,maintenance=FINISH[code]
        colors.append(dict(id=code,name=name,color=color,weight=weight,maintenance=maintenance))
    zones=uses['桌位'] if kind in ('family','focus') else uses['用餐'] if kind=='dining' else uses['起居']
    if not zones:
        zones=sorted({r for group in uses.values() for r in group})
    checks=[]
    sources=[]
    light=windows(layout)
    def add(code,application):
        status=info['sources'].get(code)
        if status and status!='禁止照搬':
            sources.append(dict(id=code,status=status,application=application))
    if uses['起居']:
        refs=[r+' / '+w[0] for r in uses['起居'] for w in light.get(r,[])]
        if refs:
            checks.append('起居邻窗 '+'、'.join(refs)+'。照度与窗外遮挡待核。')
            add('LIGHT-01','对照起居区实际关联的窗段。')
    if uses['桌位'] and uses['起居']:
        separate=set(uses['桌位']).isdisjoint(uses['起居']+uses['用餐'])
        checks.append('桌位与客餐活动分区，门位与隔声待核。' if separate else '桌位与客餐活动同区，视频会议与来客可能相互干扰。')
        add('QUIET-01','只比较工作与会客的位置，不推断隔声。')
    if info['sources'].get('WORK-01')=='可比较':
        from .case_studies import _desk_metric
        for desk in [p for p in layout['placements'] if p['category'] in DESK]:
            metric=_desk_metric(desk,light)
            if metric:
                add('WORK-01',f"{desk['id']} 桌心距窗段 {metric[1]} 约 {metric[0]:.0f} mm，复核反光。")
                break
    topics=info['topics']
    if 'flex' in topics:
        checks.extend(_flex(layout))
        if kind in ('family','shared'):
            add('FLEX-01','仅借鉴分时思路，未设置活动隔断。')
    if 'loop' in topics:
        cycle=_cycle(layout)
        checks.append('现有开口能连成 '+ ' → '.join(cycle)+'，净宽和实际通行仍待验证。' if cycle else
                      '室内连接图未形成跨房间回路。')
        checks.extend(_ring(layout))
        if uses['用餐']:
            add('MEAL-01','按同组桌椅及退椅范围检查四侧绕行，不增设岛台。')
    if 'kitchen' in topics:
        checks.append(_kitchen(layout))
    if 'partition' in topics:
        checks.extend(_partitions(layout))
    missing=[rid for rid in uses['睡眠'] if not light.get(rid)]
    if missing:
        checks.append('睡眠区 '+'、'.join(missing)+' 未匹配到相邻窗段，需核实。')
    stats=(layout.get('use_review') or {}).get('after',{})
    scenes=(layout.get('scene_review') or {}).get('after',{})
    if stats.get('total'):
        checks.append(f"使用侧通过 {stats['passed']}/{stats['total']} 项，洞口预警 {stats['risks']} 处。")
    if scenes.get('total'):
        checks.append(f"双人试算 {scenes['clear']} 组可同时进行，{scenes['staggered']} 组需错峰，{scenes['conflict']} 组冲突，{scenes['unknown']} 组待核。")
    return dict(candidate=layout.get('meta',{}).get('candidate_id'),title=title,kind=kind,
                location=located or '缺少落位证据',rooms=zones,look=look,palette=colors,
                cost=_cost(layout,baseline,info.get('economical')),checks=checks,sources=sources,
                blocked=bool((layout.get('validation') or {}).get('hard_conflicts')))


def report(info,layouts,chosen=None,style_feedback=False):
    """No alternate coordinates are sent to the sketch artist. Recompute from the current pool."""
    baseline=next((c for c in layouts if c.get('meta',{}).get('candidate_id')=='C1'),None)
    rows=[]
    for c in layouts:
        try:
            row=_board(c,info,baseline)
        except ERRORS:
            row=dict(candidate=c.get('meta',{}).get('candidate_id'),title='缺少分区数据',kind='unknown',
                     location='无法复核，暂不提供材质建议。',look='',rooms=[],palette=[],cost='',sources=[],checks=[],blocked=True)
        row['selected']=row['candidate']==chosen and bool(chosen)
        if row['blocked'] or not row['rooms'] or style_feedback:
            row.update(palette=[],look='按最新风格意见重绘，旧色板已隐藏。' if style_feedback else '保留待核项，暂不派发色板。')
        rows.append(row)
    return dict(rows=rows,distinct=len({r['kind'] for r in rows if not r['blocked']}),
                scope='色板比例为视觉建议。未核实的厨房、隔墙和环路不得按已实施展示。')


def bind(brief,layout):
    """Bind only the selected board to the existing sketch specification before its approval hash."""
    info=(brief.get('research') or {}).get('concepts')
    if not info:
        return
    row=report(info,[layout])['rows'][0]
    spec=layout.get('sketch_spec')
    if isinstance(spec,dict):
        spec.pop('concept_board',None)
    if not row['palette'] or (spec is not None and not isinstance(spec,dict)):
        return
    layout['sketch_spec']=dict(spec or {},concept_board={k:row[k] for k in ('title','rooms','look','palette','location')})


def comparison(info,selected,pool,feedback=False):
    """Publish existing scores; the board does not create or increase a professional score."""
    cid=selected['meta']['candidate_id']
    entries={r['layout']['meta']['candidate_id']:r for r in pool}
    actual={k:r['layout'] for k,r in entries.items()}
    actual[cid]=selected
    result=report(info,list(actual.values()),cid,feedback)
    for row in result['rows']:
        item=entries.get(row['candidate'])
        if not item or lv.exact_layout_hash(item['layout'])!=lv.exact_layout_hash(actual[row['candidate']]):
            continue
        if item.get('aesthetic') and not feedback and not row['blocked']:
            row['aesthetic']=item['aesthetic']
        if 'total' in item and not row['blocked']:
            row['total']=round(item['total'],2)
            dims=(item.get('review') or {}).get('dimensions',{})
            row['dimensions']={k:dims[k] for k in ('氛围','审美','需求','成本控制','可实施性','创意') if k in dims}
    return result
