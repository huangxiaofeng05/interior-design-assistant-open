"""Single inward-opening door and a straight, parallel-sided entrance aisle."""
import math


def _free(left, right, blocked):
    gaps = []
    for lo, hi, *_ in sorted(blocked):
        if hi <= left or lo >= right:
            continue
        if lo > left:
            gaps.append((left, lo))
        left = max(left, hi)
    if right > left:
        gaps.append((left, right))
    return gaps


def _swing(boxes, leaf, thickness):
    # Separating axes for a rotating rectangular door and each rectangular obstacle.
    # Expand projections by the largest possible motion to the nearest angle sample.
    guard = math.hypot(leaf, thickness) * math.radians(.125)
    near = False
    for index in range(361):
        angle = math.radians(index / 4)
        c, s = math.cos(angle), math.sin(angle)
        for x, X, y, Y, name in boxes:
            gaps = (x - (leaf*c + thickness*s), -X, y - leaf*s, -thickness*c - Y,
                    x*c + y*s - leaf, -(X*c + Y*s),
                    -X*s + y*c, -thickness - (-x*s + Y*c))
            gap = max(gaps)
            if gap <= 1e-7:
                return "fail", f"门开启到 {index/4:g}° 时与{name}相碰。", index/4
            near |= gap <= guard
    if near:
        return "review", "门扇与障碍物极为接近，请核对间隙。", None
    return "pass", "门扇从关闭到开启 90° 均可避开已标记的障碍物。", None


def entry_checks(entry, furniture, calibration):
    def row(label, status, detail, **extra):
        return dict(name="入口 · " + label, status=status, detail=detail, **extra)

    def pending(reason):
        return [row(label, "review", reason) for label in ("开门碰撞", "直线通行净宽")]

    if not entry:
        return pending("请在方案落位中标记入口、通道两侧和项目目标。")
    if calibration is None:
        return pending("缺少有效尺寸校准，请在底图上标出已知长度。")
    w, h = calibration
    hinge, latch, side1, side2 = [(x*w, y*h) for x, y in entry["points"]]
    leaf = math.dist(hinge, latch)
    thick, target = entry["thickness"], entry["target"]
    if leaf <= thick:
        return pending("门扇长度小于或等于厚度，请复核铰点、门端和厚度。")
    u, v = (latch[0]-hinge[0])/leaf, (latch[1]-hinge[1])/leaf
    nx, ny = -v, u
    if (side1[0]-hinge[0])*nx + (side1[1]-hinge[1])*ny < 0:
        nx, ny = -nx, -ny

    def local(p):
        dx, dy = p[0]-hinge[0], p[1]-hinge[1]
        return dx*u+dy*v, dx*nx+dy*ny

    def point(x, y):
        return [(hinge[0]+u*x+nx*y)/w, (hinge[1]+v*x+ny*y)/h]

    (left, d1), (right, d2) = sorted([local(side1), local(side2)])
    depth = min(d1, d2)
    if depth < leaf or abs(d1-d2) > max(2, (right-left)*.02) or left > 1e-6 or right < leaf-1e-6:
        return pending("请在同一横截面点选通道尽端两侧，确保直线通道包含整扇门及开启范围。")

    boxes = []
    unverified = None
    for item in [*furniture, *entry.get("fixed", [])]:
        poly = [local((x*w, y*h)) for x, y in item["points"]]
        xs, ys = zip(*poly)
        x, X, y, Y = min(xs), max(xs), min(ys), max(ys)
        if X < left or x > max(right, math.hypot(leaf, thick)) or Y < -thick or y > max(d1, d2):
            continue
        corners = {(round(a, 6), round(b, 6)) for a, b in poly}
        expected = {(round(a, 6), round(b, 6)) for a in (x, X) for b in (y, Y)}
        if len(expected) != 4 or corners != expected or any(abs(a-c)>1e-6 and abs(b-d)>1e-6
                                      for (a,b),(c,d) in zip(poly, poly[1:]+poly[:1])):
            unverified = item["name"]+" 的外廓需人工复核。"
            continue
        boxes.append((x, X, y, Y, item["name"]))
    swing, detail, angle = _swing(boxes, leaf, thick)
    if unverified and swing != "fail":
        swing, detail = "review", unverified
    if angle is not None:
        a = math.radians(angle)
        mark = [point(0, 0), point(leaf*math.cos(a), leaf*math.sin(a))]
    else:
        mark = []
    door = row("开门碰撞", swing, detail, points=mark)

    # The usable straight strip must fit through the opening and every cross section.
    spans = [(x, X, y, Y) for x, X, y, Y, _ in boxes if Y >= 0 and y <= depth]
    gaps = _free(thick, leaf, spans)
    lo, hi = max(gaps, key=lambda g: g[1]-g[0], default=(thick, thick))
    straight = hi-lo
    slices = sorted({0, leaf, depth, *[max(0, min(depth, v)) for _, _, y, Y in spans for v in (y,Y)]})
    best, marker = leaf-thick, [point(thick, 0), point(leaf, 0)]
    for a, b in zip(slices, slices[1:]):
        mid = (a+b)/2
        blocked = [box for box in spans if box[2] <= mid <= box[3]]
        if mid < leaf:
            blocked.append((0, thick))
        available = _free(left, right, blocked)
        if gaps:
            available = [(l,r) for l,r in available if l <= (lo+hi)/2 <= r]
        l, r = max(available, key=lambda g: g[1]-g[0], default=(0, 0))
        if r-l < best:
            best, marker = r-l, [point(l, mid), point(r, mid)]
    width_status = "pass" if straight + 1e-7 >= target else "fail"
    if unverified and width_status == "pass":
        return [door, row("直线通行净宽", "review", unverified)]
    width_detail = (f"门口净宽 {leaf-thick:.1f} mm，最窄截面 {best:.1f} mm，"
                    f"连续直线净宽 {straight:.1f} mm，项目目标 {target:g} mm。")
    if width_status == "fail":
        width_detail += f"直线通行带还差 {target-straight:.1f} mm。"
        if unverified:
            width_detail = "按已核实的矩形外廓计算，" + width_detail + unverified
    return [door, row("直线通行净宽", width_status, width_detail, points=marker,
                      width_mm=straight, section_mm=best)]
