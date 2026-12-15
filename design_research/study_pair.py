"""Read-only, local desk and chair geometry in mm. No route or approval override.

Optional brief.study_pairs entries identify desk_id and chair_id. Supply
chair_front_axis (chair-local), pullback_mm from the drawn position, and
seated_width_mm / seated_depth_mm for the joint person-and-chair envelope.
Width runs along the desktop, centred on the chair. Depth starts at the
desk edge and grows into the room. The fully pulled chair and the occupied
position are independent checks. No body dimension or pull is defaulted.
"""
import math

import geometry_reviewer as geo
import layout_validator as lv
import space_planner as sp
import use_zone
from .case_studies import DESK, ERRORS


CHAIRS = {'desk_chair','office_chair','书椅','办公椅'}
EPS = geo.EPS


def _row(ids,detail,**extra):
    return dict(id='study:'+':'.join(ids),title='书桌与书椅 · 收椅和落座',items=ids,
                status='unknown',detail=detail,actual_mm=None,target_mm=None,**extra)


def _partner(desk,items,records):
    """A declared link wins. Do not guess the nearest seat or reuse it twice."""
    rid = desk.get('room_id')
    gid = desk.get('group_id')
    matches = [r for r in records if r.get('desk_id') == desk['id']]
    if len(matches)>1 or not rid:
        return None
    data = matches[0] if matches else {}
    if matches:
        candidate = items.get(data.get('chair_id'))
        if not candidate or candidate['category'] not in CHAIRS | {'chair','椅子'}:
            return None
        if candidate.get('room_id')!=rid or gid!=candidate.get('group_id'):
            return None
        if sum(r.get('chair_id')==candidate['id'] for r in records)!=1:
            return None
        return candidate,data,'指定编号'
    local = [p for p in items.values() if p.get('room_id')==rid and p.get('group_id')==gid]
    chairs = [p for p in local if p['category'] in CHAIRS or gid and p['category'] in ('chair','椅子')]
    if (len(chairs)!=1 or sum(p['category'] in DESK for p in local)!=1
            or any(r.get('chair_id')==chairs[0]['id'] for r in records)
            or gid and any(p['category'] in sp._TABLE for p in local)):
        return None
    return chairs[0],data,'同组' if gid else '同室唯一书桌与书椅'


def _frame(item,side):
    poly = lv.build_placement_obb(item)
    i,j = use_zone._EDGES[side]
    a,b = poly[i],poly[j]
    tangent = lv._normalize(lv._sub(b,a))
    return a,tangent,(-tangent[1],tangent[0]),math.dist(a,b)


def _region(q,seat,context):
    """Use continuous polygons, including concave room limits and actual swing arcs."""
    shell,rooms,static,doors = context
    rid = seat['room_id']
    room = rooms[rid]
    obstacles = list(static)
    for p in q['placements']:
        if p['id'] == seat['id']:
            continue
        use_zone._check_item(p)
        shape = sp._footprint(p)
        obstacles.append((p['id'],shape,sp._bbox(shape)))
    for op,a,b in sp._doors(q):
        obstacles.append((op['id'],[a,b],sp._bbox([a,b])))
    paths = []
    for path in q.get('circulation',[]):
        if geo.route_issue(path):
            raise ValueError
        width = path.get('target_clear_width_mm') or q.get('constraints',{}).get('min_passage_width_mm')
        radius = width/2 if geo.number(width) and width>0 else 0
        points = path['polyline']
        paths.extend((path['id'],a,b,radius,sp._bbox([a,b])) for a,b in zip(points,points[1:]))

    def blockers(poly):
        bounds = sp._bbox(poly)
        hits = []
        for ident,limit in (('BOUNDARY',shell),(rid,room)):
            if not use_zone._within(poly,bounds,limit):
                hits.append(ident)
        for ident,shape,box in obstacles:
            if sp._near(bounds,box) and sp._collides(poly,shape):
                hits.append(ident)
        for ident,sector,box in doors:
            if sp._near(bounds,box) and use_zone._swing_overlap(poly,sector):
                hits.append(ident)
        for ident,a,b,radius,box in paths:
            if sp._near(bounds,box,radius) and (geo._clip_box(a,b,poly) is not None
                    or radius and any(not sp._edge_clear(a,b,c,d,radius) for c,d in lv._polygon_edges(poly))):
                hits.append(ident)
        return list(dict.fromkeys(hits))

    l,b,r,t = room[1]
    return blockers,math.hypot(r-l,t-b)+1


def _state(poly,blocks):
    return dict(polygon_mm=[[round(n,4) for n in pt] for pt in poly],blockers=blocks)


def _inspect(q,desk,chair,data,basis,context):
    did,cid = desk['id'],chair['id']
    row = _row([did,cid],'',pair_basis=basis,room_id=desk['room_id'])
    # Validate the current body alone, before considering any movement request.
    use_zone._check_item(dict(chair,pullback_mm=None))
    blockers,upper = _region(q,chair,context)
    seat = lv.build_placement_obb(chair)
    desk_body = lv.build_placement_obb(desk)
    initial = list(dict.fromkeys(blockers(seat)+[k for k in blockers(desk_body) if k!=did]))
    states = dict(stowed=_state(seat,initial),sweep=None,seated=None)
    row['states'] = states
    if initial:
        return dict(row,status='risk',blockers=initial,
                    detail='收椅时桌椅与 '+'、'.join(initial)+' 的平面范围冲突，需核实桌下净空及周边占位。')
    sides = (desk.get('use_space') or {}).get('sides') or []
    side = str(desk.get('front_axis') or (sides[0] if len(sides)==1 else '')).lower()
    if side not in use_zone._EDGES or sides and side not in sides:
        return dict(row,detail='书桌使用方向缺失或相互矛盾，无法确定退椅方向。')
    origin,u,n,span = _frame(desk,side)
    local = [(lv._dot(v,u),lv._dot(v,n)) for v in (lv._sub(p,origin) for p in seat)]
    left,gap,right,back = sp._bbox(local)
    center = (left+right)/2
    if gap < -EPS or not 0 < center < span:
        return dict(row,status='risk',detail='书椅中心未对准桌前使用边，需先核实配组和位置。')
    if abs((right-left)*(back-gap)-lv.polygon_area(seat)) > .001:
        return dict(row,detail='椅子斜放，直线后移不能代表旋转退椅，需补充实际轨迹。')
    row['desk_front_axis'] = side
    row['gap_mm'] = round(max(0,gap),1)
    row['axis'] = [round(v,8) for v in n]

    def rect(a,b,start,end):
        return [[origin[k]+u[k]*x+n[k]*y for k in (0,1)]
                for x,y in ((a,start),(b,start),(b,end),(a,end))]

    def swept(distance):
        # Nested rectangles represent the complete linear sweep, not just the end pose.
        return rect(left,right,gap,back+distance)

    lo,hi = 0,upper
    while hi-lo > .0001:
        mid = (lo+hi)/2
        if blockers(swept(mid)):
            hi = mid
        else:
            lo = mid
    row.update(actual_mm=round(lo,1),limiting=blockers(swept(hi)))
    missing,risks,hits = [],[],[]
    axis = str(data.get('chair_front_axis') or chair.get('front_axis') or '').lower()
    row['chair_front_axis'] = axis if axis in use_zone._EDGES else None
    if axis not in use_zone._EDGES:
        missing.append('书椅朝向')
    elif chair.get('front_axis') and str(chair['front_axis']).lower()!=axis:
        missing.append('一致的书椅朝向')
    elif lv._dot(n,_frame(chair,axis)[2]) > -1+EPS:
        risks.append('椅子未正对书桌')

    def dimension(key,label):
        value = data.get(key,chair.get(key))
        if (not geo.number(value,100000) or value<=EPS
                or key in data and chair.get(key) is not None and value!=chair[key]):
            missing.append(label)
            return None
        return value

    pull = dimension('pullback_mm','退椅距离')
    width = dimension('seated_width_mm','就座总宽')
    depth = dimension('seated_depth_mm','就座总进深')
    row['seated_width_mm'],row['seated_depth_mm'] = width,depth
    row['target_mm'] = pull
    if pull:
        sweep = swept(pull)
        stops = blockers(sweep)
        states['sweep'] = _state(sweep,stops)
        states['sweep']['end_mm'] = _state(rect(left,right,gap+pull,back+pull),[])['polygon_mm']
        if stops:
            hits.extend(stops)
            risks.append('退椅扫掠受阻于 '+'、'.join(stops))
        if chair.get('fixed') or chair.get('anchored') or chair.get('movable') is False:
            risks.append('固定座椅无法按指定距离后移')
    if width and depth:
        if width+EPS < right-left or depth+EPS < back:
            missing.append('能容纳椅身的就座尺寸')
        else:
            occupied = rect(center-width/2,center+width/2,0,depth)
            stops = blockers(occupied)
            states['seated'] = _state(occupied,stops)
            if stops:
                hits.extend(stops)
                risks.append('就座占位受阻于 '+'、'.join(stops))
    # A hinge alone does not prove which side of the opening remains available.
    known = {oid for oid,_,_ in context[3]}
    for op,hinge,latch in sp._doors(q):
        if op.get('type')!='door' or op['id'] in known:
            continue
        radius = math.dist(hinge,latch)+(op.get('leaf_thickness_mm') or 0)/2
        polys = [desk_body]+[v['polygon_mm'] for v in states.values() if v]
        if any(lv.point_in_polygon(hinge,poly) or
               min(lv._point_to_segment_dist(hinge,a,b) for a,b in lv._polygon_edges(poly)) < radius
               for poly in polys):
            missing.append(op['id']+' 门扇开启范围')
    previous = (q.get('validation') or {}).get('hard_conflicts',[])
    required = (q.get('use_review') or {}).get('checks',[])
    if (any(set(row['items']).intersection(c.get('objects',[])) for c in previous)
            or any(c.get('id') in row['items'] and c.get('level')=='required' and c.get('status')!='pass'
                   for c in required)):
        risks.append('相关硬冲突尚未解除')
    row['missing'] = missing
    row['blockers'] = list(dict.fromkeys(hits))
    row['status'] = 'risk' if risks else 'unknown' if missing else 'pass'
    limit = '至 '+'、'.join(row['limiting'])+' ' if row['limiting'] else ''
    text = (f"{did} 与 {cid} 收椅图面间隙约 {row['gap_mm']:g} mm。"
            f"沿桌前方向{limit}的直退上限约 {row['actual_mm']:g} mm。")
    if risks:
        text += '。'.join(risks)+'。'
    if missing:
        text += '待核'+'、'.join(missing)+'。'
    if row['status']=='pass':
        text += f'按给定尺寸，直退 {pull:g} mm 和落座占位 {width:g} × {depth:g} mm 均未受阻。'
    row['detail'] = text
    return row


def review(brief,q):
    """Evaluate each desk independently. Do not rewrite the live layout or its reviews."""
    checks = []
    try:
        records = brief.get('study_pairs') or []
        items = {p['id']:p for p in q['placements']}
        if (q.get('meta',{}).get('unit','mm')!='mm' or len(items)!=len(q['placements'])
                or not isinstance(records,list) or not all(isinstance(r,dict) for r in records)):
            raise ValueError
        context = use_zone.prepare(q)
        for desk in items.values():
            if desk.get('category') not in DESK:
                continue
            pair = _partner(desk,items,records)
            if not pair:
                checks.append(_row([desk['id']],'未找到同室唯一配对的书椅，请核对桌椅编号或分组。'))
                continue
            try:
                checks.append(_inspect(q,desk,*pair,context))
            except ERRORS:
                checks.append(_row([desk['id'],pair[0]['id']],'房间、朝向或摆位尺寸不完整，无法复核。'))
    except ERRORS:
        checks.append(_row([],'底图或桌椅清单不完整，暂不能复核。'))
    passed,risk,unknown = (sum(row['status']==s for row in checks) for s in ('pass','risk','unknown'))
    summary = (f'书桌椅图面核对通过 {passed} 组，需留意 {risk} 组，待核 {unknown} 组。'
               if checks else '没有可核对的书桌。')
    return dict(summary=summary,checks=checks,status='risk' if risk else 'unknown' if unknown or not checks else 'pass',
                basis='按图示位置检查直线退椅和人椅总占位。仅供草图比较，入口到位、桌下净空和现场尺寸另核。')
