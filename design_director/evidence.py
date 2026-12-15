"""Check enclosure against the surveyed envelope, independently of zone labels.

All coordinates are mm. A wall centreline can lie up to half its recorded
thickness (capped at 150 mm) off the zone edge. Only 1 mm of drafting noise
is allowed along an edge. These are matching tolerances, not design minima.
This proves 2D enclosure only, not the room's use, acoustics or door clearance.
"""
import math

import layout_validator as lv


_SNAP = 1.0


def _point(point):
    if not (isinstance(point, (list, tuple)) and len(point) == 2 and
            all(type(x) in (int, float) and abs(x) <= 1_000_000 for x in point)):
        raise ValueError("坐标无效")
    return tuple(point)


def _intersect(a, b, c, d):
    """Include touching non-adjacent edges, which make the outline ambiguous."""
    if any(max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i])
           for i in (0, 1)):
        return False

    def same_side(p, q, x, y):
        axis = lv._sub(q, p)
        return lv._cross(axis, lv._sub(x, p)) * lv._cross(axis, lv._sub(y, p)) > 0

    return not (same_side(a, b, c, d) or same_side(c, d, a, b))


def _polygon(vertices):
    if not isinstance(vertices, (list, tuple)) or not 3 <= len(vertices) <= 1001:
        raise ValueError("轮廓顶点缺失或过多")
    points = [_point(p) for p in vertices]
    if points[-1] == points[0]:
        points.pop()
    if not lv.polygon_area(points) or len(set(points)) != len(points):
        raise ValueError("轮廓退化或顶点重复")
    edges = lv._polygon_edges(points)
    for i, (a, b) in enumerate(edges):
        incoming, outgoing = lv._sub(a, points[i - 1]), lv._sub(b, a)
        if not lv._cross(incoming, outgoing) and lv._dot(incoming, outgoing) < 0:
            raise ValueError("轮廓边折返")
        stop = len(edges) - 1 if i == 0 else len(edges)
        for j in range(i + 2, stop):
            if _intersect(a, b, *edges[j]):
                raise ValueError("轮廓自交")
    # Merge collinear edges so extra vertices cannot split a door in two.
    return [p for i, p in enumerate(points)
            if lv._cross(lv._sub(p, points[i - 1]), lv._sub(points[(i + 1) % len(points)], p))]


def _inside(poly, outer):
    return all(lv.point_in_polygon(p, outer) for p in lv.polygon_edge_samples(poly, outer))


def _edge_proof(a, b, walls, openings, refs):
    """Project observed segments onto an edge and merge their intervals."""
    axis = lv._normalize(lv._sub(b, a))
    length = math.dist(a, b)

    def project(start, end):
        p, q = lv._sub(start, a), lv._sub(end, a)
        side = lv._cross(axis, p)
        left, right = sorted((lv._dot(axis, p), lv._dot(axis, q)))
        if (abs(lv._cross(axis, q) - side) <= _SNAP and
                min(length, right) > max(0, left)):
            return left, right, side

    intervals = []
    offsets = {0}
    for start, end, half in walls:
        span = project(start, end)
        if span and abs(span[2]) <= half + _SNAP:
            intervals.append(span[:2])
            offsets.add(span[2])
    doors = []
    for start, end, kind, oid in openings:
        span = project(start, end)
        if not span:
            continue
        left, right, side = span
        if (right - left <= _SNAP or left < -_SNAP or right > length + _SNAP or
                not any(abs(offset - side) <= _SNAP for offset in offsets)):
            continue
        intervals.append((left, right))
        if kind == 'door' and oid in refs:
            doors.append(oid)
    until = 0.0
    for left, right in sorted(intervals):
        if left > until + _SNAP:
            break
        until = max(until, right)
    return until >= length - _SNAP, doors


def _check(layout, refs):
    env = layout['envelope']
    boundary = _polygon(env['boundary_polygon'])
    zones = [z for z in layout.get('zones', []) if z.get('id') in refs]
    if not zones:
        return False, '缺少引用的独立分区及其轮廓'
    walls = [(a, b, 0) for a, b in lv._polygon_edges(boundary)]
    # An exterior door plus a zone traced over the whole unit is insufficient.
    whole_unit = lv.polygon_area(boundary) - _SNAP * sum(math.dist(a, b) for a, b, _ in walls)
    for wall in env.get('walls', []):
        if wall.get('action', 'retain') in ('retain', 'new') and wall.get('id'):
            half = min(150.0, max(0.0, (wall.get('thickness_mm') or 0) / 2))
            walls.append((_point(wall['start']), _point(wall['end']), half))
    openings = [(_point(op.get('hinge_pt') or op.get('start')), _point(op.get('latch_pt') or op.get('end')), op['type'], op['id'])
                for op in env.get('openings', []) if op.get('type') in ('door', 'window')
                and op.get('id') and op.get('action', 'retain') in ('retain', 'new')]
    if not any(kind == 'door' and oid in refs and math.dist(a, b) > _SNAP
               for a, b, kind, oid in openings):
        return False, '未引用底图中的有效房门'
    furniture = [p for p in layout.get('placements', []) if p.get('id') in refs]
    for zone in zones:
        zid = zone['id']
        poly = _polygon(zone['polygon'])
        if not _inside(poly, boundary):
            reason = f'{zid} 轮廓超出户型边界'
            continue
        if lv.polygon_area(poly) >= whole_unit:
            reason = f'{zid} 沿用了整套户型的外框，缺少室内独立分区'
            continue
        outside = [p['id'] for p in furniture if not _inside(lv.build_placement_obb(p), poly)]
        if outside:
            reason = f'{zid} 未完整包含家具 {", ".join(outside)}'
            continue
        doors = []
        for i, (a, b) in enumerate(lv._polygon_edges(poly), 1):
            covered, matched = _edge_proof(a, b, walls, openings, refs)
            if not covered:
                reason = f'{zid} 第 {i} 条边缺少连续墙体、门窗或外轮廓证据'
                break
            doors.extend(matched)
        else:
            if doors:
                return True, f'{zid} 各边围合完整，房门 {doors[0]} 位于分区边上'
            reason = f'引用的房门未完整落在 {zid} 的分区边上'
    return False, reason


def check_enclosure(layout, refs):
    """Return (passed, explanation) for at least one referenced enclosed zone."""
    if not isinstance(refs, (list, tuple, set)) or not all(isinstance(r, str) and r for r in refs):
        return False, '分区或房门引用无效'
    try:
        return _check(layout, set(refs))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return False, '缺少有效的分区、墙门或家具几何数据，无法复核独立空间'
