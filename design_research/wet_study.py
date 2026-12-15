"""Read-only trials in explicitly identified kitchens and bathrooms.

All lengths are in mm. No fixture, drain, appliance supply, door or room type is
inferred from a raster, a room's dimensions or the furniture in another room.
"""
import math

import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director import alternatives, usability as use


ROOMS = {'kitchen': ('厨房', 'kitchen'),
         'bathroom': ('卫浴', 'bathroom', 'toilet', '卫生间', '浴室', '洗手间')}
SOURCES = ('verified', 'measured', 'confirmed', 'user_provided', 'surveyed')
STATIONS = {
    'kitchen': {
        '洗涤': ('sink', 'kitchen_sink', '水槽', '洗菜池'),
        '备餐': ('prep_counter', 'prep_table', 'prep_surface', 'movable_counter', '备餐台', '切菜台', '活动台'),
        '烹饪': ('stove', 'hob', 'cooktop', '灶台', '炉灶'),
    },
    'bathroom': {
        '盥洗': ('basin', 'washbasin', 'vanity', 'vanity_cabinet', 'bathroom_sink', '台盆', '洗面台', '洗手台', '台盆柜'),
        '如厕': ('toilet', 'wc', '马桶', '坐便器'),
        '淋浴或浴缸': ('shower', 'shower_zone', 'bathtub', '淋浴间', '淋浴区', '浴缸'),
    }
}
FRIDGE = ('fridge', 'refrigerator', '冰箱')
RACK = ('shelf', 'storage_rack', 'rack', '储物架', '置物架')
PORTABLE = FRIDGE + RACK + ('movable_counter', 'prep_table', '活动台')
EXTENSION = FRIDGE + ('vanity', 'vanity_cabinet', '台盆柜')
ERRORS = (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, IndexError)


def _rooms(layout):
    for room in layout.get('rooms', []):
        if room.get('status') in SOURCES and isinstance(room.get('id'), str) and room['id'].strip():
            for kind, names in ROOMS.items():
                if str(room.get('kind', '')).lower() in names:
                    yield room, kind


def _check(label, status, detail, **extra):
    return dict(label=label, status=status, detail=detail, **extra)


def _rule(item, kind):
    """Keep supplied directions and stricter requirements. Never invent drawer travel."""
    rule = use.spec(item) or {}
    raw = item.get('use_space') or {}
    extension = raw.get('extension_mm', None if item['category'] in EXTENSION else 0)
    if rule.get('level') == 'required':
        return dict(rule, extension_mm=extension)
    depth = lv.DEFAULT_FRONT_CLEARANCE_MM['kitchen_cabinet' if kind == 'kitchen' else 'toilet']
    return dict(label='操作面', level='advisory', mode=rule.get('mode','any'),
                sides=rule.get('sides', [str(item.get('front_axis') or '+y').lower()]),
                depth_mm=raw.get('depth_mm', depth), span_mm=rule.get('span_mm'),
                approach_mm=raw.get('approach_mm', 500),
                extension_mm=extension)


def _station(layout, ctx, kind, station, item):
    label = station + ' · ' + item['id']
    rule = _rule(item, kind)
    body = sp._footprint(item)
    if not use_zone._within(body, sp._bbox(body), ctx[1][item['room_id']]):
        return _check(label, 'risk', '设施外廓超出所属空间'), []
    if rule['extension_mm'] is None:
        return _check(label, 'unknown', '缺少柜门、抽屉或设备开启伸出量'), []
    if not rule['approach_mm'] or not rule['depth_mm']:
        return _check(label, 'unknown', '缺少操作进深或通行目标'), []
    # For an all-side requirement, every side needs its own entrance path.
    rules = [dict(rule,sides=[s]) for s in rule['sides']] if rule['mode']=='all' else [rule]
    results = [use._check(layout, item, r, ctx) for r in rules]
    status = min((r['status'] for r in results), key=('blocked','unknown','pass').index)
    chosen = [r for r in results if r['status']==status]
    if status == 'pass':
        detail = f"操作进深 {rule['depth_mm']:g} mm，按 {rule['approach_mm']:g} mm 核对，入口可达"
    else:
        detail = '。'.join(dict.fromkeys(r['reason'] for r in chosen))
    checks = _check(label, 'risk' if status=='blocked' else status, detail)
    return checks, results


def _kitchen(layout, room, by_role):
    label = '洗涤 → 备餐 → 烹饪'
    stations = [by_role[k] for k in STATIONS['kitchen']]
    if any(len(rows)!=1 or rows[0]['status']!='pass' for rows in stations):
        return _check(label, 'unknown', '需先确认各工位的唯一可达操作点')
    points = [rows[0]['route']['end_mm'] for rows in stations]
    width = max(rows[0]['approach_mm'] for rows in stations)
    path = [points[0]]
    for a,b in zip(points, points[1:]):
        if math.dist(a,b) < 1:
            return _check(label, 'unknown', '工位操作点重合，需复核工作面')
        leg = sp._route(layout, dict(target_clear_width_mm=width), a, b, landing=room['polygon'])
        if not leg:
            return _check(label, 'risk', f'按 {width:g} mm 试算，未找到房间内连续操作路线')
        path.extend(leg[1:])
    length = round(sum(math.dist(a,b) for a,b in zip(path,path[1:])))
    return _check(label, 'pass', f'按 {width:g} mm 试算，三处操作点间的路线共 {length} mm',
                  polyline=path, length_mm=length)


def _bath(items, by_role):
    label = '干湿区操作面'
    wet = [sp._footprint(p) for p in items if p['category'] in STATIONS['bathroom']['淋浴或浴缸']]
    dry = by_role['盥洗'] + by_role['如厕']
    overlap = [r['id'] for r in dry if r.get('polygon') and any(
        sp._collides(r['polygon'], area) for area in wet)]
    if overlap:
        return _check(label, 'risk', '、'.join(overlap)+' 操作面侵入淋浴或浴缸外廓')
    if (not wet or not by_role['盥洗'] or not by_role['如厕']
            or any(r['status']!='pass' for r in dry+by_role['淋浴或浴缸'])):
        return _check(label, 'unknown', '需确认洗浴外廓及盥洗、如厕操作面')
    return _check(label, 'pass', '盥洗、如厕操作面与洗浴外廓未重叠，隔水效果另核')


def _doors(layout, ctx, rid, items, by_role):
    label = '开门扫掠'
    ids = {c['opening_id'] for c in layout.get('connections', [])
           if rid in (c['from_room'], c['to_room'])}
    sectors = {oid:shape for oid,shape,_ in ctx[3]}
    areas = [(p['id'], sp._footprint(p)) for p in items]
    areas.extend((r['id'], r['polygon']) for rows in by_role.values() for r in rows if r.get('polygon'))
    hits = [oid+' 与 '+pid for oid,sector in sectors.items()
            for pid,poly in areas if use_zone._swing_overlap(poly,sector)]
    if hits:
        return _check(label, 'risk', '门扇扫掠与设施或操作面相交，'+'、'.join(dict.fromkeys(hits)))
    if not ids or not ids<=sectors.keys() or not items:
        return _check(label, 'unknown', '缺少可核对的入口、门扇开启资料或设施落位')
    return _check(label, 'pass', '已知门扇扫掠未碰到图示设施及已核操作面')


def _review(layout, room, kind, ctx):
    rid = room['id']
    checks = []
    items = [p for p in layout.get('placements',[]) if p.get('room_id')==rid]
    # A missing link in the room graph is not a measured clearance failure.
    _, graph = sa._network(layout)
    approach = layout if sa._chain(graph, 'outside', rid) else dict(layout, connections=[])
    roles = dict(STATIONS[kind], 置物=RACK)
    if kind=='kitchen':
        roles['冷藏'] = FRIDGE
    by_role = {name:[] for name in roles}
    for name, categories in roles.items():
        members = [p for p in items if p['category'] in categories]
        if not members and name in STATIONS[kind]:
            checks.append(_check(name, 'unknown', '缺少对应设施的落位资料'))
        for p in members:
            check, results = _station(approach,ctx,kind,name,p)
            checks.append(check)
            by_role[name].extend(results or [dict(id=p['id'], status=check['status'])])
    task = _kitchen(layout,room,by_role) if kind=='kitchen' else _bath(items,by_role)
    checks.extend([task, _doors(layout,ctx,rid,items,by_role)])
    seen = {r['status'] for r in checks}
    status = 'ready' if 'unknown' not in seen else 'unknown' if seen=={'unknown'} else 'partial'
    return dict(room_id=rid, kind=kind, status=status, checks=checks, work_mm=task.get('length_mm'))


def assess(layout):
    """Report evidence coverage separately from the number of measured risks."""
    rows, notes = [], []
    try:
        rooms = list(_rooms(layout))
        if rooms:
            ctx = use_zone.prepare(layout)
            rows = [_review(layout,r,k,ctx) for r,k in rooms]
    except ERRORS:
        notes.append('厨卫底图、设施或操作尺寸无法复核，未计入结果。')
    missing = [k for k in ROOMS if not any(r['kind']==k for r in rows)]
    for key in missing:
        notes.append(ROOMS[key][0]+'位置或用途待核，保留原有设备与管线。')
    if rows:
        notes.append('只比较图上操作条件。未指定时厨房和卫浴分别试用 900、600 mm 操作进深，'
                     '到位路径按 500 mm 试算。管线、烟道、隔水及实际设备尺寸另核。')
    checks = [c for row in rows for c in row['checks']]
    unknown = len(missing) + sum(c['status']=='unknown' for c in checks)
    risks = sum(c['status']=='risk' for c in checks)
    status = 'unknown' if not any(c['status']!='unknown' for c in checks) else 'partial' if unknown else 'ready'
    return dict(status=status, rooms=rows, risks=risks, unknown=unknown, notes=notes)


def _gain(before, after):
    """Accept only a measured gain without changing any existing pass into a risk."""
    resolved = 0
    for a,b in zip(before['checks'], after['checks']):
        if a['status']==b['status']:
            continue
        if b['status']!='pass':
            return
        resolved += a['status']=='risk'
    old, new = before['work_mm'], after['work_mm']
    if old is not None and (new is None or new>old):
        return
    saved = old-new if old is not None else 0
    if resolved or saved:
        return resolved, saved


def _moves(layout, room, kind, ctx, blocked):
    if room.get('fixed') or room.get('locked'):
        return
    current = _review(layout,room,kind,ctx)
    if not current['work_mm'] and not any(c['status']=='risk' for c in current['checks']):
        return
    old_risks = {r['opening_id'] for r in sa.opening_risks(layout, layout['placements'])}
    for p in layout['placements']:
        if (p.get('room_id')!=room['id'] or p['id'] in blocked or p.get('movable') is not True
                or p['category'] not in PORTABLE or any(p.get(k) for k in (
                    'group_id','plumbed','drain','water_supply','gas','services','built_in','pinned',
                    'anchored','structural','water_connection','fixed_position'))):
            continue
        obstacles = list(sp._obstacles(layout,[q for q in layout['placements'] if q!=p]))
        tries = 0
        for change in use._poses(layout, [p]):
            if not use._clear(layout, change, room['polygon'], obstacles):
                continue
            trial = dict(layout,placements=[change.get(q['id'],q) for q in layout['placements']])
            if any(r['opening_id'] not in old_risks for r in sa.opening_risks(trial, trial['placements'])):
                continue
            gain = _gain(current,_review(trial,room,kind,ctx))
            if gain:
                resolved, saved = gain
                reason = f"在 {room['id']} 内调整 {p['id']}"
                if resolved:
                    reason += f'，减少 {resolved} 项操作风险'
                if saved:
                    reason += f'，洗切炒路线缩短 {saved} mm'
                pose = change[p['id']]
                yield gain,dict(id=p['id'],origin_mm=pose['origin_mm'],
                                rotation_deg=pose['rotation_deg'],reason=reason)
            tries += 1
            if tries>=32:
                break


def proposals(layout, limit=8):
    """Independent one-item trials only. Caller must revalidate the whole plan."""
    if type(limit) is not int or limit<=0:
        return []
    try:
        rooms = list(_rooms(layout))
        if not rooms:
            return []
        ctx = use_zone.prepare(layout)
        blocked = alternatives._blocked(layout)
        moves = [pair for room,kind in rooms for pair in _moves(layout,room,kind,ctx,blocked)]
        return [move for _,move in sorted(moves,key=lambda x:x[0],reverse=True)[:limit]]
    except ERRORS:
        return []
