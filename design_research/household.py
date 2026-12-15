"""Read-only household diagnostics on a specific furnished layout.

Report placement and route evidence, not acoustic, illumination or legal claims.
Unknown evidence earns no points. The score is only a relative design preference.
"""
from collections import defaultdict
import math

import geometry_reviewer as geo
import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director.usability import spec
from .case_studies import DESK, ERRORS, WINDOW_SNAP_MM, windows
from .space_options import BED, SOFA


def _placed(item,rooms):
    """Do not reuse the old room assignment after a furniture move."""
    try:
        poly=rooms.get(item.get('room_id'))
        return bool(poly and sp._point(item.get('origin_mm')) and
                    all(sp._number(item['size_mm'][k]) and item['size_mm'][k]>0 for k in ('width','depth'))
                    and sp._number(item.get('rotation_deg',0)) and sp._inside(lv.build_placement_obb(item),poly))
    except ERRORS:
        return False


def _outer(span,shell):
    """Same line-match tolerance as the room-window association."""
    _,a,b=span
    mid=tuple((x+y)/2 for x,y in zip(a,b))
    direction=lv._normalize(lv._sub(b,a))
    for u,v in lv._polygon_edges(shell):
        if math.dist(u,v)<1:
            continue
        axis=lv._normalize(lv._sub(v,u))
        if (abs(lv._cross(direction,axis))<=.08 and
                0<=lv._dot(lv._sub(mid,u),axis)<=math.dist(u,v) and
                lv._point_to_segment_dist(mid,u,v)<=WINDOW_SNAP_MM):
            return True
    return False


def _daylight(layout,items,valid):
    shell=layout.get('envelope',{}).get('boundary_polygon')
    if not items or not all(p['id'] in valid for p in items):
        return None,None,{}
    light=windows(layout)
    if not light:
        return None,None,{}
    links={}
    for p in items:
        candidates=light.get(p['room_id'],[])
        links[p['id']]=dict(glazing=[w[0] for w in candidates],
                            exterior=[w[0] for w in candidates if sp._polygon(shell) and _outer(w,shell)])
    count=sum(bool(v['glazing']) for v in links.values())
    direct=sum(bool(v['exterior']) for v in links.values()) if sp._polygon(shell) else None
    return direct,count,links


def _interior(points,poly):
    """Positive length inside a possibly concave room. A flush segment or corner is not entry."""
    bounds=sp._bbox(poly)
    for a,b in zip(points,points[1:]):
        if math.dist(a,b)<=geo.EPS or not sp._near(bounds,sp._bbox([a,b])):
            continue
        # Split at every boundary intersection. The two-point polygon just tests
        # the same edge in both directions; never close the whole walking path.
        for pt in lv.polygon_edge_samples([a,b],poly):
            if lv.point_in_polygon(pt,poly) and all(
                    lv._point_to_segment_dist(pt,c,d)>geo.EPS for c,d in lv._polygon_edges(poly)):
                return True
    return False


def _key(points):
    """One trace per physical route, including when replayed in reverse."""
    path=[]
    for p in points:
        q=tuple(p)
        if path and math.dist(q,path[-1])<=geo.EPS:
            continue
        if len(path)>1 and lv._point_to_segment_dist(path[-1],path[-2],q)<=geo.EPS:
            path.pop()
        path.append(q)
    return min(tuple(path),tuple(reversed(path)))


def _current_approach(layout,item,check,route):
    """Check the goal and footprint still correspond to this pose, including after repair."""
    try:
        rule=spec(item)
        if not rule or rule['approach_mm']!=route.get('target_clear_width_mm'):
            return False
        end=route['polyline'][-1]
        if not any(z['side']==check.get('side') and not z['blockers'] and
                   any(math.dist(end,goal)<geo.EPS for goal in z['goals'])
                   for z in use_zone.inspect_item(layout,item,rule)):
            return False
        solids=((oid,poly) for oid,poly,_ in sp._obstacles(layout,layout['placements'],traffic=True))
        return not geo.route_blocker(dict(route,id=item['id']),list(solids))
    except ERRORS:
        return False


def _routes(layout,placed):
    """Keep source IDs for each distinct path. Only checked bed-side access counts for elders."""
    checks=(layout.get('use_review') or {}).get('checks',[])
    routes={}
    lengths=defaultdict(list)
    missing=bool(layout.get('unresolved_routes'))
    for r in layout.get('circulation',[]):
        if geo.route_issue(r) or sa.route_evidence(layout,r):
            missing=True
            continue
        routes.setdefault(_key(r['polyline']),r['id'])
    for c in checks:
        if c.get('status')!='pass':
            missing=True
            continue
        p=placed.get(c['id'])
        route=dict(c.get('route') or {},from_room='outside',to_item_room=c['id'])
        zone=c.get('polygon')
        if (not p or c.get('room_id')!=p['room_id'] or geo.route_issue(route)
                or not sp._polygon(zone) or not lv.point_in_polygon(route['polyline'][-1],zone)
                or sa.route_evidence(layout,route)):
            missing=True
            continue
        pts=route['polyline']
        if p.get('category') in BED and p.get('resident')=='elder':
            if not _current_approach(layout,p,c,route):
                missing=True
                continue
            lengths[p['id']].append(round(sum(math.dist(a,b) for a,b in zip(pts,pts[1:]))))
        routes.setdefault(_key(pts),c['id'])
    for c in (layout.get('scene_review') or {}).get('checks',[]):
        for actor in c.get('actors',[]):
            if actor.get('stationary') or geo.route_issue(actor):
                continue
            routes.setdefault(_key(actor['polyline']),c['id']+'/'+actor['id'])
    return routes,{k:min(v) for k,v in lengths.items()},missing


def _privacy(rooms,beds,placed,paths,missing):
    """Count each distinct route and unrelated sleeping-room pair just once."""
    if not beds or not paths or any(p['id'] not in placed for p in beds):
        return None,[]
    sleep=sorted({p['room_id'] for p in beds})
    hits=[]
    for points,label in paths.items():
        for rid in sleep:
            poly=rooms[rid]
            if lv.point_in_polygon(points[0],poly) or lv.point_in_polygon(points[-1],poly):
                continue
            if _interior(points,poly):
                hits.append(dict(route=label,room=rid))
    return (len(hits) if hits or not missing else None),hits


def diagnose(layout,targets):
    """Measure the final proposal; never infer resident roles from bed size or room name."""
    goals=set(targets or [])
    rooms={r['id']:r['polygon'] for r in layout.get('rooms',[]) if sp._polygon(r.get('polygon'))}
    items=layout.get('placements',[])
    placed={p['id']:p for p in items if _placed(p,rooms)}
    groups=items+list(layout.get('unplaced_items',[]))
    beds=[p for p in groups if p.get('category') in BED]
    desks=[p for p in groups if p.get('category') in DESK]
    elders=[p for p in beds if p.get('resident')=='elder']
    children=[p for p in beds if p.get('resident')=='child']
    learning=[p for p in desks if p.get('resident')=='child']
    office=[p for p in desks if p.get('resident')!='child']
    guests=[p for p in groups if p.get('category') in SOFA]
    dining=[p for p in groups if p.get('category') in sp._TABLE]

    def location(group):
        return {p['room_id'] for p in group} if group and all(p['id'] in placed for p in group) else None

    study=work=together=None
    if location(children) and location(learning):
        study=location(children)==location(learning)
    if location(office) and location(guests) and (not dining or location(dining)):
        work=location(office).isdisjoint(location(guests+dining))
    if location(guests) and location(dining):
        together=not location(guests).isdisjoint(location(dining))

    daylight,glazing,links=_daylight(layout,beds+desks,placed)
    paths,lengths,missing=_routes(layout,placed)
    elder=max(lengths.values()) if elders and all(p['id'] in lengths for p in elders) else None
    crossings,hits=_privacy(rooms,beds,placed,paths,missing)
    total=len(beds+desks)
    metrics=dict(elder_mm=elder,elder_paths=lengths,study=study,work=work,together=together,
                 apart=None if together is None else not together,
                 daylight=daylight,glazing=glazing,daylight_total=total,window_links=links,
                 sleep_crossings=crossings,sleep_routes=len(paths),crossings=hits)
    findings=[]
    weights={}
    scores={}

    def add(code,label,value,detail,objects,level=None):
        weights[code]=2 if code in goals else 1
        if value is not None:
            scores[code]=value*weights[code]
        findings.append(dict(code=code,label=label,detail=detail,objects=list(dict.fromkeys(objects)),
                        level=level or ('unknown' if value is None else 'ok' if value else 'risk')))

    def ids(group):
        return [p['id'] for p in group]

    if elders or 'elder' in goals:
        shell=layout.get('envelope',{}).get('boundary_polygon')
        # Use the dwelling diagonal as an internal scale, not a universal distance limit.
        value=None
        if elder is not None and sp._polygon(shell):
            x,y,r,t=sp._bbox(shell)
            scale=math.hypot(r-x,t-y)
            value=scale/(scale+elder)
        detail=('入口至长辈床使用侧最长约 '+str(elder)+' mm，按已核折线比较。' if elder is not None else
                '长辈床位缺少已核的入口到床侧路径。' if elders else '未指定长辈床位，无法比较步行距离。')
        add('elder','长辈步行',value,detail,ids(elders))
    if 'study' in goals or children or learning:
        detail={True:'学习桌与儿童床在同一区域。',False:'学习桌与儿童床未一一同区，核对孩子的学习路线。',
                None:'儿童床、学习桌或使用者归属待核。'}[study]
        add('study','孩子学习',study,detail,ids(children+learning))
    if 'work' in goals or (office and guests):
        detail={True:'工作桌与客餐活动分区，围合和隔声待核。',False:'工作桌与客餐活动同区，来客时可能打扰办公。',
                None:'缺少已定位的工作桌或会客区。'}[work]
        add('work','办公与会客',work,detail,ids(office+guests+dining))
    if len(goals & {'apart','together'})==1:
        key='apart' if 'apart' in goals else 'together'
        value=None if together is None else together==(key=='together')
        add(key,'客餐关系',value,{True:'客餐同区。',False:'客餐分区。',None:'客厅或餐厅位置待核。'}[together],
            ids(guests+dining))

    if total or 'daylight' in goals:
        detail=('床和书桌共 '+str(total)+' 件，'+str(glazing)+' 件所在分区可关联窗段，'
                +str(daylight)+' 件匹配外轮廓窗段。实际照度与遮挡待核。'
                if daylight is not None else '床桌、户型外轮廓或相邻窗段资料不足，无法核实采光条件。')
        # Separate the existence of adjacent glazing from the stronger exterior evidence.
        add('daylight','外窗线索',(glazing+daylight)/(2*total) if daylight is not None else None,detail,
            ids(beds+desks)+[w for link in links.values() for w in link['glazing']],
            'risk' if daylight is not None and daylight<total else None)
    if beds or 'quiet' in goals:
        detail=('缺少可用路线或睡眠区依据，无法排除穿行。' if crossings is None else
                f'已核 {len(paths)} 条不同路线，穿过非起终点睡眠区 {crossings} 处。')
        if hits:
            detail+='涉及 '+'、'.join(h['route']+' 经过 '+h['room'] for h in hits[:4])+'。'
        if missing and hits:
            detail+='尚有未完成的路径，实际穿行可能更多。'
        add('quiet','睡眠区穿行',None if crossings is None or missing else 1/(1+crossings),detail,
            [v for hit in hits for v in hit.values()] or ids(beds),'risk' if crossings else None)
    full=sum(weights.values())
    coverage=sum(weights[k] for k in scores)/full if full else 0
    return dict(metrics=metrics,findings=findings,score=round(100*sum(scores.values())/full,2) if scores else None,
                coverage=round(coverage,4))
