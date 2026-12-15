"""Check changes on a detached session. Commit only a newly reviewed sketch."""
from copy import deepcopy
import layout_validator as lv
import space_planner
from design_director import alternatives, decisions
from design_research import coordination
from workflow_orchestrator import InteriorDesignOrchestrator, WorkflowState


def _reject(errors):
    if errors:
        reason='。'.join(str(e.get('hint') or e.get('code') or '布局冲突') for e in errors[:3])
        raise ValueError('此次摆位未通过复核，保留原草图。'+reason[:500])


def check(s, edits, *, swap=False):
    """Validate a detached pose. Only the internal planner can request a room exchange."""
    if swap:
        from design_research import room_options
        room_options.validate(s.brief,s.locked_layout,edits)
    q=deepcopy(s.locked_layout)
    protected=alternatives.locked_ids(s.brief,q)
    if protected.intersection(edits):
        raise ValueError('任务书锁定了以下家具，不能移动。'+'、'.join(sorted(protected.intersection(edits))))
    items={p['id']:p for p in q['placements']}
    allowed={'origin_mm','rotation_deg','room_id'} if swap else {'origin_mm','rotation_deg','_house_front_axis'}
    for ident,pose in edits.items():
        if ident not in items or set(pose)-allowed:
            raise ValueError('仅支持本版活动家具的位置和角度。')
        items[ident].update(pose)
    return _recheck(s,q)


def check_selection(s,edits):
    """Only accept a freshly regenerated, commissioned size option."""
    from design_research import size_options
    size_options.validate(s.brief,s.locked_layout,edits)
    q=deepcopy(s.locked_layout)
    for p in q['placements']:
        if p['id'] in edits:
            p.update(deepcopy(edits[p['id']]))
    return _recheck(s,q)


def _recheck(s,q):
    q['meta'].pop('layout_hash',None)
    for key in ('use_review','scene_review','validation','opening_risks','allocation_notes'):
        q.pop(key,None)
    lv.validate_contract(q)
    space_planner.refresh_advice(q)
    # Do not optimize user edits away or let a model silently rewrite the pose.
    engine=InteriorDesignOrchestrator(None)
    q=alternatives.review(engine.review_use(s,q,log=False,optimize=False))
    _reject(q['validation']['hard_conflicts'])
    _reject(coordination.conflicts(q))
    from .mep import check_move
    check_move(s.locked_layout, q)
    scope=s.brief.get('_optimization')
    if scope and scope.get('required'):
        from design_research import storage_fit
        if storage_fit.assess(q,scope['target_mm'])['gap_mm']:
            raise ValueError('调整后无法满足任务书要求的可用柜宽，保留原草图。')
    return q


def redraw(s, candidate, ids, adapters):
    if s.state!=WorkflowState.HUMAN_GATE_1:
        raise ValueError('只能在草图审核阶段调整家具。')
    return _regenerate(s,candidate,ids,adapters)


def _regenerate(s,candidate,ids,adapters,*,bundle=None):
    """Re-review a detached layout. A selected bundle may also originate before rendering."""
    trial=deepcopy(s)
    old=trial.locked_layout_hash
    expected=lv.exact_layout_hash(candidate)
    if old==expected:
        raise ValueError('家具位置没有变化。')
    trial.error=trial.resume_state=None
    trial.sketch_package=trial.last_verified_dwg=trial.last_dwg_report=None
    trial.cad_retry_count=0
    b=trial.brief
    for key in ('_space_options','_retry_tools','_measured','_repairs','cad_feedback'):
        b.pop(key,None)
    ((b.get('research') or {}).get('concepts') or {}).pop('accents',None)
    b['_candidates']=[deepcopy(candidate)]
    b['_pool']=[dict(layout=candidate,report=candidate['validation'])]
    summary=f'已复核 {len(ids)} 件家具的摆位（{"、".join(ids[:8])}）。新版草图等待审核。'
    b['_designer_receipt']=dict(previous=old,ids=ids,message=summary,version=expected)
    if bundle:
        b['_designer_receipt'].update(bundle=bundle,message=bundle['message'])
    engine=InteriorDesignOrchestrator(adapters)
    if trial.director:
        director=trial.director
        director['history'].append(dict(action='bundle_selected' if bundle else 'designer_edit',
            revision=trial.revision,layout_hash=old,items=ids,**({'bundle':bundle} if bundle else {})))
        for key in ('optimization','remodel','joinery','coordination','decision'):
            director.pop(key,None)
        reviews=adapters.director.review(director,b,[candidate])
        row=b['_pool'][0]
        decisions.attach_findings(director,row,reviews[candidate['meta']['candidate_id']])
        _reject(row['report']['hard_conflicts'])
    engine.move(trial,'SCORE_RANK',bundle['message'] if bundle else '设计器回传摆位，几何与使用空间已复核。重新评审本版并生成草图。')
    engine.run_until_pause(trial)
    if trial.state!=WorkflowState.HUMAN_GATE_1 or trial.locked_layout_hash!=expected:
        raise ValueError('重绘与复核的版本不一致，保留原草图。')
    decisions.guard(trial)
    return trial
