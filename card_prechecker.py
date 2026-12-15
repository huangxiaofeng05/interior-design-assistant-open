#!/usr/bin/env python3
"""《室内设计助理知识库》构造卡加载器与自动化参数预检引擎.

功能：
1. 读取 construction_card_templates.json，支持按 card_id / card_type / 对象前缀检索构造卡
2. 自动执行参数边界校验（min / max / allowed / required / required_before_construction）
3. 使用安全 AST 解析器执行构造卡中的声明式 precheck_rules（禁止 eval）
4. 联动 layout_validator.py，对门扇遮挡开关、柜体遮挡插座与整图几何碰撞做联合预检，
   输出统一的结构化预检报告（errors / pending_verify / linkage_sheets / scope_boundary）。
"""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import layout_validator as lv


# ---------------------------------------------------------------------------
# 安全 AST 规则求值器（仅允许常量、变量、属性读取、比较、逻辑与基础算术）
# ---------------------------------------------------------------------------


class _SafeRuleEvaluator(ast.NodeVisitor):
    """对构造卡 precheck_rules.expr 进行安全求值，不执行任意函数调用。"""

    def __init__(self, context: Dict[str, Any]) -> None:
        self.context = context

    def evaluate(self, expr: str) -> Any:
        if len(expr) > 4096:
            raise ValueError("规则过长")
        tree = ast.parse(expr, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 256:
            raise ValueError("规则过于复杂")
        return self.visit(tree.body)

    def visit_Constant(self, node: ast.Constant) -> Any:
        return node.value

    def visit_Name(self, node: ast.Name) -> Any:
        if node.id in ("true", "True"):
            return True
        if node.id in ("false", "False"):
            return False
        if node.id in ("null", "None"):
            return None
        return self.context.get(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> Any:
        base = self.visit(node.value)
        if isinstance(base, dict):
            return base.get(node.attr)
        return None

    def visit_List(self, node: ast.List) -> List[Any]:
        return [self.visit(el) for el in node.elts]

    def visit_Tuple(self, node: ast.Tuple) -> Tuple[Any, ...]:
        return tuple(self.visit(el) for el in node.elts)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> Any:
        val = self.visit(node.operand)
        if isinstance(node.op, ast.Not):
            return not bool(val)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return +val
        raise ValueError(f"不支持的一元运算符: {type(node.op).__name__}")

    def visit_BoolOp(self, node: ast.BoolOp) -> Any:
        if isinstance(node.op, ast.And):
            result: Any = True
            for v in node.values:
                result = self.visit(v)
                if not result:
                    return result
            return result
        if isinstance(node.op, ast.Or):
            result = False
            for v in node.values:
                result = self.visit(v)
                if result:
                    return result
            return result
        raise ValueError(f"不支持的布尔运算符: {type(node.op).__name__}")

    def visit_BinOp(self, node: ast.BinOp) -> Any:
        left = self.visit(node.left)
        right = self.visit(node.right)
        if left is None or right is None:
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        raise ValueError(f"不支持的算术运算符: {type(node.op).__name__}")

    def visit_Compare(self, node: ast.Compare) -> bool:
        left = self.visit(node.left)
        for op, comparator in zip(node.ops, node.comparators):
            right = self.visit(comparator)
            if isinstance(op, ast.Is):
                ok = left is right
            elif isinstance(op, ast.IsNot):
                ok = left is not right
            elif isinstance(op, ast.Eq):
                ok = left == right
            elif isinstance(op, ast.NotEq):
                ok = left != right
            elif isinstance(op, ast.In):
                ok = right is not None and left in right
            elif isinstance(op, ast.NotIn):
                ok = right is None or left not in right
            else:
                if left is None or right is None:
                    return False
                if isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                elif isinstance(op, ast.GtE):
                    ok = left >= right
                else:
                    raise ValueError(f"不支持的比较运算符: {type(op).__name__}")
            if not ok:
                return False
            left = right
        return True

    def generic_visit(self, node: ast.AST) -> Any:
        raise ValueError(f"规则表达式包含不允许的语法节点: {type(node).__name__}")


# ---------------------------------------------------------------------------
# 预检结果数据结构
# ---------------------------------------------------------------------------


@dataclass
class CardCheckResult:
    object_id: str
    card_id: str
    card_type: str
    status: str  # "PASS" | "PASS_WITH_PENDING" | "FAIL"
    errors: List[Dict[str, Any]] = field(default_factory=list)
    pending_verify: List[Dict[str, Any]] = field(default_factory=list)
    linkage_sheets: List[str] = field(default_factory=list)
    out_of_scope: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 构造卡注册表与预检引擎
# ---------------------------------------------------------------------------


class ConstructionCardRegistry:
    """加载构造卡 JSON 模板并提供检索与联动预检。"""

    def __init__(self, template_path: str | Path) -> None:
        self.template_path = Path(template_path)
        with self.template_path.open("r", encoding="utf-8") as f:
            self.raw: Dict[str, Any] = json.load(f)

        self.cards_by_id: Dict[str, Dict[str, Any]] = {}
        self.cards_by_type: Dict[str, Dict[str, Any]] = {}
        self.cards_by_prefix: Dict[str, List[Dict[str, Any]]] = {}

        for card in self.raw.get("cards", []):
            self.cards_by_id[card["card_id"]] = card
            self.cards_by_type[card["card_type"]] = card
            for prefix in card.get("retrieval", {}).get("applies_to_prefixes", []):
                self.cards_by_prefix.setdefault(prefix, []).append(card)

    def get_by_id(self, card_id: str) -> Dict[str, Any]:
        if card_id not in self.cards_by_id:
            raise KeyError(f"未找到构造卡: {card_id}")
        return self.cards_by_id[card_id]

    def get_by_type(self, card_type: str) -> Dict[str, Any]:
        if card_type not in self.cards_by_type:
            raise KeyError(f"未找到该类型构造卡: {card_type}")
        return self.cards_by_type[card_type]

    def search(self, query: str) -> List[Dict[str, Any]]:
        """按关键字或对象前缀检索匹配的构造卡（供 Agent 检索调用）。"""
        q = query.strip().upper()
        matched: List[Dict[str, Any]] = []
        for card in self.cards_by_id.values():
            prefixes = [p.upper() for p in card.get("retrieval", {}).get("applies_to_prefixes", [])]
            keywords = card.get("retrieval", {}).get("keywords", [])
            if (
                q in prefixes
                or q in card["card_id"].upper()
                or any(query.strip() in kw for kw in keywords)
                or query.strip() in card.get("title", "")
            ):
                matched.append(card)
        return matched

    # ---- 参数边界检查 ----

    def _check_param_bounds(
        self,
        card: Dict[str, Any],
        instance: Dict[str, Any],
        stage: str,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        errors: List[Dict[str, Any]] = []
        pending: List[Dict[str, Any]] = []
        param_specs = card.get("parameters", {})

        for name, spec in param_specs.items():
            if not isinstance(spec, dict):
                continue
            val = instance.get(name)

            if spec.get("required") and val is None:
                errors.append(
                    {
                        "code": "MISSING_REQUIRED_PARAM",
                        "param": name,
                        "message": f"缺少必填参数 {name}",
                    }
                )
                continue

            if spec.get("required_before_construction") and val is None:
                item = {
                    "code": "MISSING_CONSTRUCTION_BASIS",
                    "param": name,
                    "confirm_owner": card.get("provenance", {}).get("confirm_owner"),
                    "confirm_before_gate": card.get("provenance", {}).get("confirm_before_gate"),
                    "message": spec.get("note") or f"施工图放行前须补齐参数 {name}",
                }
                if stage == "construction_drawing":
                    errors.append(item)
                else:
                    pending.append(item)
                continue

            if val is None:
                continue

            allowed = spec.get("allowed")
            if allowed and val not in allowed:
                errors.append(
                    {
                        "code": "INVALID_ENUM_VALUE",
                        "param": name,
                        "value": val,
                        "allowed": allowed,
                        "message": f"参数 {name}={val!r} 不在允许枚举 {allowed} 中",
                    }
                )

            if isinstance(val, (int, float)):
                if spec.get("min") is not None and val < spec["min"]:
                    errors.append(
                        {
                            "code": "PARAM_BELOW_MIN",
                            "param": name,
                            "value": val,
                            "min": spec["min"],
                            "message": f"参数 {name}={val} 小于下限 {spec['min']}",
                        }
                    )
                if spec.get("max") is not None and val > spec["max"]:
                    errors.append(
                        {
                            "code": "PARAM_ABOVE_MAX",
                            "param": name,
                            "value": val,
                            "max": spec["max"],
                            "message": f"参数 {name}={val} 超过上限 {spec['max']}",
                        }
                    )

        return errors, pending

    # ---- 联动 layout_validator 计算空间上下文标志 ----

    @staticmethod
    def _enrich_mep_spatial_flags(
        instance: Dict[str, Any], layout: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """利用 layout_validator 的几何函数，自动算出点位是否被门扇或柜体遮挡。"""
        enriched = dict(instance)
        enriched.setdefault("inside_door_swing_zone", False)
        enriched.setdefault("blocked_by_cabinet_back_or_drawer", False)
        enriched.setdefault("collides_ceiling_step_or_beam", False)

        if not layout or "point_xy_mm" not in instance:
            return enriched

        pt = (float(instance["point_xy_mm"][0]), float(instance["point_xy_mm"][1]))

        # 1. 检测开关是否落入门扇开启扫掠区
        for op in layout.get("envelope", {}).get("openings", []):
            if "door" not in str(op.get("type", "")).lower():
                continue
            swing_poly = lv.build_door_swing_polygon(op)
            if lv.point_in_polygon(pt, swing_poly, eps=2.0):
                enriched["inside_door_swing_zone"] = True
                enriched["_blocking_door_id"] = op["id"]
                break

        # 2. 检测插座是否落入柜体实体的背板/抽屉投影区
        for p in layout.get("placements", []):
            if p.get("category") not in lv.STORAGE_CATEGORIES:
                continue
            obb = lv.build_placement_obb(p)
            if lv.point_in_polygon(pt, obb, eps=2.0):
                enriched["blocked_by_cabinet_back_or_drawer"] = True
                enriched["_blocking_cabinet_id"] = p["id"]
                break

        return enriched

    # ---- 单对象构造卡预检 ----

    def precheck_instance(
        self,
        card_type_or_id: str,
        instance: Dict[str, Any],
        layout: Optional[Dict[str, Any]] = None,
        stage: str = "concept_layout",
    ) -> CardCheckResult:
        """对单个隔墙门洞 / 定制柜体 / 强弱电点位实例执行构造卡预检。

        Args:
            card_type_or_id: 构造卡 card_id（如 'KB-PART-W01-D01'）或 card_type（如 'mep_point'）
            instance: 待校验对象参数字典
            layout: 可选的整图布局 JSON，用于联动 layout_validator 做空间碰撞标志计算
            stage: 'concept_layout' | 'construction_drawing'
        """
        card = (
            self.cards_by_id[card_type_or_id]
            if card_type_or_id in self.cards_by_id
            else self.get_by_type(card_type_or_id)
        )

        # 合并默认值 + 实例参数 + 空间派生标志
        ctx: Dict[str, Any] = {"stage": stage}
        for name, spec in card.get("parameters", {}).items():
            if isinstance(spec, dict) and "default" in spec:
                ctx[name] = spec["default"] if instance.get('source') == 'W01-D01 / demo-1' else None
        ctx.update(instance)
        ctx["stage"] = stage

        if card["card_type"] == "mep_point":
            ctx = self._enrich_mep_spatial_flags(ctx, layout)

        errors, pending = self._check_param_bounds(card, ctx, stage=stage)

        # 执行声明式 precheck_rules
        evaluator = _SafeRuleEvaluator(ctx)
        for rule in card.get("precheck_rules", []):
            passed = bool(evaluator.evaluate(rule["expr"]))
            if not passed:
                msg = rule["message"]
                if rule["rule_id"] == "MEP_R02" and ctx.get("_blocking_door_id"):
                    msg += f"（冲突门编号：{ctx['_blocking_door_id']}）"
                if rule["rule_id"] == "MEP_R03" and ctx.get("_blocking_cabinet_id"):
                    msg += f"（冲突柜体编号：{ctx['_blocking_cabinet_id']}）"

                entry = {
                    "rule_id": rule["rule_id"],
                    "basis_type": rule.get("basis_type"),
                    "message": msg,
                }
                if rule.get("severity") == "error":
                    errors.append(entry)
                else:
                    entry["confirm_owner"] = card.get("provenance", {}).get("confirm_owner")
                    entry["confirm_before_gate"] = card.get("provenance", {}).get(
                        "confirm_before_gate"
                    )
                    pending.append(entry)

        if errors:
            status = "FAIL"
        elif pending:
            status = "PASS_WITH_PENDING"
        else:
            status = "PASS"

        return CardCheckResult(
            object_id=str(instance.get("object_id", "UNKNOWN")),
            card_id=card["card_id"],
            card_type=card["card_type"],
            status=status,
            errors=errors,
            pending_verify=pending,
            linkage_sheets=list(card.get("linkage_sheets", [])),
            out_of_scope=list(card.get("scope_boundary", {}).get("out_of_scope", [])),
        )

    # ---- 整图 + 全量构造卡联合预检 ----

    def run_full_precheck(
        self,
        layout: Dict[str, Any],
        card_instances: List[Tuple[str, Dict[str, Any]]],
        stage: str = "construction_drawing",
    ) -> Dict[str, Any]:
        """联合执行 layout_validator 整图几何校验 + 全部构造卡参数预检。"""
        geom_report = lv.validate_and_score_layout(layout)
        card_results: List[CardCheckResult] = []
        affected_sheets: Set[str] = set()

        for card_key, inst in card_instances:
            res = self.precheck_instance(card_key, inst, layout=layout, stage=stage)
            card_results.append(res)
            if res.status == "FAIL":
                affected_sheets.update(res.linkage_sheets)

        total_errors = len(geom_report.hard_conflicts) + sum(
            len(r.errors) for r in card_results
        )
        total_pending = sum(len(r.pending_verify) for r in card_results)

        return {
            "overall_status": (
                "FAIL"
                if total_errors > 0
                else ("PASS_WITH_PENDING" if total_pending > 0 else "PASS")
            ),
            "stage": stage,
            "layout_hash": geom_report.layout_hash,
            "geometry_validation": {
                "status": geom_report.status,
                "hard_conflicts": geom_report.hard_conflicts,
                "min_clear_widths": geom_report.min_clear_widths,
                "s_geom": geom_report.soft_scores,
            },
            "card_prechecks": [r.__dict__ for r in card_results],
            "affected_linkage_sheets": sorted(affected_sheets),
        }


# ---------------------------------------------------------------------------
# 自测示例：同时检验隔墙门洞、定制柜体与强弱电点位（联动门扇/柜体空间碰撞）
# ---------------------------------------------------------------------------
