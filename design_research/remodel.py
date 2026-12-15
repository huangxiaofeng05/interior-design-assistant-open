"""Bounded household-led replanning. The source shell is immutable throughout."""
from copy import deepcopy
import json
import math
import re

from design_director import alternatives
from spatial_workflow import alternative_key
from . import zoning as z
from .case_studies import ERRORS
from .space_options import _locks, _validated

TIERS=('保守改造','中度改造','空间重构')
REQUEST=r'户型(?:诊断|改造|重构|重排|优化)|空间(?:重构|改造)|(?:改造|诊断|重构|优化)(?:现有|本|这个|这套|原有)?户型|三档(?:方案|改造)|保守改造|中度改造|隔墙(?:开口|拆改|方案)?推演|功能分区重组'
NEG=r'(?:别|不(?:再|能|要|得|准|许|用|可|允许)?|禁止|无需|勿|取消|停止|拒绝)'
GAP=r'[^，。；,;！\n]{0,7}'
FREEZE=(r'(?:仅|只)(?:做|要|看|需|进行)?(?:户型)?(?:诊断|分析|评估)|(?:保留|保持)(?:现有|原有|原)?(?:家具位置|家具摆位|布局)'
        r'|(?:家具|布局)(?:位置|摆位)?(?:保持)?(?:原样|不变|固定|不动)|'+NEG+GAP+r'(?:移动|挪动|调整|改动)(?:任何|现有|原有)?家具')
KEEP_ROOMS=(r'(?:分区|房间分配|房间用途)(?:保持)?(?:原样|不变|固定|不动)|保留(?:原有|现有|原)?分区|'
            +NEG+GAP+r'(?:分房|重分|调分区|调整分区|换房|改分区|改变房间|空间重组)')
SINGLE=r'(?:只|仅)(?:做|要|出|给|保留)?(?:一|1)套'
ONLY_TIER=r'(?:只|仅)(?:做|允许|要|出|考虑|接受|给|保留|采用|进行)?(?:一套)?'
NO_WALL=(NEG+GAP+r'(?:拆|移墙|改墙|开墙|(?:动|改动|调整|移动|扩大|拓宽|改造)(?:任何|所有|原有|现有)?(?:墙|隔墙|开口|门洞|通口))'
         r'|保留(?:原有|现有|所有|全部|原)?(?:门窗和)?(?:墙|隔墙|开口|门洞)|(?:墙体|原墙|门洞|开口)(?:保持)?不变')
MAX_PER_TIER=3
WEIGHT=.10


def cancelled(brief):
    for line in [*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]:
        if re.search(REQUEST,line):
            return bool(re.search(NEG+r'(?:做|再做|进行|任何|所有|本次|相关|再|考虑|启动|需要|的){0,3}(?:'+REQUEST+')',line))
    return False


def request(brief):
    """Use explicit design and revision text only. Ordinary zoning keeps its own comparison."""
    if not (brief.get('base_audit') or {}).get('ready'):
        return
    sources=[*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]
    text='。'.join(sources)
    if cancelled(brief) or not re.search(REQUEST,text):
        return
    frozen=bool(re.search(FREEZE,text))
    conservative=bool(re.search(ONLY_TIER+'保守改造',text))
    moderate=bool(re.search(ONLY_TIER+'中度改造',text))
    keep_rooms=frozen or conservative or bool(re.search(KEEP_ROOMS,text))
    fixed=keep_rooms or bool(re.search(SINGLE,text))
    pref=z.preferences(brief,only_explicit=True) or []
    # Only explicit resident tags from the program can activate a household action.
    targets=list(dict.fromkeys(pref))
    if re.search('采光|邻窗|靠窗|光照',text) and not re.search('不(?:考虑|要求|用)采光',text):
        targets.append('daylight')
    if not targets:
        targets=['quiet','daylight']
    return dict(targets=targets,compare=not fixed,frozen=frozen,keep_rooms=keep_rooms,
                max_tier=0 if conservative else 1 if moderate else 2,
                wall_study=not (frozen or conservative or moderate) and not re.search(NO_WALL,text)
                and not re.search('只(?:做|看|要)?(?:软装|家具|分房|分区)',text),
                rounds=0,attempts=[],notes=[])


def local_records(project,directory):
    """Read only the integration field or a dedicated sidecar next to the local project."""
    if 'partition_evidence' in project:
        return project['partition_evidence']
    root=directory.parent.parent
    if directory.parent.name!='runs' or root.name!=project.get('id'):
        return
    file=root/'partition_evidence.json'
    try:
        if not file.exists():
            return
        if file.resolve().parent!=root.resolve() or not file.is_file() or file.stat().st_size>262144:
            return [None]
        records=json.loads(file.read_text(encoding='utf-8-sig'))
        json.dumps(records,allow_nan=False)
        return records if isinstance(records,list) else [None]
    except (OSError,ValueError,RecursionError,RuntimeError):
        return [None]


def prepare(task,payload,settings):
    if not settings:
        return task,payload
    task='只提供一套保留现状墙、门窗和房间边界的完整基础试排，程序会按任务控制比较范围。\n'+task.partition('\n')[2]
    task+="""
先落实全部家具和必选要求，禁止删改家具、改变原始结构、添加墙体证据或预填改造结论。
可换房的物件按原意交给本地分配，写 auto_room:true，省略 room_id、origin_mm。不要自行限制房间。
原话指定的位置、方向、用途、房间范围和成组关系均保留。明确到房间的家具填写 room_id，固定位置写 fixed:true。
有原话依据才可填写长辈床 resident:elder、儿童床和孩子学习桌 resident:child，不能根据床宽判定家庭身份。
入户到床位等跟随家具的通行任务写 from_room:outside 和 to_item_room，保留明确的路径和净宽目标。
无现状家具资料时只称基础试排，不得称为业主原有布置。禁止根据墙线、图像深浅推断承重或给出拆墙指令。"""
    clean=dict(targets=[z.FOCUS[k] for k in settings['targets']],compare=settings['compare'],retain_shell=True)
    if settings.get('frozen'):
        task+='\n仅作诊断，按已知原位输入，不得擅自改变位置或添加无依据的现状家具。'
    return task,dict(payload,remodel=clean)


def configure(brief,settings,raw,options,evidence):
    """Keep the local wall records and the raw solver restrictions out of all prompts."""
    info=deepcopy(settings)
    if info['compare'] and len(options)>1:
        # Extra layouts remain subject to normal review. Do not overwrite a submitted alternative.
        info['notes'].append('已收到多套试排，保留提交结果，按实际分区变化比较。')
    locked=_locks(brief,raw)
    info['pinned_poses']=sorted(x for x in locked if isinstance(x,str))
    for seed in raw:
        for key in ('placements','unplaced_items','furniture_program_candidates'):
            for p in seed.get(key) or []:
                if p.get('room_id') or p.get('auto_room') is not True or p.get('locked'):
                    locked.add(p.get('id'))
        for path in seed.get('circulation') or []:
            if any(path.get(k) for k in ('fixed','polyline','end_mm','to_room')):
                locked.add(path.get('to_item_room'))
    info['pinned']=sorted(x for x in locked if isinstance(x,str))
    if isinstance(evidence,list):
        info['evidence']=deepcopy(evidence)
    for layout in options:
        if 'elder' in info['targets']:
            layout['design_basis']['elder_access']=True
    brief['_remodel']=info


def fixed_rooms(brief,layout):
    info=brief.get('_remodel')
    if not info:
        return set()
    keep=set(info.get('pinned',[]))
    items=layout.get('placements',[])
    if info.get('keep_rooms'):
        return {p['id'] for p in items}
    groups={p['group_id'] for p in items if p.get('group_id') and p['id'] in keep}
    return keep|{p['id'] for p in items if p.get('group_id') in groups}


def _group(p):
    return ('group',p['group_id']) if p.get('group_id') else ('item',p['id'])


def _map(layout):
    return {p['id']:dict(room=p.get('room_id'),group=list(_group(p)),category=p.get('category'),resident=p.get('resident'))
            for p in layout.get('placements',[])}


def delta(info,layout):
    original=info['baseline']
    current=_map(layout)
    if (not original or original.keys()!=current.keys()
            or any(current[k]['group']!=v['group'] or current[k]['category']!=v['category'] or current[k]['resident']!=v['resident']
                   or not v['room'] or not current[k]['room'] for k,v in original.items())):
        return '待核',['清单、家庭归属或分区依据不一致，无法与首套逐组比对。']
    changes={}
    for p in layout['placements']:
        before=original[p['id']]['room']
        if before==p['room_id']:
            continue
        verb=z.NAMES.get(z._role(p,info['targets']),p['category'])
        group=_group(p)
        if group not in changes:
            label='家具组' if group[0]=='group' else ('普通床位' if verb=='睡眠' else verb)
            changes[group]=f"{label} {group[1]}　{before} → {p['room_id']}"
    return TIERS[min(2,len(changes))],list(changes.values()) or ['保留首套试排的功能分区，核对家具使用和到位路线。']


def _diagnose(q,targets):
    from .household import diagnose
    return diagnose(q,targets)


def _stats(q):
    return (q.get('scene_review') or {}).get('after',{}),(q.get('use_review') or {}).get('after',{})


def _loss(before,after,targets):
    if after.get('coverage',0)+1e-8<before.get('coverage',0):
        return '家庭需求证据减少'
    a,b=before['metrics'],after['metrics']
    for k in ('study','work'):
        if k in targets and a.get(k) is True and b.get(k) is not True:
            return z.FOCUS[k]+'未保留'
    if 'elder' in targets and a.get('elder_mm') is not None:
        if b.get('elder_mm') is None or b['elder_mm']>a['elder_mm']:
            return '长辈到床侧的实际路线未保持'
    if 'quiet' in targets and a.get('sleep_crossings') is not None:
        if b.get('sleep_crossings') is None or b['sleep_crossings']>a['sleep_crossings']:
            return '新增睡眠区穿行或缺少路径'
    return ''


def _reject(base,trial,original,diagnosis,targets):
    if trial.get('validation',{}).get('hard_conflicts'):
        return '几何、使用侧或必选任务未通过'
    for k in ('envelope','rooms','connections','base_revision','constraints','planning_requirements','cards','zones'):
        if base.get(k)!=trial.get(k):
            return '原图结构或约束出现变化'
    old={p['id']:p for p in base['placements']}
    for p in trial['placements']:
        prior=old[p['id']]
        if any(prior.get(k)!=p.get(k) for k in ('category','size_mm','pullback_mm','group_id','resident','use_space')):
            return '家具规格或绑定关系有变化'
        if prior.get('fixed_rotation') and prior.get('rotation_deg',0)%360!=p.get('rotation_deg',0)%360:
            return '固定角度发生变化'
    def usable(q):
        return {(r['id'],tuple(r['sides'])) for r in q.get('use_review',{}).get('checks',[]) if r['status']=='pass'}
    if not usable(base)<=usable(trial):
        return '已通过的家具使用要求退步'
    def conflicts(q):
        return {r['id'] for r in q.get('scene_review',{}).get('checks',[]) if r['status'] in ('conflict','unknown')}
    if not conflicts(trial)<=conflicts(base):
        return '增加双人冲突或待核场景'
    return _loss(original,diagnosis,targets)


def _rank(q,diagnosis):
    scene,use=_stats(q)
    return (diagnosis.get('score') or 0, -use.get('risks',0),scene.get('clear',0),
            -(diagnosis['metrics'].get('elder_mm') or 0),q['validation']['soft_scores']['s_geom_total'])


def _priority(pattern,targets,previous):
    key,_,gains,pieces=pattern
    # Later rounds use the verified earlier result, not the name of a strategy.
    metrics=previous['metrics']
    unmet={'study','work'} & {k for k in metrics if metrics[k] is False}
    if metrics.get('elder_mm') is not None:
        unmet.add('elder')
    if metrics.get('sleep_crossings'):
        unmet.add('quiet')
    salient=sum(1 for k in gains if k in unmet)
    order=sum(len(targets)-targets.index(k) for k in gains)
    return (salient,order,int('elder' in gains),key,-len(pieces))


def extend(brief,options,review):
    """Reach one additional tier at a time, retaining the first plan as a control."""
    info=brief.get('_remodel')
    if not info:
        return options
    base=options[0]
    info.update(baseline=_map(base),base_revision=base.get('base_revision'),baseline_id=base['meta']['candidate_id'])
    notes=info['notes']
    notes.append('改动相对首套家具试排计算。三档均保留原图结构，隔墙模拟单独列示。')
    if not info['compare']:
        notes.append('按任务保留分区或仅分析单套，未追加跨房调整。')
        return options
    if len(options)>=3:
        return options
    if (not base.get('rooms') or not base.get('placements') or len(base['placements'])>60
            or not _validated(base) or base.get('validation',{}).get('hard_conflicts')):
        notes.append('基础方案未满足分区搜索条件，先保留原有校审流程。')
        return options
    targets=info['targets']
    try:
        zones=dict(rooms=z.survey(base),targets=targets,checks=0)
        groups,rooms=z._eligible_groups(brief,base,[],zones)
        pinned=set(info['pinned'])|alternatives.locked_ids(brief,base)
        groups=[(g,choices) for g,choices in groups if all(
            p['id'] not in pinned and p.get('solver_room') is True for p in g)]
        if not groups:
            notes.append('没有授权换房且能完整移动的家具组，未生成重复方案。')
            return options
        patterns=z._patterns(base,groups,zones)
        info.update(patterns=zones['checks'],fits=0,reviews=0)
        if not patterns:
            notes.append('检查范围内没有兼顾现有约束、能改善目标的分区。')
            return options
        control=review(deepcopy(base))
        original=previous=_diagnose(control,targets)
        known={delta(info,q)[0] for q in options}
        seen={alternative_key(q) for q in options}
        for index in range(1,info.get('max_tier',2)+1):
            tier=TIERS[index]
            if len(options)>=3 or tier in known:
                continue
            queue=[v for v in patterns if min(len(v[3]),2)==index]
            queue.sort(key=lambda v:_priority(v,targets,previous),reverse=True)
            if not queue:
                notes.append(tier+'没有满足条件的不同分区。')
                continue
            info['rounds']+=1
            best=None
            reviewed=0
            for _,_,gains,pieces in queue[:z.MAX_FITS//2]:
                if reviewed>=MAX_PER_TIER:
                    break
                attempt=dict(tier=tier,focus=[z.FOCUS[k] for k in gains],changes=[
                    dict(ids=[p['id'] for p in g],room=rid) for g,rid in pieces])
                info['attempts'].append(attempt)
                info['fits']+=1
                candidate=z._arrange(base,pieces,rooms,gains[0])
                if not candidate or not _validated(candidate):
                    attempt['reason']='家具落位、通行或几何检查未通过'
                    continue
                if alternative_key(candidate) in seen:
                    attempt['reason']='与现有布置重复'
                    continue
                reviewed+=1
                info['reviews']+=1
                candidate['meta']['candidate_id']='C'+str(max(int(c['meta']['candidate_id'][1:]) for c in options)+1)
                tested=review(deepcopy(candidate))
                if tested['validation']['hard_conflicts']:
                    attempt['reason']='几何、使用侧或必选任务未通过'
                    continue
                diagnosis=_diagnose(tested,targets)
                reason=_reject(control,tested,original,diagnosis,targets)
                if not reason and index==2:
                    reason=_loss(previous,diagnosis,targets)
                if 'elder' in gains and not reason:
                    old=original['metrics'].get('elder_mm')
                    new=diagnosis['metrics'].get('elder_mm')
                    if old is None or new is None or new>=old:
                        reason='仅房间落点更近，实际到床侧未证实缩短'
                attempt.update(score=diagnosis.get('score'),elder_mm=diagnosis['metrics'].get('elder_mm'),
                               reason=reason or '可比候选')
                if reason or alternative_key(tested) in seen:
                    continue
                rank=_rank(tested,diagnosis)
                if not best or rank>best[0]:
                    best=(rank,candidate,diagnosis,attempt,alternative_key(tested))
            if best:
                _,winner,previous,record,key=best
                record['accepted']=True
                record['candidate']=winner['meta']['candidate_id']
                options.append(winner)
                seen.update((key,alternative_key(winner)))
                notes.append(tier+'保留 '+record['candidate']+'，完成几何、操作和双人动线复测。')
            else:
                notes.append(tier+'在搜索范围内没有通过复测的候选。')
        if zones['checks']>=z.MAX_MAPS or info['reviews']>=MAX_PER_TIER:
            notes.append('按有限数量的组合试排，仅比较已实际测算的结果。')
    except ERRORS as exc:
        notes.append('现有分区信息不足，保留已完成的方案。'+type(exc).__name__)
    return options


def score(info,passed):
    """Use comparable evidence only. Reserve 10 points from geometry for the household."""
    if any(delta(info,row['layout'])[0]=='待核' for row in passed):
        return
    diagnoses=[_diagnose(row['layout'],info['targets']) for row in passed]
    if any(d['score'] is None for d in diagnoses):
        return
    for row,d in zip(passed,diagnoses):
        row['household_score']=d['score']
        row['household_weight']=WEIGHT
        geom=row['report']['soft_scores']['s_geom_total']
        row['total']+=WEIGHT*(d['score']-geom)


def comparison(info,layouts):
    rows=[]
    for q in layouts:
        tier,changes=delta(info,q)
        name=q['meta']['candidate_id']
        diag=_diagnose(q,info['targets'])
        scene,use=_stats(q)
        issues=len(q.get('validation',{}).get('hard_conflicts',[]))
        rows.append(dict(candidate=name,selected=False,tier=tier,changes=changes,issues=issues,
                         scenes=scene,use=use,total=None,**diag))
    base=next((r for r in rows if r['candidate']==info['baseline_id']),None)
    original=base['metrics'].get('elder_mm') if base and base['tier']!='待核' else None
    for row in rows:
        distance=row['metrics'].get('elder_mm')
        if distance is not None and original is not None and row['tier']!='待核':
            row['elder_delta_mm']=distance-original
    return dict(rows=rows,targets=[z.FOCUS[k] for k in info['targets']],notes=list(info['notes']),
                baseline_id=info['baseline_id'],rounds=info['rounds'],combinations=info.get('patterns',0),
                fits=info.get('fits',0),reviews=info.get('reviews',0))


def _tradeoffs(rows):
    selected=next((r for r in rows if r['selected'] and r['total'] is not None),None)
    peers=[r for r in rows if not r['selected'] and r['total'] is not None]
    if not peers or not selected:
        return []
    runner=max(peers,key=lambda r:r['total'])
    lead=round(selected['total']-runner['total'],2)
    message=(f"{selected['candidate']} 比 {runner['candidate']} 高 {lead:g} 分" if lead else
             f"{selected['candidate']} 与 {runner['candidate']} 显示分数相同")
    if all('geometry' in r for r in (selected,runner)):
        message+=f"，两套几何分分别为 {selected['geometry']:g} 和 {runner['geometry']:g}"
    notes=[message+'。']
    if selected['tier']!='待核' and selected['metrics'].get('elder_mm') is not None:
        dist=selected['metrics']['elder_mm']
        shorter=[r for r in peers if r['tier']!='待核' and r['metrics'].get('elder_mm') is not None
                 and r['metrics']['elder_mm']<dist]
        if shorter:
            alt=min(shorter,key=lambda r:r['metrics']['elder_mm'])
            notes.append(f"如优先考虑长辈步行，{alt['candidate']} 从入口到床侧可再少走约 {dist-alt['metrics']['elder_mm']} mm。")
    return notes


def summary(brief,selected,pool):
    """The separate partition copy cannot reach the locked layout or drawing tools."""
    import layout_validator as lv
    from .partition_study import study
    info=brief['_remodel']
    key=selected['meta']['candidate_id']
    layouts=[selected if r['layout']['meta']['candidate_id']==key else r['layout'] for r in pool]
    report=comparison(info,layouts)
    for row,entry,q in zip(report['rows'],pool,layouts):
        row['selected']=row['candidate']==key
        if not row['issues'] and 'total' in entry and lv.exact_layout_hash(q)==lv.exact_layout_hash(entry['layout']):
            row['total']=round(entry['total'],2)
            row['geometry']=entry['report']['soft_scores']['s_geom_total']
            routes={}
            for c in q.get('use_review',{}).get('checks',[]):
                pts=c.get('route',{}).get('polyline') or []
                lengths=row['metrics'].get('elder_paths',{})
                if (c['id'] in lengths and c['status']=='pass' and len(pts)>1 and
                        round(sum(math.dist(a,b) for a,b in zip(pts,pts[1:])))==lengths[c['id']]):
                    routes[c['id']]=dict(id=c['id'],polyline=deepcopy(pts))
            row['elder_routes']=list(routes.values())
    report['tradeoffs']=_tradeoffs(report['rows'])
    check=deepcopy(selected)
    source=brief.get('parsed_layout',{}).get('meta',{}).get('source_sha256') or (brief.get('_scan') or {}).get('source_sha256')
    if source:
        check['meta']['source_sha256']=source
    report['partition']=study(check,evidence=info.get('evidence'),
                              enabled=info['wall_study'] and not check.get('validation',{}).get('hard_conflicts'))
    return report
