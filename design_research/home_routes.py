"""Three concurrent walks on one clock. Timing defaults are design assumptions."""
from itertools import combinations, product
from functools import lru_cache
import route_timing
import layout_validator as lv
import space_assignment as sa
import space_planner as sp
from design_director import scenes, usability

STEP = .25
PAIRS = tuple(combinations(range(3), 2))


def schedule(actors):
    """Delays on a finite grid, exact closest approach along each timed segment."""
    if len(actors)!=3 or len({a['id'] for a in actors})!=3:
        raise ValueError('三条行程需要不同人员编号')
    paths=[route_timing._legs(a,scenes.DELAY) for a in actors]
    required={(i,j):(actors[i]['diameter_mm']+actors[j]['diameter_mm'])/2 for i,j in PAIRS}

    @lru_cache(None)
    def gap(i,j,difference):
        # Both actors wait at their own starts, then stay at their destinations.
        # A common delay only extends the initial constant separation.
        delays=[max(0,-difference)*STEP,max(0,difference)*STEP]
        hit,_=route_timing._scan((paths[i],paths[j]),delays)
        return hit[0]-required[i,j]

    def measure(ticks):
        delays=[t*STEP for t in ticks]
        checks=[]
        for i,j in PAIRS:
            hit,_=route_timing._scan((paths[i],paths[j]),[delays[i],delays[j]])
            checks.append(dict(pair=[actors[i]['id'],actors[j]['id']],minimum_mm=round(hit[0],2),
                               required_mm=required[i,j],time_s=round(hit[1],4),positions=hit[2]))
        return dict(delay_s=delays,checks=checks,minimum_mm=min(r['minimum_mm'] for r in checks),
                    duration_s=round(max(p[-1].start+d for p,d in zip(paths,delays)),3))

    baseline=measure((0,0,0))
    for last in range(int(scenes.DELAY/STEP)+1):
        # A feasible schedule can always start with at least one departure at t=0.
        # Only one free departure once the earliest and latest are chosen.
        choices={tuple(t if i==k else last if i==j else 0 for i in range(3))
                 for j,k in product(range(3),repeat=2) if k!=j for t in range(last+1)}
        for ticks in sorted(choices,key=lambda t:(sum(t),t)):
            if all(gap(i,j,ticks[j]-ticks[i])>=-1e-6 for i,j in PAIRS):
                return dict(mode='staggered' if last else 'clear',baseline=baseline,
                            planned=measure(ticks),actors=actors)
    return dict(mode='unresolved',baseline=baseline,planned=None,actors=actors)


def _walk(q,checks,a,b,key):
    for ident in (a,b):
        if ident==scenes.OUT:
            continue
        check=checks.get(ident)
        if (not check or check.get('status')!='pass' or not check.get('route')
                or (check.get('approach_mm') or 0)<scenes.DIAMETER or check.get('extension_polygon')):
            raise ValueError(ident+' 的到达条件或开启范围需要单独核对。')
    person=scenes._person(a,b)
    poly,via,_=scenes._route(q,person,checks,False)
    if not poly:
        raise ValueError('未找到有连续通行依据的路线。')
    return dict(person,id=key,polyline=poly,via_openings=via)


def _with_turn(q,checks,paths):
    """Try a direct, orthogonal approach to the same bedroom door, no loops."""
    original=schedule(paths)
    if original['planned']:
        return original
    for i,p in enumerate(paths):
        if scenes.OUT in (p['start'],p['end']) or not p['via_openings']:
            continue
        room=checks[p['start']]['room_id']
        poly=next(r['polygon'] for r in q['rooms'] if r['id']==room)
        start,end=p['polyline'][:2]
        if min(abs(a-b) for a,b in zip(start,end))<1:
            continue
        aperture=next(o for o in q['envelope']['openings'] if o['id']==p['via_openings'][0])
        if lv._point_to_segment_dist(end,aperture['start'],aperture['end'])>1:
            # The planner can use a hinge/latch span rather than the wall centreline.
            span=sa._network(q)[0].get(aperture['id'])
            if not span or lv._point_to_segment_dist(end,*span)>1:
                continue
        dx,dy=lv._sub(aperture['start'],aperture['end'])
        normal=1 if abs(dx)>abs(dy) else 0
        u,v=list(start),list(end)
        u[normal]=v[normal]=(start[normal]+end[normal])/2
        if not all(lv.point_in_polygon(x,poly) for x in (u,v)):
            continue
        route=dict(id='three',target_clear_width_mm=p['diameter_mm'],from_room=room,
                   to_item_room=p['end'],via_openings=p['via_openings'],
                   polyline=[start,u,v,*p['polyline'][1:]])
        # Walk the threshold segment in reverse so the planner can enter the room.
        if any(len(sp._route(q,route,a,b,landing=poly) or [])!=2
               for a,b in ((start,u),(u,v),(end,v))) or sa.route_evidence(q,route):
            continue
        trial=paths.copy()
        trial[i]=dict(p,polyline=route['polyline'])
        result=schedule(trial)
        if result['planned']:
            result['alternative']=dict(actor=p['id'],original=p['polyline'],door=aperture['id'])
            return result
    return original


def review(q):
    items=sorted(q.get('placements',[]),key=lambda p:p['id'])
    beds=[]
    rooms=set()
    for p in items:
        if usability._kind(p)=='bed' and p.get('room_id') and p['room_id'] not in rooms:
            beds.append(p['id'])
            rooms.add(p['room_id'])
    sofa=next((p['id'] for p in items if usability._kind(p)=='sofa'),None)
    checks={}
    for row in (q.get('use_review') or {}).get('checks',[]):
        if row.get('status')=='pass':
            checks.setdefault(row['id'],row)
    rows=[]
    if len(beds)>=3 and sofa:
        for i in range(3):
            a,b,c=(beds[(i+j)%3] for j in range(3))
            row=dict(id='rush-'+a+'-'+b+'-'+c,items=[a,b,c,sofa],
                     title=f'{a} 出门、回到 {b}、{c} 去客厅 {sofa}',status='unknown',mode='unknown')
            rows.append(row)
            try:
                paths=[_walk(q,checks,u,v,key) for u,v,key in
                       [(a,scenes.OUT,'A'),(scenes.OUT,b,'B'),(c,sofa,'C')]]
                data=_with_turn(q,checks,paths)
            except (ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
                row['detail']=str(exc) if isinstance(exc,ValueError) else '现有资料不足以复核三条路线。'
                continue
            row.update(data)
            plan=data['planned']
            row['status']='pass' if data['mode']=='clear' else 'risk'
            detail=f"同时出发时，最小中心距 {data['baseline']['minimum_mm']:g} mm。"
            if data.get('alternative'):
                detail=f"{c} 沿床侧转向原门洞 {data['alternative']['door']}。"+detail
            if plan and data['mode']=='staggered':
                labels=[a+' 出门','回 '+b,c+' 去客厅']
                moves=[label+f' 晚 {delay:g} 秒出发' for label,delay in zip(labels,plan['delay_s']) if delay]
                detail+='、'.join(moves)+f"后，最小中心距 {plan['minimum_mm']:g} mm。"
            elif not plan:
                detail+='在本次试算时间范围和步长内未找到可用安排。'
            row['detail']=detail
    count=lambda k:sum(c['mode']==k for c in rows)
    summary=(f"三人同时试算 {len(rows)} 组，直接通过 {count('clear')} 组，"
             f"可错峰 {count('staggered')} 组，未解 {count('unresolved')} 组，待核 {count('unknown')} 组。"
             if rows else '三人试算需有三个独立床位房间和客厅沙发。')
    return dict(summary=summary,checks=rows,
                basis=f'按三间卧室和一处沙发假设三人活动。每人占位直径 {scenes.DIAMETER} mm、步速 {scenes.SPEED} mm/s，'
                      f'从 0 至 {scenes.DELAY} 秒按 {STEP} 秒试排出发时间，连续核对三对人员间距。'
                      '出发前在起点等候，到达后停留。仅供方案比较。')
