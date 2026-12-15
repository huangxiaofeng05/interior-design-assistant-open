"""房间净轮廓的地面排版和逐边立面试排。所有坐标系均以毫米计。"""

import math

from dwelling_vertical import clear_height, heights
from geometry_reviewer import EPS, number, opening_span, point


def _edges(poly):
    return zip(poly, poly[1:] + poly[:1])


def _area(poly):
    return sum(a[0]*b[1] - a[1]*b[0] for a, b in _edges(poly)) / 2


def _merge(spans):
    merged = []
    for lo, hi in sorted(spans):
        if hi - lo <= EPS:
            continue
        if merged and lo <= merged[-1][1] + EPS:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return merged


def _subtract(spans, holes):
    result = []
    cuts = _merge(holes)
    for lo, hi in spans:
        for x, y in cuts:
            if x >= hi:
                break
            if x > lo + EPS:
                result.append([lo, x])
            lo = max(lo, y)
        if hi > lo + EPS:
            result.append([lo, hi])
    return result


def _slice(poly, axis, v):
    """Even-odd line intersection, excluding portions on the room perimeter."""
    crossings, perimeter = [], []
    for p, q in _edges(poly):
        x, y = p[axis], q[axis]
        a, b = p[1-axis], q[1-axis]
        if abs(x-v) < EPS and abs(y-v) < EPS:
            perimeter.append(sorted((a, b)))
        elif min(x, y) <= v < max(x, y):
            crossings.append(a + (b-a)*(v-x)/(y-x))
    crossings.sort()
    return _subtract(_merge(zip(crossings[::2], crossings[1::2])), perimeter)


def _clip(poly, axis, value, sign):
    """Half-plane clipping. Signed area cancels any coincident boundary bridges."""
    result = []
    for p, q in _edges(poly):
        a, b = p[axis]-value, q[axis]-value
        if (a*sign >= 0) != (b*sign >= 0):
            result.append([x + (y-x)*a/(a-b) for x, y in zip(p, q)])
        if b*sign >= 0:
            result.append(q)
    return result


def _phase(runs, step, base):
    """Maximize smallest end piece over wall/floor runs, favor full tile edges."""
    residues = sorted({(v-base) % step for run in runs for v in run} | {0})
    mids = [(a+b)/2 for a, b in zip(residues, residues[1:] + [residues[0]+step])]

    def score(offset):
        smallest, aligned = step, 0
        for a, b in runs:
            smallest = min(smallest, b-a)
            for size in ((base+offset-a) % step, (b-base-offset) % step):
                if min(size, step-size) < EPS:
                    aligned += 1
                else:
                    smallest = min(smallest, size)
        return round(smallest, 6), aligned

    best = max(residues + mids, key=score)
    return base + (best-step if best > EPS else 0), score(best)[0], score(0)[0]


def _grid(origin, maximum, step):
    if maximum - origin > 20000*step:
        raise ValueError("排版分格过密，请检查模数及毫米单位")
    n = math.ceil((maximum - origin - EPS)/step)
    return [origin + i*step for i in range(n+1)]


def _floor(room_id, poly, tile):
    orthogonal = all(min(abs(p[k]-q[k]) for k in (0, 1)) <= EPS for p, q in _edges(poly))
    coords = [sorted(set(values)) for values in zip(*poly)]
    origins, after, before, grids, seams = [], [], [], [], []
    for k in (0, 1):
        lo, hi = coords[k][0], coords[k][-1]
        runs = {(lo, hi)}
        if orthogonal:
            bands = coords[1-k]
            runs = {tuple(span) for a, b in zip(bands, bands[1:])
                    for span in _slice(poly, 1-k, (a+b)/2)}
        origin, best, initial = _phase(runs, tile[k], lo)
        origins.append(origin)
        after.append(best)
        before.append(initial)
        grid = _grid(origin, hi, tile[k])
        grids.append(grid)
        for v in grid[1:-1]:
            for a, b in _slice(poly, k, v):
                seams.append([[v, a], [v, b]] if k == 0 else [[a, v], [b, v]])

    xs, ys = grids
    if (len(xs)-1)*(len(ys)-1) > 100000:
        raise ValueError("地面排版格数超限，请检查模数及毫米单位")
    full = cut = 0
    covered = 0.0
    for x, right in zip(xs, xs[1:]):
        strip = _clip(_clip(poly, 0, x, 1), 0, right, -1)
        for y, top in zip(ys, ys[1:]):
            piece = _clip(_clip(strip, 1, y, 1), 1, top, -1)
            area = abs(_area(piece))
            if area <= EPS:
                continue
            covered += area
            if math.isclose(area, tile[0]*tile[1], abs_tol=EPS):
                full += 1
            else:
                cut += 1
    area = abs(_area(poly))
    if not math.isclose(covered, area, abs_tol=0.01):
        raise ValueError(f"{room_id} 地面裁切面积不闭合")
    return dict(room_id=room_id, polygon=poly, tile_mm=list(tile), origin_mm=origins,
                area_m2=round(area/1e6, 8), covered_m2=round(covered/1e6, 8),
                full_count=full, cut_count=cut, piece_count=full+cut, seams=seams,
                min_edge_mm=min(after) if orthogonal else None,
                before_min_edge_mm=min(before) if orthogonal else None)


def _project(a, u, length, ends, tolerance):
    p, q = ends
    if not (point(p) and point(q)):
        return None
    distances = [(v[0]-a[0])*u[1] - (v[1]-a[1])*u[0] for v in ends]
    if max(map(abs, distances)) > tolerance+EPS or abs(distances[0]-distances[1]) > 1:
        return None
    x, y = sorted((v[0]-a[0])*u[0] + (v[1]-a[1])*u[1] for v in ends)
    x, y = max(0, x), min(length, y)
    if y-x > EPS:
        return [x, y]


def _wall_counts(bands, xs, zs, tile):
    """Each grid cell contributes once, including cells split by an opening."""
    if (len(xs)-1)*(len(zs)-1) > 100000:
        raise ValueError("墙面排版格数超限，请检查模数及毫米单位")
    cells = {}
    for bottom, top, runs in bands:
        for j, (z, high) in enumerate(zip(zs, zs[1:])):
            h = min(top, high)-max(bottom, z)
            if h <= EPS:
                continue
            for i, (x, right) in enumerate(zip(xs, xs[1:])):
                width = sum(max(0, min(right, b)-max(x, a)) for a, b in runs)
                if width > EPS:
                    cells[i, j] = cells.get((i, j), 0) + h*width
    full = sum(math.isclose(v, tile[0]*tile[1], abs_tol=EPS) for v in cells.values())
    return dict(piece_count=len(cells), full_count=full, cut_count=len(cells)-full,
                covered_m2=round(sum(cells.values())/1e6, 8))


def _wall_grid(spans, openings, tile, height):
    """Leave the whole horizontal opening blank when the vertical extent is unknown."""
    holes = []
    for op in openings:
        z, h = op["sill_mm"], op["height_mm"]
        bottom, top = (0, height) if z is None or h is None else (z, min(height, z+h))
        if bottom < top:
            holes.append((op["x_mm"], op["x_mm"]+op["width_mm"], bottom, top))
    zs = sorted({0, height} | {v for h in holes for v in h[2:]})
    bands = [(low, high, _subtract(spans, [(a, b) for a, b, c, d in holes
                                           if c < high and d > low]))
             for low, high in zip(zs, zs[1:])]
    runs = {tuple(span) for _, _, band in bands for span in band}
    area = sum((hi-lo)*(b-a) for lo, hi, band in bands for a, b in band)
    if not runs:
        return dict(seams=[], origin_mm=None, tiled_area_m2=0, piece_count=0,
                    full_count=0, cut_count=0, covered_m2=0)
    x0 = _phase(runs, tile[0], spans[0][0])[0]
    z0 = _phase([(0, height)], tile[1], 0)[0]
    xs, zs = _grid(x0, spans[-1][1], tile[0]), _grid(z0, height, tile[1])
    seams = []
    for x in xs[1:-1]:
        if any(a+EPS < x < b-EPS for a, b in spans):
            cuts = [(c, d) for a, b, c, d in holes if a-EPS <= x <= b+EPS]
            seams.extend([[x, z], [x, end]] for z, end in _subtract([[0, height]], cuts))
    for z in zs[1:-1]:
        cuts = [(a, b) for a, b, c, d in holes if c-EPS <= z <= d+EPS]
        seams.extend([[x, z], [end, z]] for x, end in _subtract(spans, cuts))
    counts = _wall_counts(bands, xs, zs, tile)
    if not math.isclose(area/1e6, counts["covered_m2"], abs_tol=1e-8):
        raise ValueError("墙面裁切面积不闭合")
    return dict(seams=seams, origin_mm=[x0, z0], tiled_area_m2=round(area/1e6, 8), **counts)


def _elevation(room_id, index, a, b, env, links, slack, height, tile, finish):
    length = math.dist(a, b)
    u = [(y-x)/length for x, y in zip(a, b)]
    walls, openings = {}, []
    # Openings can bridge a gap between two disconnected wall traces.
    tolerance = 150 + slack
    for wall in env.get("walls", []):
        if wall.get("action") == "demolish":
            continue
        thickness = wall.get("thickness_mm")
        half = thickness/2 if number(thickness) and thickness > 0 else 0
        span = _project(a, u, length, (wall["start"], wall["end"]), half+slack)
        if span:
            walls[wall["id"]] = span
            tolerance = max(tolerance, half+slack)
    for op in env.get("openings", []):
        if op.get("action") == "demolish":
            continue
        if op["id"] in links and room_id not in links[op["id"]]:
            continue
        if op.get("wall_id") and op["wall_id"] not in walls:
            continue
        ends = opening_span(op)
        if not all(map(point, ends)):
            ends = op.get("start"), op.get("end")
        span = _project(a, u, length, ends, tolerance)
        if span:
            x, end = span
            openings.append(dict(id=op["id"], type=op.get("type"), x_mm=x, width_mm=end-x,
                                 sill_mm=op["sill_mm"], height_mm=op["height_mm"]))
    spans = _merge(walls.values())
    result = dict(id=f"{room_id}-E{index:02d}", room_id=room_id, a=a, b=b,
                  source="wall" if spans else "boundary", wall_ids=list(walls),
                  wall_spans_mm=spans, openings=openings, length_mm=length,
                  height_mm=height, tile_mm=list(tile) if finish and spans else None, seams=[])
    if finish and spans:
        result.update(_wall_grid(spans, openings, tile, height))
    return result


def design(layout, options=None):
    """Return a reversible preview, without modifying the source model or choosing room uses."""
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError("铺装选项应为对象")
    floor, walls, elevations = (options.get(k, True) for k in ("floor", "walls", "elevations"))
    if not all(type(v) is bool for v in (floor, walls, elevations)):
        raise ValueError("floor、walls、elevations 必须是布尔值")
    ft, wt = options.get("floor_tile_mm", [800, 800]), options.get("wall_tile_mm", [600, 300])
    for key, tile in (("floor_tile_mm", ft), ("wall_tile_mm", wt)):
        if not point(tile) or min(tile) <= 0:
            raise ValueError(f"{key} 必须是两项正数，单位 mm")
    ceiling = clear_height(layout.get("meta", {}))
    height = options.get("height_mm", ceiling if ceiling is not None else 2600)
    if not number(height) or height <= 0:
        raise ValueError("height_mm 必须是正数，单位 mm")
    if ceiling is not None:
        if options.get('height_source') == 'default':
            height = ceiling
        elif abs(height - ceiling) > EPS:
            raise ValueError("立面展开高度与本版室内净高不符，请核对尺寸来源。")
    floors, faces, issues, notes = [], [], [], []
    env = layout.get("envelope", {})
    if walls or elevations:
        # Derive the vertical extents once, even when two rooms share this opening.
        env = dict(env, openings=[dict(op, **heights(op, ceiling)) for op in env.get("openings", [])
                                  if op.get("action") != "demolish"])
    links = {}
    for conn in layout.get("connections", []):
        links.setdefault(conn.get("opening_id"), set()).update((conn.get("from_room"), conn.get("to_room")))
    scale = layout.get("meta", {}).get("scale_calibration", {}).get("estimated_mm_per_pixel")
    slack = min(60, max(1, 3*scale)) if number(scale) else 1
    for room in layout.get("rooms", []):
        rid = room["id"]
        poly = [list(p) for p in room["polygon"]]
        if poly and poly[-1] == poly[0]:
            poly.pop()
        if (len(poly) < 3 or not all(map(point, poly)) or abs(_area(poly)) < EPS
                or any(math.dist(a, b) <= EPS for a, b in _edges(poly))):
            raise ValueError(f"{rid} 房间净轮廓无效")
        if _area(poly) > 0:
            poly = poly[:1] + poly[:0:-1]
        if floor:
            floors.append(_floor(rid, poly, ft))
        if walls or elevations:
            faces.extend(_elevation(rid, i, a, b, env, links, slack, height, wt, walls)
                         for i, (a, b) in enumerate(_edges(poly), 1))

    def flag(code, objects, detail):
        if objects:
            issues.append(dict(code=code, status="unknown", objects=sorted(set(objects)), detail=detail))

    if floor or walls:
        notes.append("统一模数仅用于试排，未指定房间用途、材料、缝宽、损耗或采购量。")
        notes.append("每个有面积的网格计一块，同格分片不重复计，整块与切块分计。")
    if floor:
        notes.append("地面按净轮廓裁切，最小边条按正交净跨端部统计。")
        flag("floor_oblique", [f["room_id"] for f in floors if f["min_edge_mm"] is None],
             "斜边地面已裁切，最小边条需复核。")
    if walls or elevations:
        basis = "为试算值" if ceiling is None else "取自本版户型资料"
        notes.append(f"展开自 a 向 b，房间在右，向上为 z。净高 {height:g} mm {basis}，墙线投影容差含 {slack:.1f} mm 图像误差。")
        notes.append("墙段投影仅为平面依据，空白分区边不作实墙。洞口竖向不明时整列留空。")
        flag("face_boundary", [f["id"] for f in faces if f["source"] == "boundary"],
             "分区边未找到对应实体墙，保留定位，不作铺装。")
        ops = [op for f in faces for op in f["openings"]]
        flag("opening_vertical", [op["id"] for op in ops if op["sill_mm"] is None or op["height_mm"] is None],
             "洞口底高或高度未知，整列留空，待复尺。")
        projected = {op["id"] for op in ops}
        flag("opening_unmatched", [op["id"] for op in env.get("openings", [])
                                   if op.get("action") != "demolish" and op["id"] not in projected],
             "未匹配到房间边，未强行投影洞口。")
    return dict(floors=floors, elevations=faces, issues=issues, notes=notes)
