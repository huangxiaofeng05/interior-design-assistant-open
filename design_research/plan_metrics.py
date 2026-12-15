"""Read-only comparison of furnished plans. None means insufficient evidence.

These preference scores never authorize a plan or override the hard checks.
Only caller-supplied design requests influence weighting. Geometry uses mm.
"""
import math
import re

import geometry_reviewer as geo
import layout_validator as lv
import space_planner as sp
from design_director import scenes, usability
from . import case_studies, household, space_options, storage_fit


_TOPICS = {
    'comfort': r'舒适[度性]?|居住体验|床侧|退椅|使用便利',
    'space': r'活动空间|连续空地|空间利用率?|空间效率|空地|宽敞',
    'storage': r'收纳|储物|柜前|柜宽|衣柜',
    'daylight': r'采光|自然光|日照|临窗|明亮',
    'circulation': r'动线|通行|过道|走道|通道|少走路|无障碍',
}
_TOPIC = re.compile('|'.join(f'(?P<{key}>{pattern})' for key,pattern in _TOPICS.items()))
_NEG = re.compile(r'不|无需|无须|没必要|取消|放弃|勿|(?<!特)别|避免|禁止|忽略|而非|非重点')
_BEFORE = re.compile(r'(?:优先|注重|重视|重在|重点|看重|在意|改善|增加|加强|优化|尤其是|更要|偏重|偏向|希望|兼顾)(?:考虑|保障|保证|提升|提高|改善|优化|更多|全屋|的|保证好|要|让|有){0,3}$')
_AFTER = re.compile(r'^(?:空间|容量|效率|条件|体验|长度|方面|是|为|更|要|最|很|作为|放在|排在){0,3}(?:优先|为主|重点|首要|重要|第一|足够|充足|好|强|短|流畅|顺畅|宽松|宽敞|多一点|越多越好)')


def _request(brief):
    return brief if isinstance(brief,dict) else dict(text=brief if isinstance(brief,str) else '')


def weights(brief):
    """Equal starting weights. Double a stated priority once, never per mention."""
    brief=_request(brief)
    priority=set()
    feedback=brief.get('feedback_constraints') or []
    sources=[brief.get('text',''),*([feedback] if isinstance(feedback,str) else feedback)]
    for text in sources:
        if not isinstance(text,str):
            continue
        for clause in re.split(r'[,，。；;！!？?\n]|但是?|而是|改为|改成|转为',text):
            clause=re.sub(r'\s+','',clause)
            groups=[]
            for m in _TOPIC.finditer(clause):
                if groups and clause[groups[-1][-1].end():m.start()] in ('和','、','与','及','以及','跟'):
                    groups[-1].append(m)
                else:
                    groups.append([m])
            for i,group in enumerate(groups):
                before=clause[groups[i-1][-1].end() if i else 0:group[0].start()]
                after=clause[group[-1].end():groups[i+1][0].start() if i+1<len(groups) else None]
                keys={m.lastgroup for m in group}
                if (_NEG.search(before) or re.match(r'^(?:方面|空间|也|并|就|都|可以|先)*'+
                                                    r'(?:不|无需|无须|取消|放弃|无所谓|次要|随意)',after)):
                    priority.difference_update(keys)
                elif _BEFORE.search(before) or _AFTER.search(after):
                    priority.update(keys)
    total=len(_TOPICS)+len(priority)
    return {key:(2 if key in priority else 1)/total for key in _TOPICS}


def _result(score,evidence,**metrics):
    if score is not None:
        if not math.isfinite(score):
            raise ValueError('无效分值')
        score=round(min(100,max(0,score)),2)
    return dict(score=score,evidence=evidence,metrics=metrics)


def _comfort(q,valid):
    # Old sketches contain geometry only. Verify their actual poses without
    # accepting any new placement from the operation-side planner.
    checked=q if valid and q.get('use_review') else usability.run(q,optimize=False)
    use=(checked.get('use_review') or {}).get('after',{})
    scene=(checked.get('scene_review') or scenes.assess(checked))['after']
    seats={p['id'] for p in q['placements'] if p.get('pullback_mm')}
    issues=[*valid.get('hard_conflicts',[]),*valid.get('use_conflicts',[])]
    if seats and (not valid or 'use_conflicts' not in valid and not q.get('use_review')):
        issues.extend(sp.use_conflicts(q))
    failed={item for c in issues for item in c.get('objects',[]) if item in seats}
    # A simultaneous sweep can block a path without naming any single seat.
    if any(c.get('code')=='PULLBACK_ROUTE' and not seats.intersection(c['objects']) for c in issues):
        failed=seats
    active=use.get('total',0)-use.get('unknown',0)
    passed=use.get('passed',0)
    trials=scene['total']-scene['unknown']
    clear=scene['clear']
    staggered=scene['staggered']
    n=active+trials+len(seats)
    if not n:
        return _result(None,'缺少可复核的操作面、退椅或多人场景。')
    # Each checked action has one vote. A staggered trial earns half.
    credit=passed+len(seats)-len(failed)+clear+.5*staggered
    parts=[]
    if active:
        parts.append(f'操作面通过 {passed}/{active}')
    if seats:
        parts.append(f'退椅通过 {len(seats)-len(failed)}/{len(seats)}')
    if trials:
        parts.append(f'多人同时使用通过 {clear}/{trials}，另有 {staggered} 项需错峰')
    unknown=use.get('unknown',0)+scene['unknown']
    if unknown:
        parts.append(f'{unknown} 项待核')
    return _result(100*credit/n,'，'.join(parts)+'。',use_passed=passed,use_checked=active,
                   seats=len(seats),blocked_seats=sorted(failed),clear=clear,staggered=staggered,
                   conflict=scene['conflict'],unknown=unknown)


def _space(q):
    # Use the existing exact, orthogonal empty-rectangle solver. A room's
    # bounding box must never stand in for a concave room or a tilted bed.
    occupied={p.get('room_id') for p in q['placements'] if p.get('room_id')}
    rows=[]
    for rid in sorted(occupied):
        data=space_options._room_data(q,rid)
        if data is None:
            continue
        room,_,boxes,_=data
        left,bottom,right,top=room
        blocks=[(max(x,left),max(y,bottom),min(u,right),min(v,top))
                for x,y,u,v in boxes.values() if x<right and u>left and y<top and v>bottom]
        area=(right-left)*(top-bottom)/1e6
        free=space_options._free_area(room,blocks)
        rows.append(dict(room_id=rid,area_m2=round(area,4),free_m2=free))
    total=sum(row['area_m2'] for row in rows)
    if total<=0:
        return _result(None,'没有可按实放家具核算连续矩形空地的房间。')
    free=sum(row['free_m2'] for row in rows)
    return _result(100*free/total,
                   f'已布置的 {len(rows)}/{len(occupied)} 间可测，各间最大连续矩形空地合计 {free:.2f} ㎡，可测面积 {total:.2f} ㎡。',
                   rooms=rows,free_m2=round(free,3),area_m2=round(total,3),occupied_rooms=len(occupied))


def _storage(q,brief):
    target=(brief.get('_optimization') or {}).get('target_mm')
    if '_optimization' not in brief and (brief.get('base_audit') or {}).get('ready'):
        from . import optimization
        target=(optimization.request(brief,automatic=True) or {}).get('target_mm')
    if not sp._number(target) or target<=0:
        target=None
    review=storage_fit.assess(q,target)
    rows=review['items']
    good={r['id'] for r in rows if r['status']=='pass'}
    unknown=[r['id'] for r in rows if r['status']=='unknown']
    blocked=[r['id'] for r in rows if r['status']=='blocked']
    if rows and len(unknown)==len(rows):
        return _result(None,f'{len(rows)} 组柜体的操作方向、开启或到位条件待核。',unknown=unknown)
    if not rows and not q.get('placements'):
        return _result(None,'缺少柜体及家具布置清单。')
    usable=review['usable_mm']
    cabinets=[p for p in q['placements'] if p['id'] in good]
    area=sum(p['size_mm']['width']*p['size_mm']['depth'] for p in cabinets)/1e6
    details=dict(usable_mm=usable,usable_m2=round(area,4),installed_mm=review['installed_mm'],
                 target_mm=target,blocked=blocked,unknown=unknown)
    text=f'全宽操作和到位通过的柜面 {usable:g} mm，投影 {area:.2f} ㎡'
    if target:
        score=100*usable/target
        text+=f'，目标 {target:g} mm'
    elif sp._polygon(q.get('envelope',{}).get('boundary_polygon')):
        # Reuse the existing floor-area curve even for aliases recognised
        # by storage_fit but not present in the validator's category list.
        eligible=[dict(p,category='storage_cabinet') for p in cabinets]
        score=lv._score_storage(dict(q,placements=eligible))
        details['floor_m2']=round(lv.polygon_area(q['envelope']['boundary_polygon'])/1e6,3)
    else:
        return _result(None,text+'，缺少柜宽目标或完整面积。',**details)
    if blocked or unknown:
        text+=f'，受阻 {len(blocked)} 组、待核 {len(unknown)} 组均未计入'
    return _result(score,text+'。',**details)


def _circulation(q,valid):
    routes=q.get('circulation') or []
    if not routes:
        return _result(None,'未提供可量测的通行路径。')
    widths=valid.get('min_clear_widths',{})
    if any(p['id'] not in widths for p in routes):
        _,widths=lv.check_circulation_clear_widths(q)
    measured=[]
    for path in routes:
        w=widths.get(path['id'])
        goal=lv.passage_target(q,path)
        if sp._number(w) and w>=0 and goal and not geo.route_issue(path):
            measured.append((path,w,goal))
    if not measured:
        return _result(None,'通行路径的实测净宽或目标宽度不足，暂无法对照。')
    met=sum(w>=goal for _,w,goal in measured)
    worst,w,target=min(measured,key=lambda t:t[1])
    total=len(routes)+len(q.get('unresolved_routes') or [])
    efficiency=lv._score_circulation(dict(q,circulation=[t[0] for t in measured]),widths)
    return _result(efficiency*met/total,
                   f'{total} 条路径中 {met} 条达到净宽目标，最窄 {worst["id"]} 为 {w:g} mm，目标 {target:g} mm。',
                   met=met,total=total,measured=len(measured),min_clear_mm=w,target_mm=target,
                   route_id=worst['id'],efficiency=efficiency)


def _exterior_windows(q,shell):
    for op in q['envelope'].get('openings') or []:
        if (op.get('type')!='window' or op.get('action','retain') not in ('retain','existing',None)
                or op.get('status') in ('new','proposed','demolish','removed') or op.get('existing') is False
                or op.get('exterior') is False or op.get('is_exterior') is False):
            continue
        a,b=geo.opening_span(op)
        if not sp._point(a) or not sp._point(b) or math.dist(a,b)<1:
            continue
        if household._outer((op['id'],a,b),shell):
            yield op,a,b


def _sightline(q,rid,rooms,origin,point,window):
    """Reject intervening walls, internal glazing and borrowed light."""
    if not sp._inside([origin,point],q['envelope']['boundary_polygon']):
        return False
    if any(household._interior([origin,point],poly) for key,poly in rooms.items() if key!=rid):
        return False
    for wall in q['envelope'].get('walls',[]):
        if wall.get('action')=='demolish':
            continue
        hit=geo._line_intersection(origin,point,wall['start'],wall['end'])
        if hit is None:
            continue
        # A window may sit on a continuous exterior wall centreline.
        a,b=geo.opening_span(window)
        tolerance=geo.SNAP+(wall.get('thickness_mm') or 0)/2
        axis=lv._normalize(lv._sub(wall['end'],wall['start']))
        if (abs(lv._cross(axis,lv._normalize(lv._sub(b,a))))>.08
                or lv._point_to_segment_dist(hit,a,b)>tolerance):
            return False
    for other in q['envelope'].get('openings',[]):
        if other is window or other.get('action')=='demolish':
            continue
        if geo._line_intersection(origin,point,*geo.opening_span(other)) is not None:
            return False
    return True


def _daylight(q):
    shell=q['envelope'].get('boundary_polygon')
    if not sp._polygon(shell):
        return _result(None,'缺少可用于区分内外窗的建筑轮廓。')
    windows=list(_exterior_windows(q,shell))
    if not windows:
        return _result(None,'未识别可核对的现有外窗，无法估计临窗条件。')
    rooms=case_studies._rooms(q)
    kinds=space_options.BED|space_options.SOFA|case_studies.DESK|sp._TABLE
    points=[p for p in q['placements'] if p.get('category') in kinds]
    high=[]
    missing=False
    for p in q['placements']:
        height=p.get('size_mm',{}).get('height') or p.get('height_mm')
        if not sp._number(height) or height<=0:
            missing=True
        elif height>=1800:  # same high-furniture classification as layout_validator
            high.append((p['id'],lv.build_placement_obb(p)))
    links=[]
    for p in points:
        if not household._placed(p,rooms):
            continue
        box=lv.build_placement_obb(p)
        origin=tuple(sum(t)/len(box) for t in zip(*box))
        best=None
        for op,a,b in windows:
            if op.get('room_id') and op['room_id']!=p['room_id']:
                continue
            # A diagonal ray through a gap at a room corner is insufficient.
            # The window must also face the room in facade projection.
            axis=lv._normalize(lv._sub(b,a))
            extent=[lv._dot(lv._sub(v,a),axis) for v in rooms[p['room_id']]]
            width=math.dist(a,b)
            if max(extent)<=0 or min(extent)>=width:
                continue
            # Sample three equal sections of the actual aperture. Distance
            # is measured to the window segment, not to the facade or room.
            seen=clear=0
            for f in (1/6,.5,5/6):
                if not min(extent)<=f*width<=max(extent):
                    continue
                sample=tuple(x+f*(y-x) for x,y in zip(a,b))
                if not _sightline(q,p['room_id'],rooms,origin,sample,op):
                    continue
                seen+=1
                if not any(key!=p['id'] and geo._clip_box(origin,sample,shape) is not None
                           for key,shape in high):
                    clear+=1
            if not seen:
                continue
            distance=lv._point_to_segment_dist(origin,a,b)
            score=100*width/(width+distance)*clear/3
            if best is None or score>best['score']:
                best=dict(item=p['id'],window=op['id'],distance_mm=round(distance,1),
                          width_mm=round(width,1),visible=clear,samples=3,score=score)
        if best:
            links.append(best)
    if not links:
        return _result(None,f'{len(windows)} 处现有外窗与主要停留点之间缺少可核对的直达关系。')
    avg=sum(r['distance_mm'] for r in links)/len(links)
    visible=sum(r['visible'] for r in links)
    evidence=(f'{len(links)}/{len(points)} 处停留点可核对直达外窗，平均距离 {avg/1000:.2f} m，'
              f'平面视线通畅 {visible}/{len(links)*3}，'+('家具高度待核，' if missing else '')+'仅作比较，不代表照度或日照。')
    # Include coverage in the denominator: losing the farther of two
    # traceable points must not improve the comparison.
    return _result(sum(r['score'] for r in links)/len(points),evidence,
                   links=links,points=len(points),linked=len(links),windows=len(windows),height_unknown=missing)


def measure(q,brief):
    """Use current validation results where available, without editing q."""
    q=q if isinstance(q,dict) else {}
    valid=q.get('validation') or {}
    try:
        if not valid.get('layout_hash') or valid['layout_hash']!=lv.compute_layout_hash(q):
            valid={}
    except case_studies.ERRORS:
        valid={}
    methods={'comfort':lambda:_comfort(q,valid),'space':lambda:_space(q),
             'storage':lambda:_storage(q,_request(brief)),'daylight':lambda:_daylight(q),
             'circulation':lambda:_circulation(q,valid)}
    labels=('使用面或场景','房间轮廓与家具占地','柜体尺寸与开合','现有外窗与停留点','路径与净宽')
    result={}
    meta=q.get('meta') or {}
    for (name,fn),label in zip(methods.items(),labels):
        if not isinstance(meta,dict) or meta.get('unit','mm')!='mm':
            result[name]=_result(None,'尺寸未统一为毫米，暂不可比。')
            continue
        try:
            result[name]=fn()
        except case_studies.ERRORS:
            result[name]=_result(None,label+'资料不完整，暂不可比。')
    return result
