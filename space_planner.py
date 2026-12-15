"""Deterministic mm layout proposals. No inference of walls, dimensions or seat counts.

Items use the normal corner origin, local +Y front and counterclockwise rotation.
A missing origin requires room_id/zone_id or explicit auto_room delegation. Dining sets
share group_id. pullback_mm reserves a swept strip behind a chair. Route requests
use start_mm/end_mm and the normal target_clear_width_mm. Search is bounded and
incomplete: an unsolved task is kept, never replaced by a provisional coordinate.
"""
from collections import defaultdict
from copy import deepcopy
import heapq
import math

import layout_validator as lv
import geometry_reviewer as geometry


_EPS = 1e-6
_TABLE = {'dining_table', '餐桌'}
_CHAIR = {'dining_chair', 'chair', '餐椅', '椅子'}


def _number(v, limit=1_000_000):
    return type(v) in (int, float) and abs(v) <= limit and math.isfinite(v)


def _point(p):
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(_number(x) for x in p)


def _polygon(poly):
    return (isinstance(poly, (list, tuple)) and 3 <= len(poly) <= 1000
            and all(_point(p) for p in poly) and lv.polygon_area(poly) > _EPS)


def _room(layout, item):
    rid, zid = item.get('room_id'), item.get('zone_id')
    if not rid and not zid:
        return None
    # A candidate's zone cannot replace a surveyed room of the same ID.
    ident = rid or zid
    if layout.get('rooms'):
        for room in layout['rooms']:
            if room.get('id') == ident:
                return room.get('polygon') or room.get('boundary_polygon') or []
        if rid:
            return []
    for zone in layout.get('zones') or []:
        if zone.get('id') == ident:
            return zone.get('polygon') or []
    return []


def _infer_room(layout, item):
    if item.get('room_id') or not layout.get('rooms'):
        return
    body = lv.build_placement_obb(item)
    possible = []
    for room in layout['rooms']:
        polygon = room.get('polygon') or room.get('boundary_polygon')
        if _polygon(polygon) and _inside(body,polygon):
            possible.append(room['id'])
    if len(possible) == 1:
        item['room_id'] = possible[0]


def _bbox(poly):
    xx, yy = zip(*poly)
    return min(xx), min(yy), max(xx), max(yy)


def _near(a, b, gap=0.0):
    return not (a[2]+gap < b[0] or b[2]+gap < a[0] or a[3]+gap < b[1] or b[3]+gap < a[1])


def _inside(poly, boundary):
    return all(lv.point_in_polygon(p, boundary)
               for p in lv.polygon_edge_samples(poly, boundary))


def _turn(x, y, angle):
    r = math.radians(angle)
    return (round(x*math.cos(r) - y*math.sin(r), 8),
            round(y*math.cos(r) + x*math.sin(r), 8))


def _footprint(item):
    """Include the full sweep when a measured pullback is supplied."""
    poly = lv.build_placement_obb(item)
    pull = item.get('pullback_mm')
    if _number(pull) and pull > 0:
        dx, dy = _turn(0, -pull, item.get('rotation_deg', 0))
        for i in (0, 1):
            poly[i] = poly[i][0]+dx, poly[i][1]+dy
    return poly


def _collides(poly, other):
    if len(other) > 2:
        return lv.sat_convex_overlap(poly, other)[0]
    return geometry._clip_box(*other, poly) is not None


def _doors(layout):
    for op in layout['envelope'].get('openings') or []:
        a,b = geometry.opening_span(op)
        if geometry.walkable(op) and _point(a) and _point(b):
            yield op, a, b


def _obstacles(layout, occupied, *, traffic=False):
    for ident, poly in geometry.obstacles(layout):
        yield ident, poly, _bbox(poly)
    for item in occupied:
        poly = _footprint(item)
        yield item['id'], poly, _bbox(poly)
    if traffic:
        return
    for op, a, b in _doors(layout):
        yield op['id'], [a, b], _bbox([a, b])
        if ('door' in str(op.get('type', '')).lower() and _point(op.get('hinge_pt'))
                and _point(op.get('latch_pt')) and op.get('swing_dir')
                and op.get('swing_angle_deg', 90) is not None):
            swing = lv.build_door_swing_polygon(op)
            yield op['id'], swing, _bbox(swing)


def _bad_item(item):
    if not isinstance(item.get('id'), str) or not item['id'].strip():
        return '缺家具编号'
    if not isinstance(item.get('category'), str) or not item['category'].strip():
        return '缺家具类别'
    size = item.get('size_mm')
    if not isinstance(size, dict) or not all(_number(size.get(k), 100000) and size[k] > 0
                                             for k in ('width', 'depth')):
        return '缺有效宽度或深度'
    if item.get('origin_mm') is not None and not _point(item['origin_mm']):
        return '家具坐标格式无效'
    if item.get('fixed') and not _point(item.get('origin_mm')):
        return '固定家具缺少已知定位'
    if item.get('rotation_deg') is not None and not _number(item['rotation_deg']):
        return '家具角度无效'
    if item.get('pullback_mm') is not None:
        if not _number(item['pullback_mm']) or item['pullback_mm'] < 0:
            return '后拉距离无效'
        if item['pullback_mm'] and item.get('front_axis') not in ('+y', '+Y', None):
            return '退椅方向需要局部 +Y 朝向'
    if item.get('group_id') is not None and not isinstance(item['group_id'], str):
        return '家具组编号无效'
    for key in ('room_id','separate_rooms'):
        if item.get(key) is not None and (not isinstance(item[key],str) or not item[key].strip()):
            return '房间编号或分室要求无效'
    options=item.get('room_options')
    if 'room_options' in item and (not isinstance(options,list) or not options or
                                   not all(isinstance(v,str) and v.strip() for v in options)):
        return '可选房间应为非空编号列表'
    return ''


def _dining(members):
    tables = [p for p in members if p['category'] in _TABLE]
    chairs = [p for p in members if p['category'] in _CHAIR]
    return (tables[0], chairs) if (len(tables) == 1 and 0 < len(chairs) <= 24
                                  and len(members) == len(chairs)+1) else (None, [])


def _templates(members):
    """Produce variants relative to the table corner. No extra chairs are created."""
    if len(members) == 1:
        yield [dict(members[0], origin_mm=[0, 0])]
        return
    table, chairs = _dining(members)
    if not table:
        return
    w, d = table['size_mm']['width'], table['size_mm']['depth']
    # Prefer balanced seating along the long edges, then try all four sides.
    n = len(chairs)
    first, second = ((0, 2), (1, 3)) if w >= d else ((1, 3), (0, 2))
    for sides in (first, second, first+second, second+first):
        template = [dict(table, origin_mm=[0, 0])]
        for i, side in enumerate(sides):
            row = chairs[i::len(sides)]
            length = (w, d, w, d)[side]
            sizes = [c['size_mm']['width'] for c in row]
            if sum(sizes) > length + _EPS:
                break
            gap = (length - sum(sizes)) / max(1, len(row))
            cursor = gap/2
            for seat, sw in zip(row, sizes):
                sd = seat['size_mm']['depth']
                x, y = ((cursor, -sd), (w+sd, cursor),
                        (cursor+sw, d+sd), (-sd, cursor+sw))[side]
                template.append(dict(seat, origin_mm=[x,y], rotation_deg=90*side,
                                     front_axis='+y'))
                cursor += sw+gap
        else:
            yield template


def _anchors(bounds, shape, preferred):
    left, bottom, right, top = bounds
    x0, y0, x1, y1 = shape
    lo, hi = left-x0, right-x1
    low, high = bottom-y0, top-y1
    if hi < lo-_EPS or high < low-_EPS:
        return
    if preferred:
        yield preferred
    mid = ((lo+hi)/2, (low+high)/2)
    # Check the centre, perimeter and a bounded lattice. Traverse near the
    # preferred point first; the full polygon test follows the bounding box.
    def axis(a, b):
        n = min(20, max(1, math.ceil((b-a)/150)))
        return {a, b, (a+b)/2} | {a+(b-a)*i/n for i in range(1,n)}
    options = [(x,y) for x in axis(lo,hi) for y in axis(low,high)]
    yield from sorted(options, key=lambda p: (math.dist(p, preferred or mid), p))


def _respect_anchors(result, pinned):
    """Allow swaps between identical seat slots, never move an existing seat."""
    available = [q.copy() for q in result if q['category'] in _CHAIR]
    fixed = set()
    for old in pinned:
        if old['category'] not in _CHAIR:
            continue
        slot = next((q for q in available if q['size_mm'] == old['size_mm']
                     and q.get('pullback_mm') == old.get('pullback_mm')
                     and math.dist(q['origin_mm'],old['origin_mm']) <= _EPS
                     and (q['rotation_deg'] - old.get('rotation_deg',0)) % 360 == 0), None)
        if not slot:
            return None
        available.remove(slot)
        fixed.add(old['id'])
    unmatched = [q for q in result if q['category'] in _CHAIR and q['id'] not in fixed]
    for item in unmatched:
        slot = next((q for q in available if q['size_mm'] == item['size_mm']
                     and q.get('pullback_mm') == item.get('pullback_mm')), None)
        if not slot:
            return None
        available.remove(slot)
        item.update(origin_mm=slot['origin_mm'], rotation_deg=slot['rotation_deg'])
    return result


def _fit(layout, members, occupied, *, anchor=None, pinned=()):
    """Search a room. An existing anchor lets us add seats without moving its table."""
    table, _ = _dining(members)
    lead = table or members[0]
    room = _room(layout, lead)
    if not _polygon(room):
        return None
    shell = layout['envelope']['boundary_polygon']
    blocks = list(_obstacles(layout, occupied))
    bounds = _bbox(room)
    # Reserve the requested corridor on both sides of an existing pathway.
    for route in layout.get('circulation') or []:
        points = route.get('polyline') or []
        if isinstance(points, list) and all(_point(p) for p in points):
            try:
                radius = (lv.passage_target(layout,route) or 0) / 2
            except ValueError:
                continue  # _check_routes will explicitly report the bad target.
            for a,b in zip(points, points[1:]):
                if math.dist(a,b) <= _EPS:
                    continue
                ux,uy = lv._normalize(lv._sub(b,a))
                strip = [(p[0]-sign*uy*radius,p[1]+sign*ux*radius)
                         for p,sign in ((a,1),(b,1),(b,-1),(a,-1))] if radius else [a,b]
                blocks.append((route.get('id'),strip,_bbox(strip)))
    angle = lead.get('rotation_deg') or 0
    rotations = [angle] if anchor or lead.get('fixed_rotation') else [angle + i*90 for i in range(4)]
    for template in _templates(members):
        for rot in rotations:
            local = []
            for i, p in enumerate(template):
                x, y = _turn(*p['origin_mm'], rot)
                theta = rot if not i else (rot + p['rotation_deg']) % 360
                local.append(dict(p, origin_mm=[x,y], rotation_deg=theta))
            outlines = [_footprint(p) for p in local]
            shape = _bbox([v for poly in outlines for v in poly])
            preferred = lead.get('origin_mm')
            center = lead.get('preferred_center_mm')
            if not preferred and _point(center):
                preferred = (center[0]-(shape[0]+shape[2])/2, center[1]-(shape[1]+shape[3])/2)
            proposals = [anchor['origin_mm']] if anchor else _anchors(bounds, shape, preferred)
            for x, y in proposals:
                for outline in outlines:
                    poly = [(px+x,py+y) for px,py in outline]
                    box = _bbox(poly)
                    if (any(_near(box,b) and _collides(poly,ob) for _,ob,b in blocks)
                            or not _inside(poly,room) or (room != shell and not _inside(poly,shell))):
                        break
                else:
                    result = [dict(p, origin_mm=[x+p['origin_mm'][0], y+p['origin_mm'][1]])
                              for p in local]
                    if not pinned or _respect_anchors(result,pinned):
                        return result
    return None


def _edge_clear(a, b, c, d, radius):
    if geometry._line_intersection(a, b, c, d) is not None:
        return False
    return min(lv._point_to_segment_dist(a,c,d), lv._point_to_segment_dist(b,c,d),
               lv._point_to_segment_dist(c,a,b), lv._point_to_segment_dist(d,a,b)) + _EPS >= radius


def _route(layout, route, start, end, *, landing=None):
    """A* on a compressed rectilinear grid. Check entire edges and turn clearance."""
    shell = layout['envelope']['boundary_polygon']
    if not _polygon(shell) or not _point(start) or not _point(end) or math.dist(start,end) < _EPS:
        return None
    radius = max(2.0, (lv.passage_target(layout,route) or 0) / 2)
    start, end = tuple(start), tuple(end)
    obstacles = list(_obstacles(layout, layout['placements'], traffic=True))
    edges = []
    for _, poly, box in obstacles:
        if len(poly)>2 and any(lv.point_in_polygon(p,poly) for p in (start,end)):
            return None
        for a,b in ([poly] if len(poly)==2 else lv._polygon_edges(poly)):
            edges.append((a,b,_bbox([a,b])))
    if not all(lv.point_in_polygon(p,shell) for p in (start,end)):
        return None
    # Permit crossing the perimeter only at a documented, passable threshold.
    portals = [(a,b) for _,a,b in _doors(layout)]
    for c,d in lv._polygon_edges(shell):
        cuts = []
        for a,b in portals:
            if (all(lv._point_to_segment_dist(q,c,d) <= _EPS for q in (a,b))
                    and any(lv._point_to_segment_dist(p,a,b) <= _EPS for p in (start,end))):
                cuts.append(sorted((a,b), key=lambda q: math.dist(q,c)))
        prev = c
        for u,v in sorted(cuts,key=lambda pair: math.dist(pair[0],c)):
            if math.dist(u,c) > math.dist(prev,c):
                edges.append((prev,u,_bbox([prev,u])))
            if math.dist(v,c) > math.dist(prev,c):
                prev = v
        edges.append((prev,d,_bbox([prev,d])))

    # The last leg of a furniture approach starts at a real portal. Restrict
    # detours to the destination room, allowing the threshold-to-room gap.
    bounds=_bbox([*landing,start,end]) if landing else _bbox(shell)
    if landing:
        edges=[edge for edge in edges if _near(bounds,edge[2],radius)]
        obstacles=[ob for ob in obstacles if _near(bounds,ob[2],radius)]
    for q in (start,end):
        if any(lv._point_to_segment_dist(q,a,b)+_EPS<radius for a,b,_ in edges):
            return None

    limits=_bbox(landing) if landing else bounds
    def clear(a,b):
        box = _bbox([a,b])
        if landing:
            if not lv.point_in_polygon(b,landing):
                return False
            if a==start and not lv.point_in_polygon(a,landing):
                samples=sorted(lv.polygon_edge_samples([a,b],landing),key=lambda p:math.dist(a,p))
                entered=False
                for q in samples:
                    if lv.point_in_polygon(q,landing):
                        entered=True
                    elif entered:
                        return False
            elif not _inside([a,b],landing):
                return False
        return (lv.point_in_polygon(b,shell)
                and all(_edge_clear(a,b,c,d,radius) for c,d,extent in edges
                        if _near(box,extent,radius)))

    if clear(start,end):
        return [list(start),list(end)]
    for corner in ((start[0],end[1]), (end[0],start[1])):
        if corner not in (start,end) and clear(start,corner) and clear(corner,end):
            return [list(start), list(corner), list(end)]

    def axis(i):
        minimum, maximum = limits[i],limits[i+2]
        coords = {start[i],end[i],*((a[i]+b[i])/2 for a,b in portals)}
        for _, _, extent in obstacles:
            coords.update((extent[i]-radius, extent[i+2]+radius))
        for p in (landing or shell):
            coords.update((p[i]-radius, p[i]+radius))
            if landing:
                coords.add(p[i])
        coords = [v for v in coords if minimum <= v <= maximum or v==start[i]]
        return sorted(sorted(coords, key=lambda v: (min(abs(v-start[i]),abs(v-end[i])), v))[:90])

    xs, ys = axis(0), axis(1)
    start_idx = xs.index(start[0]), ys.index(start[1]), None
    fringe, prev, cost = [(0,0,start_idx)], {start_idx: None}, {start_idx: 0}
    while fringe:
        _,g,key = heapq.heappop(fringe)
        if g > cost[key]:
            continue
        i,j,axis_in = key
        a = xs[i],ys[j]
        if a == end:
            path = []
            while key is not None:
                i,j,_ = key
                if len(path)>=2 and ((xs[i]==path[-1][0]==path[-2][0])
                                     or (ys[j]==path[-1][1]==path[-2][1])):
                    path.pop()
                path.append([xs[i],ys[j]])
                key = prev[key]
            return path[::-1]
        for u,v in ((i+1,j),(i,j+1),(i-1,j),(i,j-1)):
            if not (0 <= u < len(xs) and 0 <= v < len(ys)):
                continue
            b = xs[u],ys[v]
            axis_out = int(i == u)
            turn = radius if axis_in is not None and axis_in != axis_out else 0
            distance = g+math.dist(a,b)+turn
            child = u,v,axis_out
            if distance >= cost.get(child,math.inf) or not clear(a,b):
                continue
            cost[child], prev[child] = distance, key
            heapq.heappush(fringe,(distance+abs(b[0]-end[0])+abs(b[1]-end[1]),distance,child))
    return None


def _check_routes(layout):
    from space_assignment import route_to_room
    valid, pending = [], []
    for route in (layout.get('circulation') or []) + (layout.get('unresolved_routes') or []):
        route.pop('reason', None)
        if not isinstance(route.get('id'), str) or not route['id'].strip():
            pending.append(dict(route, reason='缺路径编号'))
            continue
        try:
            lv.passage_target(layout,route)
        except ValueError as exc:
            pending.append(dict(route, reason=str(exc)))
            continue
        start, end = route.get('start_mm'), route.get('end_mm')
        if any(route.get(k) is not None and not isinstance(route[k],str)
               for k in ('from_room','to_room','to_item_room')):
            pending.append(dict(route,reason='房间与目标物件须使用编号'))
            continue
        if (route.get('from_room') and (route.get('to_room') or route.get('to_item_room'))
                and not route.get('polyline')):
            if any(pt is not None and not _point(pt) for pt in (start,end)):
                pending.append(dict(route,reason='给定的路径端点不是有效坐标'))
                continue
            completed,reason=route_to_room(layout,route)
            if completed:
                valid.append(completed)
            else:
                pending.append(dict(route,reason=reason))
            continue
        if not geometry.route_issue(route):
            pts = route['polyline']
            if all(q is None or (_point(q) and math.dist(q,p) <= _EPS)
                   for q,p in ((start,pts[0]),(end,pts[-1]))):
                valid.append(route)
                continue
        if not _point(start) or not _point(end) or math.dist(start,end) <= _EPS:
            pending.append(dict(route, reason='需要明确且不同的起点与终点毫米坐标'))
            continue
        points = _route(layout,route,start,end)
        if points:
            valid.append(dict(route, polyline=points))
        else:
            pending.append(dict(route, reason='未找到避开障碍且满足已知净宽目标的连续路径'))
    layout['circulation'], layout['unresolved_routes'] = valid, pending


def _assign(layout, items, requirements):
    from space_assignment import allocate
    placed, missing = [], []
    by_req = {r['id']:r for r in requirements if isinstance(r,dict) and r.get('id')}
    groups = defaultdict(list)
    for p in items:
        p.pop('reason', None)
        if p.get('origin_mm') is None:
            p['solver_positioned']=True
        rule = by_req.get(p.get('requirement_id'), {})
        for key in ('group_id','room_id','zone_id','pullback_mm'):
            if key == 'pullback_mm' and p.get('category') not in _CHAIR:
                continue
            if p.get(key) is None and rule.get(key) is not None:
                p[key] = rule[key]
        # A delegated pose inside a specified room does not authorize changing rooms.
        if p.get('origin_mm') is None:
            p.pop('solver_room',None)
        if p.get('auto_room') is True and not p.get('room_id') and p.get('origin_mm') is None:
            p['solver_room']=True
    for i,p in enumerate(allocate(layout,items)):
        reason = _bad_item(p)
        if reason:
            missing.append(dict(p,reason=reason))
            continue
        if _point(p.get('origin_mm')):
            if 'rotation_deg' in p and p['rotation_deg'] is None:
                missing.append(dict(p,reason='已有坐标但旋转角度未知'))
                continue
            _infer_room(layout,p)
            placed.append(p)
        else:
            groups[p.get('group_id') or i].append(p)

    # Stable sort by footprint. A failed group stays pending as a group.
    def size(group):
        return sum(p['size_mm']['width']*p['size_mm']['depth'] for p in group)

    for key, group in sorted(groups.items(), key=lambda row: -size(row[1])):
        existing = [p for p in placed if p.get('group_id') == key]
        linked = existing + group
        table, _ = _dining(linked)
        dining = table is not None
        batches = [linked] if dining else [[p] for p in group]
        for batch in batches:
            pending = [p for p in batch if not _point(p.get('origin_mm'))]
            room = _room(layout, table or batch[0])
            result = None
            if not _polygon(room) or any(_room(layout,p) != room for p in batch):
                reason = '需要有效且一致的房间或分区边界'
            elif dining and existing and table not in existing:
                reason = '已有座位定位，需确认对应餐桌位置'
            elif not dining and batch[0]['category'] in ('dining_chair','餐椅') and batch[0].get('group_id'):
                reason = '缺少同组餐桌定位或尺寸'
            else:
                anchor = table if dining and existing else None
                blockers = [p for p in placed if not dining or p not in existing]
                result = _fit(layout,batch,blockers,anchor=anchor,pinned=existing if dining else ())
                reason = '在给定尺寸和操作范围内未找到可用位置'
            if result:
                proposed = {p['id']:p for p in result}
                placed.extend(proposed[p['id']] for p in pending)
            else:
                missing.extend(dict(p,reason=reason) for p in pending)
    for item in placed:
        _infer_room(layout,item)
    layout['placements'], layout['unplaced_items'] = placed, missing


def plan_layout(layout, requirements=None):
    """Copy inputs. Preserve all supplied IDs, valid placements, tasks and base geometry."""
    out = deepcopy(layout)
    out.pop('validation', None)
    out.pop('use_review',None)
    out.pop('scene_review',None)
    if isinstance(requirements, dict):
        requirements = requirements.get('requirements')
    items = ((out.get('placements') or []) + (out.pop('furniture_program_candidates', None) or [])
             + (out.get('unplaced_items') or []))
    if len(items)>500:
        raise ValueError('家具与候选清单合计不能超过 500 项')
    ids=[p.get('id') for p in items if isinstance(p.get('id'),str) and p['id'].strip()]
    if len(set(ids))!=len(ids):
        raise ValueError('家具与候选清单编号重复')
    _assign(out,items,requirements or [])
    _check_routes(out)
    return refresh_advice(out)


def refresh_advice(out):
    """Derive the review panel from the actual layout, including after a local move."""
    from space_assignment import allocation_notes,opening_risks
    out.pop('allocation_notes',None)
    if any(p.get('room_options') for p in out['placements']):
        out['allocation_notes']=allocation_notes(out)
    out.pop('opening_risks',None)
    risks=opening_risks(out,out['placements'])
    if risks:
        out['opening_risks']=risks
    return out


def _facing(chair, table):
    poly = lv.build_placement_obb(chair)
    mid = tuple((a+b)/2 for a,b in zip(poly[2],poly[3]))
    facing = lv._normalize(lv._sub(poly[3],poly[0]))
    return any(lv._ray_segment_intersect(mid, facing, a,b) is not None
               for a,b in lv._polygon_edges(lv.build_placement_obb(table)))


def use_conflicts(layout):
    """Independent checks for assigned rooms and explicitly requested swept areas."""
    from space_assignment import route_evidence
    issues = []
    shell = layout['envelope']['boundary_polygon']
    placed = layout.get('placements') or []
    blocks = list(_obstacles(layout, placed))
    tables = [p for p in placed if p.get('category') in _TABLE]
    assignments={}
    for path in layout.get('circulation') or []:
        reason=route_evidence(layout,path)
        if reason:
            issues.append(dict(code='ROUTE_EVIDENCE',owner='空间规划师',overlap_mm=0,
                               severity='error',objects=[path['id']],hint=path['id']+' '+reason))
    for p in placed:
        ident = p['id']
        room = _room(layout,p)
        poly = lv.build_placement_obb(p)
        def issue(code, hint, *related):
            issues.append(dict(code=code,owner='空间规划师',overlap_mm=0,severity='error',
                               objects=[ident,*related],hint=f'{ident} {hint}'))
        if 'room_options' in p and p.get('room_id') not in p['room_options']:
            issue('ROOM_OPTIONS','家具不在指定的可选房间内')
        if p.get('separate_rooms'):
            key=(p['separate_rooms'],p.get('room_id'))
            if key in assignments:
                issue('DISTINCT_ROOMS','需要分别布置在不同房间',assignments[key])
            assignments[key]=ident
        if layout.get('rooms') and layout.get('base_revision') and not p.get('room_id'):
            issue('ROOM_MISSING','需注明有效房间编号，无法根据外廓唯一判定所属房间')
            continue
        if room is not None and (not _polygon(room) or not _inside(poly,room)):
            issue('ROOM_MISMATCH','超出指定房间或缺少可验证的房间边界',p.get('room_id') or p.get('zone_id'))
            continue
        if p.get('pullback_mm') is None:
            continue
        if (_bad_item(p) or p['pullback_mm'] <= 0 or p.get('front_axis') not in ('+y','+Y')):
            issue('INVALID_PULLBACK','需要正后拉距离和局部 +Y 正面朝向')
            continue
        if p['category'] in _CHAIR:
            matching = [q for q in tables if q.get('group_id') == p.get('group_id')]
            if len(matching) != 1 or not _facing(p,matching[0]):
                issue('SEAT_FACING','座椅朝向未对准唯一对应的餐桌')
        sweep = _footprint(p)
        box = _bbox(sweep)
        if not _inside(sweep,shell) or (room and not _inside(sweep,room)):
            issue('PULLBACK_BOUNDS','退椅范围越出有效边界')
        for oid, obstacle, bounds in blocks:
            if oid != ident and _near(box,bounds) and _collides(sweep,obstacle):
                issue('PULLBACK_COLLISION',f'后拉扫过区域与 {oid} 或其使用区重叠',oid)
        for path in layout.get('circulation') or []:
            points = path.get('polyline') or []
            if any(geometry._clip_box(a,b,sweep) for a,b in zip(points,points[1:])):
                issue('PULLBACK_ROUTE','退椅时占用通行路径',path['id'])
    if layout.get('circulation') and any(p.get('pullback_mm') for p in placed) and not issues:
        # Re-measure with all swept footprints occupied, including the case
        # where a chair narrows a passage without crossing its centreline.
        expanded = []
        for p in placed:
            pull = p.get('pullback_mm')
            if pull:
                p = dict(p,origin_mm=_footprint(p)[0],
                         size_mm=dict(p['size_mm'],depth=p['size_mm']['depth']+pull))
            expanded.append(p)
        original, _ = lv.check_circulation_clear_widths(layout)
        narrowed, _ = lv.check_circulation_clear_widths(dict(layout,placements=expanded))
        failed_routes = {e['objects'][0] for e in original}
        for problem in narrowed:
            if problem['objects'][0] not in failed_routes:
                issues.append(dict(problem,code='PULLBACK_ROUTE',owner='空间规划师',
                                   hint='全部座椅后拉后，'+problem['hint']))
    return issues


def _problem_keys(layout):
    conflicts = lv.validate_and_score_layout(layout).hard_conflicts + use_conflicts(layout)
    return {(c['code'],tuple(c['objects'])) for c in conflicts}


def repair_layout(layout, conflicts):
    """Try targeted reroutes or room-constrained group relocation.

    Reject proposals that introduce any new geometric problem. Return None when
    geometric changes cannot help, so a semantic re-plan can be requested.
    """
    out = deepcopy(layout)
    out.pop('validation', None)
    affected = {i for c in conflicts for i in c.get('objects', [])}
    placed = out.get('placements') or []
    routes = out.get('circulation') or []
    old = _problem_keys(out)
    for i,path in enumerate(routes):
        if path['id'] not in affected or path.get('fixed') or geometry.route_issue(path):
            continue
        points = path['polyline']
        result = _route(out,path,points[0],points[-1])
        if result and result != points:
            routes[i] = dict(path,polyline=result)
            if _problem_keys(out) < old:
                return refresh_advice(out)
            routes[i] = path
    groups = set()
    for p in placed:
        if p['id'] not in affected or p.get('fixed'):
            continue
        key = p.get('group_id')
        group = [q for q in placed if q.get('group_id')==key] if key else [p]
        table, chairs = _dining(group)
        if not table:
            group = [p]
        elif key in groups or any(q.get('fixed') for q in chairs):
            continue
        else:
            groups.add(key)
        room = _room(out,table or p)
        if not _polygon(room) or any(_room(out,item)!=room for item in group):
            continue
        ids = {q['id'] for q in group}
        rest = [q for q in placed if q['id'] not in ids]
        updated = _fit(out,group,rest,anchor=table if table and table.get('fixed') else None)
        if not updated:
            continue
        by_id = {q['id']:q for q in updated}
        out['placements'] = [by_id[q['id']] if q['id'] in by_id and not q.get('fixed') else q
                             for q in placed]
        if _problem_keys(out) < old:
            return refresh_advice(out)
        out['placements'] = placed
    return None
