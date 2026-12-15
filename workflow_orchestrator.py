"""Persistent two-loop workflow. External effects are injected and never simulated in production."""
from copy import deepcopy
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
import json
import threading
from pathlib import Path

import layout_validator as lv
import dwelling
import card_prechecker as cp
import dwg_reopen_verifier as drv
import design_director as dd
import spatial_workflow as spatial
from design_director import decisions

STATE_LOCK = threading.RLock()


class WorkflowState(str, Enum):
    INGEST_PARSE = 'INGEST_PARSE'
    PLAN_GENERATE = 'PLAN_GENERATE'
    HARD_VALIDATE = 'HARD_VALIDATE'
    SCORE_RANK = 'SCORE_RANK'
    SKETCH_RENDER = 'SKETCH_RENDER'
    HUMAN_GATE_1 = 'HUMAN_GATE_1'
    CAD_DEEPEN = 'CAD_DEEPEN'
    DWG_REOPEN_VERIFY = 'DWG_REOPEN_VERIFY'
    HUMAN_GATE_2 = 'HUMAN_GATE_2'
    DELIVERED = 'DELIVERED'
    FAILED = 'FAILED'


@dataclass
class AgentAdapters:
    generate_candidates: object
    repair_layout: object
    critic_score: object
    render_sketch: object
    classify_feedback: object
    run_cad_tools: object
    ingest: object = None
    director: object = None
    research: object = None
    review_images: object = None
    revise_sketch: object = None


@dataclass
class ProjectSession:
    project_id: str
    brief: dict
    state: WorkflowState = WorkflowState.INGEST_PARSE
    revision: int = 1
    locked_layout: dict = None
    locked_layout_hash: str = None
    sketch_package: dict = None
    cad_retry_count: int = 0
    last_dwg_report: dict = None
    last_verified_dwg: str = None
    execution_log: list = field(default_factory=list)
    error: str = None
    resume_state: str = None
    director: dict = None

    def save(self, path):
        with STATE_LOCK:
            self._save(path)

    def _save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        temp.replace(path)

    @classmethod
    def load(cls, path):
        with STATE_LOCK:
            data = json.loads(Path(path).read_text(encoding='utf-8'))
        data['state'] = WorkflowState(data['state'])
        return cls(**data)


class InteriorDesignOrchestrator:
    def __init__(self, adapters, card_template_path=None, max_repair_turns=5, max_cad_retries=3, checkpoint=None):
        self.adapters = adapters
        self.registry = cp.ConstructionCardRegistry(card_template_path or Path(__file__).with_name('construction_card_templates.json'))
        self.max_repair_turns = min(5, max_repair_turns)
        self.max_cad_retries = min(3, max_cad_retries)
        self.checkpoint = checkpoint or (lambda s: None)

    def log(self, s, detail):
        s.execution_log.append(dict(ts=datetime.now(timezone.utc).isoformat(), state=s.state.value,
                                    revision=s.revision, detail=detail))
        self.checkpoint(s)

    def move(self, s, state, detail):
        s.state = WorkflowState(state)
        self.log(s, detail)

    def validate(self, layout, *, geometry_only=False):
        report = lv.validate_and_score_layout(layout)
        if report.layout_hash=='invalid':
            layout['validation']=asdict(report)
            return report
        if not report.hard_conflicts:
            from space_planner import use_conflicts
            report.hard_conflicts.extend(use_conflicts(layout))
        if not report.hard_conflicts and (layout.get('design_basis') or {}).get('cabinet_study') is not None:
            from design_research.joinery import issues
            report.hard_conflicts.extend(issues(layout))
        if (not geometry_only and not report.hard_conflicts and (layout.get('use_review')
                or layout.get('constraints',{}).get('shared_scenarios') or any(
                p.get('use_space') is not None for p in layout.get('placements',[])))):
            # Approval and direct checks rederive evidence without moving a locked item.
            from design_director import usability
            checked=usability.run(layout,optimize=False)
            report.hard_conflicts.extend(usability.conflicts(checked.get('use_review',{})))
            if layout.get('constraints',{}).get('shared_scenarios'):
                from design_director import scenes
                report.hard_conflicts.extend(scenes.conflicts(scenes.assess(checked)))
            report.soft_scores=lv.compute_s_geom(layout,report.min_clear_widths,
                                                 operation_checks=checked.get('use_review',{}).get('checks'))
        pending = deepcopy(layout.get('pending_verify', []))
        for path in layout.get('circulation', []):
            pts = path.get('polyline', [])
            if pts and any(lv.at_door_threshold(layout, point) for point in (pts[0],pts[-1])):
                pending.append(dict(parameter=path['id'] + ' 门口通行净宽', reason='路径净宽取室内采样，门扇开启后门口净宽另核',
                                    confirm_owner='平面设计', confirm_before_gate='HUMAN_GATE_2'))
            if lv.passage_target(layout, path) is None:
                pending.append(dict(parameter=path['id'] + ' 通行净宽目标', reason='仅核对路径与障碍，净宽目标待核',
                                    confirm_owner='平面设计', confirm_before_gate='HUMAN_GATE_2'))
        for kind, instance in layout.get('cards', []):
            card = self.registry.precheck_instance(kind, instance, layout, 'concept_layout')
            pending.extend(card.pending_verify)
            for err in card.errors:
                report.hard_conflicts.append(dict(code=err.get('rule_id',err.get('code','CARD_ERROR')), objects=[card.object_id],
                    overlap_mm=0, hint=err['message'], affected_linkage_sheets=card.linkage_sheets))
        if not geometry_only and not report.hard_conflicts:
            from design_research import coordination
            report.hard_conflicts.extend(coordination.conflicts(layout))
        for issue in report.hard_conflicts:
            issue.setdefault('owner','空间规划师')
        layout['pending_verify'] = list({json.dumps(p,sort_keys=True,ensure_ascii=False):p for p in pending}.values())
        if report.hard_conflicts:
            report.status = 'FAIL'
        layout['validation'] = asdict(report)
        return report

    def review_use(self,s,layout,*,log=True,optimize=True):
        from design_director import usability, alternatives
        # Never reuse a model's pass claims or stale operating paths after a repair.
        layout.pop('use_review',None)
        layout.pop('scene_review',None)
        base=self.validate(layout,geometry_only=True)
        if base.hard_conflicts:
            return layout
        trial=usability.run(layout,pinned=alternatives.locked_ids(s.brief,layout),
                            optimize=optimize and not (s.brief.get('_remodel') or {}).get('frozen')
                            and not (s.brief.get('_dispatch') or {}).get('freeze'))
        review=trial.get('use_review')
        if not review:
            return layout
        if review['moves']:
            # A new pose cannot trade away a previous hard check or an explicit task.
            if self.validate(trial,geometry_only=True).hard_conflicts:
                trial=usability.run(layout,optimize=False)
                review=trial['use_review']
        report=trial['validation']
        report['soft_scores']=lv.compute_s_geom(trial,report['min_clear_widths'],operation_checks=review['checks'])
        report['hard_conflicts'].extend(usability.conflicts(review))
        if report['hard_conflicts']:
            report['status']='FAIL'
        before,after=review['before'],review['after']
        if not log:
            return trial
        self.log(s,f"{trial['meta']['candidate_id']} 使用空间复核，调整 {len(review['moves'])} 项，"
                   f"入口到使用侧通过 {before['passed']} → {after['passed']} / {after['total']}，"
                   f"开口预警 {after['risks']} 处")
        return trial

    def evaluate_batch(self, s, layouts, cache, *, compare=False):
        from design_director import alternatives
        rows, pending = [], []
        layouts=[alternatives.review(self.review_use(s,layout)) for layout in layouts]
        if compare and s.director and len(layouts)>1:
            layouts=alternatives.compare(layouts,s.brief,lambda q:self.review_use(s,q,log=False))
        if s.director and s.brief.get('_optimization'):
            from design_research import optimization
            layouts=optimization.refine(s.brief,layouts,
                lambda q:alternatives.review(self.review_use(s,q,log=False,optimize=False)),
                lambda message:self.log(s,message))
        if s.director and compare:
            # Only the first draft pass. A manual adjustment goes directly to re-review.
            from house_bridge.optimize import before_review
            layouts=[before_review(s.brief,q,lambda message:self.log(s,message)) for q in layouts]
        revisions={}
        daily={}
        home={}
        search={}
        routes={}
        motions={}
        if compare and s.director and s.brief.get('base_audit',{}).get('ready'):
            from design_director.plan_revision import refine
            revisions=refine(s.brief,layouts,lambda message:self.log(s,message))
            from design_director import day_repair
            daily=day_repair.refine(s.brief,layouts,lambda message:self.log(s,message))
            from design_director import home_review
            home=home_review.refine(s.brief,layouts,daily,lambda message:self.log(s,message))
            from design_director import layout_search
            search=layout_search.refine(s.brief,layouts,daily,home,lambda message:self.log(s,message))
            from design_director import route_study
            routes=route_study.refine(s.brief,layouts,daily,home,lambda message:self.log(s,message))
            from design_director import motion_review
            motions=motion_review.refine(s.brief,layouts,daily,home,lambda message:self.log(s,message))
        for layout in layouts:
            scene=layout.get('scene_review')
            if scene:
                name=layout['meta']['candidate_id']
                transfer=scene.get('transfer')
                if transfer:
                    self.log(s,f"{name} 参考 {transfer['from_candidate']} 调整 {'、'.join(transfer['items'])}，{transfer['reason']}")
                stats=scene['after']
                self.log(s,f"{name} 双人试算 {stats['total']} 项，同时通过 {stats['clear']}，需错峰 {stats['staggered']}，"
                           f"冲突 {stats['conflict']}，待核 {stats['unknown']}")
            row = dict(layout=layout, report=layout['validation'])
            if layout['meta']['candidate_id'] in daily:
                row['daily_review']=daily[layout['meta']['candidate_id']]
            if layout['meta']['candidate_id'] in home:
                row['home_review']=home[layout['meta']['candidate_id']]
            if layout['meta']['candidate_id'] in search:
                row['layout_search']=search[layout['meta']['candidate_id']]
            if layout['meta']['candidate_id'] in routes:
                row['route_study']=routes[layout['meta']['candidate_id']]
            if layout['meta']['candidate_id'] in motions:
                row['motion_review']=motions[layout['meta']['candidate_id']]
            if layout['meta']['candidate_id'] in revisions:
                row['spatial_revision']=revisions[layout['meta']['candidate_id']]
            if s.director and not row['report']['hard_conflicts']:
                from design_research import coordination
                errors=coordination.conflicts(layout)
                if errors:
                    row['report']['hard_conflicts'].extend(errors)
                    row['report']['status']='FAIL'
            rows.append(row)
            if s.director and not row['report']['hard_conflicts']:
                key = (layout['meta']['candidate_id'], lv.exact_layout_hash(layout),
                       dd.fingerprint([layout.get('sketch_spec'),dd.assignment(s.director)]))
                if key in cache:
                    decisions.attach_findings(s.director, row, cache[key])
                else:
                    pending.append((key, row))
        if pending:
            self.log(s, f'设计总监对照任务书复查 {len(pending)} 份方案')
            reviews = self.adapters.director.review(s.director, s.brief, [r['layout'] for _,r in pending])
            for key, row in pending:
                cache[key] = reviews[key[0]]
                decisions.attach_findings(s.director, row, cache[key])
        return rows

    def repair_pool(self, s):
        from design_director.alternatives import locked_ids
        from design_research.remodel import fixed_rooms
        results, cache = {}, {}
        active = deepcopy(s.brief['_candidates'])
        history = {c['meta']['candidate_id']: [] for c in active}
        for turn in range(self.max_repair_turns + 1):
            batch = self.evaluate_batch(s, active, cache, compare=turn==0)
            active = []
            for row in batch:
                current, report = row['layout'], row['report']
                name = current['meta']['candidate_id']
                past = history[name]
                errors = report['hard_conflicts']
                total = sum(float(c.get('overlap_mm') or 0) for c in errors)
                # Semantic fixes can change zones, cards or paths without moving furniture.
                identity = (lv.exact_layout_hash(current), dd.fingerprint(current.get('sketch_spec')))
                count = len(errors)
                reason = None
                if not count:
                    reason = 'HARD_PASS'
                elif turn >= self.max_repair_turns:
                    reason = 'MAX_TURNS_REACHED'
                elif any(h[0] == identity for h in past):
                    reason = 'OSCILLATION_DETECTED'
                elif len(past) >= 2 and count >= past[-1][1] >= past[-2][1] and all(
                        (a-b)/max(a, 1) < .1 for a,b in ((past[-2][2],past[-1][2]),(past[-1][2],total))):
                    reason = 'STALL_DETECTED'
                self.log(s, f'{name} 第 {turn} 轮，冲突 {count} 项，违例 {total:.1f} mm，{reason or "继续自修"}')
                if reason:
                    row['stop_reason'] = reason
                    results[name] = row
                    continue
                past.append((identity, count, total))
                instructions = [e for e in errors if e.get('requirement')]
                if instructions:
                    for issue in instructions:
                        s.director['history'].append(dict(action='revise', candidate_id=name,
                            revision=s.revision, turn=turn+1, issue=deepcopy(issue)))
                        self.log(s, f"总监退回 {name} · {issue['hint']}")
                repair_input = deepcopy(current)
                if s.director:
                    repair_input['_director_assignment'] = deepcopy(dd.assignment(s.director))
                s.brief.setdefault('_repairs',[]).append(dict(revision=s.revision,candidate_id=name,
                    turn=turn+1,codes=[e['code'] for e in errors],hints=[e.get('hint') for e in errors][:4]))
                try:
                    repaired = self.adapters.repair_layout(repair_input, deepcopy(errors))
                    spatial.check_repair(current,repaired,bool(instructions),pinned=locked_ids(s.brief,current),
                                         fixed_rooms=fixed_rooms(s.brief,current))
                    self.validate(repaired,geometry_only=True)
                except spatial.FORMAT_ERRORS as exc:
                    row.update(stop_reason='INVALID_REPAIR',repair_error=str(exc)[:250])
                    self.log(s,f'{name} 的返修数据未通过校验，保留上轮记录。{row["repair_error"]}')
                    results[name]=row
                    continue
                active.append(repaired)
            if not active:
                break
        pool = [results[name] for name in history]
        if all(row.get('repair_error') for row in pool):
            raise ValueError('所有返修稿均不符合交接条件。'+pool[0]['repair_error'])
        if any(not r['report']['hard_conflicts'] for r in pool):
            return pool
        # Only relax permitted depths for geometric conflicts. Never relax the task book.
        for round_no in (1, 2):
            relaxed = []
            for row in results.values():
                if (row.get('repair_error') or row['layout'].get('unplaced_items') or row['layout'].get('unresolved_routes')
                        or any(e.get('requirement') for e in row['report']['hard_conflicts'])):
                    continue
                candidate = deepcopy(row['layout'])
                changed = False
                pinned=locked_ids(s.brief,candidate)
                for p in candidate.get('placements', []):
                    if p['id'] in pinned or p.get('movable') is False:
                        continue
                    minimum = (p.get('flexibility') or {}).get('min_depth_mm')
                    if not p.get('fixed') and type(minimum) in (int,float) and 0 < minimum < p['size_mm']['depth']:
                        p['size_mm']['depth'] -= (p['size_mm']['depth'] - minimum)*round_no/2
                        changed = True
                if changed:
                    candidate['meta']['degrade_penalty'] = 5*round_no
                    candidate['meta']['candidate_id'] += f'-R{round_no}'
                    relaxed.append(candidate)
            if not relaxed:
                break
            rows = self.evaluate_batch(s, relaxed, cache)
            for row in rows:
                row['stop_reason'] = 'SOFT_DEGRADE'
            pool.extend(rows)
            self.log(s, f'软约束降级 {round_no}/2')
            if any(not r['report']['hard_conflicts'] for r in rows):
                break
        return pool

    def read_and_check(self,s):
        if self.adapters.ingest:
            s.brief.pop('_source_overlay',None)
            s.brief.update(self.adapters.ingest(s.brief))
        audit=s.brief.get('base_audit')
        if audit:
            info=audit.get('local_scan')
            if info:
                counts=info['counts']
                self.log(s,f"本地初读得到 {len(info['readings'])} 处尺寸读数、{counts['walls']} 段墙体候选、{counts['rooms']} 处可用区域候选。将按原图复核。")
                if info.get('chains'):
                    n=sum(c.get('recognized_count') or 0 for c in info['chains'])
                    closed=sum(c['status']=='closed' for c in info['chains'])
                    self.log(s,f"读到 {n} 个分段，{closed}/{len(info['chains'])} 条尺寸链与同侧总标注相符。对边差异另核。")
                reg=info.get('registration',{}).get('summary',{})
                if reg:
                    self.log(s,f"原图开口与分界共 {reg['total']} 处，双侧墙体支持 {reg['wall_pairs']} 处，"
                               f"分段对应 {reg['paired']} 处，差异 {reg['conflicts']} 处。保留图示位置。")
            for index,attempt in enumerate(audit['attempts'],1):
                message='结构检查通过' if attempt['ready'] else '、'.join(attempt['issues'][:2])
                self.log(s,f'原始底图识别师第 {index} 次核对。{message}')
            if not audit['ready']:
                s.brief['_escalated_conflict']=True
                s.sketch_package=dict(diagnostic=True,bound_layout_hash=None,escalated_conflict=True,
                    human_review_brief=['当前仅有底图核对结果，尚未生成布局。请在修改意见中补充缺失的底图信息。'])
                if s.brief.get('_source_overlay'):
                    s.sketch_package['plan_path']=s.brief['_source_overlay']
                self.move(s,'HUMAN_GATE_1','原图重读后仍缺少结构依据，展示底图问题，禁止深化')
                return
        self.move(s,'PLAN_GENERATE','底图解析完成，开始编制任务书')

    def prepare_candidates(self,s,candidates):
        dwelling.guard(s.brief)
        from design_research import joinery,coordination
        routing=s.brief.get('_dispatch')
        coordination_scope=(routing['trades'] if routing else coordination.request(s.brief)) if s.director else None
        if not isinstance(candidates,list) or not 1<=len(candidates)<=3:
            raise ValueError('模型应返回 1 至 3 个候选')
        valid=[]
        reasons=[]
        for i,c in enumerate(candidates,1):
            try:
                if s.brief.get('base_audit'):
                    base=s.brief['parsed_layout']
                    if not s.brief['base_audit']['ready'] or base.get('base_revision')!=s.brief['base_audit']['base_revision']:
                        raise ValueError('底图未通过检查或版本已失效')
                    for field in ('envelope','base_revision','rooms','connections'):
                        if c.get(field)!=base.get(field):
                            raise ValueError('候选与原始底图不一致')
                    dwelling.guard(s.brief,c)
                lv.validate_contract(c)
                if s.director:
                    dd.prepare_layout(c,s.director)
                    if not s.brief.get('_joinery') and joinery.TOOL in s.director['drawing_tools']:
                        joinery.configure(s.brief,joinery.request(dict(text='柜体立面')),None)
                    joinery.bind(c,s.brief.get('_joinery'))
                    coordination.bind(c,coordination_scope)
                from design_director import scenes
                scenes.normalize(c.get('constraints',{}).get('shared_scenarios',[]))
                c.pop('candidate_id',None)
                c.pop('use_review',None)
                c.pop('scene_review',None)
                c.setdefault('meta',{}).pop('degrade_penalty',None)
                c['meta'].update(candidate_id=f'C{i}',design_status='candidate')
                self.validate(c,geometry_only=True)
                from design_director.usability import spec
                if 'outside' in spatial.identifiers(c):
                    raise ValueError('outside 为外部入口专用编号')
                for p in c.get('placements',[]):
                    if c.get('rooms') or p.get('use_space') is not None:
                        spec(p)
                valid.append(c)
            except spatial.FORMAT_ERRORS as exc:
                reason=f'C{i} 输入无效，已隔离。{str(exc)[:200]}'
                reasons.append(reason)
                self.log(s,reason)
        if not valid:
            raise ValueError('。'.join(reasons))
        if s.director and not s.brief.get('_joinery') and any(
                joinery.TOOL in q['constraints']['drawing_tools'] for q in valid):
            joinery.configure(s.brief,dict(preferences=[],draw=False,cabinets=True,corner=False,try_storage=False),None)
        return valid

    def run_until_pause(self, s, card_instances=None):
        try:
            while s.state not in (WorkflowState.HUMAN_GATE_1, WorkflowState.HUMAN_GATE_2, WorkflowState.DELIVERED, WorkflowState.FAILED):
                if s.state == WorkflowState.INGEST_PARSE:
                    self.read_and_check(s)
                elif s.state == WorkflowState.PLAN_GENERATE:
                    dwelling.guard(s.brief)
                    if self.adapters.director and not s.director:
                        from design_director import dispatch
                        routing=dispatch.attach(s.brief)
                        if routing:
                            self.log(s,'本次分工包括'+'、'.join(r['name'] for r in routing['tasks'] if r['mode']!='excluded'))
                        self.log(s, '设计总监整理原始需求、优先级和各专业验收条件')
                        s.director = self.adapters.director.plan(s.brief)
                        if routing:
                            s.director['excluded_tools']=routing['blocked'][:]
                        s.director['history'] = s.brief.pop('_director_history', [])
                        s.brief['director_assignment'] = deepcopy(dd.assignment(s.director))
                        self.log(s, f"总监下达 {len(s.director['tasks'])} 项任务。{s.director['objective']}")
                    if self.adapters.research:
                        study=self.adapters.research(s.brief)
                        s.brief['research']=study
                        self.log(s,f"检索到 {study['match_count']} 条知识库记录和 {len(study['case_summaries'])} 个同账号已交付案例，开始构思空间方案")
                    raw=self.adapters.generate_candidates(s.brief)
                    for note in s.brief.get('_planning_notes',[]):
                        self.log(s,note)
                    s.brief['_candidates']=self.prepare_candidates(s,raw)
                    if s.director and s.brief.get('base_audit',{}).get('ready') and not s.brief.get('_remodel'):
                        from design_director import plan_selection
                        s.brief['_candidates']=plan_selection.prepare(s,s.brief['_candidates'],lambda m:self.log(s,m))
                    if s.brief.get('_remodel'):
                        from design_research import remodel
                        from design_director import alternatives
                        self.log(s,'按首套家具分区进行户型诊断，复核可调整的功能组、床侧路径和双人场景')
                        remodel.extend(s.brief,s.brief['_candidates'],
                            lambda q:alternatives.review(self.review_use(s,q,log=False)))
                        for note in s.brief['_remodel']['notes']:
                            self.log(s,note)
                    self.log(s,f"空间规划师提交 {len(s.brief['_candidates'])} 套可校审布局")
                    self.move(s, 'HARD_VALIDATE', '候选进入几何与构造预检')
                elif s.state == WorkflowState.HARD_VALIDATE:
                    try:
                        ((s.brief.get('research') or {}).get('concepts') or {}).pop('accents',None)
                        s.brief['_pool'] = self.repair_pool(s)
                        if s.director and (s.brief.get('research') or {}).get('concepts'):
                            from design_director.aesthetics import refine
                            refine(self,s,s.brief['_pool'])
                    except dd.MissingRequirements as exc:
                        if s.brief.get('_omitted_quotes'):
                            raise ValueError('任务书仍有遗漏，已停止自动重排。' + '、'.join(exc.args[0])) from exc
                        s.brief['_omitted_quotes'] = exc.args[0]
                        s.brief['_director_history'] = s.director['history'] + [
                            dict(action='revise_assignment',revision=s.revision,quotes=exc.args[0])]
                        s.director = None
                        self.move(s, 'PLAN_GENERATE', '总监发现需求漏项，自动补全任务书并重新生成方案')
                        continue
                    self.move(s, 'SCORE_RANK', '自修结束，过滤硬冲突并择优')
                elif s.state == WorkflowState.SCORE_RANK:
                    from design_director import plan_selection
                    pool = s.brief['_pool']
                    for row in pool:
                        for key in ('total','spatial_score','spatial_weight','duplicate_of','tie_reason'):
                            row.pop(key,None)
                    passed = [r for r in pool if not r['report']['hard_conflicts']]
                    if passed:
                        if s.director:
                            critic = {r['layout']['meta']['candidate_id']:(r['review']['score'],r['review']['notes'])
                                      for r in passed}
                        else:
                            critic = self.adapters.critic_score([r['layout'] for r in passed])
                        for row in passed:
                            c = row['layout']; score, notes = critic[c['meta']['candidate_id']]
                            if not 0 <= score <= 100 or len(notes) != 3: raise ValueError('评审应返回 0–100 分和三条取舍说明')
                            from design_director.usability import penalty
                            from design_director import scenes
                            row['use_penalty']=penalty(c.get('use_review',{}))
                            row['scene_penalty']=scenes.penalty(c.get('scene_review',{}))
                            row['total'] = (.7*row['report']['soft_scores']['s_geom_total']+.3*score
                                            -c['meta'].get('degrade_penalty',0)-row['use_penalty']-row['scene_penalty'])
                            row['notes'] = notes
                        from design_research.space_options import choose_tied
                        if s.brief.get('_remodel'):
                            from design_research import remodel
                            remodel.score(s.brief['_remodel'],passed)
                        weights=plan_selection.rank(s,pool,passed)
                        chosen = choose_tied([r for r in passed if 'total' in r],s.brief.get('_space_options'))
                        chosen = plan_selection.break_tie(pool,chosen)
                    else:
                        weights=plan_selection.rank(s,pool,[])
                        chosen = min(pool, key=lambda r:(sum(float(c.get('overlap_mm') or 0) for c in r['report']['hard_conflicts']),len(r['report']['hard_conflicts'])))
                        chosen['notes'] = ['已达到自动自修止损条件。','所示方案仍有硬冲突，详见标记。','需修改布局并消除硬冲突后才能深化。']
                    s.locked_layout = deepcopy(chosen['layout'])
                    if passed and (s.brief.get('research') or {}).get('concepts'):
                        from design_research.concepts import bind
                        bind(s.brief,s.locked_layout)
                    s.locked_layout['meta']['design_status'] = 'selected_for_demo'
                    s.locked_layout_hash = lv.exact_layout_hash(s.locked_layout)
                    s.locked_layout['meta']['layout_hash'] = s.locked_layout_hash
                    s.brief['_review_brief'] = chosen['notes']
                    s.brief['_escalated_conflict'] = not bool(passed)
                    if s.director:
                        plan_selection.record(s,chosen,pool,weights)
                        from design_director import day_repair
                        day_repair.record(s,chosen,pool)
                        from design_director import home_review
                        home_review.record(s,chosen,pool)
                        from design_director import layout_search
                        layout_search.record(s,chosen,pool)
                        from design_director import route_study
                        route_study.record(s,chosen,pool)
                        from design_director import motion_review
                        motion_review.record(s,chosen,pool)
                        from design_director import flex_review
                        flex_review.record(s,chosen,pool)
                        if s.brief.get('_remodel'):
                            from design_research import remodel
                            s.director['remodel']=remodel.summary(s.brief,s.locked_layout,pool)
                        if s.brief.get('_optimization'):
                            from design_research import optimization
                            from design_director import alternatives
                            s.director['optimization']=optimization.summary(s.brief,s.locked_layout,pool,
                                lambda q:alternatives.review(self.review_use(s,q,log=False,optimize=False)))
                        if s.brief.get('_joinery'):
                            from design_research import joinery
                            from design_director import alternatives
                            s.director['joinery']=joinery.summary(s.brief,s.locked_layout,s.director.get('optimization'),
                                lambda q:alternatives.review(self.review_use(s,q,log=False,optimize=False)))
                            self.log(s,'柜体分格与厨卫核对完成，试放建议保持独立，不计入施工清单。')
                        if (s.locked_layout.get('design_basis') or {}).get('coordination') and passed:
                            from design_research import coordination
                            s.director['coordination']=coordination.build(s.locked_layout)
                            self.log(s,'各专业按本版分区联动复核，试排图与施工依据分列。')
                        import atlas_publish
                        atlas_publish.record(s)
                        if s.director.get('drawing_atlas'):
                            self.log(s,f"已编制 {len(s.director['drawing_atlas']['sheets'])} 张工程图纸目录，草图通过后出校审稿。")
                        decisions.record_selection(s, chosen, pool)
                        self.log(s, s.director['decision']['reason'])
                        from design_director import portfolio
                        options=(s.director.get('flex_review') or {}).get('portfolio')
                        if options and portfolio.automatic(s.brief):
                            winner=next(e for p in options['plans'] for e in p['entries']
                                        if e['id']==options['selected'])
                            if winner['layout_hash']!=s.locked_layout_hash:
                                try:
                                    portfolio.apply(s,winner['id'],self.adapters,auto=True)
                                except ValueError as exc:
                                    self.log(s,'组合未通过重新评审，保留本轮草图。'+str(exc)[:180])
                                else:
                                    self.log(s,s.brief['_designer_receipt']['message'])
                                    continue
                    self.move(s, 'SKETCH_RENDER', '选定布局，生成草图')
                elif s.state == WorkflowState.SKETCH_RENDER:
                    dwelling.guard(s.brief,s.locked_layout)
                    # A checkpoint during an optional redraw already has a reviewed incumbent.
                    # A restart must not spend the same image-generation budget twice.
                    saved=s.sketch_package or {}
                    resuming=(s.resume_state=='SKETCH_RENDER' and saved.get('sketch_path') and
                              saved.get('bound_layout_hash')==s.locked_layout_hash)
                    if s.resume_state=='SKETCH_RENDER':
                        s.resume_state=None
                    if resuming and saved.get('revision_review'):
                        audit=saved['revision_review']
                        if not audit.get('stop'):
                            audit['stop']='上次返修中断，保留最近一次已审图的草图，未重复调用生图。'
                            if audit['rounds'] and not audit['rounds'][-1]['accepted']:
                                audit['rounds'][-1]['reason']=audit['stop']
                        self.move(s,'HUMAN_GATE_1',audit['stop'])
                        continue
                    sketch_input = deepcopy(s.locked_layout)
                    research=s.brief.get('research') or {}
                    if research.get('style_hints') and not s.brief.get('_style_feedback'):
                        sketch_input['_style_hints']=deepcopy(research['style_hints'])
                    if s.brief.get('_style_feedback') and isinstance(sketch_input.get('sketch_spec'),dict):
                        sketch_input['sketch_spec'].pop('concept_board',None)
                    if s.director:
                        sketch_input['_director'] = dict(objective=s.director['objective'],strategies=s.director['strategies'],
                            style_tasks=[r['task'] for r in s.director['requirements'] if r['proof']=='style'])
                    if not resuming or saved.get('visual_review'):
                        s.sketch_package = self.adapters.render_sketch(sketch_input, s.brief.get('_style_feedback'))
                    s.sketch_package.update(bound_layout_hash=s.locked_layout_hash, human_review_brief=s.brief['_review_brief'],
                                            escalated_conflict=s.brief['_escalated_conflict'])
                    if self.adapters.review_images and s.sketch_package.get('sketch_path') and not s.sketch_package.get('diagnostic'):
                        self.log(s,'设计总监对照本版平面与意向草图，复核图像和案例依据')
                        s.sketch_package['visual_review']=self.adapters.review_images(sketch_input,s.sketch_package,s.brief)
                    if self.adapters.revise_sketch and s.sketch_package.get('visual_review'):
                        self.adapters.revise_sketch(sketch_input,s.sketch_package,s.brief,lambda detail:self.log(s,detail))
                    self.move(s, 'HUMAN_GATE_1', '草图待审核')
                elif s.state == WorkflowState.CAD_DEEPEN:
                    dwelling.guard(s.brief,s.locked_layout)
                    if lv.exact_layout_hash(s.locked_layout) != s.locked_layout_hash: raise ValueError('锁定布局已改变')
                    if s.locked_layout['meta'].get('design_status') != 'user_approved':
                        raise ValueError('草图尚未获得人工批准')
                    cad_layout = deepcopy(s.locked_layout)
                    cad_layout['_cad_feedback'] = s.brief.get('cad_feedback', [])
                    try:
                        measured = self.adapters.run_cad_tools(cad_layout, s.brief.get('_retry_tools'), s.cad_retry_count)
                    except dd.LayoutReviewRequired:
                        if not s.director or not s.brief.get('cad_feedback'):
                            raise
                        decisions.reset_for_layout(s, '\n'.join(s.brief['cad_feedback']))
                        self.move(s, 'PLAN_GENERATE', '终审意见改变布局，撤销旧版出图，返回草图流程')
                        continue
                    s.brief['_measured'] = asdict(measured)
                    self.move(s, 'DWG_REOPEN_VERIFY', '已重开 DWG 导出 DXF，开始五类核验')
                elif s.state == WorkflowState.DWG_REOPEN_VERIFY:
                    measured = drv.MeasuredDrawing(**s.brief['_measured'])
                    report = drv.verify_reopened_drawing(measured, s.locked_layout, self.registry,
                                                         card_instances or s.locked_layout.get('cards', []))
                    if s.director:
                        decisions.check_drawings(s, measured, report)
                        if report['release_to_human_gate_2'] and s.director.get('coordination'):
                            import coordination_cad
                            coordination_cad.export_book(s,measured,report)
                            self.log(s,'联动校审册已按重开图纸生成，逐页复核文字与矢量图形。')
                        if report['release_to_human_gate_2'] and s.director.get('drawing_atlas'):
                            import atlas_publish
                            atlas_publish.guard(s,False)
                            self.log(s,'正在分张绘制工程图册，回读原生尺寸、图元和视口。')
                            atlas_publish.export(s,measured,report)
                            self.log(s,'工程图册与同版 PDF 已逐页回读，现场待核项随册列出。')
                    report['pending_verify'].extend(s.locked_layout.get('pending_verify', []))
                    report['pending_verify_count'] = len(report['pending_verify'])
                    s.last_dwg_report = report
                    if report['release_to_human_gate_2']:
                        s.last_verified_dwg = measured.file_path
                        decisions.record_event(s, 'ready_for_review',
                            f"重开图纸已通过五类核验。仍有 {report['pending_verify_count']} 项待核，请终审本版图纸。")
                        self.move(s, 'HUMAN_GATE_2', '五类核验通过，成图包待终审')
                    elif s.cad_retry_count < self.max_cad_retries:
                        decisions.record_event(s, 'revise', f"重开图纸发现 {report['error_count']} 项问题，退回绘图修正。")
                        s.cad_retry_count += 1
                        s.brief['_retry_tools'] = report['recommended_retry_tools']
                        self.move(s, 'CAD_DEEPEN', f'核验失败，局部重绘 {s.cad_retry_count}/3')
                    else:
                        decisions.record_event(s, 'blocked', '图纸仍有硬错误，未放行终审')
                        raise RuntimeError('CAD 三轮自修后仍有硬错误，未放行终审')
            return self._build_pause_payload(s)
        except Exception as exc:
            s.resume_state = s.state.value
            s.error = str(exc)
            self.move(s, 'FAILED', s.error)
            raise

    def submit_human_gate_1(self, s, approved, feedback_text='', card_instances=None):
        from design_director.preferences import choices
        if s.state != WorkflowState.HUMAN_GATE_1: raise ValueError('当前并非草图审核阶段')
        if approved:
            decisions.guard(s)
            if self.validate(s.locked_layout).hard_conflicts: raise ValueError('硬冲突尚未消除，请提交布局修改意见')
            choices(s,feedback_text,True)
            s.locked_layout['meta']['design_status'] = 'user_approved'
            s.cad_retry_count = 0
            self.move(s, 'CAD_DEEPEN', '用户明确批准草图')
        else:
            if not feedback_text.strip(): raise ValueError('请填写修改意见')
            from design_director import portfolio
            ident=portfolio.command(feedback_text)
            if ident:
                portfolio.apply(s,ident,self.adapters)
                s.revision+=1
                self.log(s,s.brief['_designer_receipt']['message'])
                return self._build_pause_payload(s)
            updated=dwelling.prepare(s.brief,feedback_text)
            choices(s,feedback_text,False)
            s.revision += 1
            if s.brief.get('base_audit',{}).get('ready') is False or any(k in feedback_text for k in
                    ('重读底图','底图有误','漏识','漏墙','原图识别','原有门位','底图识别','识图错误')):
                decisions.reset_for_layout(s,feedback_text)
                for key in ('parsed_layout','base_audit','_source_overlay','_scan','research','_dwelling'):
                    s.brief.pop(key,None)
                self.move(s,'INGEST_PARSE','根据草图意见重新识图，旧布局和出图记录已失效')
                return self.run_until_pause(s,card_instances)
            from design_director import dispatch
            route = ('layout_change' if updated or s.brief.get('_escalated_conflict') or
                     (s.brief.get('_dispatch') and dispatch.changes(feedback_text))
                     else self.adapters.classify_feedback(feedback_text))
            if route == 'style_only':
                s.brief['_style_feedback'] = '\n'.join(filter(None, (s.brief.get('_style_feedback'),feedback_text)))
                s.sketch_package = None
                if s.director:
                    s.director['history'].append(dict(action='style_only', revision=s.revision, feedback=feedback_text))
                self.move(s, 'SKETCH_RENDER', '仅重绘材质风格，布局哈希保持不变')
            else:
                decisions.reset_for_layout(s, feedback_text)
                s.brief.update(updated)
                self.move(s, 'PLAN_GENERATE', '修改意见作为新布局约束重新生成')
        return self.run_until_pause(s, card_instances)

    def submit_human_gate_2(self, s, approved, retry_tools=None, feedback_text='', card_instances=None):
        if s.state != WorkflowState.HUMAN_GATE_2: raise ValueError('当前并非施工图终审阶段')
        if approved:
            decisions.guard(s, final=True)
            decisions.record_event(s, 'delivered', '草图与成图均已由用户审核通过，已归档本版。')
            self.move(s, 'DELIVERED', '用户明确批准成图包，归档交付')
        else:
            if not feedback_text.strip(): raise ValueError('请填写修改意见')
            updated=dwelling.prepare(s.brief,feedback_text)
            s.revision += 1; s.cad_retry_count = 0
            s.last_verified_dwg = s.last_dwg_report = None
            from design_director import dispatch
            if updated or (s.brief.get('_dispatch') and dispatch.changes(feedback_text)):
                decisions.reset_for_layout(s,feedback_text)
                s.brief.update(updated)
                self.move(s,'PLAN_GENERATE','终审意见改变专业范围，重新分工并回到草图审核')
                return self.run_until_pause(s,card_instances)
            decisions.record_event(s, 'revise', '按终审意见局部重绘，完成后重新核验。')
            s.brief['_retry_tools'] = retry_tools or ['cad_auto_annotate']
            s.brief.setdefault('cad_feedback', []).append(feedback_text)
            self.move(s, 'CAD_DEEPEN', '按指定图种定向重绘')
        return self.run_until_pause(s, card_instances)

    @staticmethod
    def _build_pause_payload(s):
        return asdict(s)
