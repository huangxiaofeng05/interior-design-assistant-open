"""Evidence-bound case transfer. Example projects never confer approval or dimensions."""
from copy import deepcopy
import json
import math
from pathlib import Path
import re

import geometry_reviewer as geo
import layout_validator as lv
import space_planner as sp
from . import residential_cases

DESK={'desk','书桌','办公桌','work_desk'}
CABINET={'cabinet','wardrobe','closet','shoe_cabinet','storage','衣柜','收纳柜','鞋柜','定制柜'}
ERRORS=(KeyError,ValueError,TypeError,AttributeError,IndexError,ArithmeticError)
GOALS={
    'WORK-01':r'办公|书桌|书房|工作位|学习桌|学习区|写字台',
    'LIGHT-01':r'采光|暗厅|借光|自然光|窗边|临窗|靠窗',
    'STORE-01':r'收纳|衣柜|储物|鞋柜|玄关柜',
    'MEAL-01':r'餐位|餐区|餐厅|餐桌|用餐|餐椅|岛台|退椅',
    'FLEX-01':r'多功能|可变|移动隔断|灵活分区|分时|客卧兼|一房多用',
    'QUIET-01':r'独立书房|独立办公|安静|隐私|视频会议|隔音|隔声',
}
# Search tolerance from an opening centreline to a finished room edge, never a building requirement.
WINDOW_SNAP_MM=250


def catalog():
    return json.loads(Path(__file__).with_name('casebook.json').read_text(encoding='utf8'))


def _rooms(layout):
    return {r['id']:r.get('polygon') or r.get('boundary_polygon') for r in layout.get('rooms',[])
            if r.get('id') and sp._polygon(r.get('polygon') or r.get('boundary_polygon'))}


def windows(layout):
    """Only assign an opening to a room if a parallel edge overlaps its projected midpoint."""
    result={}
    for op in layout.get('envelope',{}).get('openings',[]):
        if op.get('type')!='window' or op.get('action')=='demolish' or not op.get('id'):
            continue
        a,b=geo.opening_span(op)
        if not (sp._point(a) and sp._point(b)) or math.dist(a,b)<1:
            continue
        mid=[(x+y)/2 for x,y in zip(a,b)]
        tangent=lv._normalize(lv._sub(b,a))
        candidates=[]
        for rid,poly in _rooms(layout).items():
            if op.get('room_id') and rid!=op['room_id']:
                continue
            for u,v in lv._polygon_edges(poly):
                if math.dist(u,v)<1:
                    continue
                axis=lv._normalize(lv._sub(v,u))
                if abs(lv._cross(tangent,axis))>.08:
                    continue
                if not 0<=sum(x*y for x,y in zip(lv._sub(mid,u),axis))<=math.dist(u,v):
                    continue
                distance=lv._point_to_segment_dist(mid,u,v)
                if distance<=WINDOW_SNAP_MM:
                    candidates.append((distance,rid))
        rooms={rid for _,rid in candidates}
        if len(rooms)==1:
            result.setdefault(rooms.pop(),[]).append((op['id'],a,b))
    return result


def study(brief,report):
    """Match explicit project needs to source-backed methods. Keep direct transfer distinct."""
    base=brief.get('parsed_layout') or {}
    if not (brief.get('base_audit') or {}).get('ready') or not base:
        return []
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    win=windows(base)
    doors=[op['id'] for op in base.get('envelope',{}).get('openings',[]) if op.get('type')=='door' and geo.walkable(op)]
    anchors='、'.join(f'{r}/{w[0][0]}' for r,w in sorted(win.items())[:6])
    methods=[]
    context=residential_cases.triggers(text)
    # A strong first result may suggest a read-only comparison, never a design change.
    first=next(iter(report.get('cards',[])),{})
    suggestion=(first.get('url') if first.get('kind')=='设计案例' and
                first.get('semantic_score',0)>=.54 and
                report.get('retrieval',{}).get('mode')=='hybrid' else None)
    for entry in catalog():
        code=entry['id']
        if suggestion==entry['url'] and code not in context and not re.search(GOALS.get(code,r'(?!)'),text):
            wanted=residential_cases.counts(text)
            if code=='SHARED-01' and wanted.get('baths',1)!=1:
                continue
            methods.append(dict(entry,status='仅参考',trigger='语义关联',wanted=wanted,
                                reason='由相近生活需求找到，只对照现有布置。不得据此增加硬性要求、移位或改变房间数量。'))
            continue
        if code in residential_cases.CODES:
            if code in context:
                trigger,state,reason=context[code]
                methods.append(dict(entry,status=state,reason=reason,trigger=trigger,
                                    wanted=report.get('plans',{}).get('wanted') or residential_cases.counts(text)))
            continue
        hit=re.search(GOALS[code],text)
        if not hit:
            continue
        state='可比较'
        if code in ('WORK-01','LIGHT-01'):
            reason=f'相邻窗段候选 {anchors}，需复核实际窗位。' if win else '缺少能关联到房间的窗段，不能比较临窗距离。'
            if not win:
                state='缺依据'
            if code=='WORK-01':
                clauses=re.split(r'[。？！；，,;\n]',text)
                if not any(re.search(GOALS[code],s) and re.search(GOALS['LIGHT-01'],s) for s in clauses):
                    state,reason='仅参考','未明确提出办公采光需求，不主动移桌。'
                if any(re.search(r'不.{0,6}(?:靠窗|临窗|窗边|采光|移动家具|移.{0,3}桌|挪.{0,3}桌)|(?:书桌|桌位|办公桌).{0,8}(?:保留|固定|不动|不变|原位|远离窗)|(?:保留|固定|禁止移动).{0,6}(?:书桌|办公桌|办公位|桌位)|不动家具|保留家具|取消.{0,5}(采光|办公|书房|窗)',s) for s in clauses):
                    state,reason='不移桌','已有位置限制或取消意见，保留原桌位。'
        elif code=='STORE-01':
            state='禁止照搬'
            reason='本流程锁定原始墙体。只比较保留墙体的柜体布置，不派发拆墙。'
        elif code=='QUIET-01':
            reason='底图房门候选 '+ '、'.join(doors[:6]) if doors else '目前只有洞口或缺少明确房门，不能认定独立书房成立。'
            if not doors:
                state='缺依据'
        elif code=='FLEX-01':
            state='缺依据'
            reason='需要两种使用状态的图面证据。'
            if re.search(r'禁止隔断|不做隔断|不要隔断|必须.{0,5}独立|固定分区',text):
                state,reason='禁止照搬','任务明确限制分区变化，禁止用移动构件替代固定分区。'
        else:
            reason='可用同组餐桌、餐椅及通行路线核对。案例未提供本案的退椅尺寸。'
        methods.append(dict(entry,status=state,reason=reason,trigger=hit.group()))
    # A plan silhouette is not a before/after study. Keep that evidence separate.
    plans=[p for p in (report.get('plans') or {}).get('items',[])
           if not p.get('differences') and p.get('kind')!='fallback']
    if plans and re.search(r'入户|玄关|回家|动线|通道',text):
        p=next((x for x in plans if x.get('same_entry_side')),plans[0])
        methods.append(dict(id='ENTRY-01',title='入户与起居区衔接',project=p['id']+' · ResPlan',
            url='https://github.com/m-agour/ResPlan',trigger='入户关系',tags=['动线'],status='对照图',
            problem='仅有单张户型图，没有原项目改造前的记录。',method=p['observation'],
            result='无法从单张图推出效率提升或真实生活体验。',apply=p.get('lesson','核对实际入户路线。'),
            cost='入口在同一侧也不保证开门和通行净宽相同。',check='核对起点是否落在入户洞口，再查看实际路径长度。',
            reason='只借鉴空间关系，不能复制墙位。'))
    # A matching feed can suggest a second comparison, never a verified original outcome.
    from .feeds import strategies, valid_url
    for card in report.get('cards',[]):
        if card.get('kind') not in ('案例线索','设计灵感') or not valid_url(card.get('url','')):
            continue
        cue=strategies(card.get('excerpt',''))
        for method in methods:
            pattern={'WORK-01':'书桌与坐卧|自然采光|落地窗','LIGHT-01':'自然采光|落地窗',
                     'STORE-01':'嵌入式收纳|开放式收纳','FLEX-01':'多功能家具|滑动门扇',
                     'QUIET-01':'玻璃隔断|滑动门扇|开放布局','MEAL-01':'开放布局'}.get(method['id'])
            if pattern and re.search(pattern,cue) and 'supplement' not in method:
                method['supplement']=dict(note=cue,url=card['url'])
                break
    return methods


def _center(item):
    corners=lv.build_placement_obb(item)
    return tuple(sum(v)/4 for v in zip(*corners))


def _desk_metric(item,win):
    if item.get('room_id') not in win:
        return None
    return min((lv._point_to_segment_dist(_center(item),a,b),key)
               for key,a,b in win[item['room_id']])


def desk_context(layout,desk):
    """Actual outer edges only. This is not a chair sweep, light simulation or usable area."""
    rid=desk['room_id']
    room=_rooms(layout)[rid]
    near=[]
    area=0
    own=lv.build_placement_obb(desk)
    for p in layout['placements']:
        if p.get('room_id')!=rid:
            continue
        poly=lv.build_placement_obb(p)
        area+=lv.polygon_area(poly)
        if p['id']==desk['id']:
            continue
        gap=0 if lv.sat_convex_overlap(own,poly)[0] else min(
            lv._point_to_segment_dist(pt,a,b) for first,second in ((own,poly),(poly,own))
            for pt in first for a,b in lv._polygon_edges(second))
        near.append((gap,p['id']))
    pct=round(100*area/lv.polygon_area(room),1)
    distance,other=min(near) if near else (None,None)
    return dict(gap=round(distance) if distance is not None else None,other=other,footprint=pct)


def _evidence(code,layout,items,win):
    desks=[p for p in items if p['category'] in DESK]
    if code=='WORK-01':
        values=[]
        for desk in desks:
            metric=_desk_metric(desk,win)
            if metric:
                d,key=metric
                info=desk_context(layout,desk)
                gap=f"，与 {info['other']} 最近边距 {info['gap']} mm" if info['other'] else ''
                values.append(f"{desk['id']} · {desk['room_id']} 桌心距 {key} 约 {d:.0f} mm{gap}，区内家具外廓合计占 {info['footprint']}%")
        return '。'.join(values[:6])+'。边距不能代替座椅和通道复核。' if values else '缺少能与相邻窗段关联的已落位书桌。'
    if code=='LIGHT-01':
        ids={p.get('room_id') for p in items if p['category'] in {'sofa','沙发','couch'}}
        refs=sorted({w[0] for rid in ids for w in win.get(rid,[])})
        return '沙发所在区邻接 '+ '、'.join(refs)+'，照度未核。' if refs else '未找到沙发与窗段同区的证据。'
    if code=='QUIET-01':
        from design_director.evidence import check_enclosure
        if not desks:
            return '无书桌落位，缺少办公位置证据。'
        doors=[x['id'] for x in layout['envelope'].get('openings',[]) if x.get('type')=='door']
        results=[]
        for desk in desks[:5]:
            shared=any(x['category'] in {'sofa','沙发','bed','床'} and x.get('room_id')==desk.get('room_id')
                       for x in items if desk.get('room_id'))
            refs=[desk['id'],*doors,*(z['id'] for z in layout.get('zones',[]))]
            enclosed,_=check_enclosure(layout,refs)
            label='与床或沙发同区，独立性待核' if shared else '有围合和门位证据，隔声待核' if enclosed else '缺少围合或门位证据'
            results.append(desk['id']+' '+label)
        return '，'.join(results)
    if code=='STORE-01':
        units=[x for x in items if x['category'] in CABINET]
        if not units:
            return '未识别已落位收纳柜，不能计算收纳变化。'
        area=sum(lv.polygon_area(lv.build_placement_obb(x)) for x in units)/1e6
        return f'{len(units)} 件柜体外廓面积合计 {area:.2f} ㎡，未核有效容积和开启范围。'
    if code=='MEAL-01':
        groups={x.get('group_id') for x in items if x['category'] in sp._TABLE and x.get('group_id')}
        seats=[x for x in items if x['category'] in sp._CHAIR and x.get('group_id') in groups]
        if not seats:
            return '缺少同组桌椅数据。'
        backed=[x for x in seats if sp._number(x.get('pullback_mm')) and x['pullback_mm']>0]
        issues=[e for e in sp.use_conflicts(layout) if e['code'].startswith(('PULLBACK','SEAT','INVALID_PULLBACK'))]
        paths=[p for p in layout.get('circulation',[]) if len(p.get('polyline') or [])>1]
        crosses=set()
        for path in paths:
            for a,b in zip(path['polyline'],path['polyline'][1:]):
                for seat in backed:
                    if geo._clip_box(a,b,sp._footprint(seat)) is not None:
                        crosses.add((seat['id'],path['id']))
        detail='，'.join('/'.join(pair) for pair in sorted(crosses)[:4])
        return (f'{len(seats)} 席，{len(backed)} 席有后拉尺寸，使用冲突 {len(issues)} 项。'+
                (('路径中心线进入座椅使用区 '+detail) if crosses else
                 '路径中心线未穿过已知后拉范围，另核净宽。' if paths and backed else '路径或后拉数据不足。'))
    if code=='ENTRY-01':
        exterior={x['opening_id'] for x in layout.get('connections',[]) if
                  'outside' in (x.get('from_room'),x.get('to_room'))}
        spans=[geo.opening_span(x) for x in layout['envelope'].get('openings',[]) if x.get('id') in exterior and geo.walkable(x)]
        paths=[]
        for path in layout.get('circulation',[]):
            pts=path.get('polyline') or []
            if len(pts)>=2 and any(lv._point_to_segment_dist(pts[0],a,b)<=1 for a,b in spans):
                length=sum(math.dist(a,b) for a,b in zip(pts,pts[1:]))
                paths.append(f"{path['id']} 约 {length/1000:.2f} m")
        return '从入户候选口出发，'+'，'.join(paths[:5]) if paths else '未能确认从入口起步的连续路径。'
    return '当前只核对单一状态，不能验证开合转换。'


def observe(methods,layout):
    if not methods:
        return []
    out=[]
    for method in methods:
        try:
            if method['id'] in residential_cases.CODES:
                verdict,text=residential_cases.check(method,layout)
                out.append(dict(id=method['id'],verdict=verdict,measurement=text))
                continue
            text=_evidence(method['id'],layout,layout.get('placements',[]),windows(layout))
        except ERRORS:
            text='图面数据不足，暂无法复核。'
            if method.get('id') in residential_cases.CODES:
                out.append(dict(id=method['id'],verdict='待核实',measurement=text))
                continue
        out.append(dict(id=method['id'],measurement=text))
    return out


def _clear(layout):
    return (not layout.get('unplaced_items') and not layout.get('unresolved_routes')
            and not lv.validate_and_score_layout(layout).hard_conflicts and not sp.use_conflicts(layout))


def _drawing(layout):
    # Keep the workflow's approval hash untouched. Tool assignments do not change a placement.
    constraints=dict(layout.get('constraints') or {})
    constraints.pop('drawing_tools',None)
    geometry=dict(layout,constraints=constraints)
    # Review annotations are derived. Actual moves are still part of placements.
    geometry.pop('use_review',None)
    geometry.pop('scene_review',None)
    return lv.exact_layout_hash(geometry)


def _proposal(layout,desk,window):
    """Try the same orientation in the same room. No movement of any other object."""
    key,a,b=window
    center=_center(desk)
    d=lv._point_to_segment_dist(center,a,b)
    other=[p for p in layout['placements'] if p['id']!=desk['id']]
    # Move toward the projection, then try the middle of the window.
    axis=lv._sub(b,a)
    t=max(0,min(1,sum(x*y for x,y in zip(lv._sub(center,a),axis))/math.dist(a,b)**2))
    for factor in (t,.5):
        point=[x+factor*y for x,y in zip(a,axis)]
        target=dict(desk,origin_mm=None,preferred_center_mm=point,fixed_rotation=True)
        found=sp._fit(layout,[target],other)
        if not found:
            continue
        trial=deepcopy(layout)
        trial.pop('validation',None)
        trial.pop('candidate_id',None)
        moved=next(x for x in trial['placements'] if x['id']==desk['id'])
        moved['origin_mm']=found[0]['origin_mm']
        after=lv._point_to_segment_dist(_center(moved),a,b)
        # 50 mm is the planner's approximate duplicate grid, not a clearance standard.
        if d-after<50 or not _clear(trial):
            continue
        note=dict(id='WORK-01',item=desk['id'],window=key,room=desk['room_id'],
                  before=round(d),after=round(after),baseline=_drawing(layout),
                  original_context=desk_context(layout,desk),trial_context=desk_context(trial,moved))
        trial['design_basis']['case_trial']=note
        trial['concept']=f"保持其余家具及通行路径，单独比较 {desk['id']} 靠近 {key} 的位置。另核眩光与窗扇开合。"
        old,new=note['original_context'],note['trial_context']
        if old['gap'] is not None and new['gap'] is not None and new['gap']<old['gap']:
            trial['concept']+=f"同区最近家具边距从 {old['gap']} 缩小至 {new['gap']} mm。不要仅因靠窗而优先推荐，需复核桌椅与相邻家具的使用面。"
        trial['design_basis']['concept']=trial['concept']
        note=dict(note,variant=_drawing(trial))
        return trial,note


def offer_trial(brief,options,raw):
    """An optional additional candidate, never an overwrite or a reason to stop planning."""
    report=(brief.get('research') or {}).get('references') or {}
    methods=report.get('methods',[])
    report.pop('trial',None)
    if not any(m['id']=='WORK-01' and m['status']=='可比较' for m in methods):
        return
    if len(options)>=3:
        report['trial']=dict(reason='已有三套方案，直接对照各自的桌窗距离。')
        return
    try:
        from spatial_workflow import alternative_key
        existing={alternative_key(c) for c in options}
        # The model may have used the same ID in several options. Any pinned occurrence wins.
        pinned={x['id'] for row in raw for x in row.get('placements',[])
                if x.get('origin_mm') is not None or x.get('fixed')}
        for layout in options:
            win=windows(layout)
            if not _clear(layout):
                continue
            for desk in layout['placements']:
                if (desk['category'] not in DESK or desk['id'] in pinned or desk.get('fixed') or desk.get('movable') is False
                        or desk.get('group_id') or desk.get('joinery') or not desk.get('room_id')):
                    continue
                if any(desk['id']==r.get('to_item_room') for r in layout.get('circulation',[])):
                    continue
                metric=_desk_metric(desk,win)
                if metric is None:
                    continue
                window=next(w for w in win[desk['room_id']] if w[0]==metric[1])
                result=_proposal(layout,desk,window)
                if not result or alternative_key(result[0]) in existing:
                    continue
                trial,note=result
                options.append(trial)
                report['trial']=note
                brief.setdefault('_planning_notes',[]).append(
                    f"窗边工作位试排 · {note['item']} 桌心距 {note['window']} 约 {note['before']} → {note['after']} mm。保留原方案，照度待核。")
                return
    except ERRORS:
        report['trial']=dict(reason='试排资料不足，已保留原有方案。')
        return
    report['trial']=dict(reason='没有可移动且能通过复查的同室更近桌位，保留原方案。')


def comparison(report,layouts,chosen=None):
    """A modified or repaired variant must not inherit the original trial measurements."""
    out=[]
    trial=report.get('trial') or {}
    for i,layout in enumerate(layouts,1):
        cid=layout.get('meta',{}).get('candidate_id') or f'C{i}'
        key=_drawing(layout)
        relation=('原方案' if key==trial.get('baseline') else '临窗试排' if key==trial.get('variant') else '当前方案')
        out.append(dict(candidate=cid,relation=relation,chosen=cid==chosen,
                        measurements=observe(report.get('methods') or [],layout)))
    return out
