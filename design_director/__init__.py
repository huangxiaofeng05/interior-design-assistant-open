"""Project-specific direction and evidence-based critique. No authority to approve."""
from copy import deepcopy
import hashlib
import json
import re

from .evidence import check_enclosure
from .prompts import PLAN, REVIEW
from . import architecture
from .quantities import add_quantity, quantity_error


RUBRIC = {'需求': 20, '布局': 15, '动线': 10, '人体工学': 10, '审美': 15,
          '氛围': 10, '可实施性': 10, '成本控制': 5, '创意': 5}
DRAWINGS = {
    'cad_draw_furn_plan': '家具平面外廓',
    'cad_draw_wall_opening': '墙线与门扇开启',
    'cad_auto_annotate': '家具编号和尺寸文字',
    'cad_draw_wall_demolition': '已确认拆除墙线',
    'cad_draw_cabinet_elev': '已落位柜体立面，启用定制深化后附分格剖面与构造节点示意',
    'cad_draw_ceiling_light': '顶灯点位',
    'cad_draw_floor_mep': '非顶灯机电点位',
    'cad_draw_coordination': '按委托生成顶面、灯控、插座、给排水、铺装或立面联动校审图，含试排和待核，不供施工',
}
BASE_TOOLS = ('cad_draw_furn_plan', 'cad_draw_wall_opening', 'cad_auto_annotate')
PROOFS = {'object', 'passage', 'enclosed_room', 'style', 'drawing', 'unavailable','shared_scene'}


class MissingRequirements(Exception):
    """The independent reviewer found a gap in the original assignment."""


class LayoutReviewRequired(ValueError):
    """CAD feedback changes the previously approved layout."""


def _text(value, limit=600):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('缺少有效文字或内容过长')
    return value.strip()


def _items(value, minimum=0, maximum=100):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError('清单长度不符合约定')
    return value


def _index(items, key, expected):
    rows = {r[key]: r for r in _items(items)}
    if len(rows) != len(items) or set(rows) != set(expected):
        raise ValueError('必须完整覆盖编号且不能重复 ' + '、'.join(expected))
    return rows


def inputs(brief):
    return dict(text=brief.get('text', ''), feedback=brief.get('feedback_constraints', []))


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def assignment(plan):
    return {key: plan[key] for key in ('objective', 'strategies', 'requirements', 'drawing_tools')}


def _plan(raw, brief):
    sources = [brief['text'], *brief['feedback']]
    strategies = [_text(v) for v in _items(raw['strategies'], 1, 6)]
    requirements, tasks, tools = [], [], list(BASE_TOOLS)
    for i, row in enumerate(_items(raw['requirements'], 1), 1):
        rid = f'REQ{i:02d}'
        item = {k: _text(row[k]) for k in ('text', 'priority', 'owner', 'task', 'acceptance', 'proof')}
        item.update(id=rid, source=_text(row['source']))
        if item['priority'] not in ('must', 'prefer', 'verify') or item['proof'] not in PROOFS:
            raise ValueError(f'{rid} 需要明确优先级和核验方法')
        if item['priority'] == 'must' and not any(item['source'] in s for s in sources):
            raise ValueError(f'{rid} 的必选依据必须逐字引用用户原话')
        if item['proof'] == 'passage':
            width = row.get('target_mm')
            if type(width) not in (int, float) or not 0 < width <= 100000:
                raise ValueError(f'{rid} 缺少通行目标毫米值')
            item['target_mm'] = width
        if item['proof'] == 'drawing':
            tool = row.get('drawing_tool')
            if tool not in DRAWINGS:
                raise ValueError(f'{rid} 不支持此图种，请标为 unavailable')
            item['drawing_tool'] = tool
            if tool not in tools and item['priority'] != 'verify':
                tools.append(tool)
        if item['proof'] == 'object' and re.search(r'(?:独立|封闭)(?:的|式)?(?:书房|卧室|办公室|客房|厨房|卫生间)', item['text']):
            item['proof'] = 'enclosed_room'
        add_quantity(item, row)
        if item['proof']=='shared_scene':
            from .scenes import record_rule
            record_rule(item,row)
        if row.get('use_space') is not None:
            from .usability import record_rule
            record_rule(item,row)
        requirements.append(item)
        tasks.append(dict(id=f'T{i:02d}', requirement_id=rid, owner=item['owner'], task=item['task'],
                          acceptance=item['acceptance'], status='待核实' if item['priority']=='verify' else '已安排'))
    # A literal imperative in a new brief must have a corresponding source.
    # On later revisions the reviewer resolves any superseded requirements.
    if not brief['feedback']:
        for clause in re.split(r'[。！？\n，；]', brief['text']):
            if re.search(r'必须|务必|严禁|不得|一定要|禁止', clause) and not any(
                    r['priority']=='must' and (r['source'] in clause or clause in r['source'])
                    for r in requirements):
                raise ValueError(f'明确要求未列为必选项，请核对原文 {clause[:160]}')
    return dict(objective=_text(raw['objective']), strategies=strategies, requirements=requirements,
                tasks=tasks, drawing_tools=tools, decision=None, source_hash=fingerprint(brief), history=[])


def prepare_layout(layout, plan):
    """Only local drawing tools can be dispatched. Resolve scope before hashing a layout."""
    from .usability import apply_requirements
    apply_requirements(layout,plan['requirements'])
    from . import scenes
    scenes.apply_requirements(layout,plan['requirements'])
    constraints = layout.setdefault('constraints', {})
    requested = constraints.get('drawing_tools') or []
    if not isinstance(requested, list) or any(t not in DRAWINGS for t in requested):
        raise ValueError('候选包含无法执行的绘图工具')
    blocked=set(plan.get('excluded_tools',[]))
    tools = [t for t in dict.fromkeys([*plan['drawing_tools'], *requested]) if t not in blocked]
    if any(w.get('action') == 'demolish' for w in layout['envelope'].get('walls', [])):
        if 'cad_draw_wall_demolition' in blocked:
            raise ValueError('拆除墙线与本次保留结构或平面委托冲突。')
        if 'cad_draw_wall_demolition' not in tools:
            tools.append('cad_draw_wall_demolition')
    constraints['drawing_tools'] = tools


def _evidence_error(req, layout, refs):
    proof = req['proof']
    if proof == 'unavailable':
        return '现有工作台不能核实该项交付，请调整交付范围或补齐依据'
    if proof == 'style':
        spec = layout.get('sketch_spec') or {}
        if 'SKETCH' not in refs or not any(isinstance(spec.get(k), str) and spec[k].strip() for k in ('style','prompt')):
            return '草图指令中缺少可复核的风格说明'
        return ''
    if proof == 'drawing':
        tool = req['drawing_tool']
        if tool not in refs or tool not in layout['constraints']['drawing_tools']:
            return '未编入出图任务 ' + DRAWINGS[tool]
        if tool in ('cad_draw_furn_plan','cad_auto_annotate') and not layout.get('placements'):
            return '未提供可绘制和标注的家具'
        if tool=='cad_draw_coordination' and not (layout.get('design_basis') or {}).get('coordination'):
            return '缺少专业联动范围及分区依据'
        if tool == 'cad_draw_wall_demolition' and not any(
                w.get('action')=='demolish' for w in layout['envelope'].get('walls', [])):
            return '没有已确认的拆除墙段'
        if tool == 'cad_draw_cabinet_elev' and not any(
                p['id'].startswith('J') and p['size_mm'].get('height') for p in layout.get('placements', [])):
            return '缺少具有明确高度的柜体编号'
        if tool in ('cad_draw_ceiling_light', 'cad_draw_floor_mep') and not any(
                kind == 'mep_point' and card.get('point_xy_mm') and
                (card.get('point_subtype') == 'ceiling_light') == (tool == 'cad_draw_ceiling_light')
                for kind, card in layout.get('cards', [])):
            return '缺少对应图种的定位卡与坐标'
        return ''
    ids = {'BOUNDARY'}
    for group in ('placements', 'zones', 'circulation', 'walls', 'openings'):
        container = layout['envelope'] if group in ('walls', 'openings') else layout
        ids.update(o.get('id') for o in container.get(group, []))
    ids.update(c.get('object_id') for _, c in layout.get('cards', []))
    if not refs or set(refs) - ids:
        return '缺少本候选内可追查的对象编号'
    if proof == 'object':
        if req.get('use_space'):
            from .quantities import _matches
            matched=[p for p in layout.get('placements',[]) if p['id'] in refs and _matches(p,req['category'])
                     and p.get('use_space')==req['use_space']]
            checks=layout.get('use_review',{}).get('checks',[])
            if not matched or any(not any(c['id']==p['id'] for c in checks)
                                  or any(c['status']!='pass' for c in checks if c['id']==p['id'])
                                  for p in matched):
                return '所引家具缺少入口至指定使用侧的核查依据'
        return quantity_error(req, layout, refs)
    if proof == 'shared_scene':
        from .scenes import passed
        scene=next((c for c in layout.get('scene_review',{}).get('checks',[]) if c['id']==req['id']),None)
        if not scene or not passed(scene) or not set(scene['objects'])<=set(refs):
            return '缺少该场景同时通过的复测证据或涉及的家具编号'
    if proof == 'enclosed_room':
        ok, message = check_enclosure(layout, refs)
        if not ok:
            return message
    if proof == 'passage':
        widths = layout['validation']['min_clear_widths']
        measured = [widths[r] for r in refs if r in widths]
        if not measured or any(v is None or v < req['target_mm'] for v in measured):
            return f"所引路径没有达到 {req['target_mm']:g} mm 的净宽实测依据"
    return ''


def _check(req, row, layout):
    status = row['status']
    if status not in ('met', 'unmet', 'unknown'):
        raise ValueError('需求核查结果无效')
    refs = [_text(i, 100) for i in _items(row['refs'])]
    evidence = _text(row['evidence'])
    fix = (row.get('fix') or '').strip()
    if req['priority'] == 'verify':
        status, evidence = 'unknown', req['text']
    elif req['proof'] == 'drawing':
        # The sketch gate checks dispatch readiness. File evidence can only exist after approval.
        refs = [req['drawing_tool']]
        problem = _evidence_error(req, layout, refs)
        status = 'unknown' if problem else 'met'
        evidence = problem or (DRAWINGS[refs[0]] + '已编入出图任务，待草图通过后绘制并回读')
        fix = req['task'] if problem else ''
    elif status == 'met':
        problem = _evidence_error(req, layout, refs)
        if problem:
            status, evidence, fix = 'unknown', problem, req['task'] + '。复查 ' + req['acceptance']
    if status != 'met' and not fix:
        fix = req['task']
    return dict(requirement_id=req['id'], status=status, owner=req['owner'], evidence=evidence,
                refs=refs, fix=fix if status != 'met' else '')


def _review(raw, plan, candidates, brief):
    if raw.get('omissions'):
        quotes = [_text(x) for x in _items(raw['omissions'])]
        if any(not any(q in s for s in [brief['text'], *brief['feedback']]) for q in quotes):
            raise ValueError('漏项只能引用仍然有效的用户原话')
        raise MissingRequirements(quotes)
    rows = _index(raw['reviews'], 'id', [c['meta']['candidate_id'] for c in candidates])
    result = {}
    for layout in candidates:
        name = layout['meta']['candidate_id']
        row = rows[name]
        dims = _items(row['dimensions'], len(RUBRIC), len(RUBRIC))
        if any(type(v) not in (int, float) or not 0 <= v <= 10 for v in dims):
            raise ValueError('九项专业分须在 0–10 分之间')
        notes = [_text(v) for v in _items(row['tradeoffs'], 3, 3)]
        flags = [_text(v) for v in _items(row.get('experience_red_flags', []))]
        score = max(0, sum(v*w for v,w in zip(dims, RUBRIC.values()))/10 - (25 if flags else 0))
        checks = _index(row['checks'], 'requirement_id', [r['id'] for r in plan['requirements']])
        checked = [_check(r, checks[r['id']], layout) for r in plan['requirements']]
        result[name] = dict(checks=checked, dimensions=dict(zip(RUBRIC, dims)), score=round(score, 2),
                            notes=notes, red_flags=flags)
        findings = architecture.observations(row.get('architecture'), layout)
        if findings:
            result[name]['observations'] = findings
    return result


class DesignDirector:
    def __init__(self, model):
        self.model = model

    def _ask(self, task, data, parse, candidates=None):
        for attempt in range(2):
            raw = self.model(task, deepcopy(data), candidates)
            try:
                return parse(raw)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                if attempt:
                    raise ValueError(f'设计总监未能给出可核查结果，已暂停。{exc}') from exc
                task += f'\n上次返回格式或证据有误，请按原始资料重新输出完整结果。问题为 {exc}'

    def plan(self, brief):
        from design_research import coordination
        from . import dispatch
        source = inputs(brief)
        routing=brief.get('_dispatch') or dispatch.resolve(brief)
        scope=routing['trades'] if routing else coordination.request(brief)
        supported=dict(DRAWINGS)
        for key in (routing or {}).get('blocked',[]):
            supported.pop(key,None)
        if not scope:
            supported.pop(coordination.TOOL,None)
        data = dict(**source, parsed_layout=brief.get('parsed_layout'), supported_drawings=supported,
                    omitted_quotes=brief.get('_omitted_quotes', []))
        if routing:
            data['work_scope']=dispatch.for_model(routing)
        def parse(raw):
            plan=_plan(raw,source)
            if routing:
                plan['excluded_tools']=routing['blocked'][:]
                if set(plan['drawing_tools']).intersection(routing['blocked']):
                    raise ValueError('请按修改后的本次委托选择 supported_drawings 内的图种，试放柜位不要求施工图。')
            return plan
        plan=self._ask(PLAN, data, parse)
        if scope and coordination.TOOL not in plan['drawing_tools']:
            plan['drawing_tools'].append(coordination.TOOL)
        return plan

    def review(self, plan, brief, candidates):
        data = dict(**inputs(brief), assignment=assignment(plan), rubric=list(RUBRIC), candidates=candidates)
        task=REVIEW
        if (brief.get('base_audit') or {}).get('ready'):
            from .day_repair import for_review as daily_evidence
            daily=daily_evidence(brief,candidates)
            if daily:
                data['daily_review']=daily
                task+='\n结合 daily_review 说明有依据的生活场景取舍和设备待核项。场景时间、柜前共用净距和窗前筛查均为试算，不能据此认定真实作息、合规、遮窗或施工条件。与现有双人及使用面复查重叠的风险不重复扣分。'
            from .motion_review import for_review as movement_evidence
            motion=movement_evidence(brief,candidates)
            if motion:
                data['motion_review']=motion
                task+='\n对照 motion_review 评估拉椅、起身、来人和开启过程。区分原始静态判断与动态试算，不重复扣分。假设数据和错峰结果不能替代净宽、入座可达性或现场依据，未测项不得计为通过。'
        if brief.get('_optimization'):
            from design_research.optimization import for_review
            data['optimization_review']=for_review(brief,candidates)
            task+='\n按 optimization_review 中已复测的摆位、可用柜宽和厨卫核查结果评审。留意等待时间取舍。未知厨卫、假设柜位不得作为完成证据。'
        if brief.get('_remodel'):
            from design_research.remodel import comparison
            data['remodel_review']=comparison(brief['_remodel'],candidates)
            task+='\n按 remodel_review 的实际变化与首套试排比较，明确长辈入口到床侧全程、学习与会客、邻窗线索、卧室穿行和取舍。' \
                  '达标证据不足则待核。家庭适配分由程序单列，不重复加减分。保留原墙，隔墙推演不属于本次批准范围。'
        concepts=(brief.get('research') or {}).get('concepts')
        if concepts:
            from design_research.concepts import report as concept_report
            data['concept_review']=concept_report(concepts,candidates)
            from .aesthetics import assess
            data['aesthetic_review']=[assess(c,board) for c,board in zip(candidates,data['concept_review']['rows'])]
            task+='\n根据 aesthetic_review 和对应平面独立判断空间比例、视觉焦点、材质协调、采光线索、设计完整性。家具对轴仅是一种可选构图，不以对齐代替审美判断。根据每案真实代价给出审美与氛围分，在取舍说明中指出仍待改善的具体位置。没有照片或照度数据时不可断言实景效果。'
            task+='\n结合 concept_review 分析空间体验、审美、功能、成本与实施条件。仅把实际落位计入功能，不给待核隔墙、开放厨房或环路加分。不凭色板比例推算报价。'
        zoning=(brief.get('research') or {}).get('zoning')
        if zoning:
            from design_research.zoning import summary as zoning_summary
            data['zoning_review']=zoning_summary(zoning,candidates)
            task+='\n结合 zoning_review 评审家庭成员与空间关系，说明各方案的代价。家具用途是建议，不能证明合规、围合或隔音。路径仅到房间落点，另查使用侧到达情况。不得据图像或墙厚推断可拆。'
        if brief.get('_space_options'):
            from design_research.space_options import remeasure, summary
            remeasure(brief['_space_options'],candidates)
            data['space_comparison']=summary(brief['_space_options'],candidates)
            task+='\n参考 space_comparison 对照当前布置。空地包括通行区域，柜前余量不表示收纳容量，动线中心线距离不能当净宽。核对房间尺度、使用面、洞口风险和代价，独立评审每套方案。'
        task += architecture.guide('check', 'critique', review=True)
        return self._ask(task, data, lambda raw: _review(raw, plan, candidates, inputs(brief)), candidates)
