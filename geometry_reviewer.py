"""Independent, read-only checks for measured walls and planning geometry (mm).

Wall coordinates are centrelines. With unknown thickness we can prove crossings
but cannot infer the distance to a finished face. Windows never grant passage.
"""
import math

import layout_validator as lv

EPS = 1e-6
SNAP = 1.0  # drafting tolerance for associating an opening with its wall, mm


def _move(p, axis, d):
    return (p[0] + axis[0] * d, p[1] + axis[1] * d)


def opening_span(op):
    """A rough opening does not imply a hinge, a leaf or a swing direction."""
    if op.get('type') == 'door':
        return op.get('hinge_pt'), op.get('latch_pt')
    return (op.get('start') or op.get('hinge_pt'), op.get('end') or op.get('latch_pt'))


def walkable(op):
    kind = str(op.get('type', '')).lower()
    return (op.get('action') != 'demolish' and op.get('passable') is not False
            and 'window' not in kind and ('door' in kind or kind in {'opening', 'passage', 'archway'}))


def solid_segments(layout):
    """Yield (original wall, start, end) after merging and removing door intervals."""
    env = layout['envelope']
    openings = [op for op in env.get('openings', []) if walkable(op)]
    for wall in env.get('walls', []):
        if wall.get('action') == 'demolish':
            continue
        a, b = wall['start'], wall['end']
        length = math.dist(a, b)
        if length <= EPS:
            raise ValueError(f"{wall['id']} 墙段长度无效")
        u = lv._normalize(lv._sub(b, a))
        half = (wall.get('thickness_mm') or 0) / 2
        cuts = []
        for op in openings:
            if op.get('wall_id') and op['wall_id'] != wall['id']:
                continue
            p, q = (lv._sub(pt, a) for pt in opening_span(op))
            offsets = (lv._cross(u, p), lv._cross(u, q))
            if max(map(abs, offsets)) > half + SNAP or abs(offsets[1] - offsets[0]) > SNAP:
                continue
            lo, hi = sorted([lv._dot(u, p), lv._dot(u, q)])
            if hi > 0 and lo < length:
                cuts.append((max(0, lo), min(length, hi)))
        start = 0.0
        for lo, hi in sorted(cuts) + [(length, length)]:
            if lo - start > EPS:
                yield wall, _move(a, u, start), _move(a, u, lo)
            start = max(start, hi)


def obstacles(layout):
    """Yield (object id, 2 centreline points or 4 wall corners) for routing."""
    for wall, a, b in solid_segments(layout):
        half = (wall.get('thickness_mm') or 0) / 2
        if half > EPS:
            ux, uy = lv._normalize(lv._sub(b, a))
            v = (-uy, ux)
            yield wall['id'], [_move(a, v, -half), _move(b, v, -half),
                               _move(b, v, half), _move(a, v, half)]
        else:
            yield wall['id'], [a, b]
    # Some source drawings already split wall segments around windows.
    for op in layout['envelope'].get('openings', []):
        if op.get('action') != 'demolish' and 'window' in str(op.get('type', '')).lower():
            yield op['id'], list(opening_span(op))


def wall_edges(layout):
    for oid, points in obstacles(layout):
        if len(points) == 2:
            yield oid, *points
        else:
            for a, b in lv._polygon_edges(points):
                yield oid, a, b


def _clip_box(a, b, corners):
    """Clip a segment to the strict interior of a rotated rectangle, ignoring flush edges."""
    lo, hi = 0.0, 1.0
    p = corners[0]
    travel = lv._sub(b, a)
    for q in (corners[1], corners[-1]):
        axis = lv._normalize(lv._sub(q, p))
        length = math.dist(p, q)
        x = lv._dot(lv._sub(a, p), axis)
        dx = lv._dot(travel, axis)
        if abs(dx) < EPS:
            if not EPS < x < length - EPS:
                return None
        else:
            enter, leave = sorted(((EPS - x) / dx, (length - EPS - x) / dx))
            lo, hi = max(lo, enter), min(hi, leave)
            if hi <= lo:
                return None
    return _move(a, travel, (lo + hi) / 2)


def _line_intersection(a, b, c, d):
    """Include crossings at route vertices and routes coincident with the wall."""
    u, v, w = lv._sub(b, a), lv._sub(d, c), lv._sub(c, a)
    det = lv._cross(u, v)
    if abs(det) > EPS:
        t, s = lv._cross(w, v) / det, lv._cross(w, u) / det
        if 0 <= t <= 1 and 0 <= s <= 1:
            return _move(a, u, t)
    else:
        for p in (a, b, c, d):
            if lv._point_to_segment_dist(p, a, b) < EPS and lv._point_to_segment_dist(p, c, d) < EPS:
                return p
    return None


def _issue(code, objects, hint, **details):
    return dict(code=code, severity='error', objects=objects, owner='空间规划师',
                overlap_mm=0, hint=hint, **details)


def _xy(point):
    return [round(value, 2) for value in point]


def route_blocker(path, solids):
    """Continuous intersection, independent of net-width sample spacing."""
    pts = path['polyline']
    for segment, (a, b) in enumerate(zip(pts, pts[1:])):
        for oid, shape in solids:
            hit = _line_intersection(a, b, *shape) if len(shape) == 2 else _clip_box(a, b, shape)
            if hit is not None:
                return _issue('ROUTE_WALL_CROSSING', [path['id'], oid],
                              f"动线 {path['id']} 第 {segment + 1} 段穿入墙窗 {oid}，请经通行洞口重新寻路",
                              segment_index=segment, location=_xy(hit), bottleneck_pt=_xy(hit))
    return None


def wall_conflicts(layout):
    """Return conflicts for placed items and routes against all solid wall spans."""
    invalid = candidate_issues(layout)
    if invalid:
        return invalid
    solids = list(obstacles(layout))
    portals = [op for op in layout['envelope'].get('openings', []) if walkable(op)]
    issues = []
    for p in layout.get('placements', []):
        box = lv.build_placement_obb(p)
        seen = set()
        for oid, shape in solids:
            if oid in seen:
                continue
            if len(shape) == 2:
                hit = _clip_box(*shape, box)
                if hit is None:
                    continue
                info = dict(location=_xy(hit), basis='centreline')
            else:
                intersects, depth, vector = lv.sat_convex_overlap(shape, box)
                if not intersects:
                    continue
                info = dict(overlap_mm=round(depth, 2), push_vector=list(vector), basis='wall_faces')
                # A crossing edge or a contained point provides an actual conflicting location.
                hit = next((q for src, dst in ((box, shape), (shape, box))
                            for a, b in lv._polygon_edges(src)
                            if (q := _clip_box(a, b, dst)) is not None), None)
                if hit is None:
                    hit = next(q for q in box + shape if lv.point_in_polygon(q, box)
                               and lv.point_in_polygon(q, shape))
                info['location'] = _xy(hit)
            issue = _issue('FURNITURE_WALL_COLLISION', [oid, p['id']],
                           f"{p['id']} 侵入墙窗 {oid}，保持底图不动并重新布置该家具组")
            issue.update(info)
            issues.append(issue)
            seen.add(oid)
        # Furniture must leave a passage free even if its leaf/swing is not known.
        for op in portals:
            hit = _clip_box(*opening_span(op), box)
            if hit is not None:
                issues.append(_issue('FURNITURE_OPENING_BLOCKED', [op['id'], p['id']],
                                     f"{p['id']} 侵入通行洞口 {op['id']}，请调整家具位置",
                                     location=_xy(hit)))
    for path in layout.get('circulation', []):
        issue = route_issue(path) or route_blocker(path, solids)
        if issue:
            issues.append(issue)
    return issues


def number(v, bound=1_000_000):
    return type(v) in (int, float) and abs(v) <= bound and math.isfinite(v)


def point(p):
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(map(number, p))


def route_issue(path):
    pts = path.get('polyline')
    rid = path.get('id') or '未编号路径'
    if (not isinstance(pts, (list, tuple)) or not 2 <= len(pts) <= 1000
            or not all(map(point, pts)) or not any(math.dist(pts[0], p) > EPS for p in pts[1:])):
        return _issue('INVALID_ROUTE', [rid], f'{rid} 缺少有效路径，需至少两个不同的毫米坐标点',
                      field='polyline')
    for name, expected in (('start_mm', pts[0]), ('end_mm', pts[-1])):
        endpoint = path.get(name)
        if endpoint is not None and (not point(endpoint) or math.dist(endpoint, expected) > EPS):
            return _issue('INVALID_ROUTE', [rid], f'{rid} 路径与指定端点不一致', field=name)
    return None


def candidate_issues(layout):
    """Reject bad fields with object-level diagnostics before doing any arithmetic."""
    issues = []
    ids = set()
    for key in ('walls', 'openings', 'placements', 'circulation'):
        group = layout['envelope'] if key in ('walls', 'openings') else layout
        items = group.get(key, [])
        if not isinstance(items, list):
            issues.append(_issue('INVALID_LIST', [key], f'{key} 应为清单', field=key))
            continue
        for i, item in enumerate(items):
            oid = item.get('id') if isinstance(item, dict) else None
            if not isinstance(oid, str) or not oid.strip() or oid in ids:
                label = f'{key}[{i}]'
                issues.append(_issue('INVALID_ID', [label], f'{label} 编号缺失或重复 {oid}', field='id'))
                continue
            ids.add(oid)
            if key == 'placements':
                dims = item.get('size_mm')
                if 'category' in item and not isinstance(item['category'], str):
                    issues.append(_issue('INVALID_PLACEMENT', [oid], f'{oid} 类别无效', field='category'))
                if not point(item.get('origin_mm')):
                    issues.append(_issue('INVALID_PLACEMENT', [oid], f'{oid} 缺少有效毫米坐标', field='origin_mm'))
                if not number(item.get('rotation_deg', 0)):
                    issues.append(_issue('INVALID_PLACEMENT', [oid], f'{oid} 旋转角无效', field='rotation_deg'))
                required = ['width', 'depth']
                if isinstance(dims, dict) and dims.get('height') is not None:
                    required.append('height')
                if not isinstance(dims, dict) or any(
                        not number(dims.get(k), 100_000) or dims[k] <= 0 for k in required):
                    issues.append(_issue('INVALID_PLACEMENT', [oid], f'{oid} 家具尺寸无效', field='size_mm'))
            elif key == 'circulation':
                issue = route_issue(item)
                if issue:
                    issues.append(issue)
                try:
                    lv.passage_target(layout, item)
                except ValueError as exc:
                    issues.append(_issue('INVALID_ROUTE', [oid], str(exc), field='target_clear_width_mm'))
    return issues


def unresolved_issues(layout):
    """An explicit to-do is still a blocking problem even after invalid points were separated."""
    issues = []
    for key, code, label in [('unplaced_items', 'UNPLACED_ITEM', '家具未落位'),
                             ('furniture_program_candidates', 'UNPLACED_ITEM', '家具未落位'),
                             ('unresolved_routes', 'UNRESOLVED_ROUTE', '路径未生成')]:
        for i, item in enumerate(layout.get(key) or []):
            row = item if isinstance(item, dict) else {'id': str(item)}
            oid = str(row.get('id') or f'{key}[{i}]')
            reason = row.get('reason') or '缺少可核查的几何位置'
            issues.append(_issue(code, [oid], f'{oid} {label}，{reason}', field=key, reason=reason))
    return issues
