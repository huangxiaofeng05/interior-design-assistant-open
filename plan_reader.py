"""Read-only floor-plan evidence and quality gates for the planning stage.

Dark strokes are image observations, never walls, structural classifications
or measured thicknesses. All raster coordinates refer to the EXIF-oriented
original. Millimetres run right and up from scale_calibration.origin_px.
"""
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median

from PIL import Image, ImageDraw, ImageFont, ImageOps

from design_director.evidence import _inside, _point, _polygon
import layout_validator as lv


def _checksum(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _bands(mask):
    """Group runs of similar length across adjacent scanlines, tolerating one gap."""
    w, h = mask.size
    short = min(w, h)
    minimum = max(4, round(short * .006))
    pattern = re.compile(b'\x00{%d,}' % max(16, round(short * .025)))
    data = mask.tobytes()
    active = []
    for y in range(h + 2):
        live = []
        for band in active:
            if y - band[-1][0] <= 2:
                live.append(band)
            elif minimum <= len(band) <= short * .055:
                rows, starts, ends = zip(*band)
                if len(rows) >= .8 * (rows[-1] - rows[0] + 1):
                    yield median(rows), median(starts), median(ends), rows[-1] - rows[0] + 1
        active = live
        for run in pattern.finditer(data[y*w:(y+1)*w]):
            a, b = run.start(), run.end() - 1
            for band in active:
                prev, left, right = band[-1]
                if y != prev and min(right, b) - max(left, a) >= .78 * max(right-left, b-a):
                    band.append((y, a, b))
                    break
            else:
                active.append([(y, a, b)])


def inspect_image(path):
    """Return bounded JSON evidence for the model, without changing the source."""
    with Image.open(path) as raw:
        if raw.width * raw.height > 50_000_000:
            raise ValueError('底图超过 5000 万像素，请先按比例缩小')
        gray = ImageOps.exif_transpose(raw).convert('L')
    w, h = gray.size
    gray.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    sx, sy = w / gray.width, h / gray.height
    if sum(gray.histogram()[:90]) > gray.width * gray.height / 2:
        gray = ImageOps.invert(gray)
    mask = gray.point(lambda value: 0 if value < 90 else 255)
    strips = []
    for vertical, image in ((False, mask), (True, mask.transpose(Image.Transpose.TRANSPOSE))):
        for row, start, end, width in _bands(image):
            def pixel(col):
                x, y = (row, col) if vertical else (col, row)
                return [round(x*sx, 1), round(y*sy, 1)]
            strips.append(dict(start_px=pixel(start), end_px=pixel(end),
                               width_px=round(width*(sx if vertical else sy), 1)))
    strips.sort(key=lambda s: -math.dist(s['start_px'], s['end_px']))
    for i, strip in enumerate(strips[:200], 1):
        strip['id'] = f'S{i:02d}'
    return dict(sha256=_checksum(path), size_px=[w, h], strips=strips[:200],
                truncated=len(strips) > 200,
                scope='原图左上角零点，x 向右、y 向下。仅抽查横竖粗实线，短块可能重复或来自符号。'
                      '须另读细线、斜墙、门窗及尺寸，不可据此认定承重或实测墙厚。')


def _positive(value):
    return type(value) in (int, float) and 0 < value <= 1_000_000


def _projection(calibration):
    scale = calibration.get('estimated_mm_per_pixel', calibration.get('mm_per_pixel'))
    if not _positive(scale) or scale < 1e-4:
        return None
    try:
        x, y = _point(calibration.get('origin_px'))
    except ValueError:
        return None
    return lambda p: (x + p[0]/scale, y - p[1]/scale)


def _coverage(strip, lines):
    """Fraction of a stroke supported by parallel walls, including split segments."""
    a, b = strip['start_px'], strip['end_px']
    axis = lv._normalize(lv._sub(b, a))
    length = math.dist(a, b)
    tolerance = strip['width_px'] / 2 + 2
    spans = []
    for start, end in lines:
        vector = lv._sub(end, start)
        if math.hypot(*vector) < 1e-6 or abs(lv._cross(axis, lv._normalize(vector))) > .10:
            continue
        p, q = lv._sub(start, a), lv._sub(end, a)
        lo, hi = sorted((lv._dot(p, axis), lv._dot(q, axis)))
        left, right = max(0, lo), min(length, hi)
        if right <= left:
            continue
        slope = lv._cross(axis, vector) / lv._dot(axis, vector)
        offset = lv._cross(axis, p) - slope * lv._dot(axis, p)
        if max(abs(offset + slope*t) for t in (left, right)) <= tolerance:
            spans.append((left, right))
    until = covered = 0
    for left, right in sorted(spans):
        if until and left-until > strip['width_px'] + 2:
            # A fabricated doorway must not be hidden by two long matching flanks.
            return 0
        covered += max(0, right - max(left, until))
        until = max(until, right)
    return covered / length


def _check_image(evidence, calibration, boundary, walls, result, defer):
    project = _projection(calibration)
    issues = result['issues']
    if project is None:
        issues.append('缺少像素原点 origin_px 或有效比例 estimated_mm_per_pixel，无法将毫米底图叠回原图')
    else:
        w, h = evidence['size_px']
        if any(not (-2 <= x <= w+2 and -2 <= y <= h+2) for x, y in map(project, boundary)):
            issues.append('底图外框投影超出原图范围，请核对原点、轴向和比例')
    if not calibration.get('basis_source') or not calibration.get('method'):
        issues.append('补充比例依据 basis_source 和换算方法 method，估读值须标为假设')
    mm = calibration.get('reference_width_mm')
    pixels = calibration.get('reference_width_px')
    if project and _positive(mm) and _positive(pixels):
        if abs(project((mm, 0))[0] - project((0, 0))[0] - pixels) > max(2, pixels * .01):
            issues.append('比例与给定的参考标注长度不符，请重新量取参考端点')
    lines = [(project(a), project(b)) for a, b in walls] if project else []
    missing, ambiguous = [], []
    for strip in evidence['strips']:
        sid = strip['id']
        if _coverage(strip, lines) >= .80:
            result['matched_ids'].append(sid)
        else:
            result['unmatched_ids'].append(sid)
            start, end = strip['start_px'], strip['end_px']
            if math.dist(start, end) >= strip['width_px'] * 2.5:
                missing.append(f'{sid} {start}→{end}')
            else:
                ambiguous.append(sid)
    if missing:
        issues.append(f'有 {len(missing)} 段明显粗线未与原墙对应。局部重读这些像素区，先核对比例再查漏墙或错位 ' +
                      '、'.join(missing[:8]))
    if ambiguous:
        defer('短粗块 ' + '、'.join(ambiguous[:20]), '未与墙轴对应，可能为柱、墙端或符号，须核对障碍范围')
    if evidence.get('truncated'):
        defer('粗线抽查范围', '图面线段密集，仅抽查最长 200 段，请核对其余区域')
    defer('图面估算', '图像识别仅支持初排，请复核比例、墙柱边界、洞口和现场净尺寸')


def _items(source, field, issues, limit=500):
    rows = source.get(field, [])
    if not isinstance(rows, list) or len(rows) > limit or not all(isinstance(r, dict) for r in rows):
        issues.append(f'{field} 须为不超过 {limit} 项的对象列表')
        return []
    return rows


def _span(obj):
    if obj.get('type') == 'door' or (obj.get('type') == 'window' and 'start' not in obj):
        start, end = obj.get('hinge_pt'), obj.get('latch_pt')
        if (obj.get('start') or start, obj.get('end') or end) != (start, end):
            raise ValueError('洞口与门扇端点不一致')
    else:
        start, end = obj.get('start'), obj.get('end')
    a, b = _point(start), _point(end)
    if math.dist(a, b) <= 1:
        raise ValueError('线段退化')
    return a, b


def _rooms_overlap(a, b):
    """Ignore shared edges; split edges to catch concave and crossing shapes."""
    for i in (0, 1):
        if (max(p[i] for p in a) <= min(p[i] for p in b) or
                max(p[i] for p in b) <= min(p[i] for p in a)):
            return False
    if set(a) == set(b):
        return True
    for inner, outer in ((a, b), (b, a)):
        edges = lv._polygon_edges(outer)
        if any(lv.point_in_polygon(p, outer) and
               all(lv._point_to_segment_dist(p, u, v) > 1 for u, v in edges)
               for p in lv.polygon_edge_samples(inner, outer)):
            return True
    return False


def _graph(layout, rooms, boundary, spans, issues, defer):
    """Idx by opening; check geometry as well as symbolic reachability."""
    graph = {name: set() for name in rooms}
    graph['outside'] = set()
    used = set()
    for i, link in enumerate(_items(layout, 'connections', issues), 1):
        op, p, q = (link.get(k) for k in ('opening_id', 'from_room', 'to_room'))
        if not all(isinstance(k, str) for k in (op, p, q)) or p not in graph or q not in graph or p == q:
            issues.append(f'连接 {i} 缺少有效的 opening_id、from_room 或 to_room，外部记作 outside')
            continue
        if op not in spans or op in used:
            issues.append(f'{op} 必须是唯一有效的通行口，窗户不能通行')
            continue
        a, b = spans[op]
        midpoint = tuple((u+v)/2 for u, v in zip(a, b))
        for rid in (p, q):
            outline = boundary if rid == 'outside' else rooms[rid]
            # Allow a wall reveal between a centreline and a clear room polygon.
            # This is a matching tolerance only, never a passage-width requirement.
            if outline and any(min(lv._point_to_segment_dist(pt, u, v)
                                   for u, v in lv._polygon_edges(outline)) > 250
                               for pt in (a, midpoint, b)):
                issues.append(f'{op} 与 {rid} 边缘不相邻，请核对洞口两端与关联房间')
        used.add(op)
        graph[p].add(q)
        graph[q].add(p)
    if rooms:
        if not graph['outside']:
            defer('入户口', '未确认外部入口，只可核对室内各区之间的连接')
        reached = set(graph['outside']) or {next(iter(rooms))}
        stack = list(reached)
        while stack:
            for item in graph[stack.pop()] - reached - {'outside'}:
                stack.append(item)
                reached.add(item)
        if set(rooms) - reached:
            issues.append('缺少可通行连接，请重查洞口与房间 ' + '、'.join(sorted(set(rooms)-reached)))


def audit_base(layout, evidence=None):
    """Fail closed on incomplete or contradictory structure; no in-place edits."""
    issues, pending = [], []
    result = dict(ready=False, issues=issues, pending_verify=pending, base_revision='',
                  matched_ids=[], unmatched_ids=[])

    def defer(parameter, reason):
        pending.append(dict(parameter=parameter, reason=reason, confirm_owner='底图识别与复尺',
                            confirm_before_gate='HUMAN_GATE_2'))

    if not isinstance(layout, dict) or not isinstance(layout.get('envelope'), dict):
        issues.append('缺少底图 envelope，请重读原始结构图')
        return result
    env = layout['envelope']
    meta = layout.get('meta') or {}
    if not isinstance(meta, dict) or meta.get('unit') != 'mm':
        issues.append('请统一为毫米坐标，meta.unit 应为 mm')
        meta = {}
    cal = meta.get('scale_calibration') or {}
    if not isinstance(cal, dict):
        issues.append('比例依据 scale_calibration 格式无效')
        cal = {}
    try:
        boundary = _polygon(env.get('boundary_polygon'))
    except ValueError as exc:
        issues.append(f'缺少有效户型边界，请核对外框。{exc}')
        boundary = []

    seen = {'outside'}
    def indexed(container, name, limit=500):
        for i, row in enumerate(_items(container, name, issues, limit), 1):
            oid = row.get('id')
            if not isinstance(oid, str) or not oid.strip() or oid in seen:
                issues.append(f'{name} 第 {i} 项编号缺失或重复')
                continue
            seen.add(oid)
            yield oid, row

    walls, passages, rooms, thicknesses = {}, {}, {}, {}
    unknown_walls, unknown_doors = [], []
    for group in ('walls', 'openings'):
        for oid, obj in indexed(env, group):
            try:
                a, b = (_span(dict(start=obj.get('start'), end=obj.get('end'))) if group == 'walls'
                        else _span(obj))
            except ValueError as exc:
                issues.append(f'{oid} 两端缺少有效坐标。{exc}')
                continue
            if obj.get('action', 'retain') != 'retain':
                issues.append(f'{oid} 原始底图应记录现状，禁止在识图阶段新增或拆改')
                continue
            if boundary and not all(lv.point_in_polygon(pt, boundary, eps=1) for pt in
                                    (a, b, [(x+y)/2 for x, y in zip(a, b)])):
                issues.append(f'{oid} 超出户型边界，请核对坐标')
            if group == 'walls':
                thick = obj.get('thickness_mm')
                if thick is None:
                    unknown_walls.append(oid)
                elif not _positive(thick):
                    issues.append(f'{oid} 墙厚必须为正值，未知时填 null')
                thicknesses[oid] = thick if _positive(thick) else 0
                walls[oid] = (a, b)
                continue
            kind = obj.get('type')
            if kind not in ('door', 'opening', 'window'):
                issues.append(f'{oid} 必须区分门 door、通行洞 opening 或窗 window')
                continue
            if obj.get('wall_id') is not None:
                wall = obj['wall_id']
                if not isinstance(wall, str) or wall not in walls:
                    issues.append(f'{oid} 关联墙体不存在')
                else:
                    start, end = walls[wall]
                    u = lv._normalize(lv._sub(end, start))
                    if abs(lv._cross(u, lv._sub(b, a))) > 1 or any(
                            lv._point_to_segment_dist(pt, start, end) > thicknesses[wall]/2+1 for pt in (a, b)):
                        issues.append(f'{oid} 未落在所引用的 {wall} 上')
            if kind == 'window':
                continue
            if kind == 'door':
                angle = obj.get('swing_angle_deg')
                if obj.get('swing_dir') not in ('ccw', 'cw') or not _positive(angle) or angle > 180:
                    issues.append(f'{oid} 门向或开启角缺少依据，门向未知时改为 opening 并记录 start/end')
                if obj.get('leaf_thickness_mm') is not None and not _positive(obj['leaf_thickness_mm']):
                    issues.append(f'{oid} 门扇厚度需为正数或 null')
            elif obj.get('status') != 'confirmed':
                unknown_doors.append(oid)
            if obj.get('passable') is not False:
                passages[oid] = (a, b)
    if unknown_walls:
        defer('墙厚 ' + '、'.join(unknown_walls[:20]), '只有轴线，尚不能确认墙面净距')
    if unknown_doors:
        defer('通行口 ' + '、'.join(unknown_doors[:20]), '通行口估读，门型、门向和开启净宽尚未核实')
    for rid, room in indexed(layout, 'rooms', 120):
        try:
            poly = _polygon(room.get('polygon'))
        except ValueError as exc:
            issues.append(f'{rid} 可用边界无法核实。{exc}')
            continue
        if boundary and not _inside(poly, boundary):
            issues.append(f'{rid} 超出户型边界，请核对房间轮廓')
        for other, polygon in rooms.items():
            if _rooms_overlap(poly, polygon):
                issues.append(f'{rid} 与 {other} 的可用边界相互重叠')
                break
        rooms[rid] = poly
    if not rooms:
        issues.append('缺少现状房间 rooms 及可用多边形，请按墙线和通行口划分')
    single_open = layout.get('open_plan') is True and len(rooms) == 1
    if not walls and not single_open:
        issues.append('原图墙段为空，请重读内外墙及柱。仅单间开放空间可明确标注 open_plan')
    if not passages and not single_open:
        issues.append('缺少有效的门或通行洞，请按原图保留可见两端，窗不能代替通行口')
    if len(rooms) == 1 and set(boundary) == set(next(iter(rooms.values()))):
        for wid, (a, b) in walls.items():
            midpoint = tuple((u+v)/2 for u, v in zip(a, b))
            if all(lv._point_to_segment_dist(midpoint, p, q) > thicknesses[wid]/2+1
                   for p, q in lv._polygon_edges(boundary)):
                issues.append(f'{wid} 位于室内，请依据墙段划分可用空间，不能以整套外框代替房间')
                break
    _graph(layout, rooms, boundary, passages, issues, defer)
    if evidence:
        if meta.get('source_sha256') and meta['source_sha256'] != evidence['sha256']:
            issues.append('底图来源与当前图片不一致，请重读当前版本')
        lines = walls.values()
        if not issues:
            # Share the same doorway subtraction as collision review and CAD.
            from geometry_reviewer import solid_segments
            lines = [(a, b) for _, a, b in solid_segments(layout)]
        _check_image(evidence, cal, boundary, lines, result, defer)
    proof = dict(sha256=(evidence or {}).get('sha256') or meta.get('source_sha256'),
                 scale=cal, envelope=env, rooms=layout.get('rooms'), connections=layout.get('connections'),
                 open_plan=single_open)
    if meta.get('clear_height_mm') is not None:
        proof['clear_height_mm']=meta['clear_height_mm']
    try:
        packed = json.dumps(proof, sort_keys=True, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError):
        issues.append('底图包含无法保存的数值或字段')
    else:
        result['base_revision'] = 'sha256:' + hashlib.sha256(packed.encode()).hexdigest()
    result['ready'] = not issues
    return result


def overlay(path, layout, evidence, outpath):
    """Local QA retaining the image's size and original registration."""
    if Path(outpath).resolve() == Path(path).resolve() or _checksum(path) != evidence['sha256']:
        raise ValueError('底图版本不符或输出路径与原图相同')
    result = audit_base(layout, evidence)
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw).convert('RGB')
    draw = ImageDraw.Draw(image)
    factor = max(1, round(max(image.size)/1200))
    try:
        font = ImageFont.truetype('msyh.ttc', size=12*factor)
    except OSError:
        font = ImageFont.load_default()

    def mark(pt, text, color):
        if 0 <= pt[0] < image.width and 0 <= pt[1] < image.height:
            draw.text(pt, str(text)[:18], font=font, fill=color, stroke_width=2*factor,
                      stroke_fill='white', anchor='mm')

    for region in evidence.get('unresolved_spaces',[]):
        points=[tuple(p) for p in region['polygon_px']]
        draw.polygon(points,outline='#a76732',width=2*factor)
        mark(tuple((min(col)+max(col))/2 for col in zip(*points)),region['id'],'#a76732')
    if isinstance(layout, dict) and isinstance(layout.get('meta'), dict):
        cal = layout['meta'].get('scale_calibration')
        project = _projection(cal) if isinstance(cal, dict) else None
        env = layout.get('envelope')
        if project and isinstance(env, dict):
            try:
                poly = [project(p) for p in _polygon(env.get('boundary_polygon'))]
                draw.polygon(poly, outline='#245bc9', width=2*factor)
            except ValueError:
                pass
            for wall in _items(env, 'walls', []):
                try:
                    draw.line([project(p) for p in _span(wall)], fill='#50b7ff', width=5*factor)
                except ValueError:
                    pass
            for opening in _items(env, 'openings', []):
                try:
                    a, b = [project(p) for p in _span(opening)]
                except ValueError:
                    continue
                is_window = opening.get('type') == 'window'
                color = '#8661bf' if is_window else '#cf7606'
                draw.line([a, b], fill=color, width=3*factor)
                mark(tuple((x+y)/2 for x, y in zip(a, b)), opening.get('id', '?'), color)
            for room in _items(layout, 'rooms', [], 120):
                try:
                    points = [project(p) for p in _polygon(room.get('polygon'))]
                except ValueError:
                    continue
                center = tuple((min(col)+max(col))/2 for col in zip(*points))
                if lv.point_in_polygon(center, points):
                    mark(center, room.get('id', '?'), '#213a84')
    for strip in evidence['strips']:
        start, end = strip['start_px'], strip['end_px']
        matched = strip['id'] in result['matched_ids']
        color = '#11b277' if matched else '#ef3d30'
        draw.line([tuple(start), tuple(end)], fill=color, width=3*factor)
        if not matched:
            mark(tuple((x+y)/2 for x, y in zip(start, end)), strip['id'], color)
    image.save(outpath, format='PNG')
    return str(outpath)
