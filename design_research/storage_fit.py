"""Measure cabinet frontage and test one optional storage position at a time.

Trial sizes and clearance are explicit design assumptions in mm. No hypothetical
piece is added to a design, assigned a user, or counted towards its capacity.
"""
import math
import re
from collections import Counter

from design_director import usability as use
import geometry_reviewer as gr
import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone as zone


_EXCLUDE = re.compile(
    r'kitchen|toilet|bath|shower|lavatory|utility|equipment|laundry|shaft|wet|terrace|balcony|'
    r'corridor|passage|circulation|stairs?|outside|garage|\bwc\b|厨房|厨区|卫生间|卫浴|主卫|次卫|'
    r'客卫|洗手间|浴室|厕所|阳台|露台|过道|走廊|走道|过厅|交通|楼梯|管井|设备|洗衣区', re.I)
_WET_ITEMS = re.compile(r'kitchen|toilet|shower|sink|cooktop|stove|hob|bath|basin|vanity|^wc$|'
                        r'马桶|坐便器|台盆|灶|淋浴|浴缸|水槽|洗菜池|橱柜')
_ERRORS = (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError)


def _front(item, rule):
    # Width is a local measurement. A front facing local X runs along depth.
    side = item.get('front_axis') or rule['sides'][0]
    return side.lower(), item['size_mm']['depth' if side.lower().endswith('x') else 'width']


def _free(shape, rid, context):
    shell, rooms, static, doors = context
    box = sp._bbox(shape)
    return (rid in rooms and zone._within(shape, box, rooms[rid]) and zone._within(shape, box, shell)
            and not any(sp._near(box, b) and sp._collides(shape, obstacle) for _, obstacle, b in static)
            and not any(sp._near(box, b) and zone._swing_overlap(shape, s) for _, s, b in doors))


def _existing(layout, p, rule, context):
    """Recompute access. Neither a cached review nor a narrow test patch proves the full frontage."""
    side, width = _front(p, rule)
    if side not in rule['sides'] or (not p.get('front_axis') and len(rule['sides']) > 1):
        return 'unknown', '柜体正面和操作方向需核对'
    if not p.get('room_id'):
        return 'unknown', '柜体所在分区待核'
    body = sp._footprint(p)
    if (not _free(body, p['room_id'], context)
            or any(sp._collides(body, sp._footprint(q)) for q in layout['placements'] if q is not p)
            or any(gr._clip_box(a, b, body) for _, a, b in sp._doors(layout))):
        return 'blocked', '柜体越界或与已有物件、门墙冲突'
    sides = rule['sides'] if rule['mode'] == 'all' else [side]
    for face in sides:
        span = max(width if face == side else 0, rule.get('span_mm') or 0) or None
        check = use._check(layout, p, dict(rule, sides=[face], span_mm=span), context)
        if check['status'] != 'pass':
            return check['status'], check['reason']
    return 'pass', '柜前全宽、开启伸出和入口到位路径通过试算'


def assess(layout, target_mm=None):
    """Count placed and accessible cabinet frontages separately, never volume."""
    if target_mm is not None and (not gr.number(target_mm) or target_mm < 0):
        raise ValueError('收纳目标应为非负毫米数')
    items = []
    placed = layout.get('placements') or []
    ids = set()
    context = None
    for p in placed:
        if use._kind(p) != 'wardrobe':
            continue
        zone._check_item(p)
        if p['id'] in ids:
            raise ValueError('收纳柜编号重复')
        ids.add(p['id'])
        rule = use.spec(p)
        side, width = _front(p, rule)
        try:
            if context is None:
                context = zone.prepare(layout)
            status, reason = _existing(layout, p, rule, context)
        except _ERRORS:
            status, reason = 'unknown', '缺少可核对的几何或通行资料'
        items.append(dict(id=p['id'], room_id=p.get('room_id'), width_mm=width, front_axis=side,
                          status=status, reason=reason))
    installed = round(sum(r['width_mm'] for r in items), 3)
    usable = round(sum(r['width_mm'] for r in items if r['status'] == 'pass'), 3)
    notes = ['按布置清单统计柜体正面长度，单位为毫米。内部净容积、分格和收口需另核。']
    if any(r['status'] != 'pass' for r in items):
        notes.append('未能核实开合和到位条件的柜体不计入可用长度。')
    return dict(installed_mm=installed, usable_mm=usable, target_mm=target_mm,
                gap_mm=None if target_mm is None else max(0, round(target_mm - usable, 3)),
                items=items, notes=notes)


def _strip(a, b, half, extra=0):
    """Conservative keep-out for a portal or a segment traversed by a moving disk."""
    axis = lv._normalize(lv._sub(b, a)) if math.dist(a, b) > gr.EPS else (1, 0)
    normal = (-axis[1], axis[0])
    return [gr._move(gr._move(pt, axis, x), normal, y)
            for pt, x, y in ((a, -extra, -half), (b, extra, -half), (b, extra, half), (a, -extra, half))]


def _protected(layout, ctx):
    """Do not take over a work surface, a pullback sweep or an already reserved route."""
    yield from (shape for _, shape, _ in ctx[2])
    yield from (sp._footprint(p) for p in layout['placements'])
    for op in layout['envelope'].get('openings', []):
        if op.get('action') != 'demolish':
            # Keep the front of openings unobstructed even for unconfirmed window sill heights.
            yield _strip(*gr.opening_span(op), 500 if gr.walkable(op) else 350)
    paths = []
    widths = (layout.get('validation') or {}).get('min_clear_widths') or {}
    for p in layout.get('circulation', []):
        target = lv.passage_target(layout, p)
        if not target:
            raise ValueError('通行预留宽度待核')
        # Protect an already achieved width even if the original target was narrower.
        # Leave one trial increment on each side to allow for off-centre paths.
        paths.append((p['polyline'], max(target, widths.get(p['id']) or 0) + 100))
    for row in use._inspect(layout, use._rules(layout), ctx):
        if row.get('polygon'):
            yield row['polygon']
        if row.get('route'):
            paths.append((row['route']['polyline'], row['route']['target_clear_width_mm']))
    for scene in (layout.get('scene_review') or {}).get('checks', []):
        paths.extend((a['polyline'], a['diameter_mm']) for a in scene.get('actors', []) if a.get('polyline'))
    seen = set()
    for points, width in paths:
        if not width:
            raise ValueError('通行预留宽度待核')
        for a, b in zip(points, points[1:] or points):
            key = (tuple(a), tuple(b), width)
            if key not in seen:
                seen.add(key)
                yield _strip(a, b, width / 2, width / 2)


def _gaps(a, b, obstacles, depth):
    """Project blockers touching the full cabinet + operating strip onto a room edge.

    A concave return inside this strip splits the available edge even when the
    four trial corners would all lie inside the room. Limit tests below confirm it.
    """
    u = lv._normalize(lv._sub(b, a))
    length = math.dist(a, b)
    blocked, beyond = [], []
    for shape in obstacles:
        local = [lv._sub(pt, a) for pt in shape]
        y = [lv._cross(u, p) for p in local]
        if max(y) <= gr.EPS:
            continue
        x = [lv._dot(u, p) for p in local]
        if min(x) < length and max(x) > 0:
            if min(y) < depth - gr.EPS:
                blocked.append((min(x), max(x)))
            elif min(y) < depth + 50:
                beyond.append((min(x), max(x)))
    cursor = 0
    for left, right in sorted(blocked) + [(length, length)]:
        # 50 mm trial increments, 450..2400 mm per independent unit.
        width = min(2400, 50 * math.floor((left - cursor + gr.EPS) / 50))
        if width >= 450:
            start = (left + cursor - width) / 2
            tight = any(lo < start + width and hi > start for lo, hi in beyond)
            yield gr._move(a, u, start), width, tight
        cursor = max(cursor, right)


def _priority(room, placed):
    label = ' '.join(str(room.get(k, '')) for k in ('kind', 'name', 'type', 'function'))
    if _EXCLUDE.search(label) or any(_WET_ITEMS.search(p['category'].lower()) for p in placed):
        return None
    beds = [p for p in placed if use._kind(p) == 'bed']
    if any(p.get('resident') for p in beds):
        return 0
    return 1 if beds else 2 if placed else 3


def _trials(layout, context, obstacles):
    _, graph = sa._network(layout)
    limits = list(lv._polygon_edges(context[0][0]))
    budget = 600
    for room in layout.get('rooms', []):
        rid = room['id']
        placed = [p for p in layout['placements'] if p.get('room_id') == rid]
        priority = _priority(room, placed)
        if (priority is None or not sa._chain(graph, 'outside', rid)
                or any(use._kind(p) == 'wardrobe' and use.spec(p)['extension_mm'] is None for p in placed)):
            continue
        poly = context[1][rid][0]
        if sum(lv._cross(a, b) for a, b in lv._polygon_edges(poly)) < 0:
            poly = list(reversed(poly))
        edges = lv._polygon_edges(poly)
        blocks = [*obstacles, *limits, *edges]
        for a, b in edges:
            if math.dist(a, b) < 450:
                continue
            budget -= 1
            if budget < 0:
                return
            angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360
            for depth in (600, 350):
                for pt, width, tight in _gaps(a, b, blocks, depth + 600):
                    yield (priority, -width, -depth, rid, list(pt), angle, tight)


def proposals(layout, limit=12):
    """Independent optional locations only. Never sum their widths or install them automatically."""
    if type(limit) is not int or limit < 0:
        raise ValueError('试排数量应为非负整数')
    if not limit or not layout.get('rooms') or not layout.get('connections') or layout.get('unresolved_routes'):
        return []
    base = dict(layout, placements=layout.get('placements', []))
    if any(p.get('id') == '_storage_trial' for p in base['placements']):
        return []
    try:
        context = zone.prepare(base)
        obstacles = list(_protected(base, context))
        candidates = sorted(_trials(base, context, obstacles))
    except _ERRORS:
        return []
    # Try one position in each furnished room first, then the remaining variants.
    counts = Counter()
    ranked = []
    for entry in candidates:
        rid = entry[3]
        ranked.append((entry[0] == 3, counts[rid], entry))
        counts[rid] += 1
    out = []
    for _, _, entry in sorted(ranked)[:48]:
        priority, negwidth, negdepth, rid, origin, angle, tight = entry
        width, depth = -negwidth, -negdepth
        rule = dict(sides=['+y'], depth_mm=600, approach_mm=500, extension_mm=0,
                    mode='all', level='advisory')
        spec = dict(category='storage_cabinet', room_id=rid, origin_mm=origin,
                    rotation_deg=angle, use_space=rule, front_axis='+y')
        item = dict(spec, id='_storage_trial', size_mm=dict(width=width, depth=depth))
        body = sp._footprint(item)
        if not _free(body, rid, context):
            continue
        trial = dict(base, placements=[*base['placements'], item])
        if any(item['id'] in w['objects'] for w in sa.opening_risks(trial, trial['placements'])):
            continue
        check = use._check(trial, item, use.spec(item), context)
        if check['status'] != 'pass':
            continue
        reason = ('睡眠区' if priority <= 1 else '分区') + '边缘余量，按无外伸柜门、柜前 600 mm 试排。墙面与收口待核。'
        if tight:
            reason += '操作区前缘附近有障碍或预留范围，进深余量需复尺。'
        if priority == 3:
            reason += '原分区用途待核。'
        out.append(dict(spec, width_mm=width, depth_mm=depth, footprint=body, operation=check['polygon'],
                        reason=reason))
        if len(out) >= min(limit, 12):
            break
    return out
