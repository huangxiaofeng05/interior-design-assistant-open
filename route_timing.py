"""Continuous two-person timing checks on supplied, already routed polylines.

Positions and disk diameters are in millimetres, time in seconds. Assumptions
about speed and the size of the occupied footprint come from the caller.
"""
import math
from typing import NamedTuple


_EPS_MM = 1e-6
_MAX_POINTS = 512
_MAX_JUMPS = 256


class _Leg(NamedTuple):
    start: float
    end: float
    x: float
    y: float
    vx: float
    vy: float


def _number(value):
    return type(value) in (int, float) and -1e6 <= value <= 1e6 and math.isfinite(value)


def _legs(actor, limit):
    if not isinstance(actor, dict) or not isinstance(actor.get('id'), str) or not actor['id'].strip():
        raise ValueError('每条路线需提供人员编号')
    stationary = actor.get('stationary', False)
    if type(stationary) is not bool:
        raise ValueError('原地停留需使用布尔值')
    speed = actor.get('speed_mm_s', 0 if stationary else None)
    diameter = actor.get('diameter_mm')
    if not _number(speed) or speed < 0 or (not stationary and not speed):
        raise ValueError('移动速度须为有效正数，原地停留可填零')
    if not _number(diameter) or diameter <= _EPS_MM:
        raise ValueError('占位直径须为有效正数')
    points = actor.get('polyline')
    if (not isinstance(points, (list, tuple)) or not 2 <= len(points) <= _MAX_POINTS
            or any(not isinstance(p, (list, tuple)) or len(p) != 2
                   or not all(map(_number, p)) for p in points)):
        raise ValueError(f'每人须有 2 至 {_MAX_POINTS} 个有效毫米坐标点')
    # The waiting leg shifts with departure and is clipped at global time zero.
    legs = [_Leg(-limit, 0., *points[0], 0., 0.)]
    t = 0.
    for a, b in zip(points, points[1:]):
        length = math.dist(a, b)
        if not length:
            continue
        if stationary:
            raise ValueError('原地停留者的所有坐标必须相同')
        dt = length / speed
        if t + dt <= t or t + dt > 1e6:
            raise ValueError('路线过长或分段时长无法可靠计算')
        legs.append(_Leg(t, t + dt, *a, (b[0]-a[0])/dt, (b[1]-a[1])/dt))
        t += dt
    if not t and not stationary:
        raise ValueError('每条路线至少需要两个不同的坐标点')
    # A person stays at the destination. When both are stationary the minimum
    # occurs at the beginning of that interval, exactly at the last arrival.
    legs.append(_Leg(t, math.inf, *points[-1], 0., 0.))
    return legs


def _closest(a, b, da, db):
    start = max(0., a.start + da, b.start + db)
    end = min(a.end + da, b.end + db)
    if end < start:
        return None
    ax = a.x + a.vx * (start - da - a.start)
    ay = a.y + a.vy * (start - da - a.start)
    bx = b.x + b.vx * (start - db - b.start)
    by = b.y + b.vy * (start - db - b.start)
    # Squared relative distance is a convex quadratic in elapsed time.
    vx, vy = a.vx - b.vx, a.vy - b.vy
    v2 = vx*vx + vy*vy
    dt = 0.
    if v2:
        dt = min(end - start, max(0., -((ax-bx)*vx + (ay-by)*vy) / v2))
    p = [ax + a.vx*dt, ay + a.vy*dt]
    q = [bx + b.vx*dt, by + b.vy*dt]
    return math.dist(p, q), start + dt, [p, q]


def _scan(paths, delays):
    """Merge both trajectories' time breakpoints in linear time."""
    one, two = paths
    da, db = delays
    i = j = 0
    best = pair = None
    while i < len(one) and j < len(two):
        a, b = one[i], two[j]
        hit = _closest(a, b, da, db)
        if hit is not None and (best is None or hit[0] < best[0]):
            best, pair = hit, (a, b)
        end_a, end_b = a.end + da, b.end + db
        if end_a <= end_b:
            i += 1
        if end_b <= end_a:
            j += 1
    return best, pair


def _delay(paths, index, required, limit, first_pair):
    """Find a feasible delay by skipping only intervals with a proven overlap.

    For a pair of constant-velocity legs, the simultaneous time constraints
    are linear in (time, delay) and the disk overlap is convex in those two
    variables. Its projection onto the delay axis is one interval. Advance
    past that interval, then recheck the *entire* walk for other leg pairs.
    The union over all pairs need not be monotonic.
    """
    delays = [0., 0.]
    pair = first_pair
    for _ in range(_MAX_JUMPS):
        lo, hi = delays[index], limit
        delays[index] = hi
        hit = _closest(*pair, *delays)
        if hit is not None and hit[0] + _EPS_MM < required:
            return None, True
        for _ in range(64):
            mid = (lo + hi) / 2
            if not lo < mid < hi:
                break
            delays[index] = mid
            hit = _closest(*pair, *delays)
            if hit is not None and hit[0] < required:
                lo = mid
            else:
                hi = mid
        delays[index] = hi
        hit, pair = _scan(paths, delays)
        if hit[0] + _EPS_MM >= required:
            return (hit, delays), True
    return None, False


def evaluate(actors, max_delay_s=0):
    """Check two walks, optionally staggering one departure up to max_delay_s.

    All arrays preserve input actor order. minimum_mm measures centre distance.
    A tangent contact within floating-point tolerance is accepted. A conflict
    returns the simultaneous measurement. If search_complete is false, the
    delay search hit its work limit and cannot rule out other schedules.
    A stationary=True actor must have repeated identical points, can omit
    speed, and occupies its point throughout. Delays cannot avoid that disk.
    """
    if not isinstance(actors, (tuple, list)) or len(actors) != 2:
        raise ValueError('时序复核需提供两人的路线')
    if not _number(max_delay_s) or max_delay_s < 0:
        raise ValueError('允许延后时间须为有效非负秒数')
    paths = [_legs(actor, max_delay_s) for actor in actors]
    ids = [actor['id'] for actor in actors]
    if ids[0].strip() == ids[1].strip():
        raise ValueError('两人的编号不能相同')
    required = sum(a['diameter_mm'] for a in actors) / 2

    def report(hit, delays):
        minimum, instant, positions = hit
        status = 'conflict' if minimum + _EPS_MM < required else ('staggered' if any(delays) else 'clear')
        return dict(status=status, minimum_mm=minimum, required_mm=required,
                    time_s=instant, positions=positions, delay_s=delays,
                    duration_s=max(path[-1].start + d for path, d in zip(paths, delays)))

    hit, pair = _scan(paths, [0., 0.])
    baseline = report(hit, [0., 0.])
    options = []
    complete = True
    if max_delay_s and baseline['status'] == 'conflict' and not any(a.get('stationary') for a in actors):
        for index in (0, 1):
            answer, done = _delay(paths, index, required, max_delay_s, pair)
            complete = complete and done
            if answer:
                options.append(report(*answer))
    best = min(options, key=lambda r: (sum(r['delay_s']), r['duration_s'], r['delay_s'][0]),
               default=baseline)
    return dict(best, actor_ids=ids, baseline=baseline, max_delay_s=max_delay_s, search_complete=complete)
