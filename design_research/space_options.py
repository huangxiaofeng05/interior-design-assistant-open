"""Bounded comparisons for movable furniture. Only measured improvements earn a slot."""
from copy import deepcopy
import math
import re

import layout_validator as lv
import space_planner as sp
from spatial_workflow import alternative_key
from .case_studies import _drawing, _rooms, ERRORS

SOFA = {'sofa','couch','沙发'}
BED = {'bed','double_bed','single_bed','床','双人床','单人床'}
STORE = {'wardrobe','closet','衣柜','储物柜','storage_cabinet','sideboard','shoe_cabinet','鞋柜'}
LABEL = {'comfort':'舒适优先', 'storage':'柜前操作优先', 'space':'连续空地优先', 'route':'客餐厅动线优先'}
MEASURE = {'side':'床长边两侧较小余量', 'front':'沙发前方余量', 'access':'柜前余量',
           'path':'外廓至动线中心线', 'area':'最大矩形空地'}
OBJECTIVE = {'comfort':('side','front','access','path'), 'storage':('access',), 'space':('area',), 'route':('path',)}
LIMIT = 3
EPS = 1e-5


def goals(brief):
    """Only user text activates search. No priority can be introduced by an RSS tag."""
    text='。'.join([*reversed(brief.get('feedback_constraints',[])),brief.get('text','')])
    if re.search(r'(?:不|别|禁止|无需|勿).{0,6}(?:优化|试排|重排|改布局|移动家具|挪动家具|调整家具)|(?:布局|家具).{0,4}(?:不动|保持不变|固定|不变)|只(?:出|要|做)一套',text):
        return []
    patterns={
        'comfort':r'舒适(?:度)?优先|优化.{0,6}(?:卧室|床位|床侧|舒适)|床侧.{0,4}(?:宽松|宽敞)',
        'storage':r'(?:储物|收纳|衣柜|柜前)(?:空间|操作)?优先|优化.{0,6}(?:收纳|衣柜|柜前)|改善柜前',
        'space':r'(?:活动空间|空间利用率?|空地|空间效率)优先|优化.{0,5}(?:活动空间|空间利用|空地)|增加.{0,4}(?:活动空间|空地)',
        'route':r'(?:通行|动线)优先|优化.{0,6}(?:动线|通行|客餐厅|餐区|餐厅|客厅)|改善.{0,4}(?:通行|动线)'
    }
    matches={k:re.search(p,text) for k,p in patterns.items()}
    blocked={k for k,m in matches.items() if m and re.search(r'(?:不|别|勿|无需|禁止)[^，。；,;\n]{0,6}$',text[:m.start()])}
    wanted=sorted((m.start(),key) for key,m in matches.items() if m and key not in blocked)
    if re.search('多策略|自动优化布局|优化家具布局|优化平面布局',text):
        wanted += [(len(text),key) for key in ('comfort','storage','space') if key not in blocked]
    return list(dict.fromkeys(key for _,key in wanted))


def planning_task(task, targets):
    if not targets:
        return task
    # Reserve room for verified refinements without dropping alternative zoning.
    return task.replace('生成 2 到 3 套实质不同的布局','生成 1 到 2 套基础布局，有不同分区时保留第二套') + (
        '\n本地追加对照试排，目标为'+'、'.join(LABEL[k] for k in targets)+'。可移动单件及整组餐桌椅用 origin_mm:null 和 preferred_center_mm。'
        '有明确位置要求的物件保留实测定位或固定，禁止为了试排松动约束。柜体和沙发局部 +Y 指向使用面，方向未知请写 front_axis:null。')


def _locks(brief, raw):
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    ids=set()
    terms={**dict.fromkeys(BED,'床'),**dict.fromkeys(SOFA,'沙发'),**dict.fromkeys(STORE,'柜'),
           **dict.fromkeys(sp._TABLE|sp._CHAIR,'餐桌|餐椅|桌椅|餐区')}
    for seed in raw:
        if not isinstance(seed,dict):
            continue
        for key in ('placements','unplaced_items','furniture_program_candidates'):
            for p in seed.get(key) or []:
                if not isinstance(p,dict) or not isinstance(p.get('id'),str):
                    continue
                term='(?:'+re.escape(p['id'])+'|'+terms.get(p.get('category'),'家具')+')'
                lock=r'(?:不动|不变|固定|原位|锁定|保留位置|(?:不|别|不要|禁止|勿).{0,4}(?:动|移|挪|调))'
                if (p.get('origin_mm') is not None or p.get('fixed') or p.get('movable') is False or p.get('joinery') or
                        re.search(lock+r'[^，。；,;\n]{0,8}'+term+'|'+term+r'[^，。；,;\n]{0,8}'+lock,text,re.I)):
                    ids.add(p['id'])
    return ids


def _sets(layout, pinned):
    items=layout['placements']
    locked=pinned | {r.get('to_item_room') for r in layout.get('circulation',[])}
    locked.update(card.get('object_id') for _,card in layout.get('cards',[]))
    for p in items:
        cat=p['category']
        members=[p]
        if p.get('group_id'):
            if cat not in sp._TABLE:
                continue
            members=[q for q in items if q.get('group_id')==p['group_id']]
            table,seats=sp._dining(members)
            if not table or not all((s.get('pullback_mm') or 0)>0 for s in seats):
                continue
        elif cat not in SOFA|BED|STORE:
            continue
        if any(q['id'] in locked or q.get('fixed') or q.get('movable') is False or q.get('zone_id') or q.get('joinery')
               or q.get('room_id')!=p.get('room_id') for q in members):
            continue
        if cat in SOFA|STORE and p.get('front_axis','+y') not in ('+Y','+y'):
            continue
        yield p['room_id'], [q['id'] for q in members]


def _overlap(a,b):
    return all(min(a[k+2],b[k+2])-max(a[k],b[k])>EPS for k in (0,1))


def _free_area(room, blocks):
    """Largest axis-aligned empty rectangle. Paths are not deducted from floor area."""
    left,bottom,right,top=room
    edges=sorted({left,right,*(x for b in blocks for x in (b[0],b[2]) if left<x<right)})
    best=0
    for i,x in enumerate(edges):
        for end in edges[i+1:]:
            cursor=bottom
            for lo,hi in sorted((b[1],b[3]) for b in blocks if b[0]<end-EPS and b[2]>x+EPS):
                best=max(best,(end-x)*(lo-cursor))
                cursor=max(cursor,hi)
            best=max(best,(end-x)*(top-cursor))
    return round(best/1e6,3)


def _clearance(b, room, others, side):
    """Depth of the clear strip across the entire projected face, bounded by its room."""
    axis=side%2
    cross=1-axis
    limits=[c for c in others if min(b[cross+2],c[cross+2])-max(b[cross],c[cross])>EPS]
    if side<2:
        return min([b[axis]-room[axis]]+[b[axis]-c[axis+2] for c in limits if c[axis+2]<=b[axis]+EPS])
    return min([room[axis+2]-b[axis+2]]+[c[axis]-b[axis+2] for c in limits if c[axis]>=b[axis+2]-EPS])


def _path_distance(box, segments):
    x,y,r,t=box
    rect=[(x,y),(r,y),(r,t),(x,t)]
    best=math.inf
    for a,b in segments:
        if sp.geometry._clip_box(a,b,rect):
            return 0
        nearest=min(math.hypot(max(x-u,0,u-r),max(y-v,0,v-t)) for u,v in (a,b))
        best=min(best,nearest,*(lv._point_to_segment_dist(p,a,b) for p in rect))
    return best


def _metrics(room, rid, items, boxes, paths):
    nums={('area',rid):_free_area(room,list(boxes.values()))}
    for p in items:
        ident,cat=p['id'],p['category']
        b=boxes[ident]
        others=[v for k,v in boxes.items() if k!=ident]
        if cat in BED:
            axis=0 if b[2]-b[0]<=b[3]-b[1] else 1
            nums['side',ident]=round(min(_clearance(b,room,others,s) for s in (axis,axis+2)))
        if cat in SOFA|STORE and p.get('front_axis','+y') in ('+Y','+y'):
            side=(3,0,1,2)[round(p.get('rotation_deg',0)/90)%4]
            nums['front' if cat in SOFA else 'access',ident]=round(_clearance(b,room,others,side))
        if paths and cat in SOFA|sp._TABLE:
            ids=[ident] if not p.get('group_id') else [q['id'] for q in items if q.get('group_id')==p['group_id']]
            nums['path',ident]=round(min(_path_distance(boxes[k],paths) for k in ids))
    return nums


def _room_data(layout,rid):
    poly=_rooms(layout).get(rid)
    if not poly:
        return
    room=sp._bbox(poly)
    if abs(lv.polygon_area(poly)-(room[2]-room[0])*(room[3]-room[1]))>EPS:
        return
    items=[p for p in layout['placements'] if p.get('room_id')==rid]
    if not items or len(items)>16 or any(abs(p.get('rotation_deg',0)/90-round(p.get('rotation_deg',0)/90))>EPS for p in items):
        return
    x,y,r,t=room
    rect=[(x,y),(r,y),(r,t),(x,t)]
    for _,shape in sp.geometry.obstacles(layout):
        if sp._collides(rect,shape):
            return
    if any(_overlap(room,sp._bbox(sp._footprint(p))) for p in layout['placements'] if p.get('room_id')!=rid):
        return
    boxes={p['id']:tuple(round(v,5) for v in sp._bbox(sp._footprint(p))) for p in items}
    paths=[(a,b) for path in layout.get('circulation',[]) for a,b in zip(path['polyline'],path['polyline'][1:])]
    if len(paths)>80:
        return
    return room,items,boxes,paths


def _moves(room,boxes,ids,cabinet=False):
    # Positions toward either end, the middle and half-way points. Never resize a group.
    def offsets(k):
        lo=room[k]-min(boxes[i][k] for i in ids)
        hi=room[k+2]-max(boxes[i][k+2] for i in ids)
        low=min(0,lo+50)
        high=max(0,hi-50)
        values={0,low,high,low/2,high/2,(low+high)/2}
        if cabinet:
            # An additional near-edge sample for case furniture, not an installation tolerance.
            values.update((min(0,lo+20),max(0,hi-20)))
        return sorted(values)
    for dx in offsets(0):
        for dy in offsets(1):
            if math.hypot(dx,dy)<50-EPS:
                continue
            moved={i:tuple(v+(dx if k%2==0 else dy) for k,v in enumerate(boxes[i])) for i in ids}
            if any(_overlap(b,c) for b in moved.values() for name,c in boxes.items() if name not in moved):
                continue
            yield dx,dy,{**boxes,**moved}


def _gain(old,new,goal):
    # Keep bed sides, fronts and existing local path offsets. Area tradeoffs remain visible.
    if any(new[k]<v for k,v in old.items() if k[0]!='area'):
        return 0
    return sum(new[k]-v for k,v in old.items() if k[0] in OBJECTIVE[goal])


def _search(layout, goal, pinned):
    by_room={}
    for rid,ids in _sets(layout,pinned):
        by_room.setdefault(rid,[]).append(ids)
    trial=deepcopy(layout)
    trial.pop('validation',None)
    placed={p['id']:p for p in trial['placements']}
    steps=0
    changes=[]
    for rid,groups in by_room.items():
        data=_room_data(layout,rid)
        if not data:
            continue
        room,items,boxes,paths=data
        before=now=_metrics(room,rid,items,boxes,paths)
        if not any(k[0] in OBJECTIVE[goal] for k in before):
            continue
        changes_here={}
        for ids in groups:
            best=None
            for dx,dy,proposal in _moves(room,boxes,ids,placed[ids[0]]['category'] in STORE):
                if steps>=450:
                    break
                steps+=1
                after=_metrics(room,rid,items,proposal,paths)
                gain=_gain(now,after,goal)
                if gain+EPS < (.05 if goal=='space' else 50):
                    continue
                key=(gain,-math.hypot(dx,dy),after['area',rid])
                if best is None or key>best[0]:
                    best=(key,proposal,after,dx,dy)
            if best:
                _,boxes,now,dx,dy=best
                changes_here.update({i:(dx,dy) for i in ids})
        if not changes_here:
            continue
        for ident,(dx,dy) in changes_here.items():
            x,y=placed[ident]['origin_mm']
            placed[ident]['origin_mm']=[round(x+dx,6),round(y+dy,6)]
        changes.append(dict(room=rid,items=list(changes_here)))
    return trial,changes,steps


def _notes(base,trial,rooms):
    rows=[]
    for change in rooms:
        rid=change['room']
        def read(c):
            boundary,items,boxes,paths=_room_data(c,rid)
            return _metrics(boundary,rid,items,boxes,paths)
        before,after=read(base),read(trial)
        for key,old in before.items():
            kind,ident=key
            if after[key]!=old:
                rows.append(dict(room=rid,kind=kind,label=MEASURE[kind],item=ident,
                                 before=old,after=after[key],unit='㎡' if kind=='area' else 'mm'))
    return rows


def _validated(layout):
    if layout.get('unplaced_items') or layout.get('unresolved_routes'):
        return None
    report=lv.validate_and_score_layout(layout)
    if report.hard_conflicts or sp.use_conflicts(layout):
        return None
    return report


def _risks(layout):
    return {(r['opening_id'],obj) for r in layout.get('opening_risks',[]) for obj in r['objects']}


def _restore_risky_rooms(base,trial,changes,log):
    """A bad move in one room need not discard improvements in independent rooms."""
    sp.refresh_advice(trial)
    risks=_risks(trial)-_risks(base)
    reset={r['room'] for r in changes if any(i in r['items'] for _,i in risks)}
    if reset:
        for i,p in enumerate(trial['placements']):
            if p.get('room_id') in reset:
                trial['placements'][i]=deepcopy(base['placements'][i])
        doors='、'.join(sorted({w for w,_ in risks}))
        log.append('检测到 '+doors+' 新增通行风险，恢复 '+'、'.join(sorted(reset))+' 原位并复查。')
    return [r for r in changes if r['room'] not in reset]


def _check(base,trial,original):
    sp.refresh_advice(trial)
    if _risks(trial)-_risks(base):
        return '增加洞口通行风险'
    report=_validated(trial)
    if not report:
        return '几何或使用复核未通过'
    if any(report.min_clear_widths.get(k,0)+EPS < v for k,v in original.min_clear_widths.items()):
        return '原有路径的最小净宽下降'
    if report.soft_scores['daylight_access'] < original.soft_scores['daylight_access']:
        return '高柜遮窗风险增加'
    return ''


def offer(brief,options,raw,targets):
    """One unmodified reference and at most two additional designs. Keep original ordering."""
    if not targets or not (brief.get('base_audit') or {}).get('ready'):
        return
    info=dict(priorities=targets,trials=[],checks=0,log=[])
    try:
        if len(options)>=LIMIT:
            info['log'].append('已有三套候选，保留原分区与方案。')
            return info
        pinned=_locks(brief,raw)
        seen={alternative_key(c) for c in options}
        for base in options:
            if (base.get('design_basis') or {}).get('case_trial') or len(base['placements'])>60:
                continue
            validated=_validated(base)
            if validated:
                break
        else:
            info['log'].append('未找到适合局部试排且通过几何检查的原方案。')
            return info
        info['source']=_drawing(base)
        for goal in targets:
            name=LABEL[goal]
            if len(options)>=LIMIT:
                info['log'].append(name+'已超出三套候选名额。')
                continue
            trial,rooms,checks=_search(base,goal,pinned)
            info['checks']+=checks
            rooms=_restore_risky_rooms(base,trial,rooms,info['log'])
            key=alternative_key(trial)
            if not rooms or key in seen:
                info['log'].append(name+('与已有布置重复。' if rooms else '未找到有明确改善的可移动组合。'))
                continue
            reason=_check(base,trial,validated)
            if reason:
                info['log'].append(name+'未纳入，'+reason+'。')
                continue
            measures=_notes(base,trial,rooms)
            if not any(m['kind'] in OBJECTIVE[goal] and m['after']>m['before'] for m in measures):
                continue
            moved=[i for r in rooms for i in r['items']]
            trial['concept']=name+'，同区平移 '+'、'.join(moved)+'。保留原尺寸、朝向和动线，复核操作面及洞口。'
            trial['design_basis']['concept']=trial['concept']
            info['trials'].append(dict(strategy=goal,hash=_drawing(trial),moved=moved,measurements=measures))
            options.append(trial)
            seen.add(key)
    except ERRORS as exc:
        info['log'].append('局部试排资料不完整，保留已校验布局。'+type(exc).__name__)
    return info


def _input_hash(layout):
    """Match a generated candidate only if reversing the recorded poses restores it exactly."""
    moves=(layout.get('use_review') or {}).get('moves',[])
    if not moves:
        return _drawing(layout)
    items=deepcopy(layout['placements'])
    for m in reversed(moves):
        p=next((p for p in items if p['id']==m['id']),None)
        if not p or p['origin_mm']!=m['after_mm'] or p.get('rotation_deg',0)!=m['after_angle']:
            return None
        p.update(origin_mm=m['before_mm'],rotation_deg=m['before_angle'])
        if 'before_room' in m:
            p['room_id']=m['before_room']
    return _drawing(dict(layout,placements=items))


def remeasure(info,layouts):
    """The use-side solver can move furniture after the first trial. Recheck the final pair."""
    if not info.get('source') or not info['trials']:
        return
    current={_input_hash(c):c for c in layouts}
    source=current.get(info['source'])
    if not source or not any((c.get('use_review') or {}).get('moves') for c in layouts):
        return
    rows=[]
    adjustments=set()
    log=[]
    for c in layouts:
        adjustments.update(m['id'] for m in (c.get('use_review') or {}).get('moves',[]))
    for entry in info['trials']:
        trial=current.get(entry['hash'])
        if not trial:
            log.append(LABEL[entry['strategy']]+'缺少同版数据，已隐藏原测算。')
            continue
        by_id={p['id']:p for p in source['placements']}
        moved=[p for p in trial['placements'] if by_id.get(p['id'])!=p]
        rooms=[dict(room=rid) for rid in sorted({p['room_id'] for p in moved})]
        try:
            measures=_notes(source,trial,rooms)
        except ERRORS:
            log.append(LABEL[entry['strategy']]+'调整后无法复测，已隐藏原测算。')
            continue
        goal=entry['strategy']
        gain=any(m['kind'] in OBJECTIVE[goal] and m['after']>m['before'] for m in measures)
        if not gain:
            log.append(LABEL[goal]+'复核后未保留原目标增益。')
        rows.append(dict(strategy=goal,hash=_drawing(trial),moved=[p['id'] for p in moved],
                         measurements=measures,gain=gain))
    log.append('使用空间复核调整了 '+'、'.join(sorted(adjustments))+'，按最终位置重算。')
    info.update(source=_drawing(source),trials=rows,log=info['log']+log)


def summary(info,layouts,chosen=None):
    """Only show gains for an exact pair. Repairs invalidate obsolete comparison numbers."""
    names={_drawing(c):c.get('meta',{}).get('candidate_id') for c in layouts}
    base=names.get(info.get('source'))
    out=dict(checks=info['checks'],priorities=[LABEL[g] for g in info['priorities']],
             original=base,rows=[],log=list(info['log']))
    for entry in info['trials']:
        cid=names.get(entry['hash'])
        if not base or not cid:
            out['log'].append(LABEL[entry['strategy']]+'缺少同版对照，已隐藏原测算。')
            continue
        out['rows'].append(dict(candidate=cid,selected=chosen==cid,title=LABEL[entry['strategy']],
                                moved=entry['moved'],measurements=entry['measurements']))
    return out


def choose_tied(rows,info):
    """Compare verified siblings only on an exact total tie. Never reward a rejected plan."""
    best=max(rows,key=lambda r:r['total'])
    if not info:
        return best
    tied={_drawing(r['layout']):r for r in rows if r['total']==best['total'] and not r['report']['hard_conflicts']}
    if info.get('source') in tied and tied[info['source']] is best:
        for variant in info['trials']:
            if variant.get('gain',True) and variant['hash'] in tied:
                row=tied[variant['hash']]
                row['notes']=['综合分相同，按任务偏好选择'+LABEL[variant['strategy']]+'。'+row['notes'][0],*row['notes'][1:]]
                return row
    return best
