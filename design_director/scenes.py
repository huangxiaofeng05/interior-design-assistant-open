"""Two-person trials on actual access routes. Only an explicit task can require a pass."""
from copy import deepcopy
from itertools import combinations
import re

import layout_validator as lv
import route_timing
import space_assignment as sa
import space_planner as sp
from . import usability
from .quantities import _matches

DIAMETER=500
SPEED=1000
DELAY=7
OUT='outside'
STATES=('clear','staggered','conflict','unknown')


def _number(v,limit):
    return type(v) in (int,float) and 0<v<=limit


def _person(a,b):
    return dict(start=a,end=b,diameter_mm=DIAMETER,speed_mm_s=SPEED)


def normalize(raw):
    if not isinstance(raw,list) or len(raw)>24:
        raise ValueError('多人场景须为不超过 24 项的清单')
    result=[]
    for item in raw:
        if not isinstance(item,dict) or set(item)-{'id','label','actors','level','max_delay_s','allow_staggered'}:
            raise ValueError('多人场景字段不合法')
        scene=dict(level='required',max_delay_s=DELAY,allow_staggered=False)
        scene.update(deepcopy(item))
        name=scene.get('id')
        label=scene.setdefault('label',name)
        if (not all(isinstance(v,str) and v.strip() and len(v)<=600 for v in (name,label))
                or name.startswith('auto:') or any(s['id']==name for s in result)
                or scene['level'] not in ('required','advisory') or type(scene['allow_staggered'])!=bool
                or type(scene['max_delay_s']) not in (int,float) or not 0<=scene['max_delay_s']<=60):
            raise ValueError('场景编号、等级或等候条件不合法')
        people=scene.get('actors')
        if not isinstance(people,list) or len(people)!=2:
            raise ValueError(name+' 需列出两人的起点、终点')
        for a in people:
            if (not isinstance(a,dict) or set(a)-{'start','end','diameter_mm','speed_mm_s'}
                    or not all(isinstance(a.get(k),str) and a[k].strip() and len(a[k])<=100 for k in ('start','end'))
                    or a['start']==a['end']==OUT
                    or not _number(a.setdefault('diameter_mm',DIAMETER),3000)
                    or not _number(a.setdefault('speed_mm_s',SPEED),10000)):
                raise ValueError(name+' 起终点、占位或速度不合法')
        result.append(scene)
    return result


def record_rule(req,raw):
    """Task book describes activities. The planner cannot supply motion evidence."""
    activity=raw.get('scene')
    if (not isinstance(activity,dict) or set(activity)!={'actors'}
            or not isinstance(activity['actors'],list)
            or any(not isinstance(a,dict) or set(a)!={'start','end'} for a in activity['actors'])):
        raise ValueError(req['id']+' 应填写两组起终点，不能预填分数、速度或通过结果')
    source=req['source']
    if req['priority']=='must' and not re.search(r'同时|两人|二人|相向|另一|互不|会车|并行',source):
        raise ValueError(req['id']+' 缺少同时使用的原话依据')
    if re.search(r'(禁止|不许|不要|无需|不能|不允许|不得|不需要).{0,6}(?:同时|两人|二人|会车|并行)',source):
        raise ValueError(req['id']+' 禁止或免除同时使用的条件不能转为正向双人动线')
    if re.search(r'占位|体宽|身宽|肩宽|直径|速度|步速|每秒|秒钟|毫米|厘米|公分|秒|(?:mm|cm|m/s)\b',source,re.I):
        raise ValueError(req['id']+' 明确指定的身体尺寸或速度不可按默认值证明，请单列为 unavailable')
    rule=dict(id=req['id'],label=req['text'],actors=activity['actors'],
              level='required' if req['priority']=='must' else 'advisory')
    req['scene']=normalize([rule])[0]


def apply_requirements(layout,reqs):
    constraints=layout.setdefault('constraints',{})
    rules=normalize(constraints.get('shared_scenarios',[]))
    for req in reqs:
        if req.get('scene') and req['priority']!='verify':
            rules=[r for r in rules if r['id']!=req['id']]+[deepcopy(req['scene'])]
    if rules:
        # Pin resolved selectors now. A later repair may add a new item whose
        # ID sorts first, but cannot silently replace an existing destination.
        items=sorted(layout.get('placements',[]),key=lambda p:p['id'])
        resolved=normalize(rules)
        for scene in resolved:
            _resolve(scene,items,keep_missing=True)
        constraints['shared_scenarios']=resolved


def _resolve(scene,items,*,keep_missing=False):
    for a in scene['actors']:
        for key in ('start','end'):
            ref=a[key]
            match=re.fullmatch(r'(bed|desk|sofa|wardrobe)#([1-9]\d{0,2})',ref)
            if match:
                # Advisory checks include all storage. Explicit requests use the real category.
                group=[p['id'] for p in items if _matches(p,match[1])]
                n=int(match[2])
                a[key]=group[n-1] if n<=len(group) else (ref if keep_missing else None)


def _activities(layout):
    kinds={k:[] for k in usability.DEFAULTS}
    items=sorted(layout.get('placements',[]),key=lambda p:p['id'])
    for p in items:
        kind=usability._kind(p)
        if kind:
            kinds[kind].append(p['id'])
    explicit=normalize(layout.get('constraints',{}).get('shared_scenarios',[]))
    for scene in explicit:
        _resolve(scene,items)
        yield scene
    if not layout.get('use_review'):
        return

    def test(key,label,a,b,c,d):
        return dict(id='auto:'+key,label=label,level='advisory',allow_staggered=False,
                    max_delay_s=DELAY,actors=[_person(a,b),_person(c,d)])
    beds=kinds['bed'][:3]
    for a,b in combinations(beds,2):
        yield test('cross-'+a+'-'+b,f'{a} 出门 · 另一人回到 {b}',a,OUT,OUT,b)
    for k,label in [('sofa','沙发'),('desk','书桌'),('wardrobe','柜前')]:
        for p in kinds[k][:1]:
            for bed in beds:
                if k=='sofa':
                    yield test('guest-'+p+'-'+bed,f'{bed} 出门 · 访客到沙发 {p}',bed,OUT,OUT,p)
                else:
                    yield test('stay-'+p+'-'+bed,f'{label} {p} 使用中 · 另一人到 {bed}',p,p,OUT,bed)
    for desk in kinds['desk'][:1]:
        for sofa in kinds['sofa'][:1]:
            yield test('work-'+desk+'-'+sofa,f'书桌 {desk} 使用中 · 访客到沙发 {sofa}',desk,desk,OUT,sofa)


def _route(layout,person,checks,extra):
    """Use a proved outside route or reroute when occupancies or endpoint pairs differ."""
    a,b=person['start'],person['end']
    width=person['diameter_mm']
    if a==b:
        pt=checks[a]['route']['end_mm']
        return [pt,pt],[],''
    reverse=b==OUT
    if reverse:
        a,b=b,a
    dest=checks[b]
    path=dest['route']
    if a==OUT and not extra and path['target_clear_width_mm']>=width:
        return (path['polyline'][::-1] if reverse else path['polyline'],
                path['via_openings'][::-1] if reverse else path['via_openings'],'')
    request=dict(id='scene',target_clear_width_mm=width,from_room=OUT,to_item_room=b,end_mm=path['end_mm'])
    if a!=OUT:
        origin=checks[a]
        request.update(from_room=origin['room_id'],start_mm=origin['route']['end_mm'])
        if dest['room_id']==origin['room_id']:
            poly=next(r['polygon'] for r in layout['rooms'] if r['id']==dest['room_id'])
            points=sp._route(layout,request,request['start_mm'],request['end_mm'],landing=poly)
            return points,[],'' if points else '房间内两处使用侧之间未找到可走路线'
    route,error=sa.route_to_room(layout,request,use_landing=True)
    if not route or (error:=sa.route_evidence(layout,route)):
        return None,[],error
    return (route['polyline'][::-1] if reverse else route['polyline'],
            route['via_openings'][::-1] if reverse else route['via_openings'],'')


def _detour(layout,actors,checks):
    """Replan around a conservative square enclosing the stationary occupant."""
    index=next(i for i,a in enumerate(actors) if a['stationary'])
    if actors[1-index]['stationary']:
        return
    fixed=actors[index]
    x,y=fixed['polyline'][0]
    d=fixed['diameter_mm']
    block=dict(id='@occupant',category='occupancy',origin_mm=[x-d/2,y-d/2],
               size_mm=dict(width=d,depth=d),rotation_deg=0)
    other=dict(layout,placements=layout['placements']+[block])
    poly,via,_=_route(other,actors[1-index],checks,True)
    if poly:
        trial=actors.copy()
        trial[1-index]=dict(actors[1-index],polyline=poly,via_openings=via)
        return trial


def _extension_conflict(people,refs,checks):
    opened={x:checks[x]['extension_polygon'] for x in refs if checks[x].get('extension_polygon')}
    for x,y in combinations(opened,2):
        if sp._collides(opened[x],opened[y]):
            return x+' 与 '+y+' 同时开启时伸出范围重叠'
    for a in people:
        for x in (a['start'],a['end']):
            if x==OUT:
                continue
            point=checks[x]['route']['end_mm']
            for y,poly in opened.items():
                if lv.point_in_polygon(point,poly) or any(
                        lv._point_to_segment_dist(point,u,v)+1e-6<a['diameter_mm']/2 for u,v in lv._polygon_edges(poly)):
                    return x+' 使用者与 '+y+' 伸出范围冲突'


def _check(layout,scene,checks):
    people=scene.pop('actors')
    refs=list(dict.fromkeys(x for a in people for x in (a['start'],a['end']) if x and x!=OUT))
    result=dict(scene,objects=refs,requests=people,status='unknown')
    if any(a['start']==a['end']==OUT for a in people):
        return dict(result,reason='入口不得兼作家具编号或驻留位置')
    if any(not a['start'] or not a['end'] for a in people):
        return dict(result,reason='任务引用的家具未落位，无法核对两人路线')
    extra=any(checks.get(x,{}).get('extension_polygon') for x in refs)
    for x in refs:
        c=checks.get(x)
        if not c or c['status']=='unknown':
            return dict(result,reason=x+' '+(c['reason'] if c else '没有可验证的使用侧'))
        if c['status']!='pass':
            return dict(result,status='conflict',reason=x+' '+c['reason'])
        if c.get('extension_polygon'):
            layout=usability.with_extension(layout,c,c,c)
    if extra:
        problem=_extension_conflict(people,refs,checks)
        if problem:
            return dict(result,status='conflict',reason=problem)
    actors=[]
    for key,a in zip(('A','B'),people):
        if any(x!=OUT and a['diameter_mm']>checks[x]['approach_mm'] for x in (a['start'],a['end'])):
            return dict(result,reason=key+' 占位超过使用侧已验证宽度，需按更大宽度重算落点')
        poly,via,error=_route(layout,a,checks,extra)
        if not poly:
            return dict(result,status='conflict',reason=key+' '+error)
        actors.append(dict(a,id=key,polyline=poly,via_openings=via,stationary=a['start']==a['end']))
    try:
        timing=route_timing.evaluate(actors,scene['max_delay_s'])
        if timing['status']=='conflict' and any(a['stationary'] for a in actors):
            trial=_detour(layout,actors,checks)
            if trial:
                other=route_timing.evaluate(trial,scene['max_delay_s'])
                if other['status']=='clear':
                    result['detour']=dict(original=timing['baseline'],actors=actors)
                    actors,timing=trial,other
    except ValueError as exc:
        return dict(result,reason='路线无法核算。'+str(exc))
    result.update(timing,actors=actors)
    state=timing['status']
    if result.get('detour'):
        reason=f"原路线最近 {result['detour']['original']['minimum_mm']:.1f} mm，已绕开驻留者并复测"
    elif state=='clear':
        reason='两人最小中心距满足试算条件'
    elif state=='staggered':
        i=0 if timing['delay_s'][0] else 1
        reason=f"同时出发会相遇，{actors[i]['id']} 延后约 {timing['delay_s'][i]:.3f} 秒可避让"
    elif any(a['stationary'] for a in actors):
        reason='有人持续占用使用侧，另一人沿本路线经过时距离不足'
    elif not timing['search_complete']:
        reason='同时出发距离不足，错峰搜索未完成'
    else:
        reason=f"沿本路线同时出发距离不足，{scene['max_delay_s']:g} 秒内未找到错峰解"
    return dict(result,reason=reason)


def assess(layout):
    checks={}
    for row in layout.get('use_review',{}).get('checks',[]):
        # Multiple sides are evaluated individually by usability. Use the first proved side.
        if checks.get(row['id'],{}).get('status')!='pass':
            checks[row['id']]=row
    rows=[_check(layout,scene,checks) for scene in _activities(layout)]
    stats=dict(total=len(rows),**{k:sum(c['status']==k for c in rows) for k in STATES})
    return dict(before=stats.copy(),after=stats,checks=rows,initial=[],transfer=None)


def passed(c):
    return c['status']=='clear' or (c['status']=='staggered' and c['allow_staggered'])


def conflicts(review):
    return [dict(code='SHARED_SCENE_REQUIRED',owner='空间规划师',severity='error',overlap_mm=0,
                 objects=c['objects'],hint=c['id']+' '+c['label']+'。'+c['reason'])
            for c in review.get('checks',[]) if c['level']=='required' and not passed(c)]


def penalty(review):
    """Cap the trial deduction at three points. Missing evidence never improves the score."""
    s=review.get('after',{})
    if not s.get('total'):
        return 0
    return round((s['staggered']+3*(s['unknown']+s['conflict']))/s['total'],3)


def compact(review):
    if not review:
        return None
    rows=[]
    for c in review['checks']:
        row={k:c[k] for k in ('id','label','level','status','reason','minimum_mm','required_mm',
                              'delay_s','time_s','duration_s','allow_staggered','objects') if k in c}
        if c.get('baseline'):
            row['baseline']={k:c['baseline'][k] for k in ('time_s','minimum_mm')}
            row['actor_ids']=c['actor_ids']
            row['actors']=[{k:a[k] for k in ('id','start','end','stationary')} for a in c['actors']]
        rows.append(row)
    transfer=review.get('transfer')
    return dict(before=review['before'],after=review['after'],checks=rows,
                transfer={k:transfer[k] for k in ('from_candidate','items','reason')} if transfer else None)


def for_model(layout):
    """Retain the measured result, avoid sending alternate geometries to the renderer."""
    review=layout.get('scene_review')
    if not review:
        return layout
    return dict(layout,scene_review=compact(review))


def for_workbench(layout):
    """One passive base per layout and measured trajectories, no pre-rendered frames."""
    import use_diagram
    review=layout.get('scene_review')
    data=compact(review)
    if not data or not layout.get('use_review'):
        return data
    for row,source in zip(data['checks'],review['checks']):
        if source.get('actors'):
            row['motion']=dict(actors=source['actors'],baseline=source['baseline'])
            if source.get('detour'):
                row['motion']['detour']=source['detour']
            polys=[c['extension_polygon'] for c in layout['use_review']['checks']
                   if c['id'] in source['objects'] and c.get('extension_polygon')]
            if polys:
                row['motion']['extensions']=polys
    if any('motion' in c for c in data['checks']):
        data['diagram']=dict(base=use_diagram.uri(layout,scene=True),view_box=use_diagram.view_box(layout))
    return data
