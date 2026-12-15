"""Convert Agent furniture boxes to the designer's centre-based, y-down pose."""
import math

import layout_validator as lv
from design_director.quantities import _matches

# Local axis pointing towards the front of the item (towards the foot for beds).
# The designer has zero rotation for a back facing the top of the drawing.
FRONT = {'-y': 0, '-x': 90, '+y': 180, '+x': 270}
VECTORS = {'-y': (0, -1), '-x': (-1, 0), '+y': (0, 1), '+x': (1, 0)}
CATEGORIES = {
    'nightstand': 'nightstand', 'bedside_table': 'nightstand', '床头柜': 'nightstand',
    'coffee_table': 'coffeeTable', '茶几': 'coffeeTable', 'side_table': 'sideTable',
    'tv_cabinet': 'tvCabinet', 'tv_stand': 'tvCabinet', '电视柜': 'tvCabinet',
    'shoe_cabinet': 'shoeCabinet', '鞋柜': 'shoeCabinet', '餐边柜': 'sideboard',
    'desk_chair': 'officeChair', 'office_chair': 'officeChair', '书椅': 'officeChair',
    '书柜': 'bookshelf', 'bookcase': 'bookshelf', 'bookshelf': 'bookshelf',
    'bench': 'diningBench', 'dining_bench': 'diningBench', '卡座': 'booth',
    'cabinet': 'cabTall', 'joinery_cabinet': 'cabTall', 'storage_cabinet': 'cabTall',
    '储物柜': 'cabTall', '柜体': 'cabTall', 'sideboard': 'sideboard',
    'basin': 'vanity', 'washbasin': 'vanity', '洗面台': 'vanity', '浴室柜': 'vanity',
    'toilet': 'toilet', '马桶': 'toilet', '坐便器': 'toilet', 'bathtub': 'bathtub',
    'shower': 'shower', '淋浴房': 'shower', '淋浴区': 'shower',
    'kitchen': 'counter', 'kitchen_cabinet': 'counter', '橱柜': 'counter',
    'sink': 'counter', 'kitchen_sink': 'counter', '水槽': 'counter', '灶台': 'counter',
    'fridge': 'fridge', 'refrigerator': 'fridge', '冰箱': 'fridge',
    'washer': 'washer', 'washing_machine': 'washer', '洗衣机': 'washer',
    'dryer': 'dryer', 'armchair': 'armchair', 'rug': 'rug', 'plant': 'plant',
    'dresser': 'dresser', 'sofa_bed': 'sofa', 'stool': 'stool', 'island': 'island',
}
SERVICES = {'counter', 'shower', 'toilet', 'vanity', 'bathtub', 'washer', 'dryer', 'fridge', 'island'}
BEDS = {'bed12', 'bed15', 'bed18', 'bed20'}
SINKS = {'sink', 'kitchen_sink', '水槽'}


def _key(p):
    if _matches(p, 'bed'):
        side = min(p['size_mm']['width'], p['size_mm']['depth'])
        return min(((1200, 'bed12'), (1500, 'bed15'), (1800, 'bed18'), (2000, 'bed20')),
                   key=lambda pair: abs(pair[0] - side))[1]
    for category, key in (('wardrobe', 'wardrobe'), ('dining_seat', 'chair'),
                          ('dining_table', 'diningTable'), ('sofa', 'sofa'), ('desk', 'desk')):
        if _matches(p, category):
            if key == 'wardrobe' and (p.get('use_space') or {}).get('extension_mm') == 0:
                return 'cabSlide'
            return key
    return CATEGORIES.get(p['category'].lower().replace(' ', '_'), 'freeBox')


def _rotate(x, y, degrees):
    r = math.radians(degrees)
    return (x * math.cos(r) - y * math.sin(r), x * math.sin(r) + y * math.cos(r))


def _center(p):
    shape = lv.build_placement_obb(p)
    return tuple((a + b) / 2 for a, b in zip(shape[0], shape[2]))


def _axis(layout, p, key, center):
    given = p.get('front_axis') or p.get('_house_front_axis')
    if given:
        if str(given).lower() not in FRONT:
            raise ValueError(f"{p['id']} 家具正面方向无效")
        return given.lower()
    theta = p.get('rotation_deg', 0)
    w, d = p['size_mm']['width'], p['size_mm']['depth']
    if key == 'officeChair':
        desks = [_center(q) for q in layout['placements']
                 if _matches(q, 'desk') and q.get('room_id') == p.get('room_id')]
        if desks:
            desk = min(desks, key=lambda pt: math.dist(center, pt))
            dx, dy = _rotate(desk[0]-center[0], desk[1]-center[1], -theta)
            return max(VECTORS, key=lambda k: dx * VECTORS[k][0] + dy * VECTORS[k][1])
    if key not in BEDS | SERVICES | {'diningBench', 'booth'}:
        return '+y'
    # Use the nearer room edge behind the item for unlabelled bed heads and fixtures.
    room = next((r['polygon'] for r in layout.get('rooms', [])
                 if r['id'] == p.get('room_id')), None)
    along_x = w > d if key in BEDS | {'toilet'} else w < d
    choices = ['-x', '+x'] if along_x else ['-y', '+y']
    if key in ('fridge', 'washer', 'dryer') and abs(w-d) < 100:
        choices = list(VECTORS)
    if not room:
        return choices[0]

    def gap(k):
        dx, dy = VECTORS[k]
        back = _rotate(-dx, -dy, theta)
        half = (w if dx else d) / 2
        distances = (lv._ray_segment_intersect(center, back, a, b)
                     for a, b in lv._polygon_edges(room))
        return min((abs(t - half) for t in distances if t is not None), default=math.inf)
    return min(choices, key=gap)


def _item(layout, p, top):
    key = _key(p)
    x, y = _center(p)
    axis = _axis(layout, p, key, (x, y))
    w, d = p['size_mm']['width'], p['size_mm']['depth']
    if axis.endswith('x'):
        w, d = d, w
    spec = dict(key=key, at=[x, top-y], rot=(FRONT[axis]-p.get('rotation_deg', 0)) % 360, w=w, d=d)
    if p['size_mm'].get('height'):
        spec['h'] = p['size_mm']['height']
    if key == 'counter':
        sink = p['category'].lower() in SINKS
        spec['kit'] = {'depth': d, 'shape': 'I', 'wall': False, 'sink': False, 'hob': False, 'hood': False}
        if sink or p['category'].lower() in ('kitchen', '灶台'):
            spec['kit']['sink' if sink else 'hob'] = dict(leg=0, at=w/2, w=min(700, w*0.8))
    elif key == 'freeBox':
        spec['name'] = '外廓示意 · ' + p['category'][:40]
        spec.setdefault('h', 700)
    return spec, axis


def export(layout, top):
    """Keep placement order. The browser creates random IDs which the caller rebinds."""
    return [_item(layout, p, top)[0] for p in layout.get('placements', [])]


def _number(item, field):
    value = item.get(field)
    if type(value) not in (float, int) or not -1e6 <= value <= 1e6:
        raise ValueError('设计器家具坐标、尺寸或角度无效')
    return value


def changes(layout, top, plan):
    """Read only x, y and rot. Caller verifies the remaining native fields against its snapshot."""
    items = plan.get('furniture') if isinstance(plan, dict) else None
    placed = layout.get('placements', [])
    if not isinstance(items, list) or len(items) != len(placed):
        raise ValueError('请保留原有家具清单，暂不支持增删家具')
    lookup = {r['id']: r for r in items if isinstance(r, dict) and isinstance(r.get('id'), str)}
    if len(lookup) != len(placed) or lookup.keys() != {p['id'] for p in placed}:
        raise ValueError('家具编号与本版不一致，请重新下载设计器')
    pinned = {card.get('object_id') for _, card in layout.get('cards', [])}
    delta = {}
    for p in placed:
        ident = p['id']
        native = lookup[ident]
        spec, axis = _item(layout, p, top)
        if (native.get('key') != spec['key'] or any(_number(native, k) != spec[k]
                for k in ('w', 'd', 'h') if k in spec)):
            raise ValueError(ident + ' 类型或尺寸已改变，请只移动或旋转活动家具')
        x, y, angle = (_number(native, k) for k in ('x', 'y', 'rot'))
        turn = (spec['rot'] - angle + 180) % 360 - 180
        if abs(turn) < 1e-8 and math.dist([x, y], spec['at']) < 1e-6:
            continue
        if (ident in pinned or ident.startswith('J') or p.get('fixed') or p.get('locked')
                or p.get('movable') is False or p.get('joinery') or spec['key'] in SERVICES):
            raise ValueError(ident + ' 是固定家具、构造卡关联对象或厨卫设备，请通过草图修改意见调整')
        if p.get('fixed_rotation') and abs(turn) >= 1e-8:
            raise ValueError(ident + ' 已锁定角度，不能旋转')
        before = p.get('rotation_deg', 0)
        rotation = before if abs(turn) < 1e-8 else (before + turn) % 360
        dx, dy = _rotate(p['size_mm']['width']/2, p['size_mm']['depth']/2, rotation)
        delta[ident] = dict(origin_mm=[round(x-dx, 6), round(top-y-dy, 6)], rotation_deg=rotation)
        if not p.get('front_axis'):
            delta[ident]['_house_front_axis'] = axis
    return delta
