#!/usr/bin/env python3
"""AutoCAD 2025 重开 DWG/DXF 实量提取与 5 类施工图硬核验引擎骨架.

定位：施工图自动深化闭环中的「重开 DWG 核验」节点。
工作方式：
- 在本地 Windows 工作台环境：AutoCAD 2025 存盘 DWG 并同步导出同版 DXF（或经 accoreconsole/ODA 转换），
  由本脚本通过 ezdxf 重开读取实体，提取「实量 JSON（MeasuredDrawing）」。
- 依次执行 5 类硬核验：
  1. 图数一致性核验（DWGPROPS.layout_hash + 实测坐标/尺寸与锁定布局 JSON 容差 <= 1mm）
  2. 二次几何与通行复核（用 DWG 实测图元重新喂入 layout_validator.py）
  3. 构造参数与承重安全核验（承重墙严禁落入拆除层 + 联动 card_prechecker.py）
  4. 图层与实体卫生核验（INSUNITS=4 毫米、0/Defpoints 层污染、零长线段、未闭合墙体）
  5. 标注可读性与防压字核验（TEXT/MTEXT/DIMENSION 外包框互压与压墙检测）
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import card_prechecker as cp
import layout_validator as lv

try:
    import ezdxf  # type: ignore
except ImportError:  # 允许在未装 ezdxf 的测试环境直接运行核验逻辑
    ezdxf = None  # type: ignore

# 标准图层约定（与模块化 CAD 工具集对齐）
LAYER_WALL_EXIST = "A-WALL-EXIST"
LAYER_WALL_DEMO = "A-WALL-DEMO"
LAYER_WALL_NEW = "A-WALL-NEW"
LAYER_DOOR = "A-DOOR"
LAYER_FURN = "A-FURN"
LAYER_DIM = "A-DIM"
LAYER_ANNO = "A-ANNO"
FORBIDDEN_BUSINESS_LAYERS = {"0", "DEFPOINTS"}

# 实量比对容差（mm）
DIM_TOLERANCE_MM = 1.0


# ---------------------------------------------------------------------------
# 实量 JSON 数据结构（DWG/DXF 重开提取结果）
# ---------------------------------------------------------------------------


@dataclass
class MeasuredDrawing:
    file_path: str
    insunits: int  # 4 表示毫米（mm）
    dwg_layout_hash: Optional[str] = None
    walls_exist: List[Dict[str, Any]] = field(default_factory=list)
    walls_demo: List[Dict[str, Any]] = field(default_factory=list)
    walls_new: List[Dict[str, Any]] = field(default_factory=list)
    placements: List[Dict[str, Any]] = field(default_factory=list)
    annotations: List[Dict[str, Any]] = field(default_factory=list)
    hygiene_raw: Dict[str, Any] = field(default_factory=dict)
    openings: List[Dict[str, Any]] = field(default_factory=list)
    drawing_features: Dict[str, List[Any]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 第 0 步：通过 ezdxf 重开 DXF（由 AutoCAD 2025 存盘时同步导出）提取实量 JSON
# ---------------------------------------------------------------------------


def _bbox_from_points(pts: List[Tuple[float, float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def extract_measured_from_dxf(dxf_path: str | Path) -> MeasuredDrawing:
    """使用 ezdxf 重开 DXF 文件，按图层提取墙体、家具外廓、标注外包框与图纸元数据。"""
    if ezdxf is None:
        raise RuntimeError("当前环境未安装 ezdxf，请在本地工作台执行 `pip install ezdxf` 后调用。")

    path = Path(dxf_path)
    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()

    insunits = int(doc.header.get("$INSUNITS", 0))
    # 读取自定义属性中的 layout_hash（AutoCAD 写入 DWGPROPS）
    dwg_hash = doc.header.get("$PROJECTNAME")
    if isinstance(dwg_hash,str) and dwg_hash.lower().startswith('sha256:'):
        dwg_hash=dwg_hash.lower()

    measured = MeasuredDrawing(
        file_path=str(path),
        insunits=insunits,
        dwg_layout_hash=dwg_hash,
        hygiene_raw={
            "forbidden_layer_entities": [],
            "zero_length_lines": [],
            "unclosed_wall_polylines": [],
        },
    )

    for entity in msp:
        dxftype = entity.dxftype()
        layer = str(entity.dxf.layer)
        handle = str(entity.dxf.handle)
        if layer.startswith('X-CO-') or entity.has_xdata('COORDQA'):
            import joinery_cad
            measured.drawing_features.setdefault('coordination',[]).append(joinery_cad.read(entity,app='COORDQA'))
        if layer.startswith('A-CAB-') or entity.has_xdata('CABINETQA'):
            import joinery_cad
            if layer in joinery_cad.LAYERS or entity.has_xdata(joinery_cad.APP):
                measured.drawing_features.setdefault(joinery_cad.KEY,[]).append(joinery_cad.read(entity))
        if dxftype == 'CIRCLE' and layer in ('A-LIGHT', 'A-MEP'):
            measured.drawing_features.setdefault(layer, []).append(list(entity.dxf.center)[:2])

        # 卫生检查：业务实体是否误画在 0 层或 Defpoints 层
        if layer.upper() in FORBIDDEN_BUSINESS_LAYERS and dxftype in {
            "LINE",
            "LWPOLYLINE",
            "INSERT",
            "TEXT",
            "MTEXT",
            "DIMENSION",
        }:
            measured.hygiene_raw["forbidden_layer_entities"].append(
                {"handle": handle, "type": dxftype, "layer": layer}
            )

        # 墙体线段提取
        if dxftype == "LINE":
            s = (float(entity.dxf.start.x), float(entity.dxf.start.y))
            e = (float(entity.dxf.end.x), float(entity.dxf.end.y))
            seg_len = math.hypot(e[0] - s[0], e[1] - s[1])
            if seg_len < 1.0:
                measured.hygiene_raw["zero_length_lines"].append(
                    {"handle": handle, "layer": layer, "length_mm": round(seg_len, 3)}
                )
                continue
            seg_rec = {"handle": handle, "start": [s[0], s[1]], "end": [e[0], e[1]]}
            if layer == LAYER_WALL_EXIST:
                measured.walls_exist.append(seg_rec)
            elif layer == LAYER_WALL_DEMO:
                measured.walls_demo.append(seg_rec)
            elif layer == LAYER_WALL_NEW:
                measured.walls_new.append(seg_rec)
            elif layer in ('A-WINDOW','A-OPENING'):
                measured.drawing_features.setdefault(layer,[]).append([s,e])

        # 闭合多段线：墙体轮廓或家具外廓
        elif dxftype == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
            if layer == 'A-CAB-ELEV' and entity.closed and len(pts) == 4:
                measured.drawing_features.setdefault(layer, []).append(
                    [math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2])])
            if layer == LAYER_DOOR:
                measured.openings.append(dict(handle=handle,points=pts))
            if layer in {LAYER_WALL_EXIST, LAYER_WALL_NEW, LAYER_WALL_DEMO}:
                target = {LAYER_WALL_EXIST: measured.walls_exist, LAYER_WALL_NEW: measured.walls_new,
                          LAYER_WALL_DEMO: measured.walls_demo}[layer]
                for a,b in zip(pts, pts[1:] + (pts[:1] if entity.closed else [])):
                    target.append(dict(handle=handle, start=list(a), end=list(b)))
            if layer in {LAYER_WALL_EXIST, LAYER_WALL_NEW} and not entity.closed:
                measured.hygiene_raw["unclosed_wall_polylines"].append(
                    {"handle": handle, "layer": layer, "vertex_count": len(pts)}
                )
            if layer == LAYER_FURN and len(pts) >= 4:
                obj_id = handle
                if entity.has_xdata('PLANSTUDIO'):
                    obj_id = next((tag.value for tag in entity.get_xdata('PLANSTUDIO') if tag.code == 1000), handle)
                width = math.dist(pts[0], pts[1])
                depth = math.dist(pts[1], pts[2])
                rotation = math.degrees(math.atan2(pts[1][1]-pts[0][1], pts[1][0]-pts[0][0]))
                if not entity.closed or len(pts) != 4:
                    measured.hygiene_raw.setdefault('unsupported_geometry', []).append(handle)
                measured.placements.append(
                    {
                        "id": obj_id,
                        "handle": handle,
                        "origin_mm": list(pts[0]),
                        "size_mm": {
                            "width": width,
                            "depth": depth,
                        },
                        "rotation_deg": rotation,
                        "measured_polygon": pts,
                    }
                )

        # 文字与标注外包框（用于防压字核验）
        elif dxftype in {"TEXT", "MTEXT", "DIMENSION"}:
            from ezdxf import bbox
            box = bbox.extents([entity])
            if box.has_data:
                content = entity.plain_text() if dxftype in {'TEXT', 'MTEXT'} else entity.dxf.get('text', '')
                measured.annotations.append(dict(handle=handle, layer=layer, text=content or '', type=dxftype,
                    bbox=[box.extmin.x, box.extmin.y, box.extmax.x, box.extmax.y]))
            else:
                measured.hygiene_raw.setdefault('unsupported_geometry', []).append(handle)
            continue

    if 'coordination' in measured.drawing_features or any(t.name.startswith('CO-') for t in doc.layouts):
        import coordination_cad
        measured.drawing_features['coordination_views']=coordination_cad.tabs(doc)
    return measured


# ---------------------------------------------------------------------------
# 5 类施工图重开核验函数
# ---------------------------------------------------------------------------


def _aabb_overlap(b1: List[float], b2: List[float], pad: float = 0.0) -> bool:
    return not (
        b1[2] + pad <= b2[0]
        or b2[2] + pad <= b1[0]
        or b1[3] + pad <= b2[1]
        or b2[3] + pad <= b1[1]
    )


def _segments_overlap(
    a1: Tuple[float, float],
    a2: Tuple[float, float],
    b1: Tuple[float, float],
    b2: Tuple[float, float],
    tol_mm: float = 5.0,
) -> bool:
    """粗判两墙线段是否共线/贴合重合（用于拦截承重墙落入拆除层）。"""
    # 检查 b1 或 b2 或中点到线段 a1-a2 的距离是否极小
    b_mid = ((b1[0] + b2[0]) * 0.5, (b1[1] + b2[1]) * 0.5)
    close_pts = sum(
        1
        for pt in (b1, b2, b_mid)
        if lv._point_to_segment_dist(pt, a1, a2) <= tol_mm
    )
    return close_pts >= 2


def check_1_hash_and_dimensions(
    measured: MeasuredDrawing, locked_layout: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """核验 1：图数一致性（layout_hash 绑定 + 实体坐标与尺寸容差 <= 1mm）。"""
    errors: List[Dict[str, Any]] = []
    expected_hash = locked_layout.get("meta", {}).get("layout_hash") or lv.compute_layout_hash(
        locked_layout
    )
    if measured.dwg_layout_hash != expected_hash:
        errors.append(
            {
                "gate": "1_HASH_DIM_CONSISTENCY",
                "code": "LAYOUT_HASH_MISMATCH",
                "expected": expected_hash,
                "actual": measured.dwg_layout_hash,
                "message": "DWG 属性中的 layout_hash 与人工审核①锁定版本不一致，存在版本错位",
            }
        )

    measured_by_id = {p["id"]: p for p in measured.placements}
    expected_ids = {p['id'] for p in locked_layout.get('placements', [])}
    if set(measured_by_id) - expected_ids or len(measured_by_id) != len(measured.placements):
        errors.append(dict(gate='1_HASH_DIM_CONSISTENCY', code='UNEXPECTED_OR_DUPLICATE_PLACEMENT',
                           message='存在额外或重复编号家具'))
    # Real DXF extraction always has hygiene keys; synthetic unit fixtures may omit them.
    if measured.hygiene_raw:
        from geometry_reviewer import solid_segments, opening_span
        segments=list(solid_segments(locked_layout))
        for action,actual in [('retain',measured.walls_exist),('new',measured.walls_new),('demolish',measured.walls_demo)]:
            walls=locked_layout.get('envelope',{}).get('walls',[])
            expected=[(a,b) for w,a,b in segments if w.get('action','retain')==action]
            if action=='demolish':
                expected=[(w['start'],w['end']) for w in walls if w.get('action')==action]
            if not walls and action=='retain':
                pts=locked_layout['envelope']['boundary_polygon'];expected=list(zip(pts,pts[1:]+pts[:1]))
            remaining=list(actual)
            for a,b in expected:
                match=next((i for i,w in enumerate(remaining) if min(max(math.dist(a,w['start']),math.dist(b,w['end'])),
                        max(math.dist(a,w['end']),math.dist(b,w['start'])))<=DIM_TOLERANCE_MM),None)
                if match is None:
                    errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='WALL_DRIFT_OR_MISSING',message='墙体实测与锁定布局不一致：'+action))
                else:remaining.pop(match)
            if remaining:errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='UNEXPECTED_WALL',message='图纸存在额外墙体：'+action))
        for kind,layer in [('opening','A-OPENING'),('window','A-WINDOW')]:
            remaining=list(measured.drawing_features.get(layer,[]))
            for op in locked_layout['envelope'].get('openings',[]):
                if op.get('type')!=kind:
                    continue
                a,b=opening_span(op)
                match=next((i for i,(p,q) in enumerate(remaining) if min(
                    max(math.dist(a,p),math.dist(b,q)),max(math.dist(a,q),math.dist(b,p)))<=DIM_TOLERANCE_MM),None)
                if match is None:
                    errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='OPENING_DRIFT_OR_MISSING',message='洞口或窗线缺失或偏移。'+op['id']))
                else:
                    remaining.pop(match)
            if remaining:
                errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='UNEXPECTED_OPENING',message='存在多余的洞口或窗线'))
        remaining=list(measured.openings)
        for opening in locked_layout['envelope'].get('openings',[]):
            if 'door' not in opening.get('type',''):continue
            pts=lv.build_door_swing_polygon(opening)
            match=next((i for i,o in enumerate(remaining) if len(o['points'])==len(pts) and
                        max(math.dist(a,b) for a,b in zip(pts,o['points']))<=DIM_TOLERANCE_MM),None)
            if match is None:errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='DOOR_DRIFT_OR_MISSING',message='门扇扫掠实量不一致：'+opening['id']))
            else:remaining.pop(match)
        if remaining:errors.append(dict(gate='1_HASH_DIM_CONSISTENCY',code='UNEXPECTED_DOOR',message='图纸存在额外门扇实体'))
    for exp in locked_layout.get("placements", []):
        pid = exp["id"]
        if pid not in measured_by_id:
            errors.append(
                {
                    "gate": "1_HASH_DIM_CONSISTENCY",
                    "code": "MISSING_PLACEMENT_IN_DWG",
                    "object_id": pid,
                    "message": f"锁定布局中的对象 {pid} 未在重开 DWG 中检出",
                }
            )
            continue

        act = measured_by_id[pid]
        dx = abs(act["origin_mm"][0] - exp["origin_mm"][0])
        dy = abs(act["origin_mm"][1] - exp["origin_mm"][1])
        dw = abs(act["size_mm"]["width"] - exp["size_mm"]["width"])
        dd = abs(act["size_mm"]["depth"] - exp["size_mm"]["depth"])
        expected_polygon = lv.build_placement_obb(exp)
        actual_polygon = act.get('measured_polygon') or lv.build_placement_obb(act)
        max_err = max(dx, dy, dw, dd, *(math.dist(a,b) for a,b in zip(expected_polygon, actual_polygon)))
        if max_err > DIM_TOLERANCE_MM:
            errors.append(
                {
                    "gate": "1_HASH_DIM_CONSISTENCY",
                    "code": "DIM_DRIFT_EXCEEDED",
                    "object_id": pid,
                    "max_error_mm": round(max_err, 2),
                    "message": f"对象 {pid} 在 DWG 中的实测位置/尺寸偏差 {round(max_err, 2)}mm，超过 ±{DIM_TOLERANCE_MM}mm 容差",
                }
            )
    return errors


def check_2_reopened_geometry(
    measured: MeasuredDrawing, locked_layout: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """核验 2：用 DWG 实测实体替换 placements 后重新运行 layout_validator。"""
    reopened_layout = json.loads(json.dumps(locked_layout))
    measured_by_id = {p["id"]: p for p in measured.placements}
    for p in reopened_layout.get("placements", []):
        if p["id"] in measured_by_id:
            m = measured_by_id[p["id"]]
            p["origin_mm"] = m["origin_mm"]
            p["size_mm"]["width"] = m["size_mm"]["width"]
            p["size_mm"]["depth"] = m["size_mm"]["depth"]
            p["rotation_deg"] = m.get("rotation_deg", p.get("rotation_deg", 0.0))

    geom_rep = lv.validate_and_score_layout(reopened_layout)
    if not geom_rep.hard_conflicts:
        from space_planner import use_conflicts
        geom_rep.hard_conflicts.extend(use_conflicts(reopened_layout))
        if geom_rep.hard_conflicts:
            geom_rep.status='FAIL'
    errors = [
        {
            "gate": "2_REOPENED_GEOMETRY",
            "code": c["code"],
            "objects": c["objects"],
            "overlap_mm": c.get("overlap_mm"),
            "message": f"深化出图后复检触发碰撞/净宽冲突：{c['hint']}",
        }
        for c in geom_rep.hard_conflicts
    ]
    return errors, {
        "status": geom_rep.status,
        "min_clear_widths": geom_rep.min_clear_widths,
        "s_geom": geom_rep.soft_scores,
    }


def check_3_construction_and_load_bearing(
    measured: MeasuredDrawing,
    locked_layout: Dict[str, Any],
    registry: Optional[cp.ConstructionCardRegistry] = None,
    card_instances: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """核验 3：承重墙拆除红线拦截 + 调用 card_prechecker 执行施工图阶段参数预检。"""
    errors: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []

    # 3.1 检查承重墙是否被误画在拆除层 A-WALL-DEMO
    load_bearing_walls = [
        w
        for w in locked_layout.get("envelope", {}).get("walls", [])
        if w.get("is_load_bearing")
    ]
    for lbw in load_bearing_walls:
        a1, a2 = tuple(lbw["start"]), tuple(lbw["end"])
        for demo in measured.walls_demo:
            b1, b2 = tuple(demo["start"]), tuple(demo["end"])
            if _segments_overlap(a1, a2, b1, b2, tol_mm=5.0):
                errors.append(
                    {
                        "gate": "3_CONSTRUCTION_SAFETY",
                        "code": "LOAD_BEARING_IN_DEMO_LAYER",
                        "wall_id": lbw["id"],
                        "demo_handle": demo.get("handle"),
                        "message": f"承重墙 {lbw['id']} 误出现在拆除图层 {LAYER_WALL_DEMO}，阻断出图",
                    }
                )

    # 3.2 联动 card_prechecker 做施工图阶段构造卡复检
    if registry and card_instances:
        for card_key, inst in card_instances:
            res = registry.precheck_instance(
                card_key, inst, layout=locked_layout, stage="construction_drawing"
            )
            for err in res.errors:
                errors.append(
                    {
                        "gate": "3_CONSTRUCTION_SAFETY",
                        "object_id": res.object_id,
                        "card_id": res.card_id,
                        **err,
                    }
                )
            for p_item in res.pending_verify:
                pending.append(
                    {"object_id": res.object_id, "card_id": res.card_id, **p_item}
                )

    return errors, pending


def check_4_cad_hygiene(measured: MeasuredDrawing) -> List[Dict[str, Any]]:
    """核验 4：CAD 图层与实体卫生（毫米单位、禁止业务实体落入 0/Defpoints 层、零长线与未闭合墙）。"""
    errors: List[Dict[str, Any]] = []
    if measured.insunits != 4:
        errors.append(
            {
                "gate": "4_CAD_HYGIENE",
                "code": "INVALID_INSUNITS",
                "actual": measured.insunits,
                "expected": 4,
                "message": f"图纸单位 INSUNITS={measured.insunits}，施工图必须为毫米（4）",
            }
        )

    raw = measured.hygiene_raw or {}
    if raw.get('unsupported_geometry'):
        errors.append(dict(gate='4_CAD_HYGIENE', code='UNSUPPORTED_GEOMETRY',
                           message='含无法完整实量的实体，禁止自动放行'))
    if raw.get("forbidden_layer_entities"):
        errors.append(
            {
                "gate": "4_CAD_HYGIENE",
                "code": "FORBIDDEN_LAYER_POLLUTION",
                "count": len(raw["forbidden_layer_entities"]),
                "samples": raw["forbidden_layer_entities"][:5],
                "message": "存在业务图形落在 0 层或 Defpoints 层，请归入标准专业图层",
            }
        )
    if raw.get("zero_length_lines"):
        errors.append(
            {
                "gate": "4_CAD_HYGIENE",
                "code": "ZERO_LENGTH_ENTITIES",
                "count": len(raw["zero_length_lines"]),
                "message": "存在零长度废线段，请执行清理后重出",
            }
        )
    if raw.get("unclosed_wall_polylines"):
        errors.append(
            {
                "gate": "4_CAD_HYGIENE",
                "code": "UNCLOSED_WALL_POLYLINE",
                "count": len(raw["unclosed_wall_polylines"]),
                "message": "存在未闭合的墙体轮廓多段线，可能导致填充漏色或算量出错",
            }
        )
    return errors


def check_5_annotation_overlaps(measured: MeasuredDrawing) -> List[Dict[str, Any]]:
    """核验 5：标注可读性与防压字（检测文字外包框互压，输出局部偏移重排提示）。"""
    errors: List[Dict[str, Any]] = []
    annos = measured.annotations

    for i in range(len(annos)):
        for j in range(i + 1, len(annos)):
            if _aabb_overlap(annos[i]["bbox"], annos[j]["bbox"], pad=5.0):
                errors.append(
                    {
                        "gate": "5_ANNOTATION_READABILITY",
                        "code": "TEXT_OVERLAP",
                        "handles": [annos[i]["handle"], annos[j]["handle"]],
                        "texts": [annos[i]["text"], annos[j]["text"]],
                        "hint": (
                            f"调用 cad_auto_annotate 将标注 {annos[j]['handle']} "
                            f"沿 +Y 方向偏移至少 {round(annos[i]['bbox'][3] - annos[j]['bbox'][1] + 40)}mm"
                        ),
                    }
                )
    return errors


# ---------------------------------------------------------------------------
# 主入口：执行全套 5 类施工图重开核验
# ---------------------------------------------------------------------------


def verify_reopened_drawing(
    measured: MeasuredDrawing,
    locked_layout: Dict[str, Any],
    registry: Optional[cp.ConstructionCardRegistry] = None,
    card_instances: Optional[List[Tuple[str, Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """聚合 5 类硬闸结果，决定「放行人工审核②」或「自动回退局部重绘」。"""
    all_errors: List[Dict[str, Any]] = []

    all_errors.extend(check_1_hash_and_dimensions(measured, locked_layout))
    g2_errors, g2_summary = check_2_reopened_geometry(measured, locked_layout)
    all_errors.extend(g2_errors)
    g3_errors, pending_verify = check_3_construction_and_load_bearing(
        measured, locked_layout, registry=registry, card_instances=card_instances
    )
    all_errors.extend(g3_errors)
    all_errors.extend(check_4_cad_hygiene(measured))
    all_errors.extend(check_5_annotation_overlaps(measured))

    # 根据报错门类自动路由需要回退重跑的 CAD 工具
    retry_tools: List[str] = []
    gates_failed = {e["gate"] for e in all_errors}
    if "1_HASH_DIM_CONSISTENCY" in gates_failed or "2_REOPENED_GEOMETRY" in gates_failed:
        retry_tools.append("cad_draw_furn_plan")
    if any(e['code'] in {'WALL_DRIFT_OR_MISSING','UNEXPECTED_WALL','DOOR_DRIFT_OR_MISSING','UNEXPECTED_DOOR',
                          'OPENING_DRIFT_OR_MISSING','UNEXPECTED_OPENING'} for e in all_errors):
        retry_tools.extend(['cad_draw_wall_opening','cad_draw_wall_demolition'])
    if "3_CONSTRUCTION_SAFETY" in gates_failed:
        retry_tools.append("cad_draw_wall_demolition")
    if "4_CAD_HYGIENE" in gates_failed:
        retry_tools.append("cad_init_sheet")
    if "5_ANNOTATION_READABILITY" in gates_failed:
        retry_tools.append("cad_auto_annotate")

    can_release_to_human_gate_2 = len(all_errors) == 0
    return {
        "release_to_human_gate_2": can_release_to_human_gate_2,
        "status": "PASS_READY_FOR_REVIEW" if can_release_to_human_gate_2 else "FAIL_AUTO_RETRY",
        "file_path": measured.file_path,
        "error_count": len(all_errors),
        "pending_verify_count": len(pending_verify),
        "recommended_retry_tools": retry_tools,
        "errors": all_errors,
        "pending_verify": pending_verify,
        "reopened_geometry_summary": g2_summary,
    }


# ---------------------------------------------------------------------------
# 端到端自测：模拟 DWG 重开后捕获 4 类典型施工图缺陷
# ---------------------------------------------------------------------------
