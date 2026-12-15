"""Independent furniture checks for both HouseSpec and the editor's native plan."""
import math
import re

import layout_validator as lv
from house_bridge import furniture as bridge


# Millimetre coordinates may be rounded to two decimals on a drawing axis.
MM_TOLERANCE = .02
ANGLE_TOLERANCE = 1e-6


def _number(n):
    if type(n) not in (float, int) or not -1e7 <= n <= 1e7:
        raise ValueError('家具投影坐标、尺寸或角度无效')
    return n


def _export(layout, xy):
    """Use the same key, face and orientation as the return path."""
    rows = bridge.export(layout, 0)
    for obj in rows:
        x, y = obj['at']
        obj['at'] = list(xy((x, -y)))
        if 'name' in obj:
            obj['name'] = re.sub(r'[<>"&\x00-\x1f]', ' ', obj['name'])
    return rows


def _errors(p, row, expected, xy):
    """Recover native corners independently of the centre-based exporter."""
    if row.get('key') != expected['key']:
        raise ValueError(p['id'] + ' 设计器家具类型不一致')
    at = [row['x'], row['y']] if 'x' in row and 'y' in row else row.get('at')
    if not isinstance(at, (list, tuple)) or len(at) != 2:
        raise ValueError(p['id'] + ' 缺少设计器家具中心点')
    x, y = map(_number, at)
    rot = _number(row.get('rot'))
    a = math.radians(rot)
    w, d = _number(row.get('w')), _number(row.get('d'))
    if w <= 0 or d <= 0:
        raise ValueError(p['id'] + ' 设计器外廓尺寸无效')
    corners = [(x + u*math.cos(a) - v*math.sin(a), y + u*math.sin(a) + v*math.cos(a))
               for u in (-w/2, w/2) for v in (-d/2, d/2)]
    original = lv.build_placement_obb(p)
    source = [xy(q) for q in original]
    center = xy(tuple((a+b)/2 for a,b in zip(original[0], original[2])))
    # Width/depth swaps and 180-degree reversals can leave all corners unchanged.
    facing = str(p.get('front_axis') or p.get('_house_front_axis') or '').lower()
    dims = p['size_mm']
    sizes = {k:expected[k] for k in ('w','d','h') if k in expected}
    rotation = expected['rot']
    if facing:
        sizes['w'], sizes['d'] = dims['width'], dims['depth']
        if facing.endswith('x'):
            sizes['w'], sizes['d'] = sizes['d'], sizes['w']
        rotation = bridge.FRONT[facing] - p.get('rotation_deg', 0)
    if dims.get('height') is not None:
        sizes['h'] = dims['height']
    errors = dict(
        center_error_mm=math.dist(center, (x, y)),
        corner_error_mm=max(min(math.dist(q, c) for c in corners) for q in source),
        size_error_mm=max(abs(_number(row.get(k)) - value) for k, value in sizes.items()),
        rotation_error_deg=abs(math.remainder(rot - rotation, 360)))
    for field, value in errors.items():
        tolerance = ANGLE_TOLERANCE if field.endswith('_deg') else MM_TOLERANCE
        if not math.isfinite(value) or value > tolerance:
            raise ValueError(f"{p['id']} 设计器家具位置、尺寸或朝向不一致（{field} {value:.4g}）")
    return errors


def _audit(layout, furniture, xy, baseline):
    source = layout.get('placements', [])
    if not isinstance(furniture, list) or len(source) != len(furniture) or any(
            not isinstance(f, dict) for f in furniture):
        raise ValueError('设计器家具清单与当前布局不符')
    ids = {p['id'] for p in source}
    if len(ids) != len(source):
        raise ValueError('原始家具编号重复')
    # Native plans have stable identifiers after the editor binds the placements.
    # HouseSpec itself uses ordering, before these identifiers have been assigned.
    if any('id' in f or 'x' in f or 'y' in f for f in furniture):
        positions = {f['id']: i for i, f in enumerate(furniture) if isinstance(f.get('id'), str)}
        if positions.keys() != ids:
            raise ValueError('设计器家具编号重复或与当前布局不符')
    else:
        positions = {p['id']: i for i, p in enumerate(source)}
    notes, mapping = [], []
    for item, expected in zip(source, baseline, strict=True):
        idx = positions[item['id']]
        row = furniture[idx]
        errors = _errors(item, row, expected, xy)
        front = (expected['rot'] + item.get('rotation_deg', 0)) % 360
        axis = min(bridge.FRONT, key=lambda k: abs(math.remainder(bridge.FRONT[k]-front, 360)))
        origin = 'front_axis' if item.get('front_axis') else (
            'saved' if item.get('_house_front_axis') else 'inferred')
        mapping.append(dict(id=item['id'], index=idx, category=item.get('category'),
                            room_id=item.get('room_id'), key=row['key'], rot=row['rot'],
                            front_axis=axis, orientation_source=origin,
                            fallback=row['key'] == 'freeBox', **errors))
    if any(m['orientation_source'] == 'inferred' for m in mapping):
        notes.append('未指定的床头、设备与座椅方向按外廓、房间边界或桌位推定，需核对。')
    if any(p['size_mm'].get('height') is None for p in source):
        notes.append('未标高度沿用模型示意值，柜内分格、开启方式及设备细节需核对。')
    missing = [m['id'] for m in mapping if m['fallback']]
    if missing:
        notes.append(f'未匹配模型的 {len(missing)} 件物品用同尺寸外廓示意，编号包括 ' + '、'.join(missing[:6]) + '。')
    return notes, mapping


def inspect(layout, furniture, xy):
    """Audit the unedited snapshot before it is made available for review."""
    return _audit(layout, furniture, xy, _export(layout, xy))


def build(layout, xy):
    """Export a new list and check its footprints against the source geometry."""
    furniture = _export(layout, xy)
    notes, mapping = _audit(layout, furniture, xy, furniture)
    return furniture, notes, mapping
