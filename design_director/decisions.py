"""Local policy for design revisions, ranking and binding a recommendation to its evidence."""
from copy import deepcopy
import math

import layout_validator as lv
from . import DRAWINGS, assignment, fingerprint, inputs
from dwg_reopen_verifier import DIM_TOLERANCE_MM

PROFESSIONAL_TARGET = 85


def attach_findings(plan, row, review):
    row['review'] = review
    required = {r['id']: r for r in plan['requirements'] if r['priority']=='must'}
    for check in review['checks']:
        req = required.get(check['requirement_id'])
        if not req or check['status'] == 'met':
            continue
        details = '。'.join(t.rstrip('。') for t in
            (req['text'], check['evidence'], check['fix'], '验收依据为' + req['acceptance']))
        row['report']['hard_conflicts'].append(dict(
            code='DIRECTOR_' + req['id'], severity='error', objects=check['refs'], overlap_mm=0,
            owner=req['owner'], requirement=req, evidence=check['evidence'],
            hint=f"{req['owner']} · {details}"))
    if row['report']['hard_conflicts']:
        row['report']['status'] = 'FAIL'


def _reason(row):
    if row.get('duplicate_of'):
        return '最终摆位接近 '+row['duplicate_of']+'，已合并方向。'
    errors = row['report']['hard_conflicts']
    if errors:
        return '。'.join(str(e.get('hint') or e['code']) for e in errors[:2])
    return row['notes'][0]


def _guard_base(session):
    layout=session.locked_layout
    import dwelling
    dwelling.guard(session.brief,layout)
    audit=session.brief.get('base_audit')
    if audit is not None:
        base=session.brief.get('parsed_layout',{})
        if not audit.get('ready') or not layout:
            raise ValueError('底图仍缺少可验证的结构信息，禁止深化')
        if (not audit.get('base_revision') or layout.get('base_revision')!=audit['base_revision']
                or any(base.get(key)!=layout.get(key) for key in ('rooms','connections','base_revision','envelope'))
                or base.get('meta',{}).get('scale_calibration')!=layout.get('meta',{}).get('scale_calibration')):
            raise ValueError('底图、比例或连通关系已改变，请重新审核草图')


def record_selection(session, chosen, pool):
    plan = session.director
    layout = session.locked_layout
    _guard_base(session)
    review = chosen.get('review', {})
    checks = review.get('checks', [])
    failed = bool(chosen['report']['hard_conflicts'])
    name = layout['meta']['candidate_id']
    reason = _reason(chosen)
    if failed:
        reason = '本轮仅供修改，暂不能深化。' + reason
    else:
        eligible = sum('total' in row for row in pool)
        lead = '唯一满足硬性条件' if eligible == 1 else f'在 {eligible} 份通过核查的方案中综合分最高'
        reason = f'{name} {lead}。' + chosen.get('tie_reason','') + reason.rstrip('。')
        if layout.get('use_review'):
            after=layout['use_review']['after']
            reason+=f"。入口到使用侧通过 {after['passed']}/{after['total']} 项，开口预警 {after['risks']} 处"
            if chosen.get('use_penalty'):
                reason+=f"，使用空间扣 {chosen['use_penalty']:g} 分"
        if layout.get('scene_review'):
            data=layout['scene_review']
            stat=data['after']
            reason+=(f"。双人试算 {stat['total']} 项，同时通过 {stat['clear']}，需错峰 {stat['staggered']}，"
                     f"冲突 {stat['conflict']}，待核 {stat['unknown']}，扣 {chosen.get('scene_penalty',0):g} 分")
            if data.get('transfer'):
                reason+='。参考 '+data['transfer']['from_candidate']+' 调整 '+'、'.join(data['transfer']['items'])
        if plan.get('daily_review'):
            day=next(p for p in plan['daily_review']['plans'] if p['id']==name)
            reason+='。全天使用复核，'+day['summary'].rstrip('。')
            if day['repair']['status']=='adopted':
                reason+='。'+day['repair']['reason'].rstrip('。')
        if plan.get('home_review'):
            reason+='。'+plan['home_review']['summary'].rstrip('。')
        if plan.get('layout_search'):
            reason+='。'+plan['layout_search']['summary'].rstrip('。')
        if plan.get('route_study'):
            reason+='。'+plan['route_study']['summary'].rstrip('。')
        if plan.get('motion_review'):
            reason+='。'+plan['motion_review']['summary'].rstrip('。')
        bundle=(session.brief.get('_designer_receipt') or {}).get('bundle')
        if bundle:
            reason+='。'+bundle['message'].rstrip('。')
        elif (plan.get('flex_review') or {}).get('portfolio'):
            reason+='。'+plan['flex_review']['portfolio']['summary'].rstrip('。')+'。组合预览不改变当前草图'
        elif plan.get('flex_review'):
            reason+='。空间借用另列备选，试放不计入本版成果'
        remodel=plan.get('remodel')
        if remodel:
            selected=next(r for r in remodel['rows'] if r['selected'])
            reason+='。'+selected['tier']+'，'+'、'.join(selected['changes'])
            if 'household_weight' in chosen:
                reason+=f"。家庭适配 {chosen['household_score']:g} 分，占综合分 {chosen['household_weight']:.0%}"
            if selected.get('elder_delta_mm') is not None and selected['elder_delta_mm']!=0:
                change=selected['elder_delta_mm']
                reason+=f"。长辈到床侧比首套{'缩短' if change<0 else '增加'}约 {abs(change)} mm"
        active=plan.get('optimization')
        if active:
            step=next(r for r in active['rows'] if r['candidate']==name)
            reason+=f"。局部复测 {step['attempts']} 次，采用 {step['accepted']} 轮改排"
            a,b=step['before'],step['after']
            if a['elder_mm'] and b['elder_mm'] and b['elder_mm']<a['elder_mm']:
                reason+=f"，长辈到床侧比本案改排前少走 {a['elder_mm']-b['elder_mm']} mm"
            if a['delay_s'] is not None and b['delay_s'] is not None and a['delay_s']!=b['delay_s']:
                reason+=f"，最长已测错峰等待从 {a['delay_s']:g} 秒变为 {b['delay_s']:g} 秒"
        if plan.get('joinery'):
            cabs=plan['joinery']['cabinets']
            built=sum(c['source']=='placed' for c in cabs)
            reason+=f"。柜体深化核对实际布置 {built} 件，另有 {len(cabs)-built} 件试放，试放不进入正式图纸"
        if plan.get('coordination'):
            summary=plan['coordination']['stats']
            reason+=f"。专业联动核对卡片点位 {summary['cards']} 个，另试排 {summary['trial']} 个，{summary['risks']} 项风险、{summary['unknown']} 项待核"
        if review['red_flags']:
            reason += '。体验风险为' + '、'.join(review['red_flags'])
    reasons = [dict(candidate_id=r['layout']['meta']['candidate_id'], reason=_reason(r),
                    score=round(r['total'], 2) if 'total' in r else None) for r in pool if r is not chosen]
    plan['decision'] = dict(action='escalate' if failed else 'recommend', candidate_id=name,
        reason=reason, checks=checks, score=round(chosen['total'], 2) if not failed else None,
        alternatives=reasons, dimensions=review.get('dimensions', {}), layout_hash=session.locked_layout_hash,
        task_hash=fingerprint(assignment(plan)), sketch_spec_hash=fingerprint(layout.get('sketch_spec')))
    if review.get('observations'):
        plan['decision']['observations'] = deepcopy(review['observations'])
    if session.brief.get('_dispatch'):
        plan['decision']['dispatch_hash']=fingerprint(session.brief['_dispatch'])
    if plan.get('plan_comparison'):
        plan['decision']['comparison_hash']=fingerprint(plan['plan_comparison'])
    if plan.get('drawing_atlas'):
        plan['decision']['atlas_hash']=fingerprint(plan['drawing_atlas'])
    if plan.get('daily_review'):
        plan['decision']['daily_hash']=fingerprint(plan['daily_review'])
    if plan.get('home_review'):
        plan['decision']['home_hash']=fingerprint(plan['home_review'])
    if plan.get('layout_search'):
        plan['decision']['search_hash']=fingerprint(plan['layout_search'])
    if plan.get('route_study'):
        plan['decision']['route_hash']=fingerprint(plan['route_study'])
    if plan.get('motion_review'):
        plan['decision']['motion_hash']=fingerprint(plan['motion_review'])
    if plan.get('flex_review'):
        plan['decision']['flex_hash']=fingerprint(plan['flex_review'])
    if plan.get('remodel'):
        plan['decision']['remodel_hash']=fingerprint(plan['remodel'])
    if plan.get('optimization'):
        plan['decision']['optimization_hash']=fingerprint(plan['optimization'])
    if plan.get('joinery'):
        plan['decision']['joinery_hash']=fingerprint(plan['joinery'])
    if plan.get('coordination'):
        plan['decision']['coordination_hash']=fingerprint(plan['coordination'])
    if not failed:
        plan['decision']['scoring'] = dict(geometry=chosen['report']['soft_scores']['s_geom_total'],
            professional=review['score'], penalty=layout['meta'].get('degrade_penalty', 0)+chosen.get('use_penalty',0)+chosen.get('scene_penalty',0),
            use_penalty=chosen.get('use_penalty',0),scene_penalty=chosen.get('scene_penalty',0),
            professional_target=PROFESSIONAL_TARGET)
        if 'household_weight' in chosen:
            plan['decision']['scoring'].update(household=chosen['household_score'],
                    household_weight=chosen['household_weight'],geometry_weight=round(.7-chosen['household_weight'],2))
        if 'spatial_weight' in chosen:
            plan['decision']['scoring'].update(spatial=chosen['spatial_score'],
                spatial_weight=chosen['spatial_weight'],
                geometry_weight=round(.7-chosen.get('household_weight',0)-chosen['spatial_weight'],2))
    for task in plan['tasks']:
        check = next((c for c in checks if c['requirement_id']==task['requirement_id']), None)
        task['status'] = {'met':'方案已响应', 'unknown':'待核实', 'unmet':'待修改'}.get(
            (check or {}).get('status'), '待复查')
    record_event(session, plan['decision']['action'], reason)


def record_event(session, action, reason):
    if not session.director:
        return
    decision = session.director['decision']
    decision.update(action=action, reason=reason)
    session.director['history'].append(dict(revision=session.revision, action=action,
        reason=reason, layout_hash=session.locked_layout_hash, candidate_id=decision['candidate_id']))


def guard(session, *, final=False):
    """Used by both the HTTP actions and the worker. UI state is never authoritative."""
    layout = session.locked_layout
    _guard_base(session)
    if not layout or not session.locked_layout_hash or lv.exact_layout_hash(layout) != session.locked_layout_hash:
        raise ValueError('锁定布局版本已改变，请重新审核草图')
    if (session.sketch_package or {}).get('bound_layout_hash') != session.locked_layout_hash:
        raise ValueError('草图与布局版本不一致')
    if session.brief.get('_escalated_conflict') or layout.get('validation', {}).get('hard_conflicts'):
        raise ValueError('仍有未解决的硬冲突，请提交修改意见')
    if final and (layout['meta'].get('design_status') != 'user_approved'
                  or not (session.last_dwg_report or {}).get('release_to_human_gate_2')):
        raise ValueError('草图未批准或图纸尚未通过核验')
    plan = session.director
    if not plan:
        if 'director_assignment' in session.brief:
            raise ValueError('缺少本版设计总监评审结果')
        return
    decision = plan.get('decision') or {}
    if plan.get('flex_review') or decision.get('flex_hash'):
        from .flex_review import current
        if not current(session):
            raise ValueError('功能分区或试放记录与本版草图不一致，请重新评审')
    if plan.get('drawing_atlas') or decision.get('atlas_hash'):
        import atlas_publish
        atlas_publish.guard(session,final)
    if plan.get('route_study') or decision.get('route_hash'):
        from .route_study import current
        if not current(session):
            raise ValueError('动线推演、可选规格或隔墙依据已改变，请重新评审')
    if plan.get('motion_review') or decision.get('motion_hash'):
        from .motion_review import current
        if not current(session):
            raise ValueError('动态使用复核或桌椅资料已改变，请重新评审')
    if plan.get('layout_search') or decision.get('search_hash'):
        from .layout_search import current
        if not current(session):
            raise ValueError('全局重排记录与本版布局不一致，请重新评审')
    if plan.get('home_review') or decision.get('home_hash'):
        from .home_review import current
        if not current(session):
            raise ValueError('全屋重构复核或桌椅资料已改变，请重新评审')
    if plan.get('daily_review') or decision.get('daily_hash'):
        from .day_repair import current
        if not current(session):
            raise ValueError('全天使用复核记录与本版布局不一致，请重新评审')
    comparison=plan.get('plan_comparison')
    if comparison or decision.get('comparison_hash'):
        if (not comparison or fingerprint(comparison)!=decision.get('comparison_hash')
                or comparison.get('layout_hash')!=session.locked_layout_hash
                or comparison.get('selected')!=layout['meta']['candidate_id']):
            raise ValueError('方案比选记录与本版布局不一致，请重新评审')
    routing=session.brief.get('_dispatch')
    if routing or decision.get('dispatch_hash') or 'excluded_tools' in plan:
        if (not routing or decision.get('dispatch_hash')!=fingerprint(routing)
                or routing['blocked']!=plan.get('excluded_tools')
                or set(routing['blocked']).intersection(layout.get('constraints',{}).get('drawing_tools',[]))
                or routing['trades']!=(layout.get('design_basis') or {}).get('coordination')):
            raise ValueError('本版专业分工或图纸范围已改变，请重新审核草图。')
    if plan.get('coordination') or decision.get('coordination_hash') or (layout.get('design_basis') or {}).get('coordination'):
        from design_research import coordination
        expected=decision.get('coordination_hash')
        if (not plan.get('coordination') or expected!=fingerprint(plan['coordination'])
                or expected!=fingerprint(coordination.build(layout))):
            raise ValueError('专业联动记录与锁定方案不一致，请重新评审')
        if final:
            record=session.last_dwg_report.get('coordination',{})
            if (record.get('hash')!=expected or record.get('mismatches')!=0 or not record.get('sheets')
                    or record.get('pdf',{}).get('pages')!=len(record['sheets'])
                    or set(record.get('files',{}))!={'dwg','dxf','pdf'}):
                raise ValueError('缺少当前专业联动图纸或校审册的回读证据')
    if plan.get('joinery') or decision.get('joinery_hash') or session.brief.get('_joinery'):
        if not plan.get('joinery') or decision.get('joinery_hash')!=fingerprint(plan['joinery']):
            raise ValueError('柜体或厨卫深化记录已改变，需重新评审')
    if plan.get('optimization') or decision.get('optimization_hash') or session.brief.get('_optimization'):
        if not plan.get('optimization') or decision.get('optimization_hash')!=fingerprint(plan['optimization']):
            raise ValueError('主动优化对照记录已改变，需重新评审')
        from design_research import optimization, storage_fit
        scope=optimization.request(session.brief)
        if scope and scope['required'] and storage_fit.assess(layout,scope['target_mm'])['gap_mm']:
            raise ValueError('当前草图未满足可用柜宽下限，试放建议不计入')
    if plan.get('remodel') or decision.get('remodel_hash') or session.brief.get('_remodel'):
        if not plan.get('remodel') or decision.get('remodel_hash')!=fingerprint(plan['remodel']):
            raise ValueError('改造对照记录已改变，需重新评审')
    if (decision.get('action') != ('ready_for_review' if final else 'recommend')
            or decision.get('layout_hash') != session.locked_layout_hash
            or decision.get('candidate_id') != layout['meta']['candidate_id']
            or decision.get('sketch_spec_hash') != fingerprint(layout.get('sketch_spec'))
            or plan['source_hash'] != fingerprint(inputs(session.brief))
            or decision.get('task_hash') != fingerprint(assignment(plan))):
        raise ValueError('设计总监评审与当前任务或布局版本不一致')
    required = {r['id'] for r in plan['requirements'] if r['priority'] == 'must'}
    checked = {c['requirement_id'] for c in decision.get('checks', [])
               if c.get('status') == 'met' and c.get('evidence') and c.get('refs')}
    if required - checked:
        raise ValueError('必选需求缺少完成证据，请修改方案')


def reset_for_layout(session, feedback):
    if session.director:
        session.brief['_director_history'] = deepcopy(session.director['history'])
        session.brief['_director_history'].append(dict(revision=session.revision, action='layout_change',
            feedback=feedback, decision=deepcopy(session.director['decision']),
            requirements=deepcopy(session.director['requirements'])))
    session.brief.setdefault('feedback_constraints', []).append(feedback)
    for key in ('_pool', '_candidates', '_escalated_conflict', '_review_brief', '_retry_tools', '_measured','_designer_receipt',
                'director_assignment', 'cad_feedback', '_omitted_quotes','research','_planning_notes','_space_options','_remodel','_optimization','_joinery','_dispatch'):
        session.brief.pop(key, None)
    session.director = session.locked_layout = session.locked_layout_hash = None
    session.sketch_package = session.last_verified_dwg = session.last_dwg_report = None
    session.cad_retry_count = 0


def _matches(expected, actual):
    remaining = list(actual)
    for item in expected:
        index = next((i for i,a in enumerate(remaining) if math.dist(item,a) <= DIM_TOLERANCE_MM), None)
        if index is None:
            return False
        remaining.pop(index)
    return not remaining


def check_drawings(session, measured, report):
    """Check the requested primitives in the reopened drawing. Layer names alone are insufficient."""
    layout = session.locked_layout
    tools = layout['constraints']['drawing_tools']
    required = {r.get('drawing_tool') for r in session.director['requirements'] if r['priority']=='must'}
    furniture = layout.get('placements', [])
    annotations = {a['text'].split()[0] for a in measured.annotations if a.get('text','').strip()}
    problems = {}
    if 'cad_auto_annotate' in tools and any(p['id'] not in annotations for p in furniture):
        problems['cad_auto_annotate'] = '缺少家具编号标注'
    for tool, layer in [('cad_draw_ceiling_light', 'A-LIGHT'), ('cad_draw_floor_mep', 'A-MEP'),
                        ('cad_draw_cabinet_elev', 'A-CAB-ELEV')]:
        if tool not in tools:
            continue
        if layer == 'A-CAB-ELEV':
            from design_research import joinery
            records=joinery.formal(layout)
            if records is not None:
                import joinery_cad
                checks=joinery_cad.compare(joinery_cad.geometry(layout,records),
                    measured.drawing_features.get(joinery_cad.KEY,[]))
                if checks:
                    problems[tool]='柜体立面、剖面及节点回读异常。'+'、'.join(checks[:4])
                expected=[[r['width_mm'],r['height_mm']] for r in records]
                for c in records:
                    for note in c['pending']+c['assumptions']:
                        report['pending_verify'].append(dict(parameter=c['id']+' 柜体',reason=note,confirm_owner='木作深化'))
            else:
                expected = [[p['size_mm']['width'], p['size_mm'].get('height')] for p in furniture
                            if p['id'].startswith('J')]
        else:
            expected = [c.get('point_xy_mm') for k,c in layout.get('cards', []) if k=='mep_point'
                        and (c.get('point_subtype')=='ceiling_light') == (layer=='A-LIGHT')]
        if ((not expected and tool in required) or any(not p or None in p for p in expected)
                or not _matches(expected, measured.drawing_features.get(layer, []))):
            problems[tool] = DRAWINGS[tool] + '实测与委托不一致'
    if 'cad_draw_coordination' in tools:
        import coordination_cad
        errors=coordination_cad.verify(session,measured,report)
        if errors:
            problems['cad_draw_coordination']='专业联动图纸回读异常。'+'、'.join(errors[:4])
    report['drawing_scope'] = [DRAWINGS[t] for t in tools]
    for tool, message in problems.items():
        report['errors'].append(dict(gate='DIRECTOR', code='DRAWING_SCOPE', message=message, tool=tool))
        if tool not in report['recommended_retry_tools']:
            report['recommended_retry_tools'].append(tool)
    if problems:
        report.update(error_count=len(report['errors']), release_to_human_gate_2=False, status='FAIL_AUTO_RETRY')
    if report['release_to_human_gate_2']:
        checks = {c['requirement_id']: c for c in (session.director.get('decision') or {}).get('checks', [])}
        for task, req in zip(session.director.get('tasks', []), session.director['requirements']):
            if req['proof']=='drawing' and req['id'] in checks and checks[req['id']]['status']=='met':
                task['status']='图纸已回读'
                checks[req['id']]['evidence'] = DRAWINGS[req['drawing_tool']] + '已在本版图纸中回读核对'
    for req in session.director['requirements']:
        if req['priority']=='verify':
            report['pending_verify'].append(dict(parameter=req['text'], reason=req['acceptance'], confirm_owner=req['owner']))
