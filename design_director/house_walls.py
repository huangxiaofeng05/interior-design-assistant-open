"""Bridge layout wall segments to HouseSpec host walls, in projection only.

Scans often stop at the faces of adjacent walls and on both sides of a
window. HouseSpec expects continuous centre lines with holes on those lines.
Never modify the approved wall list, or use space polygons as partition walls.
"""
from dataclasses import dataclass, field
from math import dist, isfinite


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)


def _pt(xy, point):
    if (not isinstance(point, (list, tuple)) or len(point) != 2 or
            not all(map(_num, point))):
        raise ValueError('墙体或开口缺少毫米坐标')
    return [round(v, 2) for v in xy(point)]


def _gap(x0, x1, y0, y1):
    return max(y0 - x1, x0 - y1, 0.0)


@dataclass
class _Segment:
    lo: float
    hi: float
    row: dict
    thick: float = 0
    source_axis: float = 0

    @property
    def opening(self):
        return not self.thick


@dataclass
class _Line:
    axis: int
    c: float
    t: float
    parts: list = field(default_factory=list)

    def add(self, part):
        self.parts.append(part)

    def at(self, position):
        return [position, self.c] if self.axis == 0 else [self.c, position]

    def runs(self, scan):
        """Keep real gaps between separate wall segments open."""
        group = []
        end = None
        for part in sorted(self.parts, key=lambda s: s.lo):
            if group:
                tolerance = 2
                if scan:
                    tolerance = 70
                    if part.opening or group[-1].opening:
                        tolerance = min(345, max(195, self.t * 1.45))
                if part.lo > end + tolerance:
                    yield _Run(self, group)
                    group = []
            end = max(part.hi, end) if group else part.hi
            group.append(part)
        if group:
            yield _Run(self, group)


class _Run:
    def __init__(self, line, group):
        self.line = line
        self.lo = group[0].lo
        self.hi = max(p.hi for p in group)
        self.parts = group
        self.solids = [p for p in group if not p.opening]
        best = max(self.solids, key=lambda p: p.hi - p.lo, default=None)
        self.t = best.thick if best else line.t
        self.position = best.source_axis if best else line.c
        self.flush = 'C'

    def _reach(self, position, scan):
        # The longest segment supplies the run's default thickness. At a corner
        # the raster may instead have a thicker pier, i.e. a wider wall cap.
        if not scan:
            return self.t / 2 + 2
        thick = max((p.thick for p in self.solids if p.lo-180 <= position <= p.hi+180),
                    default=self.t)
        return max(thick/2 + 105, thick - self.t/2 + 45)

    def _return(self, position, scan):
        # If the run ends in an opening, allow the adjacent jamb to reach a
        # short return. No such extrapolation on a measured CAD wall.
        return max((min(400, (p.hi-p.lo)*.36) for p in self.parts if scan and p.opening
                    and position in (p.lo,p.hi)), default=0)

    def end(self, point, all_runs, scan):
        # Snap to a crossing centre line only within the two wall faces.
        options = []
        for other in all_runs:
            if other.line.axis == self.line.axis:
                continue
            cross = other.line.c
            sep = abs(point - cross)
            lateral = _gap(self.line.c, self.line.c, other.lo, other.hi)
            near = min((other.lo,other.hi), key=lambda v:abs(v-self.line.c))
            if (lateral > max(self._reach(cross, scan), other._return(near, scan)) or
                    sep > max(other._reach(self.line.c, scan), self._return(point, scan))):
                continue
            if sep * 2 >= self.hi - self.lo:
                continue
            if any(p.opening and (p.lo < cross < p.hi) for p in self.parts):
                continue
            options.append((sep + lateral, cross))
        return min(options)[1] if options else point


def _align_faces(runs):
    """A change in thickness may preserve one face instead of the axis."""
    for run in runs:
        same = [other for other in runs if other.line is run.line]
        thick = max(same, key=lambda other:other.t)
        delta = (thick.t - run.t)/2
        shift = thick.position - run.position
        if delta < 25 or abs(shift) < 10 or abs(abs(shift) - delta) > 25:
            continue
        run.line.c = thick.position
        run.flush = ('W' if shift > 0 else 'E') if run.line.axis else ('N' if shift > 0 else 'S')


def _direction(a, b):
    k = int(abs(b[1]-a[1]) > abs(b[0]-a[0]))
    if abs(a[1-k] - b[1-k]) > 1:
        return None
    return k, round((a[1-k] + b[1-k]) / 2, 2), min(a[k], b[k]), max(a[k], b[k])


def _add_wall(lines, k, c, part, scan):
    # Compare with an original axis, not the previous fragment (no drift).
    options = []
    for line in lines:
        if line.axis != k:
            continue
        d = abs(line.c - c)
        delta = abs(line.t - part.thick) / 2
        if d <= 1 or (scan and (d <= min(65, min(line.t, part.thick) * .4)
                                or (d < 180 and abs(d - delta) <= 35))):
            options.append((d, line))
    if options:
        line = min(options, key=lambda pair: pair[0])[1]
    else:
        line = _Line(k, c, part.thick)
        lines.append(line)
    line.add(part)


def _host(lines, k, c, opening, scan):
    options = []
    op = opening.row
    for line in lines:
        if line.axis != k:
            continue
        d = abs(line.c-c)
        if d > line.t / 2 + (55 if scan else 1):
            continue
        solid = [s for s in line.parts if not s.opening]
        match = op.get('wall_id') and any(s.row.get('id') == op['wall_id'] for s in solid)
        gap = min(_gap(s.lo, s.hi, opening.lo, opening.hi) for s in solid)
        on_wall = any(s.lo <= opening.lo and s.hi >= opening.hi for s in solid)
        # Large openings can simply encode a circulation boundary in open plan.
        if (not match and not on_wall and op.get('type') == 'opening' and
                opening.hi-opening.lo > 1500):
            continue
        if gap > (min(345, max(195, line.t * 1.45)) if scan else 2):
            continue
        options.append((not match, not on_wall, d + gap, line))
    return min(options, key=lambda x: x[:3])[3] if options else None


def _bearing(wall, sources):
    flags = {s.get('is_load_bearing') for s in sources}
    if True in flags or flags == {False}:
        wall.update(bearing=True in flags, bearingFrom='drawing')


def _opening(part, xy, entries):
    op = part.row
    kind = {'door': 'door', 'window': 'window'}.get(op.get('type'), 'hole')
    data = {'type': kind, 'from': part.lo, 'to': part.hi}
    if op.get('id') in entries:
        data['entry'] = True
    if kind == 'door':
        a, b = op['hinge_pt'], op['latch_pt']
        x, y = xy(a)
        u, v = xy(b)
        data['hinge'] = 'from' if (x < u if abs(u-x) >= abs(v-y) else y < v) else 'to'
        direction = op.get('swing_dir')
        if direction in ('ccw', 'left', 'cw', 'right'):
            s = 1 if direction in ('ccw', 'left') else -1
            data['into'] = _pt(xy, [a[0] - s*(b[1]-a[1]), a[1] + s*(b[0]-a[0])])
        else:
            data['unsure'] = '门扇开启方向待核对。'
    for source, key in (('sill_mm', 'sill'), ('head_mm', 'head')):
        if _num(op.get(source)):
            data[key] = op[source]
    return data


def _diagonal(walls, a, b, row):
    """HouseSpec uses distances from a point on an oblique wall."""
    for w in walls:
        dx, dy = (v-u for u, v in zip(w['a'], w['b']))
        length = dist(w['a'], w['b'])
        if not length:
            continue
        points = [(x-w['a'][0], y-w['a'][1]) for x,y in (a,b)]
        lo, hi = sorted((dx*x + dy*y)/length for x,y in points)
        if lo < -1 or hi > length + 1 or any(abs(dx*y - dy*x)/length > w['t']/2 for x,y in points):
            continue
        return w, _Segment(round(max(0,lo),2), round(min(length,hi),2), row)
    return None, None


def _project(layout, xy):
    env = layout['envelope']
    raw = [w for w in env.get('walls', []) if w.get('action') != 'demolish']
    openings = [o for o in env.get('openings', []) if o.get('action') != 'demolish']
    entries = {r['opening_id'] for r in layout.get('connections', [])
               if 'outside' in (r.get('from_room'), r.get('to_room')) and r.get('opening_id')}
    scan = any(w.get('status') == 'design_assumption' for w in raw)
    lines, walls, notes, fragments, missing = [], [], [], [], []
    unknown = 0
    for w in raw:
        a, b = _pt(xy, w['start']), _pt(xy, w['end'])
        t = w.get('thickness_mm')
        if not _num(t) or t <= 0:
            t = 120
            unknown += 1
        if dist(a, b) < 1:
            raise ValueError('墙体长度无效，无法生成设计器')
        axis = _direction(a, b)
        if axis is None:
            wall = dict(a=a, b=b, t=t)
            _bearing(wall, [w])
            walls.append(wall)
        else:
            k, c, lo, hi = axis
            fragments.append((k, c, _Segment(lo, hi, w, t, c)))
    for k, c, part in sorted(fragments, key=lambda x:x[2].lo - x[2].hi):
        _add_wall(lines, k, c, part, scan)
    for op in openings:
        door = op.get('type') == 'door'
        a = _pt(xy, op.get('hinge_pt' if door else 'start'))
        b = _pt(xy, op.get('latch_pt' if door else 'end'))
        axis = _direction(a, b)
        if axis and dist(a,b) >= 1:
            k, c, lo, hi = axis
            part = _Segment(lo, hi, op)
            line = _host(lines, k, c, part, scan)
            if line is not None:
                line.add(part)
                continue
        elif dist(a,b) >= 1:
            w, part = _diagonal(walls, a, b, op)
            if w:
                data = _opening(part, xy, entries)
                if door:
                    data['hinge'] = 'from' if dist(w['a'],a) < dist(w['a'],b) else 'to'
                w.setdefault('openings', []).append(data)
                continue
        missing.append(str(op.get('id','?')))
    runs = [run for line in lines for run in line.runs(scan)]
    if scan:
        _align_faces(runs)
    for run in runs:
        line = run.line
        lo, hi = (run.end(end, runs, scan) for end in (run.lo, run.hi))
        wall = dict(a=line.at(lo), b=line.at(hi), t=run.t, flush=run.flush)
        _bearing(wall, [p.row for p in run.solids])
        for part in run.parts:
            if part.opening:
                wall.setdefault('openings', []).append(_opening(part, xy, entries))
        walls.append(wall)
    if unknown:
        notes.append(f'{unknown} 段墙厚未知，预览暂按 120 mm。')
    if any(w.get('is_load_bearing') is None for w in raw):
        notes.append('承重属性未完整确认。设计器按厚度给出的推断不可作为拆墙依据。')
    if scan:
        notes.append('墙线取自图面识别，相邻断点与墙中线已试接，墙厚、墙端、洞口位置、高度与开启方式待核。')
    if missing:
        notes.append('未找到可靠宿主墙，保留原空隙并待核的开口编号为 ' + '、'.join(missing) + '。')
    kinds = [o['type'] for w in walls for o in w.get('openings', [])]
    counts = dict(source_walls=len(raw), walls=len(walls), source_openings=len(openings),
                  openings=len(kinds), unlinked=len(missing), windows=kinds.count('window'),
                  doors=kinds.count('door'), holes=kinds.count('hole'))
    return walls, notes, counts, missing


def build(layout, xy):
    """Return HouseSpec walls, human-readable caveats, and source/output counts."""
    return _project(layout, xy)[:3]


# These tolerances classify discrepancies in two digital models, not on site.
_REVIEW_MM = 60


def _axis(a, b):
    length = dist(a, b)
    if length < 1:
        raise ValueError('墙线或洞口长度不足')
    return (b[0]-a[0])/length, (b[1]-a[1])/length, length


def _wall_error(a, b, thickness, targets):
    """Find the smallest centreline tolerance that covers all of a segment.

    Union intervals over all near-parallel pieces so an occasional match at
    the midpoint cannot conceal a missing half-wall after a T-junction cut.
    The scope here is host axes. Opening extents are compared separately.
    """
    ux, uy, length = _axis(a, b)
    intervals = []
    for p, q, t in targets:
        x, y, _ = _axis(p, q)
        if abs(ux*y - uy*x) > .01:
            continue
        offsets = [(v[0]-a[0], v[1]-a[1]) for v in (p, q)]
        lo, hi = sorted(dx*ux + dy*uy for dx,dy in offsets)
        if hi < 0 or lo > length:
            continue
        lateral = max(abs(dx*uy - dy*ux) for dx,dy in offsets)
        if lateral > max(_REVIEW_MM, (thickness+t)/2):
            continue
        # Centreline ends may be shortened by the abutting wall's half width.
        allowance = max(60, thickness/2, t/2) + 45
        intervals.append((0 if lo <= allowance else lo,
                          length if hi >= length-allowance else hi, lateral))
    for tolerance in (_REVIEW_MM, float('inf')):
        edge = 0
        for lo, hi, lateral in sorted(intervals):
            if lateral <= tolerance and lo <= edge + 2:
                edge = max(edge, hi)
        if edge >= length:
            return 'matched' if tolerance == _REVIEW_MM else 'shifted'
    return 'missing'


def _openings(walls):
    """Recover child cutout endpoints in world coordinates, regardless of order."""
    for wall in walls:
        a, b = wall['a'], wall['b']
        x, y, _ = _axis(a, b)
        axis = _direction(a, b)
        for o in wall.get('openings', []):
            if axis:
                k = axis[0]
                pts = [list(a), list(a)]
                pts[0][k], pts[1][k] = o['from'], o['to']
            else:
                pts = [[a[0]+x*s, a[1]+y*s] for s in (o['from'], o['to'])]
            yield o['type'], pts[0], pts[1]


def _pair_openings(raw, xy, converted):
    """Match each cutout once. Ignore list order and flipped wall directions."""
    costs = []
    for i, op in enumerate(raw):
        kind = op['type'] if op['type'] in ('window','door') else 'hole'
        a = _pt(xy, op['hinge_pt'] if kind == 'door' else op['start'])
        b = _pt(xy, op['latch_pt'] if kind == 'door' else op['end'])
        x, y, span = _axis(a, b)
        for j, (other, p, q) in enumerate(converted):
            if kind != other:
                continue
            u, v, _ = _axis(p, q)
            if abs(x*v - y*u) > .01:
                continue
            if x*u + y*v < 0:
                p, q = q, p
            delta = max(dist(a, p), dist(b, q))
            if delta <= min(500, max(250, span/5)):
                costs.append((delta, i, j))
    errors, taken = {}, set()
    for delta, i, j in sorted(costs):
        if i not in errors and j not in taken:
            errors[i] = delta
            taken.add(j)
    return errors


def compare(layout, xy, spec):
    """Cross-check a generated HouseSpec against the independent projection.

    This compares the two coordinate models before browser snapping. It is
    separate from source-image pixel coverage and never certifies a drawing.
    """
    _, notes, counts, uncertain = _project(layout, xy)
    notes = [n for n in notes if not n.startswith('未找到可靠宿主墙')]
    walls = spec.get('walls', [])
    targets = [(w['a'], w['b'], w.get('t') or 120) for w in walls]
    for s in spec.get('structs', []):
        if s.get('kind') != 'column' or not s.get('w') or not s.get('d'):
            continue
        x,y = s['at']
        w,d = s['w'], s['d']
        targets.extend([([x-w/2,y],[x+w/2,y],d), ([x,y-d/2],[x,y+d/2],w)])
    missing, shifted = [], []
    env = layout['envelope']
    for w in env.get('walls', []):
        if w.get('action') == 'demolish':
            continue
        state = _wall_error(_pt(xy,w['start']), _pt(xy,w['end']),
                            w.get('thickness_mm') or 120, targets)
        if state != 'matched':
            (missing if state == 'missing' else shifted).append(str(w['id']))
    raw = [o for o in env.get('openings', []) if o.get('action') != 'demolish']
    cuts = list(_openings(walls))
    errors = _pair_openings(raw, xy, cuts)
    unlinked = [str(o['id']) for i,o in enumerate(raw) if i not in errors]
    moved = [str(raw[i]['id']) for i,d in errors.items() if d > _REVIEW_MM]
    unsupported = [key for key in uncertain if key not in unlinked]
    kinds = [k for k, _, _ in cuts]
    counts.update(walls=len(walls), openings=len(cuts), windows=kinds.count('window'),
                  doors=kinds.count('door'), holes=kinds.count('hole'),
                  missing_walls=len(missing), shifted_walls=len(shifted),
                  shifted_openings=len(moved), unlinked=len(unlinked),
                  extra_openings=len(cuts)-len(errors), unsupported_openings=len(unsupported))
    for ids, label in ((missing,'导出墙线未连续覆盖原墙段'),
                       (shifted,'与锁定平面的墙中线相差超过 60 mm'),
                       (unlinked,'未匹配到同类开口'),
                       (moved,'与锁定平面的洞口端点相差超过 60 mm'),
                       (unsupported,'开口缺少独立墙段支持，可能仅表示开放区域之间的连通关系')):
        if ids:
            notes.append('、'.join(ids[:8]) + (f' 等 {len(ids)} 处' if len(ids)>8 else '') + '，' + label + '。')
    if counts['extra_openings']:
        notes.append(f"导出模型另有 {counts['extra_openings']} 处开口未与锁定平面配对。")
    return notes, counts
