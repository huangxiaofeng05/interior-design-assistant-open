#!/usr/bin/env python3
"""室内设计 Agent 前置几何校验与 S_geom 自动打分引擎（纯标准库骨架）.

对应状态机中的 HARD_VALIDATE 与 SCORE_RANK 阶段：
1. 开门扇扫掠区域碰撞检测（SAT 精确求重叠毫米数与推离方向）
2. 家具互碰与越界检测
3. 主动线垂直射线法最小通行净宽计算（含点落入障碍物内部的 0 净宽拦截）
4. S_geom 五维确定性打分与 50mm 网格防震荡指纹（layout_hash）
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple
import geometry_reviewer as gr

Point = Tuple[float, float]
Polygon = List[Point]

# 默认 S_geom 五维权重（可按户型/客户标签在调用时覆盖）
DEFAULT_GEOM_WEIGHTS: Dict[str, float] = {
    "circulation_efficiency": 0.30,
    "storage_ratio": 0.25,
    "ergonomics_margin": 0.20,
    "daylight_access": 0.15,
    "spatial_regularity": 0.10,
}

# 常见家具前方最小操作净距（mm）
DEFAULT_FRONT_CLEARANCE_MM: Dict[str, float] = {
    "shoe_cabinet": 800.0,
    "wardrobe": 800.0,
    "kitchen_cabinet": 900.0,
    "dining_table": 750.0,
    "toilet": 600.0,
}

STORAGE_CATEGORIES = {
    "shoe_cabinet",
    "wardrobe",
    "sideboard",
    "bookcase",
    "storage_cabinet",
    "kitchen_cabinet",
}


# ---------------------------------------------------------------------------
# 基础 2D 几何工具（纯标准库实现，单位：mm）
# ---------------------------------------------------------------------------


def _sub(a: Point, b: Point) -> Point:
    return (a[0] - b[0], a[1] - b[1])


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _cross(a: Point, b: Point) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _normalize(v: Point) -> Point:
    length = math.hypot(v[0], v[1])
    if length < 1e-9:
        return (0.0, 0.0)
    return (v[0] / length, v[1] / length)


def polygon_area(poly: Polygon) -> float:
    """Shoelace 公式计算多边形面积（mm^2）。"""
    n = len(poly)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return abs(acc) * 0.5


def _point_to_segment_dist(p: Point, a: Point, b: Point) -> float:
    ab = _sub(b, a)
    ap = _sub(p, a)
    ab_len_sq = _dot(ab, ab)
    if ab_len_sq < 1e-9:
        return _dist(p, a)
    t = max(0.0, min(1.0, _dot(ap, ab) / ab_len_sq))
    proj = (a[0] + t * ab[0], a[1] + t * ab[1])
    return _dist(p, proj)


def point_in_polygon(pt: Point, poly: Polygon, eps: float = 1e-6) -> bool:
    """射线法判断点是否在多边形内部或边界上。"""
    x, y = pt
    n = len(poly)
    inside = False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if _point_to_segment_dist(pt, (x1, y1), (x2, y2)) <= eps:
            return True
        if (y1 > y) != (y2 > y):
            x_intersect = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x <= x_intersect:
                inside = not inside
    return inside


def _ray_segment_intersect(
    origin: Point, direction: Point, a: Point, b: Point
) -> Optional[float]:
    """计算射线 origin + t * direction (t >= 0) 与线段 ab 的最近交距 t。"""
    v1 = _sub(origin, a)
    v2 = _sub(b, a)
    v3 = (-direction[1], direction[0])
    denom = _dot(v2, v3)
    if abs(denom) < 1e-9:
        # At a door jamb the wall axis can lie directly on the normal ray.
        length_sq = _dot(direction, direction)
        if length_sq < 1e-12 or abs(_cross(direction, v1)) > gr.EPS:
            return None
        near, far = sorted(_dot(_sub(p, origin), direction) / length_sq for p in (a, b))
        return max(0.0, near) if far >= 0 else None
    t1 = _cross(v2, v1) / denom
    t2 = _dot(v1, v3) / denom
    if t1 >= 0.0 and -1e-9 <= t2 <= 1.0 + 1e-9:
        return t1
    return None


def _project_polygon(poly: Polygon, axis: Point) -> Tuple[float, float]:
    vals = [_dot(p, axis) for p in poly]
    return min(vals), max(vals)


def sat_convex_overlap(
    poly_a: Polygon, poly_b: Polygon
) -> Tuple[bool, float, Point]:
    """分离轴定理（SAT）检测两个凸多边形是否重叠。

    Returns:
        (is_overlapping, overlap_mm, push_dir_for_b)
        其中 push_dir_for_b 为将 poly_b 推出 poly_a 所需的单位方向向量。
    """
    min_overlap = float("inf")
    best_axis: Point = (0.0, 0.0)

    for poly in (poly_a, poly_b):
        n = len(poly)
        for i in range(n):
            edge = _sub(poly[(i + 1) % n], poly[i])
            axis = _normalize((-edge[1], edge[0]))
            if axis == (0.0, 0.0):
                continue
            min_a, max_a = _project_polygon(poly_a, axis)
            min_b, max_b = _project_polygon(poly_b, axis)
            if max_a <= min_b + 1e-6 or max_b <= min_a + 1e-6:
                return False, 0.0, (0.0, 0.0)
            overlap = min(max_a - min_b, max_b - min_a)
            if overlap < min_overlap:
                min_overlap = overlap
                best_axis = axis

    center_a = (
        sum(p[0] for p in poly_a) / len(poly_a),
        sum(p[1] for p in poly_a) / len(poly_a),
    )
    center_b = (
        sum(p[0] for p in poly_b) / len(poly_b),
        sum(p[1] for p in poly_b) / len(poly_b),
    )
    if _dot(_sub(center_b, center_a), best_axis) < 0:
        best_axis = (-best_axis[0], -best_axis[1])

    return True, min_overlap, best_axis


# ---------------------------------------------------------------------------
# 构件几何构造：家具 OBB、开门扇形
# ---------------------------------------------------------------------------


def build_placement_obb(placement: Dict[str, Any]) -> Polygon:
    """将 placements 条目转为世界坐标下的 4 点旋转矩形（mm）。"""
    ox, oy = placement["origin_mm"]
    w = float(placement["size_mm"]["width"])
    d = float(placement["size_mm"]["depth"])
    rad = math.radians(float(placement.get("rotation_deg", 0.0)))
    cos_a, sin_a = math.cos(rad), math.sin(rad)

    local_pts = [(0.0, 0.0), (w, 0.0), (w, d), (0.0, d)]
    return [
        (ox + lx * cos_a - ly * sin_a, oy + lx * sin_a + ly * cos_a)
        for lx, ly in local_pts
    ]


def build_door_swing_polygon(
    opening: Dict[str, Any], arc_segments: int = 16
) -> Polygon:
    """根据门铰、门端、门扇厚与开启方向构建门扇扫掠凸多边形。

    约定：swing_dir 含 'left' 或 'ccw' 为逆时针扫掠，含 'right' 或 'cw' 为顺时针扫掠。
    """
    hinge = tuple(opening["hinge_pt"])
    latch = tuple(opening["latch_pt"])
    leaf_t = float(opening.get("leaf_thickness_mm") or 0.0)
    angle_deg = float(opening.get("swing_angle_deg", 90.0))
    swing_dir = str(opening.get("swing_dir", "inward_left")).lower()

    radius = _dist(hinge, latch) + leaf_t * 0.5
    base_rad = math.atan2(latch[1] - hinge[1], latch[0] - hinge[0])
    sign = 1.0 if ("left" in swing_dir or "ccw" in swing_dir) else -1.0
    if not 0 < angle_deg <= 180:
        raise ValueError("门扇扫掠角必须在 0–180 度之间")
    arc_segments = max(arc_segments, math.ceil(angle_deg))
    delta_rad = sign * math.radians(angle_deg)

    pts: Polygon = [hinge]
    for i in range(arc_segments + 1):
        theta = base_rad + delta_rad * (i / arc_segments)
        pts.append(
            (hinge[0] + radius * math.cos(theta), hinge[1] + radius * math.sin(theta))
        )
    return pts


def _polygon_edges(poly: Polygon) -> List[Tuple[Point, Point]]:
    return [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]


def _format_push_hint(obj_id: str, overlap_mm: float, push_dir: Point) -> str:
    move_mm = math.ceil((overlap_mm + 10.0) / 10.0) * 10
    dx, dy = round(push_dir[0], 2), round(push_dir[1], 2)
    return f"沿向量 ({dx}, {dy}) 方向移动 {obj_id} 至少 {move_mm}mm，或缩小其对应方向尺寸"


# ---------------------------------------------------------------------------
# 核心校验引擎（HARD_VALIDATE）
# ---------------------------------------------------------------------------


@dataclass
class ValidationReport:
    status: str
    hard_conflicts: List[Dict[str, Any]] = field(default_factory=list)
    min_clear_widths: Dict[str, float] = field(default_factory=dict)
    soft_scores: Dict[str, float] = field(default_factory=dict)
    layout_hash: str = ""


def check_door_swing_collisions(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    """检测所有门扇开启扫掠区与家具/柜体的碰撞。"""
    conflicts: List[Dict[str, Any]] = []
    openings = layout.get("envelope", {}).get("openings", [])
    placements = layout.get("placements", [])

    placement_obbs = [(p, build_placement_obb(p)) for p in placements]

    for op in openings:
        if "door" not in str(op.get("type", "")).lower() or op.get('action') == 'demolish':
            continue
        swing_poly = build_door_swing_polygon(op)
        for p, obb in placement_obbs:
            hit, overlap_mm, push_dir = sat_convex_overlap(swing_poly, obb)
            if hit and overlap_mm > 1e-6:
                flex = p.get("flexibility") or {}
                hint = _format_push_hint(p["id"], overlap_mm, push_dir)
                if flex.get("min_depth_mm"):
                    hint += f"（允许最小深度 {flex['min_depth_mm']}mm）"
                conflicts.append(
                    {
                        "code": "DOOR_SWING_COLLISION",
                        "severity": "error",
                        "objects": [op["id"], p["id"]],
                        "overlap_mm": round(overlap_mm, 1),
                        "push_vector": list(push_dir),
                        "hint": hint,
                    }
                )
    return conflicts


def check_placement_overlaps_and_bounds(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    """检测家具两两重叠以及超出套内边界。"""
    conflicts: List[Dict[str, Any]] = []
    boundary: Polygon = [
        tuple(pt) for pt in layout.get("envelope", {}).get("boundary_polygon", [])
    ]
    placements = layout.get("placements", [])
    obbs = [(p, build_placement_obb(p)) for p in placements]

    if len(boundary) >= 3:
        for p, obb in obbs:
            outside_pts = [pt for pt in polygon_edge_samples(obb, boundary)
                           if not point_in_polygon(pt, boundary, eps=1e-6)]
            if outside_pts:
                max_out = max(
                    min(
                        _point_to_segment_dist(pt, a, b)
                        for a, b in _polygon_edges(boundary)
                    )
                    for pt in outside_pts
                )
                conflicts.append(
                    {
                        "code": "OUT_OF_BOUNDARY",
                        "severity": "error",
                        "objects": [p["id"]],
                        "overlap_mm": round(max_out, 1),
                        "hint": f"{p['id']} 超出户型轮廓约 {math.ceil(max_out)}mm，请向内移位或缩减尺寸",
                    }
                )

    for i in range(len(obbs)):
        p1, obb1 = obbs[i]
        for j in range(i + 1, len(obbs)):
            p2, obb2 = obbs[j]
            hit, overlap_mm, push_dir = sat_convex_overlap(obb1, obb2)
            if hit and overlap_mm > 1e-6:
                conflicts.append(
                    {
                        "code": "FURNITURE_OVERLAP",
                        "severity": "error",
                        "objects": [p1["id"], p2["id"]],
                        "overlap_mm": round(overlap_mm, 1),
                        "hint": _format_push_hint(p2["id"], overlap_mm, push_dir),
                        "push_vector": list(push_dir),
                    }
                )

    return conflicts


def passage_target(layout, path):
    """Keep explicit unknown widths unknown. Legacy files may omit both fields."""
    value = path.get('target_clear_width_mm')
    if value is None:
        default = None if 'target_clear_width_mm' in path else 800.0
        value = layout.get('constraints', {}).get('min_passage_width_mm', default)
    if value is not None and (not gr.number(value) or value <= 0):
        raise ValueError('通行净宽目标应为正毫米数或待核值')
    return value


def at_door_threshold(layout, point):
    """A route may start on the exterior shell at a door. The leaf is not a usable width."""
    env = layout['envelope']
    return (any(_point_to_segment_dist(point, a, b) <= 1e-6 for a,b in _polygon_edges(env['boundary_polygon']))
            and any(gr.walkable(o) and
                    _point_to_segment_dist(point, *gr.opening_span(o)) <= 1e-6
                    for o in env.get('openings', [])))


def check_circulation_clear_widths(
    layout: Dict[str, Any], sample_step_mm: float = 50.0
) -> Tuple[List[Dict[str, Any]], Dict[str, float]]:
    """沿动线折线每隔 sample_step_mm 发射双侧法向射线，计算最小直线通行净宽。"""
    conflicts: List[Dict[str, Any]] = []
    min_widths: Dict[str, float] = {}

    boundary: Polygon = [
        tuple(pt) for pt in layout.get("envelope", {}).get("boundary_polygon", [])
    ]
    placement_obbs = [
        (p["id"], build_placement_obb(p)) for p in layout.get("placements", [])
    ]
    obstacle_edges: List[Tuple[str, Point, Point]] = []

    for a, b in _polygon_edges(boundary):
        obstacle_edges.append(("boundary", a, b))
    solids = list(gr.obstacles(layout))
    obstacle_edges.extend(gr.wall_edges(layout))
    for pid, obb in placement_obbs:
        for a, b in _polygon_edges(obb):
            obstacle_edges.append((pid, a, b))

    for path in layout.get("circulation", []):
        issue = gr.route_issue(path) or gr.route_blocker(path, solids)
        if issue:
            conflicts.append(issue)
            min_widths[path.get('id') or '未编号路径'] = 0.0
            continue
        pts: List[Point] = [tuple(pt) for pt in path['polyline']]
        target_w = passage_target(layout, path)

        min_w = float("inf")
        bottleneck_pt: Optional[Point] = None
        bottleneck_objs: Tuple[str, str] = ("", "")

        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            seg_len = _dist(a, b)
            if seg_len < 1e-6:
                continue
            tangent = _normalize(_sub(b, a))
            normal_pos = (-tangent[1], tangent[0])
            normal_neg = (tangent[1], -tangent[0])

            # Narrow obstacles or a notch in a concave boundary can fall between samples.
            outside = next((p for p in polygon_edge_samples([a, b], boundary)
                            if not point_in_polygon(p, boundary)), None)
            if outside is not None:
                min_w, bottleneck_pt, bottleneck_objs = 0.0, outside, ('boundary', 'boundary')
                break
            hit = next(((pid, pt) for pid, obb in placement_obbs
                        if (pt := gr._clip_box(a, b, obb)) is not None), None)
            if hit:
                min_w, bottleneck_pt, bottleneck_objs = 0.0, hit[1], (hit[0], hit[0])
                break

            steps = max(1, math.ceil(seg_len / sample_step_mm))
            # Include wall ends and jambs exactly, even on a centreline of unknown thickness.
            fractions = {s / steps for s in range(steps + 1)}
            for _, u, v in obstacle_edges:
                for vertex in (u, v):
                    t = _dot(_sub(vertex, a), tangent) / seg_len
                    if 1e-8 < t < 1 - 1e-8:
                        fractions.add(t)
            for t in sorted(fractions):
                p_cur = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
                if not point_in_polygon(p_cur, boundary):
                    min_w, bottleneck_pt, bottleneck_objs = 0.0, p_cur, ("boundary", "boundary")
                    break

                # 若采样点直接落入某件家具内部，通道被完全阻断（净宽 = 0）
                blocking_id = next(
                    (
                        pid
                        for pid, obb in placement_obbs
                        if point_in_polygon(p_cur, obb, eps=1.0)
                    ),
                    None,
                )
                if blocking_id is not None:
                    min_w = 0.0
                    bottleneck_pt = p_cur
                    bottleneck_objs = (blocking_id, blocking_id)
                    break

                # At a doorway both normal rays can hit the shell at distance 0.
                # Measure interior samples and report the threshold separately.
                if ((i == 0 and t == 0) or (i == len(pts)-2 and t == 1)) and at_door_threshold(layout, p_cur):
                    continue

                d_pos, obj_pos = float("inf"), "none"
                d_neg, obj_neg = float("inf"), "none"
                for oid, ea, eb in obstacle_edges:
                    hit_p = _ray_segment_intersect(p_cur, normal_pos, ea, eb)
                    if hit_p is not None and hit_p < d_pos:
                        d_pos, obj_pos = hit_p, oid
                    hit_n = _ray_segment_intersect(p_cur, normal_neg, ea, eb)
                    if hit_n is not None and hit_n < d_neg:
                        d_neg, obj_neg = hit_n, oid

                if d_pos < float("inf") and d_neg < float("inf"):
                    width_here = d_pos + d_neg
                    if width_here < min_w:
                        min_w = width_here
                        bottleneck_pt = p_cur
                        bottleneck_objs = (obj_pos, obj_neg)

            if min_w == 0.0:
                break

        if min_w == float("inf"):
            min_w = 0.0
        min_widths[path["id"]] = round(min_w, 1)

        if min_w == 0 or (target_w is not None and min_w + 1.0 < target_w):
            shortfall = (target_w or 0) - min_w
            if min_w == 0.0:
                if not bottleneck_objs:
                    bottleneck_objs = ('路径退化或宽度不可测', '路径退化或宽度不可测')
                hint = f"通道 {path['id']} 在 {bottleneck_objs[0]} 处无法取得有效净宽，请核对路径或障碍物"
                objs = [path["id"], bottleneck_objs[0]]
            else:
                hint = (
                    f"通道 {path['id']} 在 {bottleneck_objs[0]} 与 {bottleneck_objs[1]} 之间"
                    f"实测净宽 {round(min_w)}mm，低于目标 {round(target_w)}mm，"
                    f"需至少退让 {math.ceil(shortfall)}mm"
                )
                objs = [path["id"], bottleneck_objs[0], bottleneck_objs[1]]

            conflicts.append(
                {
                    "code": "PASSAGE_TOO_NARROW",
                    "severity": "error",
                    "objects": objs,
                    "overlap_mm": round(shortfall, 1),
                    "bottleneck_pt": (
                        [round(bottleneck_pt[0], 1), round(bottleneck_pt[1], 1)]
                        if bottleneck_pt
                        else None
                    ),
                    "hint": hint,
                }
            )

    return conflicts, min_widths


# ---------------------------------------------------------------------------
# S_geom 确定性自动打分（SCORE_RANK）
# ---------------------------------------------------------------------------


def _score_circulation(
    layout: Dict[str, Any], min_widths: Dict[str, float]
) -> float:
    """通行与动线效率（0-100）：净宽合理余量 + 动线绕行率。"""
    paths = layout.get("circulation", [])
    if not paths:
        return 70.0

    margin_scores: List[float] = []
    detour_scores: List[float] = []

    for path in paths:
        target_w = passage_target(layout, path)
        actual_w = min_widths.get(path["id"], 0)
        if target_w is None:
            margin_scores.append(70.0 if actual_w > 0 else 0.0)
        elif actual_w >= target_w:
            extra = min(150.0, actual_w - target_w)
            margin_scores.append(80.0 + (extra / 150.0) * 20.0)
        else:
            margin_scores.append(max(0.0, 80.0 - (target_w - actual_w) * 0.25))

        pts = [tuple(pt) for pt in path.get("polyline") or []]
        if len(pts) >= 2:
            actual_len = sum(_dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
            manhattan = abs(pts[-1][0] - pts[0][0]) + abs(pts[-1][1] - pts[0][1])
            ratio = min(1.0, manhattan / max(actual_len, 1.0))
            detour_scores.append(ratio * 100.0)

    s_margin = sum(margin_scores) / len(margin_scores)
    s_detour = sum(detour_scores) / len(detour_scores) if detour_scores else 85.0
    return round(0.6 * s_margin + 0.4 * s_detour, 2)


def _score_storage(layout: Dict[str, Any]) -> float:
    """收纳占比（0-100）：柜体投影面积 / 套内面积，对标 10%-14% 黄金区间。"""
    boundary = [tuple(pt) for pt in layout.get("envelope", {}).get("boundary_polygon", [])]
    total_area = polygon_area(boundary)
    if total_area <= 1e-6:
        return 60.0

    storage_area = 0.0
    for p in layout.get("placements", []):
        if p.get("category") in STORAGE_CATEGORIES:
            sz = p["size_mm"]
            storage_area += float(sz["width"]) * float(sz["depth"])

    ratio = storage_area / total_area
    if 0.10 <= ratio <= 0.14:
        return 100.0
    if ratio < 0.10:
        return round(max(0.0, (ratio / 0.10) * 100.0), 2)
    return round(max(40.0, 100.0 - (ratio - 0.14) * 500.0), 2)


def _score_ergonomics(layout: Dict[str, Any], operation_checks=None) -> float:
    """Count verified usable sides, then apply the original ray only to uncovered categories."""
    placements = layout.get("placements", [])
    checks=operation_checks or []
    covered={row['id'] for row in checks}
    checked=len(checks)
    passed=sum(row['status']=='pass' for row in checks)

    boundary = [tuple(pt) for pt in layout.get("envelope", {}).get("boundary_polygon", [])]
    all_edges = [(None, a, b) for a, b in _polygon_edges(boundary)]
    all_edges.extend(gr.wall_edges(layout))
    for p in placements:
        for a, b in _polygon_edges(build_placement_obb(p)):
            all_edges.append((p["id"], a, b))

    for p in placements:
        if p['id'] in covered:
            continue
        if checks and p.get('category') in ('dining_table','餐桌') and p.get('group_id'):
            # The caller has already verified collision, facing and the reserved
            # sweep of each seat. An arbitrary ray from the table end cannot
            # stand in for a seat located on its side.
            chairs=[q for q in placements if q.get('group_id')==p['group_id']
                    and q.get('category') in ('dining_chair','chair','椅子','餐椅')]
            if chairs and all(q.get('pullback_mm') for q in chairs):
                checked+=1
                passed+=1
                continue
        req = DEFAULT_FRONT_CLEARANCE_MM.get(p.get("category", ""))
        if not req:
            continue
        checked += 1
        obb = build_placement_obb(p)
        front_mid = ((obb[2][0] + obb[3][0]) * 0.5, (obb[2][1] + obb[3][1]) * 0.5)
        rad = math.radians(float(p.get("rotation_deg", 0.0)))
        front_dir = (-math.sin(rad), math.cos(rad))
        ray_origin = (front_mid[0] + front_dir[0] * 2.0, front_mid[1] + front_dir[1] * 2.0)

        min_hit = float("inf")
        for oid, ea, eb in all_edges:
            if oid == p["id"]:
                continue
            d = _ray_segment_intersect(ray_origin, front_dir, ea, eb)
            if d is not None and d < min_hit:
                min_hit = d
        if min_hit >= req:
            passed += 1

    if checked == 0:
        return 85.0
    return round((passed / checked) * 100.0, 2)


def _score_daylight(layout: Dict[str, Any]) -> float:
    """采光遮挡（0-100）：统计外窗 1500mm 进深区内高柜（height >= 1800mm）遮挡数。"""
    openings = layout.get("envelope", {}).get("openings", [])
    windows = [op for op in openings if "window" in str(op.get("type", "")).lower()]
    if not windows:
        return 85.0

    high_cabs = [
        (p, build_placement_obb(p))
        for p in layout.get("placements", [])
        if float(p["size_mm"].get("height") or 0.0) >= 1800.0
    ]
    if not high_cabs:
        return 100.0

    blocked = 0
    for win in windows:
        w_start, w_end = gr.opening_span(win)
        w_mid = ((w_start[0] + w_end[0]) * 0.5, (w_start[1] + w_end[1]) * 0.5)
        for _, obb in high_cabs:
            cab_center = (
                sum(pt[0] for pt in obb) / 4.0,
                sum(pt[1] for pt in obb) / 4.0,
            )
            if _dist(w_mid, cab_center) < 1500.0:
                blocked += 1

    return round(max(20.0, 100.0 - blocked * 25.0), 2)


def _score_regularity(layout: Dict[str, Any]) -> float:
    """空间规整度（0-100）：统计家具旋转角是否为 90° 倍数且贴近墙体（<= 60mm）。"""
    placements = layout.get("placements", [])
    if not placements:
        return 70.0

    boundary = [tuple(pt) for pt in layout.get("envelope", {}).get("boundary_polygon", [])]
    wall_segs = _polygon_edges(boundary) + [(a, b) for _, a, b in gr.wall_edges(layout)]

    aligned = 0
    for p in placements:
        rot = float(p.get("rotation_deg", 0.0)) % 90.0
        is_ortho = min(rot, 90.0 - rot) <= 2.0
        obb = build_placement_obb(p)
        near_wall = any(
            _point_to_segment_dist(pt, a, b) <= 60.0
            for pt in obb
            for a, b in wall_segs
        )
        if is_ortho and near_wall:
            aligned += 1

    return round((aligned / len(placements)) * 100.0, 2)


def compute_s_geom(
    layout: Dict[str, Any],
    min_widths: Dict[str, float],
    weights: Optional[Dict[str, float]] = None, *, operation_checks=None,
) -> Dict[str, float]:
    """计算 S_geom 五维明细及加权总分。"""
    w = weights or DEFAULT_GEOM_WEIGHTS
    scores = {
        "circulation_efficiency": _score_circulation(layout, min_widths),
        "storage_ratio": _score_storage(layout),
        "ergonomics_margin": _score_ergonomics(layout,operation_checks),
        "daylight_access": _score_daylight(layout),
        "spatial_regularity": _score_regularity(layout),
    }
    weighted_total = sum(scores[k] * w[k] for k in DEFAULT_GEOM_WEIGHTS)
    scores["s_geom_total"] = round(weighted_total, 2)
    return scores


# ---------------------------------------------------------------------------
# 防震荡指纹与自修停止条件判定
# ---------------------------------------------------------------------------


def compute_layout_hash(layout: Dict[str, Any], grid_mm: float = 50.0) -> str:
    """将所有家具位置和尺寸量化到 50mm 网格生成指纹，用于识别自修死循环。"""
    quantized = []
    for p in sorted(layout.get("placements", []), key=lambda x: x["id"]):
        ox, oy = p["origin_mm"]
        sz = p["size_mm"]
        quantized.append(
            (
                p["id"],
                round(ox / grid_mm),
                round(oy / grid_mm),
                round(sz["width"] / grid_mm),
                round(sz["depth"] / grid_mm),
                round(float(p.get("rotation_deg", 0.0)) / 15.0),
            )
        )
    digest = hashlib.sha256(json.dumps(quantized).encode("utf-8")).hexdigest()[:12]
    return f"sha256:{digest}"


def evaluate_stop_condition(
    report: ValidationReport,
    repair_turn: int,
    history_hashes: Sequence[str],
    history_violations_mm: Sequence[float],
    max_turns: int = 5,
) -> Tuple[bool, str]:
    """判断自修循环是否应当停止，返回 (should_stop, reason)。"""
    if len(report.hard_conflicts) == 0:
        return True, "HARD_PASS"
    if repair_turn >= max_turns:
        return True, "MAX_TURNS_REACHED"
    if report.layout_hash in history_hashes:
        return True, "OSCILLATION_DETECTED"

    cur_violation = sum(float(c.get("overlap_mm", 0.0)) for c in report.hard_conflicts)
    if len(history_violations_mm) >= 2:
        prev_best = min(history_violations_mm[-2:])
        if prev_best > 0 and (prev_best - cur_violation) / prev_best < 0.10:
            return True, "STALL_DETECTED"

    return False, "CONTINUE_REPAIR"


def polygon_edge_samples(poly, boundary):
    """Split edges at boundary intersections, detecting concave notches exactly."""
    result = list(poly)
    for a, b in _polygon_edges(poly):
        v = _sub(b, a)
        cuts = [0.0, 1.0]
        for c, d in _polygon_edges(boundary):
            w = _sub(d, c)
            den = _cross(v, w)
            if abs(den) > 1e-9:
                t = _cross(_sub(c, a), w) / den
                u = _cross(_sub(c, a), v) / den
                if 0 <= t <= 1 and 0 <= u <= 1:
                    cuts.append(t)
        cuts.sort()
        for left, right in zip(cuts, cuts[1:]):
            t = (left + right) / 2
            result.append((a[0] + t*v[0], a[1] + t*v[1]))
    return result


def exact_layout_hash(layout):
    """Approval identity; separate from the coarse oscillation fingerprint."""
    payload = {k: layout.get(k) for k in ('envelope', 'placements', 'circulation', 'constraints', 'zones', 'cards')}
    if 'dwelling_version' in layout.get('meta',{}):
        for field in ('dwelling_version','clear_height_mm','height_source','source_sha256','scale_calibration'):
            payload['meta.'+field]=layout['meta'].get(field)
    # Keep identities of legacy archives stable. In new projects, reassessing source
    # evidence, outstanding tasks or planning constraints invalidates old approvals.
    for key in ('base_revision', 'rooms', 'connections', 'unplaced_items', 'unresolved_routes',
                'planning_requirements', 'design_basis','use_review','scene_review'):
        if key in layout:
            payload[key] = layout[key]
        if key in layout.get('meta', {}):
            payload['meta.' + key] = layout['meta'][key]
    return 'sha256:' + hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                                allow_nan=False).encode()).hexdigest()


def _validate_base(layout):
    if layout.get('meta', {}).get('unit', 'mm') != 'mm':
        raise ValueError('布局必须使用毫米')
    env = layout.get('envelope') or {}
    boundary = env.get('boundary_polygon') or []
    if (not isinstance(boundary, (list, tuple)) or not 3 <= len(boundary) <= 1000
            or not all(map(gr.point, boundary)) or polygon_area(boundary) <= 0):
        raise ValueError('缺少有效户型边界')
    if any(isinstance(layout.get(k), list) and len(layout[k]) > 500 for k in ('placements', 'circulation')):
        raise ValueError('当前项目几何规模超过自动校验上限')
    for key in ('walls', 'openings'):
        items = env.get(key, [])
        if not isinstance(items, list) or len(items) > 2000:
            raise ValueError(f'无效底图清单 {key}')
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f'{key}[{i}] 记录无效')
            oid = item.get('id') or f'{key}[{i}]'
            a, b = gr.opening_span(item) if key == 'openings' else (item.get('start'), item.get('end'))
            if not gr.point(a) or not gr.point(b) or _dist(a, b) <= gr.EPS:
                raise ValueError(f'{oid} 缺少两个不同的有效毫米端点')
            thick = item.get('thickness_mm')
            if thick is not None and (not gr.number(thick) or thick < 0):
                raise ValueError(f'{oid} 厚度无效')
            if key == 'openings' and 'door' in str(item.get('type', '')).lower():
                angle = item.get('swing_angle_deg', 90)
                leaf = item.get('leaf_thickness_mm')
                if (not gr.point(item.get('hinge_pt')) or not gr.point(item.get('latch_pt'))
                        or leaf is not None and (not gr.number(leaf) or leaf < 0)
                        or not gr.number(angle) or not 0 < angle <= 180):
                    raise ValueError(f'{oid} 门扇几何无效，未知的门向请保留为 opening 洞口待核')


def validate_contract(layout):
    """Strict ingestion entry. Review uses failure reports for bad candidate fields."""
    _validate_base(layout)
    issues = gr.candidate_issues(layout)
    if issues:
        raise ValueError(issues[0]['hint'])
    json.dumps(layout, allow_nan=False)


def validate_and_score_layout(
    layout: Dict[str, Any], weights: Optional[Dict[str, float]] = None
) -> ValidationReport:
    """主入口：执行全部硬规则校验 + S_geom 打分 + 指纹生成。"""
    _validate_base(layout)
    issues = gr.candidate_issues(layout)
    conflicts = gr.unresolved_issues(layout)
    if issues:
        # A single malformed furniture or route must not interrupt other candidates.
        return ValidationReport(status='FAIL', hard_conflicts=issues + conflicts,
                                soft_scores={'s_geom_total': 0.0}, layout_hash='invalid')
    json.dumps(layout, allow_nan=False)
    for wall in layout.get('envelope', {}).get('walls', []):
        if wall.get('action') == 'demolish' and wall.get('is_load_bearing') is not False:
            conflicts.append(dict(code='LOAD_BEARING_DEMOLITION', severity='error', objects=[wall['id']],
                                  overlap_mm=0, hint='承重或结构性质未确认的墙体禁止拆除'))
    conflicts.extend(check_door_swing_collisions(layout))
    conflicts.extend(check_placement_overlaps_and_bounds(layout))
    # Route intersections are checked in the width pass so blocked paths receive 0 mm.
    conflicts.extend(gr.wall_conflicts(dict(envelope=layout['envelope'], placements=layout.get('placements', []))))
    cw_conflicts, min_widths = check_circulation_clear_widths(layout)
    conflicts.extend(cw_conflicts)

    scores = compute_s_geom(layout, min_widths, weights=weights)
    status = "PASS" if not conflicts else "FAIL"

    return ValidationReport(
        status=status,
        hard_conflicts=conflicts,
        min_clear_widths=min_widths,
        soft_scores=scores,
        layout_hash=compute_layout_hash(layout),
    )


# ---------------------------------------------------------------------------
# 自测示例：对比「有门扇碰撞与通道阻断的初版」与「自修后的 0 冲突版」
# ---------------------------------------------------------------------------
