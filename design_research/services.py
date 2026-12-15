"""按家具、实墙和点位卡做平面联动试排。不生成施工尺寸或管线。"""
from collections import Counter
from itertools import combinations
import math

import geometry_reviewer as gr
import layout_validator as lv
import space_assignment as sa
import space_planner as sp

from .wet_study import STATIONS

# 仅供草案筛选，均为本模块的试算参数。
FACE_GAP = 65
ACCESS_WIDTH = 500
STEP = 300
POWER = {'bed', 'sofa', 'desk', '床', '沙发', '书桌'}
TABLE = {'dining_table', '餐桌'}
WET = set(STATIONS['kitchen']['洗涤']).union(*STATIONS['bathroom'].values(),
              ('washing_machine', 'washer', 'dishwasher', '洗衣机', '洗碗机'))
TALL = {'wardrobe', 'tall_cabinet', 'cabinet', 'bookcase', 'fridge', '衣柜', '高柜'}
KIND = {'ceiling_light': 'light', 'wall_light': 'light', 'switch': 'switch',
        'power_socket': 'socket', 'weak_current_socket': 'socket',
        'water_point': 'water', 'drain_point': 'drain'}
LABEL = {'light': '灯位', 'switch': '开关', 'socket': '插座', 'water': '给水',
         'drain': '排水', 'other': '其他点位'}
TRADE = {'light': 'lighting', 'switch': 'power', 'socket': 'power',
         'water': 'plumbing', 'drain': 'plumbing'}


def _distance(pt, poly):
    if lv.point_in_polygon(pt, poly):
        return 0
    return min(lv._point_to_segment_dist(pt, a, b) for a, b in lv._polygon_edges(poly))


def _move(point, axis, distance):
    return [x + u * distance for x, u in zip(point, axis)]


def _ceiling(room, drop):
    poly = [list(p) for p in room['polygon']]
    if poly[0] != poly[-1]:
        poly.append(poly[0][:])
    inner = []
    if drop:
        x, y, r, t = sp._bbox(poly)
        if (len(poly) == 5 and min(r-x, t-y) > STEP*3 and
                set(map(tuple, poly)) == {(x,y),(r,y),(r,t),(x,t)}):
            inner = [[x+STEP,y+STEP], [r-STEP,y+STEP], [r-STEP,t-STEP],
                     [x+STEP,t-STEP], [x+STEP,y+STEP]]
    return dict(room_id=room['id'], outline=poly, step_outline=inner,
                style='周边跌级试排' if inner else '平顶意向', drop_mm=drop if inner or drop == 0 else None)


def _lights(poly, items):
    for item in items:
        if item['category'] in TABLE:
            box = lv.build_placement_obb(item)
            yield [(a+b)/2 for a,b in zip(box[0], box[2])], [item['id']]
    left, bottom, right, top = sp._bbox(poly)
    for fx in (.5, .3, .7):
        for fy in (.5, .3, .7):
            yield [left + fx*(right-left), bottom + fy*(top-bottom)], []


def _supports(p, poly, solids, wall_id=None):
    """Project a room edge to the outer face of a parallel solid segment."""
    for a, b in lv._polygon_edges(poly):
        if math.dist(a,b) < 1 or lv._point_to_segment_dist(p,a,b) > FACE_GAP:
            continue
        u = lv._normalize(lv._sub(b,a))
        n = (-u[1],u[0])
        projection = _move(a, u, lv._dot(lv._sub(p,a), u))
        if not lv.point_in_polygon(_move(projection,n,1), poly):
            n = (-n[0],-n[1])
        for w, c, d in solids:
            if wall_id and w['id'] != wall_id:
                continue
            half = (w.get('thickness_mm') or 0) / 2
            if half <= 0 or abs(lv._dot(lv._sub(c,d),n)) > 1:
                continue
            if abs(lv._dot(lv._sub(projection,c),n)-half) > FACE_GAP:
                continue
            lo, hi = sorted(lv._dot(lv._sub(q,projection),u) for q in (c,d))
            if lo <= -60 and hi >= 60:
                yield w['id'], _move(projection,n,ACCESS_WIDTH*.7)


def _route(layout, rid, approach):
    if not layout.get('connections') or not layout.get('envelope', {}).get('boundary_polygon'):
        return None
    query = dict(id='service_access', from_room='outside', to_room=rid,
                 end_mm=approach, target_clear_width_mm=ACCESS_WIDTH)
    route, _ = sa.route_to_room(layout, query, use_landing=True)
    if route and not sa.route_evidence(layout, route):
        return route['via_openings']


def _cards(layout):
    for pair in layout.get('cards', []):
        if (isinstance(pair, (list,tuple)) and len(pair) == 2 and
                pair[0] == 'mep_point' and isinstance(pair[1], dict)):
            yield pair[1]


def _kind(c):
    subtype=c.get('point_subtype')
    kind = KIND.get(subtype, 'other') if isinstance(subtype,str) else 'other'
    if kind == 'water' and c.get('water_type') in ('drain','drainage','waste'):
        return 'drain'
    return kind


def _links(c):
    links = c.get('linked_object_ids') or {}
    key = 'controlled_lights' if _kind(c) == 'switch' else 'served_equipment_or_furniture'
    ids = links.get(key) if isinstance(links,dict) else None
    return list(dict.fromkeys(s for s in ids if isinstance(s,str) and s)) if isinstance(ids,list) else []


def _datum(c):
    refs = [c.get(k) for k in ('datum_ref_x','datum_ref_y')]
    return (all(isinstance(r,dict) and isinstance(r.get('ref_object_id'),str)
                and r['ref_object_id'] and r.get('is_movable_furniture') is False
                and gr.number(r.get('distance_mm')) and r['distance_mm'] >= 0 for r in refs)
            and refs[0]['ref_object_id'] != refs[1]['ref_object_id'])


def design(layout, options=None):
    """Coordinate previously positioned cards and optional trials without changing the layout."""
    options = options or {}
    enabled = {name for name in ('ceiling','lighting','power','plumbing') if options.get(name,True)}
    ceiling, points, issues, notes = [], [], [], []
    report = dict(ceiling=ceiling, points=points, issues=issues, notes=notes)
    if not enabled:
        return report
    rooms = {r['id']: r for r in layout.get('rooms',[]) if sp._polygon(r.get('polygon'))}
    items = {a['id']: a for a in layout.get('placements',[])}
    floors = {i: sp._footprint(a) for i,a in items.items()}
    occupied = {rid: [a for a in items.values() if a.get('room_id') == rid and
                      a.get('category') in POWER | TABLE] for rid in rooms}
    occupied = {k:v for k,v in occupied.items() if v}
    env = layout.get('envelope',{})
    solids = list(gr.solid_segments(layout)) if env else []
    openings = [op for op in env.get('openings',[]) if op.get('action') != 'demolish']
    swings = [lv.build_door_swing_polygon(op) for op in openings
              if op.get('type') == 'door' and op.get('swing_dir')]
    beams = [b['polygon'] for b in env.get('beams',[]) if sp._polygon(b.get('polygon'))]
    cards = list(_cards(layout))
    known = Counter(c['object_id'] for c in cards if isinstance(c.get('object_id'),str))
    used = set(known) | set(items) | set(rooms)
    by_id = {}

    def issue(code, objects, detail, status='unknown'):
        issues.append(dict(code=code,status=status,objects=objects,detail=detail))
        for oid in objects:
            if oid in by_id and by_id[oid]['status'] != 'risk':
                by_id[oid]['status'] = status

    def add(key, rid, kind, p, links, height=None, source='card', **extra):
        if key is None:
            prefix = {'light':'LT','switch':'SW','socket':'SO'}[kind]
            index = 1
            while f'{prefix}{index:02d}' in used:
                index += 1
            key = f'{prefix}{index:02d}'
            used.add(key)
        pt = dict(id=key, room_id=rid, kind=kind, xy_mm=list(p), height_mm=height, source=source,
                  label=LABEL[kind], links=links, status='unknown' if source=='trial' else 'pass', **extra)
        by_id[key] = pt
        points.append(pt)
        return pt

    if 'ceiling' in enabled:
        drop = options.get('drop_mm')
        if drop is not None and not (gr.number(drop) and drop >= 0):
            issue('ceiling_drop_invalid', [], '未提供有效的非负跌级高度，保留待核。')
            drop = None
        for rid in occupied:
            row = _ceiling(rooms[rid],drop)
            ceiling.append(row)
            if drop and not row['step_outline']:
                issue('ceiling_shape', [rid], '分区不适用矩形周边跌级，待专项核对。')
        if ceiling:
            issue('ceiling_levels', list(occupied), '原顶标高、梁位、设备净空与完成面标高待核。')
    steps = {c['room_id']: c['step_outline'] for c in ceiling if c['step_outline']}

    def overhead(rid, p):
        step = steps.get(rid)
        return (any(_distance(p,b) < 100 for b in beams)
                or any(_distance(p,floors[i]) < 100 for i,a in items.items() if a['category'] in TALL)
                or bool(step and any(lv._point_to_segment_dist(p,a,b) < 100
                                     for a,b in lv._polygon_edges(step[:-1]))))

    def opening(p):
        return any(lv._point_to_segment_dist(p,*gr.opening_span(op)) < 250 for op in openings)

    def occupied_at(p, approach):
        return (any(_distance(p,poly) < 70 or _distance(approach,poly) < ACCESS_WIDTH/2
                    for poly in floors.values())
                or any(_distance(p,s) < 60 or _distance(approach,s) < ACCESS_WIDTH/2 for s in swings))

    # Resolve identities before validating switch links, independent of card order.
    declared = set()
    for c in cards:
        kind = _kind(c)
        if TRADE.get(kind) not in enabled and not (kind == 'other' and enabled - {'ceiling'}):
            continue
        key, p = c.get('object_id'), c.get('point_xy_mm')
        if not isinstance(key,str) or not key.strip() or known[key] != 1 or key in items or key in rooms:
            issue('point_id', [key] if isinstance(key,str) else [], '点位缺少唯一编号，未按重复编号选点。','risk')
            continue
        if not gr.point(p):
            issue('point_position', [key], '卡片缺少有效平面坐标，不代填。')
            continue
        matches = [r for r,row in rooms.items() if lv.point_in_polygon(p,row['polygon'])]
        rid = c.get('room_id') or (matches[0] if len(matches)==1 else None)
        z = c.get('install_height_mm')
        if not gr.number(z):
            z = None
        links = _links(c)
        pt = add(key,rid,kind,p,links,z,point_subtype=c.get('point_subtype'))
        declared.add((rid,kind))
        if rid not in matches:
            issue('point_room', [key], '原点无法唯一对应有效分区，保留卡片坐标。', 'unknown' if len(matches)>1 else 'risk')
        if kind == 'other':
            issue('point_type', [key], '点位类型不明确，不推断用途。')
        if z is None or c.get('height_datum_confirmed') is not True or not _datum(c):
            issue('point_datum', [key], '核对双向固定基准、安装高度及标高基准。')
        if kind == 'light' and c.get('point_subtype') != 'wall_light':
            if c.get('collides_ceiling_step_or_beam') or overhead(rid,p):
                issue('light_clash', [key], '灯位与梁、跌级或高柜投影冲突。','risk')
        elif kind in ('switch','socket','light'):
            binding = c.get('linked_object_ids') or {}
            mounted = binding.get('mounted_on_wall_or_cabinet_id') if isinstance(binding,dict) else None
            if opening(p) or any(_distance(p,s)<60 for s in swings) or c.get('inside_door_swing_zone'):
                issue('opening_clash', [key], '点位落在门窗避让范围或门扇扫掠区。','risk')
            if (c.get('blocked_by_cabinet_back_or_drawer') or
                    any(_distance(p,f)<70 and i!=mounted for i,f in floors.items())):
                issue('point_blocked', [key], '家具或抽拉投影遮挡点位。','risk')
            if rid in rooms:
                support = next(_supports(p,rooms[rid]['polygon'],solids,mounted), None)
                if not support:
                    issue('point_support', [key], '未匹配连续实墙，核对承载墙面或柜体安装依据。')
                else:
                    wall, approach = support
                    pt['wall_id'] = wall
                    route = _route(layout,rid,approach) if not occupied_at(p,approach) else None
                    if route:
                        pt['via_openings'] = route
                    else:
                        issue('point_access', [key], '入口至点位操作区的通路待核。')
        if kind in ('socket','water','drain'):
            if not links:
                issue('point_unbound', [key], '缺少明确的服务设备或家具编号。')
            for ref in links:
                if ref not in items or items[ref].get('room_id') != rid:
                    issue('point_target', [key,ref], '服务对象缺失或不在相同分区。','risk')
                elif kind in ('water','drain'):
                    if items[ref].get('category') not in WET:
                        issue('wet_target', [key,ref], '设备用水或排水需求待核。')
                    elif _distance(p,floors[ref]) > 300:
                        issue('wet_offset', [key,ref], '点位距设备投影超过试算范围，按设备接口资料复核。','risk')
    for a,b in combinations(points,2):
        if (a['xy_mm'] == b['xy_mm'] and a['height_mm'] == b['height_mm']
                and (a['kind']=='light') == (b['kind']=='light')):
            issue('point_overlap', [a['id'], b['id']], '平面位置重合，请核实安装高度和空间。',
                  'risk' if a['height_mm'] is not None else 'unknown')

    if 'lighting' in enabled:
        for rid, furniture in occupied.items():
            if (rid,'light') in declared:
                continue
            poly = rooms[rid]['polygon']
            for p, refs in _lights(poly,furniture):
                if (lv.point_in_polygon(p,poly) and not overhead(rid,p) and
                        min(lv._point_to_segment_dist(p,a,b) for a,b in lv._polygon_edges(poly)) >= 250):
                    add(None,rid,'light',p,refs,source='trial',point_subtype='ceiling_light')
                    break
            else:
                issue('light_pending', [rid], '未找到避开顶面冲突的灯位。')

    def propose(rid, kind, links, targets):
        choices = []
        poly = rooms[rid]['polygon']
        for a,b in lv._polygon_edges(poly):
            length = math.dist(a,b)
            if length < 300:
                continue
            u = lv._normalize(lv._sub(b,a))
            for d in range(150,int(length)-99,150):
                p = _move(a,u,d)
                support = next(_supports(p,poly,solids), None)
                if not support or opening(p) or occupied_at(p,support[1]):
                    continue
                if any(math.dist(p,other['xy_mm']) < 150 for other in points):
                    continue
                distance = min(lv._point_to_segment_dist(p,s,t) for s,t in targets)
                if distance <= 1600:
                    choices.append((distance,p,*support))
        for _,p,wall,approach in sorted(choices)[:6]:
            route = _route(layout,rid,approach)
            if route:
                add(None,rid,kind,p,links,source='trial',wall_id=wall,via_openings=route,
                    point_subtype='switch' if kind=='switch' else 'power_socket')
                return
        issue(kind+'_pending', [rid,*links], '未找到同时满足实墙、避让和通路试算的'+LABEL[kind]+'候选。')

    if 'power' in enabled:
        controls = set()
        served = set()
        for c in cards:
            key = c.get('object_id')
            if not isinstance(key,str) or key not in by_id:
                continue
            if c.get('point_subtype') == 'power_socket':
                served.update(_links(c))
            if _kind(c) != 'switch':
                continue
            if not _links(c):
                issue('switch_unbound', [key], '未指定受控灯位。')
            for ref in _links(c):
                if known[ref] != 1 or not any(light.get('object_id')==ref and
                        _kind(light)=='light' and gr.point(light.get('point_xy_mm')) for light in cards):
                    issue('switch_target', [key,ref], '开关未关联可定位的唯一灯位卡。','risk')
                else:
                    controls.add(ref)
        for rid,furniture in occupied.items():
            missing = [p['id'] for p in points if p['kind']=='light' and p['room_id']==rid
                       and p['id'] not in controls]
            if missing:
                ids = {c['opening_id'] for c in layout.get('connections',[])
                       if rid in (c.get('from_room'), c.get('to_room'))}
                doors = [gr.opening_span(op) for op in openings if op['id'] in ids and gr.walkable(op)]
                if doors and (rid,'switch') not in declared:
                    propose(rid,'switch',missing,doors)
                else:
                    issue('light_control', missing, '缺少入口连接或已有开关未覆盖此灯位。')
            for a in furniture:
                if a['category'] in POWER and a['id'] not in served:
                    propose(rid,'socket',[a['id']],lv._polygon_edges(lv.build_placement_obb(a)))
        for p in points:
            if p['kind']=='light' and p['room_id'] not in occupied and p['id'] not in controls:
                issue('light_control', [p['id']], '灯位未与开关联动，分区用途待核。')

    if 'plumbing' in enabled:
        wet = [k for k,a in items.items() if a.get('category') in WET]
        for key in wet:
            for kind in ('water','drain'):
                if not any(p['kind']==kind and key in p['links'] for p in points):
                    issue(kind+'_missing', [key], '缺少绑定该设备的'+LABEL[kind]+'点位卡，不推断接口位置。')
        if not wet:
            issue('wet_unknown', [], '缺少已落位的用水设备，不按空白分区猜测厨卫或补点。')
        notes.append('给排水限于点位卡与设备的平面核对。接口、立管、接驳条件另核，不生成支管或坡度。')
    if enabled - {'plumbing'}:
        if not occupied:
            issue('service_room_unknown', [], '未识别到有明确居住家具依据的分区，不自动补点。')
        trial = [p['id'] for p in points if p['source']=='trial']
        if trial:
            issue('trial_pending', trial, '试排位置、安装标高、定位基准与现场条件待核。')
        notes.append('仅在有床、书桌、沙发或餐桌依据的分区试排。平顶与跌级均为意向，未指定降高保留待核。')
        notes.append('试算参数为墙面容差65、门窗避让250、操作通路宽500、跌级边带300 mm。粗洞口的门扇方向待核。')
    notes.append('仅作平面联动草案。通过表示所列资料一致，不能作为施工依据。')
    return report
