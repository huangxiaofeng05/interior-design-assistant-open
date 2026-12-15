"""Advisory day-in-the-life trials. No inferred family, timetable or approval.

The input is a furnished candidate after use and shared-route review. Movement
hints are directions only. The caller must recheck every proposed placement.
"""
import math
import re

import geometry_reviewer as geo
import layout_validator as lv
import route_timing
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director import usability
from design_director.quantities import _matches
from . import household


_ERRORS = (KeyError, ValueError, TypeError, ArithmeticError, IndexError, AttributeError)


def _check(key, title, items, detail, status='unknown', actual=None, target=None, **data):
    return dict(id=key, title=title, items=items, detail=detail, status=status,
                actual_mm=actual, target_mm=target, **data)


def _status(rows):
    if any(r['status']=='risk' for r in rows):
        return 'risk'
    if not rows or any(r['status']=='unknown' for r in rows):
        return 'unknown'
    return 'pass'


def _scene(key, title, period, rows, absent):
    applicable=[r for r in rows if r.get('applicable',True)]
    detail=absent
    if applicable:
        counts=[sum(r['status']==s for r in applicable) for s in ('pass','risk','unknown')]
        detail=f'通过 {counts[0]} 项，需留意 {counts[1]} 项，待核 {counts[2]} 项。'
    elif rows:
        detail='当前家具位置不适用此项检查。'
    return dict(id=key,title=title,period=period,status=_status(applicable),checks=rows,
                detail=detail,applicable=bool(applicable))


def _walks(layout, items):
    """Replay simultaneous departures; never substitute a delayed distance."""
    morning, day=[], []
    sides={}
    for c in (layout.get('use_review') or {}).get('checks',[]):
        if c.get('status')=='pass' or c['id'] not in sides:
            sides[c['id']]=c
    verified={}

    def current(item):
        if item not in verified:
            p,c=items[item],sides[item]
            route=dict(c['route'],from_room='outside',to_item_room=item)
            verified[item]=(c['status']=='pass' and not sa.route_evidence(layout,route)
                            and household._current_approach(layout,p,c,route))
        return verified[item]

    solids=[(oid,poly) for oid,poly,_ in sp._obstacles(layout,list(items.values()),traffic=True)]
    for check in (layout.get('scene_review') or {}).get('checks',[]):
        key=check['id']
        if key.startswith('auto:cross-'):
            dest=morning
        elif key.startswith(('auto:guest-','auto:work-')):
            dest=day
        else:
            continue
        refs=check.get('objects',[])
        label=check.get('label') or '相向通行'
        args=key,label,refs
        if not check.get('actors'):
            # A matching desk chair is not proof that an occupied desk is inaccessible.
            blocks=[k for i in refs for k in sides.get(i,{}).get('blockers',[])]
            chair=blocks and all(items.get(k,{}).get('category') in ('desk_chair','书椅','办公椅') for k in blocks)
            reason=('书桌前有座椅，缺少就座和退椅时的轨迹。' if chair
                    else check.get('reason') or '缺少可核对的两人轨迹。')
            dest.append(_check(*args,reason,blockers=blocks))
            continue
        try:
            actors=check['actors']
            if len(refs)!=2 or not all(current(i) for i in refs):
                raise ValueError('路线与现有家具不符')
            for actor in actors:
                for end,point in (('start',actor['polyline'][0]),('end',actor['polyline'][-1])):
                    item=actor[end]
                    if item!='outside' and (item not in refs or
                            math.dist(point,sides[item]['route']['end_mm'])>geo.EPS):
                        raise ValueError('路径端点与家具落点不符')
                if 'outside' in (actor['start'],actor['end']):
                    reverse=actor['end']=='outside'
                    step=-1 if reverse else 1
                    route=dict(id=key,from_room='outside',to_item_room=actor['start' if reverse else 'end'],
                               polyline=actor['polyline'][::step], via_openings=actor['via_openings'][::step],
                               target_clear_width_mm=actor['diameter_mm'])
                    if sa.route_evidence(layout,route) or geo.route_blocker(route,solids):
                        raise ValueError('轨迹需要重新核对')
            trial=route_timing.evaluate(actors,check['max_delay_s'])
        except _ERRORS:
            dest.append(_check(*args,'两人路线或使用侧需按当前布局重新核对。'))
            continue
        baseline=trial['baseline']
        width,need=round(baseline['minimum_mm'],1),round(trial['required_mm'],1)
        status='pass' if trial['status']=='clear' else 'risk'
        detail='比较两人同时活动时的最近中心距与占位。'
        if trial['status']=='staggered':
            index=1 if trial['delay_s'][1] else 0
            detail+=f"按该路径，{actors[index]['id']} 延后约 {trial['delay_s'][index]:.3f} 秒可错开。"
        elif trial['status']=='conflict':
            detail+='沿当前路径未找到避让办法。'
        dest.append(_check(*args,detail,status,width,need,timing=trial['status'],
                           delay_s=round(max(trial['delay_s']),3)))
    return morning,day


def _front_gap(cabinet, side, bed):
    """Clip the other footprint to the front strip, even for a rotated bed."""
    box=lv.build_placement_obb(cabinet)
    i,j=use_zone._EDGES[side]
    a,b=box[i],box[j]
    along=lv._normalize(lv._sub(b,a))
    axis=(-along[1],along[0])
    length=math.dist(a,b)
    local=[(lv._dot(v,along),lv._dot(v,axis)) for v in
           (lv._sub(pt,a) for pt in lv.build_placement_obb(bed))]
    if max(u for u,_ in local)<=geo.EPS or min(u for u,_ in local)>=length-geo.EPS:
        return
    depths=[d for u,d in local if 0<=u<=length]
    for (u,d),(v,f) in lv._polygon_edges(local):
        for end in (0,length):
            if min(u,v)<end<max(u,v):
                depths.append(d+(f-d)*(end-u)/(v-u))
    if depths and max(depths)>geo.EPS:
        return max(0,min(depths)),[round(x,8) for x in axis]


def _night(layout, items, rooms):
    """Measure only the shared bed/wardrobe gap, not the whole walking path."""
    beds=[p for p in items.values() if _matches(p,'bed')]
    paths=layout.get('circulation',[])
    for p in items.values():
        if not _matches(p,'wardrobe'):
            continue
        rid=p.get('room_id')
        nearby=[q for q in beds if q.get('room_id')==rid]
        if not nearby:
            continue
        cid=p['id']
        room=rooms.get(rid,{})
        name=room.get('name') or rid or '卧室'
        title=f'{name} · 柜前与床侧共用净距'
        try:
            rule=usability.spec(p)
            explicit=(p.get('use_space') or {}).get('sides') or []
            side=(p.get('front_axis') or (explicit[0] if len(explicit)==1 else '')).lower()
            if (not rid or side not in rule['sides'] or not rule['depth_mm']
                    or rule['extension_mm'] is None):
                raise ValueError
            candidates=[]
            for bed in nearby:
                gap=_front_gap(p,side,bed)
                if gap:
                    candidates.append((*gap,bed))
            if not candidates:
                yield _check('closet:'+cid,title,[cid],'床与柜前未相对，床柜间距检查不适用。',applicable=False)
                continue
            distance,axis,bed=min(candidates,key=lambda row:(row[0],row[2]['id']))
            if not all(household._placed(obj,{rid:room['polygon']}) for obj in (p,bed)):
                raise ValueError
            targets=[lv.passage_target(layout,path) for path in paths if path.get('to_room')==rid
                     and (path.get('target_clear_width_mm') or
                          layout.get('constraints',{}).get('min_passage_width_mm'))]
            operation=max(rule['depth_mm'],rule['approach_mm'] or 0)
            # Apply the room's route width as a comfort preference, never a code requirement.
            passage=max(targets,default=0)
            target=rule['extension_mm']+max(operation,passage)
        except _ERRORS:
            yield _check('closet:'+cid,title,[cid],'柜门方向、伸出量或家具落位资料不足，待核。')
            continue
        bid=bed['id']
        actual=round(distance,1)
        status='pass' if distance+geo.EPS>=target else 'risk'
        detail=f'{cid} 与 {bid} 之间，'
        if passage>operation:
            detail+=f'参照本房通行目标 {passage:g} mm'
        else:
            detail+=f'按柜前使用深度 {operation:g} mm'
        detail+=f"，另计开启伸出 {rule['extension_mm']:g} mm。"
        yield _check(f'closet:{cid}:{bid}',title,[cid,bid],detail,status,actual,target,
                     gap_mm=round(max(0,target-distance),1),move_id=bid,axis=axis,
                     room_id=rid,blockers=[bid] if status=='risk' else [])


def _dinner(layout, items, rooms):
    """Occupy every chair sweep at once, not just its final position."""
    chairs=[p for p in items.values() if p.get('category') in sp._CHAIR]
    if not chairs and not any(_matches(p,'dining_table') for p in items.values()):
        return
    balconies={rid for rid,r in rooms.items() if re.search(
        r'阳台|露台|balcony|terrace',str(r.get('name',''))+' '+str(r.get('kind','')),re.I)}
    if not balconies:
        return
    title='同时退椅 · 前往阳台'
    refs=[p['id'] for p in chairs]
    paths=[r for r in layout.get('circulation',[]) if r.get('to_room') in balconies]
    if not paths or not chairs:
        yield _check('dinner',title,refs,'缺少餐椅或通往阳台的已绘路线。')
        return
    if any(not sp._number(p.get('pullback_mm')) or p['pullback_mm']<=0
           or p.get('front_axis') not in ('+y','+Y') for p in chairs):
        yield _check('dinner',title,refs,'退椅方向或距离未给全，不能按收椅状态判断通行。')
        return
    expanded=[]
    for p in items.values():
        if p.get('pullback_mm'):
            depth=p['size_mm']['depth']+p['pullback_mm']
            p=dict(p,origin_mm=sp._footprint(p)[0],size_mm=dict(p['size_mm'],depth=depth))
        expanded.append(p)
    for path in paths:
        key='dinner:'+path['id']
        target=lv.passage_target(layout,path)
        if (not target or not path.get('from_room') or geo.route_issue(path)
                or sa.route_evidence(layout,path)):
            yield _check(key,title,refs,'通行目标、出入口或阳台路径尚未核实。')
            continue
        trial=dict(layout,placements=expanded,circulation=[path])
        issues,widths=lv.check_circulation_clear_widths(trial)
        actual=widths[path['id']]
        hint={}
        if issues:
            issue=issues[0]
            blockers=issue.get('objects',[])[1:]
            hint.update(blockers=blockers)
            pt=issue.get('bottleneck_pt')
            if pt and actual and len(blockers)==2:
                path_points=path['polyline']
                segments=[(a,b) for a,b in zip(path_points,path_points[1:]) if math.dist(a,b)>geo.EPS]
                a,b=min(segments,key=lambda seg:lv._point_to_segment_dist(pt,*seg))
                x,y=lv._normalize(lv._sub(b,a))
                for obj,axis in zip(blockers,([-y,x],[y,-x])):
                    if obj in refs:
                        hint.update(move_id=obj,axis=axis)
                        break
        status='risk' if issues or actual<target else 'pass'
        detail=f"沿 {path['id']} 复量最窄处，计入全部退椅范围。"
        if not actual:
            detail+='原路径受阻或无法取得有效净宽。'
        yield _check(key,title,refs,detail,status,actual,target,
                     gap_mm=round(max(0,target-actual),1),route_id=path['id'],**hint)


def _credit(row):
    if row['status']=='pass':
        return 1
    if row.get('timing'):
        return .5 if row['timing']=='staggered' else 0
    if row['target_mm'] and row['actual_mm'] is not None:
        return min(1,row['actual_mm']/row['target_mm'])
    return 0


def review(brief,layout):
    """Read only the current candidate, never task text posing as proof."""
    try:
        lv._validate_base(layout)
        items={p['id']:p for p in layout.get('placements',[])}
        if len(items)!=len(layout.get('placements',[])):
            raise ValueError
        rooms={r['id']:r for r in layout.get('rooms',[])}
        for p in items.values():
            use_zone._check_item(p)
        morning,day=_walks(layout,items)
        dinner=list(_dinner(layout,items,rooms))
        night=list(_night(layout,items,rooms))
    except _ERRORS:
        return dict(scenes=[],score=None,summary='底图或家具资料不足，暂不能复核日常场景。',
                    coverage=0,checked=0,risks=0,unknown=0,status='unknown')
    scenes=[_scene('morning','同时进出','清晨',morning,'无已核对的两人相向路线。'),
            _scene('day','工作与来访','白天',day,'暂无来访或工作时的双人轨迹。'),
            _scene('dinner','用餐与家务','傍晚',dinner,'当前布局未找到用餐与阳台路线组合。'),
            _scene('night','睡前取物','夜间',night,'未识别到同室床与衣柜。')]
    rows=[c for s in scenes for c in s['checks'] if c.get('applicable',True)]
    known=[c for c in rows if c['status']!='unknown']
    risks=sum(c['status']=='risk' for c in rows)
    unknown=len(rows)-len(known)
    score=round(100*sum(map(_credit,known))/len(known),3) if known else None
    summary=f'已核 {len(known)} 项，其中 {risks} 项需留意，另有 {unknown} 项待核。' if rows else '缺少适用的日常场景。'
    return dict(scenes=scenes,status=_status(rows),score=score,summary=summary,
                checked=len(known),risks=risks,unknown=unknown,
                coverage=round(len(known)/len(rows),4) if rows else 0,
                basis='假设情景，不代表住户作息。可核项目等权，通过计满分，需错峰计一半，'
                      '双人冲突计零分，净距不足按测算值与目标比例计分。待核项目不参与评分。')
