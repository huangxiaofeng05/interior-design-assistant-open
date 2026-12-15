"""One bounded, reversible round of pose exchange between siblings before critique."""
from copy import deepcopy
import re

import space_planner as sp
from spatial_workflow import alternative_key
from . import scenes, usability
from .quantities import _matches

LIMIT=6
POSE=('origin_mm','rotation_deg','room_id')
IDENTITY=('category','size_mm','pullback_mm','group_id','front_axis','requirement_id','resident')
RANK={'unknown':0,'conflict':0,'staggered':1,'clear':2}


def locked_ids(brief,layout):
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    lock=r'(?:不动|不变|固定|原位|锁定|保留位置|(?:不|别|不要|禁止|勿).{0,4}(?:动|移|挪|调|改))'
    names={'desk':'书桌|办公桌','sofa':'沙发','bed':'床','wardrobe':'柜'}
    protected={p['id'] for p in layout.get('placements',[]) if p.get('locked')}
    scope=brief.get('_remodel') or {}
    active=brief.get('_optimization') or {}
    protected.update(active.get('pinned',[]))
    if active:
        from design_research.wet_study import FRIDGE,RACK
        protected.update(p['id'] for p in layout.get('placements',[]) if any(p.get(k) for k in
            ('plumbed','anchored','services','gas','drain','water_supply','built_in','pinned')))
    protected.update(scope.get('pinned_poses',[]))
    if scope.get('frozen') or active.get('frozen') or (brief.get('_dispatch') or {}).get('freeze'):
        return {p['id'] for p in layout.get('placements',[])}
    if not scope and re.search('不换房|不改分区|不调整分区|房间分配不变|分区不变|房间用途不变|布局保持原样',text):
        return {p['id'] for p in layout.get('placements',[])}
    for p in layout.get('placements',[]):
        key=p.get('category')
        label='餐桌|餐椅|桌椅|餐区' if key in sp._TABLE|sp._CHAIR else names.get(usability._kind(p),re.escape(str(key)))
        if active:
            if key in FRIDGE:
                label='冰箱|冷藏柜'
            elif key in RACK:
                label='置物架|储物架'
            elif key in ('movable_counter','prep_table','活动台'):
                label='活动台|备餐台|工作台'
        term='(?:家具|布局|'+re.escape(p['id'])+'|'+label+')'
        if re.search(lock+r'[^，。；,;\n]{0,8}'+term+'|'+term+r'[^，。；,;\n]{0,8}'+lock,text,re.I):
            protected.add(p['id'])
    groups={p['group_id'] for p in layout.get('placements',[]) if p.get('group_id') and p['id'] in protected}
    return protected|{p['id'] for p in layout.get('placements',[]) if p.get('group_id') in groups}


def _blocked(layout):
    return {p['id'] for p in layout.get('placements',[]) if p.get('fixed') or p.get('movable') is False
            or p.get('zone_id') or p.get('joinery') or p.get('locked')} | {
                c.get('object_id') for _,c in layout.get('cards',[])} | {
                r.get('to_item_room') for r in layout.get('circulation',[])}


def _groups(layout,donor,pinned):
    if not layout.get('base_revision') or any(layout.get(k)!=donor.get(k)
            for k in ('base_revision','envelope','rooms','connections','planning_requirements')):
        return
    peers={p['id']:p for p in donor['placements']}
    blocked=pinned|_blocked(layout)|_blocked(donor)
    seen=set()
    for p in layout['placements']:
        if p['id'] in seen or not usability._kind(p):
            continue
        g=p.get('group_id')
        group=[q for q in layout['placements'] if q.get('group_id')==g] if g else [p]
        ids={q['id'] for q in group}
        seen.update(ids)
        if not ids<=peers.keys() or blocked&ids:
            continue
        if g and {q['id'] for q in peers.values() if q.get('group_id')==g}!=ids:
            continue
        if any(not _allowed(layout,q,peers[q['id']]) for q in group):
            continue
        if any(q.get(k)!=peers[q['id']].get(k) for q in group for k in POSE):
            yield {q['id']:peers[q['id']] for q in group}


def _allowed(layout,p,q):
    if (not p.get('solver_positioned') or not q.get('room_id')
            or any(p.get(k)!=q.get(k) for k in IDENTITY)
            or (p.get('fixed_rotation') and p.get('rotation_deg',0)!=q.get('rotation_deg',0))):
        return False
    if p.get('room_id')==q['room_id']:
        return True
    if not p.get('solver_room') or not p.get('auto_room'):
        return False
    if 'room_options' in p and q['room_id'] not in p['room_options']:
        return False
    if any(r.get('room_id') and (r.get('id')==p.get('requirement_id')
           or (r.get('category') and _matches(p,r['category']))) for r in layout.get('planning_requirements',[])):
        return False
    return not any(p.get('separate_rooms') and p['separate_rooms']==o.get('separate_rooms')
                   and o.get('room_id')==q['room_id'] for o in layout['placements'])


def _borrow(layout,change,source):
    trial=deepcopy(layout)
    for key in ('validation','use_review','scene_review'):
        trial.pop(key,None)
    moves=[]
    for p in trial['placements']:
        q=change.get(p['id'])
        if not q:
            continue
        moves.append(dict(id=p['id'],before_mm=p['origin_mm'],after_mm=q['origin_mm'],
                          before_room=p['room_id'],after_room=q['room_id'],before_angle=p.get('rotation_deg',0),
                          after_angle=q.get('rotation_deg',0),reason='借鉴 '+source+' 已校验的位置并重新检查通行'))
        p.update(origin_mm=deepcopy(q['origin_mm']),rotation_deg=q.get('rotation_deg',0),room_id=q['room_id'])
    return sp.refresh_advice(trial),moves


def _better(old,new,used,*,require_scene_gain=True):
    if new['validation']['hard_conflicts'] or not new.get('use_review'):
        return '几何、使用或任务约束未通过'
    if alternative_key(new) in used:
        return '与现有方案重复'
    if not {r['opening_id'] for r in new.get('opening_risks',[])}<={r['opening_id'] for r in old.get('opening_risks',[])}:
        return '新增开口风险'
    widths=new['validation']['min_clear_widths']
    if any(w is not None and (widths.get(key) is None or widths[key]<w)
           for key,w in old['validation']['min_clear_widths'].items()):
        return '已核路径变窄'
    def passed(q):
        return {(c['id'],tuple(c['sides'])) for c in q['use_review']['checks'] if c['status']=='pass'}
    if not passed(old)<=passed(new):
        return '损失已通过的使用侧'
    def results(q):
        return {c['id']:c['status'] for c in q['scene_review']['checks']}
    before,after=results(old),results(new)
    if (before.keys()!=after.keys() or any(RANK[after[k]]<RANK[v] or (after[k]=='unknown' and v!='unknown')
                                            for k,v in before.items())):
        return '原有场景退步或证据不完整'
    if require_scene_gain and not any(RANK[after[k]]>RANK[v] for k,v in before.items()):
        return '没有改善多人场景'
    if (new['validation']['soft_scores']['s_geom_total']-usability.penalty(new['use_review'])/0.7
            <old['validation']['soft_scores']['s_geom_total']-usability.penalty(old['use_review'])/0.7):
        return '几何和使用评分降低'
    return ''


def _record(original,trial,moves,source):
    old,new=original['scene_review'],trial['scene_review']
    before,after=old['after'],new['after']
    reason=(f"同时通过 {before['clear']} → {after['clear']}，冲突 {before['conflict']} → {after['conflict']}，"
            '保留已通过的使用要求和路径净宽')
    new.update(before=before,initial=old['checks'],transfer=dict(from_candidate=source,reason=reason,
               items=[m['id'] for m in moves],before_placements=deepcopy(original['placements'])))
    first,last=original['use_review'],trial['use_review']
    last.update(before=first['before'],initial=first['initial'] or first['checks'],
                moves=first['moves']+moves+last['moves'])
    trial.setdefault('allocation_notes',[]).extend(
        f"{m['id']} 借鉴 {source}，从 {m['before_room']} 调整到 {m['after_room']}"
        if m['before_room']!=m['after_room'] else m['id']+' 在原分区内调整位置，参考 '+source for m in moves)


def review(layout):
    """Attach checks only after an independent geometry and use-side pass."""
    if not layout['validation']['hard_conflicts']:
        data=scenes.assess(layout)
        if data['checks']:
            layout['scene_review']=data
            errors=scenes.conflicts(data)
            if errors:
                layout['validation']['hard_conflicts'].extend(errors)
                layout['validation']['status']='FAIL'
    return layout


def compare(layouts,brief,validate):
    """Only the original siblings may donate. Never chain changes or change batch size."""
    used={alternative_key(q) for q in layouts if q.get('scene_review')}
    donors=sorted((q for q in layouts if q.get('scene_review') and not q['validation']['hard_conflicts']),
                  key=lambda q:scenes.penalty(q['scene_review']))
    result=[]
    for layout in layouts:
        best=layout
        info=layout.get('scene_review')
        if not info or info['after']['clear']==info['after']['total']:
            result.append(best)
            continue
        trials=[]
        pinned=locked_ids(brief,layout)
        baseline={c['id']:RANK[c['status']] for c in info['checks']}
        for donor in donors:
            if donor is layout:
                continue
            # A sibling with no better result for any unresolved activity offers
            # no demonstrated improvement to borrow for the current task.
            if not any(c['id'] in baseline and RANK[c['status']]>baseline[c['id']]
                       for c in donor['scene_review']['checks']):
                continue
            source=donor['meta']['candidate_id']
            for change in _groups(layout,donor,pinned):
                if len(trials)>=LIMIT:
                    break
                test,moves=_borrow(layout,change,source)
                trial=review(validate(test))
                why=_better(layout,trial,used)
                if not why:
                    why=_lost_preference(layout,trial,brief)
                trials.append(dict(source=source,items=list(change),reason=why or '满足改进条件'))
                if why:
                    continue
                if _rank(trial)<_rank(best):
                    _record(layout,trial,moves,source)
                    best=trial
        if trials:
            best['scene_review']['trials']=trials
        if best is not layout:
            used.add(alternative_key(best))
        result.append(best)
    return result


def _rank(q):
    return (len(q['validation']['hard_conflicts']),scenes.penalty(q['scene_review']),
            -q['validation']['soft_scores']['s_geom_total'])


def _lost_preference(original,trial,brief):
    """Preserve declared priorities from the residential zoning comparison."""
    if brief.get('_remodel'):
        from design_research.remodel import _loss,_diagnose
        targets=brief['_remodel']['targets']
        if any(a.get('room_id')!=b.get('room_id') for a,b in zip(original['placements'],trial['placements'])):
            return '保留三档比较中各自的功能分区'
        return _loss(_diagnose(original,targets),_diagnose(trial,targets),targets)
    info=(brief.get('research') or {}).get('zoning') or {}
    if info.get('creative') and not original.get('validation',{}).get('hard_conflicts'):
        from design_research.concepts import _relations
        if _relations(original)[0]!=_relations(trial)[0]:
            return '跨方案调整会替换本案的空间概念，保留独立对照'
    targets=info.get('targets')
    if not targets:
        return ''
    from design_research import zoning
    data=info.get('rooms') or zoning.survey(original)
    old,new=(zoning._features(zoning._zones(q['placements'],targets),data) for q in (original,trial))
    for key in targets:
        if key in old and (key not in new or new[key]<old[key]):
            return '不符合分区偏好，保留原有安排'
    return ''
