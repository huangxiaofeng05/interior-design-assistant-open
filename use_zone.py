"""Furniture operating areas in millimetres. Route feasibility is checked by the caller.

The first two vertices of each area lie on the local furniture side. The last
two complete a counterclockwise rectangle. Doors with a defined swing are
tested as circular sectors, including arc slivers between tessellation points.
"""
import math

import geometry_reviewer as gr
import layout_validator as lv
import space_planner as sp

# The left normal of each directed side points away from the furniture.
_EDGES = {'+x': (2, 1), '-x': (0, 3), '+y': (3, 2), '-y': (1, 0)}
_EPS = gr.EPS


def _offset(p, axis, amount):
    return [p[0] + axis[0]*amount, p[1] + axis[1]*amount]


def _limit(poly):
    if not sp._polygon(poly):
        raise ValueError('操作区缺少可用的空间边界')
    box = sp._bbox(poly)
    l, b, r, t = box
    rectangle = len(poly) == 4 and set(map(tuple, poly)) == {(l,b), (r,b), (r,t), (l,t)}
    edges = [] if rectangle else [(a,b,sp._bbox((a,b))) for a,b in lv._polygon_edges(poly)]
    return poly, box, edges


def _within(poly, box, limit):
    boundary, (l,b,r,t), edges = limit
    if box[0] < l-_EPS or box[1] < b-_EPS or box[2] > r+_EPS or box[3] > t+_EPS:
        return False
    if not edges:
        return True
    # A rectangle's open interior is connected. If no boundary segment enters
    # it, the centre and all interior points lie on the same side of the shell.
    # This catches small concave notches and allows exact edge contact.
    if any(sp._near(box,extent) and gr._clip_box(a,b,poly) is not None for a,b,extent in edges):
        return False
    center = [(a+b)/2 for a,b in zip(poly[0],poly[2])]
    return lv.point_in_polygon(center,boundary)


def _sector(op):
    direction = str(op.get('swing_dir') or '').lower()
    angle = op.get('swing_angle_deg')
    if angle is None or not direction:
        return None
    if direction == 'ccw' or direction in ('left','inward_left','outward_left'):
        sign = 1
    elif direction == 'cw' or direction in ('right','inward_right','outward_right'):
        sign = -1
    else:
        return None
    h, v = op['hinge_pt'], op['latch_pt']
    radius = math.dist(h, v) + (op.get('leaf_thickness_mm') or 0)/2
    x, y = lv._normalize(lv._sub(v, h))
    rad = math.radians(sign*angle)
    last = (x*math.cos(rad)-y*math.sin(rad), x*math.sin(rad)+y*math.cos(rad))
    # Inward normals of the initial and final half-planes.
    planes = [(-sign*y, sign*x), (sign*last[1], -sign*last[0])]
    return h, radius, planes


def _swing_overlap(poly, sector):
    """Clip by both sides of the angular wedge, then test the true radius."""
    h, radius, planes = sector
    clipped = [lv._sub(p, h) for p in poly]
    for normal in planes:
        result = []
        a = clipped[-1]
        da = lv._dot(a, normal)
        for b in clipped:
            db = lv._dot(b, normal)
            if (da > 0) != (db > 0):
                result.append(_offset(a, lv._sub(b,a), da/(da-db)))
            if db > 0:
                result.append(b)
            a, da = b, db
        if len(result) < 3:
            return False
        clipped = result
    if lv.polygon_area(clipped) <= _EPS**2:
        return False
    # The hinge lies on both clipping planes and cannot be strictly interior.
    return any(lv._point_to_segment_dist((0,0),a,b) < radius-_EPS
               for a,b in lv._polygon_edges(clipped))


def prepare(layout):
    """Reuse only while the envelope and room polygons stay unchanged.

    One context can serve every furniture rearrangement of the same floor plan.
    It deliberately holds no snapshots of placements or their moving sweeps.
    """
    if not isinstance(layout,dict) or not isinstance(layout.get('envelope'),dict):
        raise ValueError('操作区缺少底图')
    lv._validate_base(layout)
    env = layout['envelope']
    for kind in ('walls','openings'):
        for obj in env.get(kind,[]):
            if not isinstance(obj.get('id'),str) or not obj['id'].strip():
                raise ValueError('操作区无法引用未编号的底图对象')
    rooms = {}
    for room in layout.get('rooms') or []:
        rid = room.get('id') if isinstance(room,dict) else None
        if not isinstance(rid,str) or not rid.strip() or rid in rooms:
            raise ValueError('无法核对房间编号')
        rooms[rid] = _limit(room.get('polygon') or room.get('boundary_polygon'))
    static = [(oid, shape, sp._bbox(shape)) for oid,shape in gr.obstacles(layout)]
    doors = []
    for op in env.get('openings',[]):
        if op.get('action') == 'demolish' or 'door' not in str(op.get('type','')).lower():
            continue
        sector = _sector(op)
        if sector:
            (x,y), r, _ = sector
            doors.append((op['id'], sector, (x-r,y-r,x+r,y+r)))
    return _limit(env['boundary_polygon']), rooms, static, doors


def _check_item(item):
    if not isinstance(item,dict) or not isinstance(item.get('id'),str) or not item['id'].strip():
        raise ValueError('缺少家具编号')
    size = item.get('size_mm')
    if (not gr.point(item.get('origin_mm')) or not gr.number(item.get('rotation_deg',0))
            or not isinstance(size,dict) or not all(gr.number(size.get(k),100000) and size[k] > _EPS
                                                    for k in ('width','depth'))):
        raise ValueError(item['id']+' 操作区缺少有效的家具几何')
    pull = item.get('pullback_mm')
    if pull is not None and (not gr.number(pull) or pull < 0 or
                              (pull and item.get('front_axis') not in (None,'+y','+Y'))):
        raise ValueError(item['id']+' 缺少有效的后拉方向和距离')


def _rule(rule):
    if not isinstance(rule,dict):
        raise ValueError('缺少家具操作区规则')
    sides = rule.get('sides')
    if (not isinstance(sides,(list,tuple)) or not 1 <= len(sides) <= 4
            or not all(isinstance(s,str) and s in _EDGES for s in sides)
            or len(set(sides)) != len(sides)):
        raise ValueError('操作方向应为不重复的局部方向清单')
    for key in ('depth_mm','span_mm','approach_mm','extension_mm'):
        value = rule.get(key,0 if key=='extension_mm' else None)
        if value is None and key in ('span_mm','approach_mm'):
            continue
        if not gr.number(value) or (value < 0 if key=='extension_mm' else value <= _EPS):
            raise ValueError('无效操作区参数 '+key)
    return sides, rule['depth_mm'], rule.get('span_mm'), (rule.get('approach_mm') or 0)/2, rule.get('extension_mm',0)


def inspect_item(layout, item, rule, context=None):
    """Return one local-side test per requested side, preserving preference order.

    The optional extension occupies the innermost part of the zone. Goals are
    beyond that sweep, with room for the specified approach radius behind them.
    A goal is only a candidate. Routing must independently verify its access.
    """
    _check_item(item)
    sides, depth, width, radius, extension = _rule(rule)
    shell, rooms, static, doors = prepare(layout) if context is None else context
    dynamic = []
    seen = set()
    placements = layout.get('placements',[])
    if not isinstance(placements,list):
        raise ValueError('操作区需要已落位的家具清单')
    for other in placements:
        _check_item(other)
        oid = other['id']
        if oid in seen:
            raise ValueError('家具编号重复 '+oid)
        seen.add(oid)
        if oid != item['id']:
            shape = sp._footprint(other)
            dynamic.append((oid, shape, sp._bbox(shape)))
    body = lv.build_placement_obb(item)
    rid = item.get('room_id')
    if rid is None and rooms:
        body_box = sp._bbox(body)
        possible = [k for k,limit in rooms.items() if _within(body,body_box,limit)]
        if len(possible) == 1:
            rid = possible[0]
    if rid is not None and (not isinstance(rid,str) or not rid.strip()):
        raise ValueError('家具缺少有效房间编号')

    results = []
    for side in sides:
        i,j = _EDGES[side]
        a,b = body[i],body[j]
        along = lv._normalize(lv._sub(b,a))
        out = (-along[1], along[0])
        mid = [(x+y)/2 for x,y in zip(a,b)]
        span = width if width is not None else math.dist(a,b)
        start, end = _offset(mid,along,-span/2), _offset(mid,along,span/2)
        def rectangle(distance):
            return [start, end, _offset(end,out,distance), _offset(start,out,distance)]
        polygon = rectangle(extension + depth)
        box = sp._bbox(polygon)
        blockers = []
        if not _within(polygon,box,shell):
            blockers.append('BOUNDARY')
        if rid is not None or rooms:
            if rid not in rooms or not _within(polygon,box,rooms[rid]):
                blockers.append(rid or 'ROOM_MISSING')
        for group in (static, dynamic):
            for oid, shape, bounds in group:
                if sp._near(box,bounds) and sp._collides(polygon,shape):
                    blockers.append(oid)
        for oid, sector, bounds in doors:
            if sp._near(box,bounds) and _swing_overlap(polygon,sector):
                blockers.append(oid)
        goals = []
        if not blockers and radius < depth-_EPS:
            center = _offset(mid, out, extension + max(depth/2, radius))
            goals.append(center)
            offset = min(span/4, math.dist(a,b)/4, span/2-radius)
            if offset > _EPS:
                goals.extend(_offset(center,along,d) for d in (-offset,offset))
        results.append(dict(side=side, polygon=polygon, extension_polygon=rectangle(extension) if extension else [],
                            blockers=list(dict.fromkeys(blockers)), goals=goals))
    return results
