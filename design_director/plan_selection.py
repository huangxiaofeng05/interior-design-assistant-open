"""Evidence for residential choices. Only reviewed, complete candidates can compete."""
from copy import deepcopy
from collections import Counter
import re

import layout_validator as lv
from . import fingerprint

LABELS = dict(comfort='舒适度', space='空间利用', storage='收纳', daylight='采光', circulation='动线')
SHARE = .25


def _cap(brief):
    from design_research import remodel
    route=brief.get('_dispatch') or {}
    study=(brief.get('research') or {}).get('concepts') or {}
    if (not (brief.get('base_audit') or {}).get('ready') or brief.get('_remodel')
            or route.get('freeze') or study.get('single') or study.get('fixed')
            or (brief.get('_optimization') or {}).get('frozen')):
        return 0
    for line in [*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]:
        if re.search(remodel.SINGLE+'|'+remodel.FREEZE+'|(?:取消|不要|不做|无需|不需要|不出|不用)(?:多套|多方案|备选|对比|比选|重排)',line):
            return 0
        if re.search('(?:两|二|2)套(?:方案|平面|布置|布局|户型)?',line):
            return 2
        if re.search('(?:三|3)套|多套|多方案|方案比选',line):
            return 3
    return None


def prepare(s,layouts,log):
    from design_research.plan_variants import variants, distinct
    cap=_cap(s.brief)
    if cap==0 or not layouts or not any(q.get('rooms') and q.get('placements') for q in layouts):
        return layouts
    if any(q.get('validation',{}).get('hard_conflicts') or q.get('unplaced_items')
           or q.get('unresolved_routes') for q in layouts):
        # Keep invalid drafts in the mandatory repair loop before combining similar layouts.
        return layouts
    if cap is None and len(layouts)>=2 and all(distinct(q,p) for i,q in enumerate(layouts) for p in layouts[:i]):
        return layouts
    result=variants(s.brief,layouts,limit=cap or 3)
    log(f'检查 {len(layouts)} 套原案的分区、家具和朝向，保留与增补后共 {len(result)} 套。')
    return result


def _common(rows,brief):
    from design_research.plan_metrics import weights
    active={k:v for k,v in weights(brief).items() if v>0 and rows and
            all(r['metrics'][k]['score'] is not None for r in rows)}
    total=sum(active.values())
    return {k:v/total for k,v in active.items()}


def _score(row,w):
    if not w:
        return None
    return round(sum(row['metrics'][k]['score']*weight for k,weight in w.items()),2)


def _name(row):
    return row['layout']['meta']['candidate_id']


def _changes(reference,row):
    """Compare like-for-like only. The reference is draft one, not built work."""
    base={p['id']:p for p in reference['layout']['placements']}
    items=row['layout']['placements']
    if len(items)!=len(base) or any(p['id'] not in base or p['category']!=base[p['id']]['category'] for p in items):
        return None
    keys=('room_id','origin_mm','size_mm','rotation_deg','front_axis')
    return [p['id'] for p in items if any(p.get(k)!=base[p['id']].get(k) for k in keys)]


def break_tie(pool,chosen):
    if 'spatial_weight' not in chosen or 'household_weight' in chosen:
        return chosen
    ties=[r for r in pool if r.get('total')==chosen['total']]
    if len(ties)<2:
        return chosen
    if chosen['notes'][0].startswith('综合分相同，按任务偏好'):
        chosen['tie_reason']=chosen['notes'][0].split('。')[0]+'。'
        return chosen
    from .day_repair import prefer_tied
    from .motion_review import prefer_tied as motion_preference
    preferred=motion_preference(ties)
    if preferred:
        return preferred
    preferred=prefer_tied(ties)
    if preferred:
        return preferred
    from .home_review import prefer_tied as home_preference
    preferred=home_preference(ties)
    if preferred:
        return preferred
    changes=[_changes(pool[0],r) for r in ties]
    if all(items is not None for items in changes) and len({len(items) for items in changes})>1:
        best=min(range(len(ties)),key=lambda i:len(changes[i]))
        chosen=ties[best]
        chosen['tie_reason']=f'最高分并列，相对首案调整的家具较少，共 {len(changes[best])} 件。'
    else:
        chosen['tie_reason']='最高分并列，按原候选顺序推荐。'
    from .home_review import tie_note
    chosen['tie_reason']+=tie_note(ties,chosen)
    return chosen


def _issue(row):
    errors=row['report'].get('hard_conflicts',[])
    if errors:
        return '需返修。'+str(errors[0].get('hint') or errors[0].get('code'))[:150]
    return ''


def _repair(brief,row):
    name=_name(row)
    repairs=[r for r in brief.get('_repairs',[]) if r.get('candidate_id')==name]
    text=[]
    if repairs:
        codes=list(dict.fromkeys(c for r in repairs for c in r.get('codes',[])))
        text.append(f'退回 {len(repairs)} 轮，涉及 {len(codes)} 类问题。')
    text.extend(line for line in row['layout'].get('allocation_notes',[]) if isinstance(line,str) and '已在候选方案中调整' in line)
    if row.get('spatial_revision'):
        text.append(row['spatial_revision'])
    if row.get('repair_error'):
        text.append('返修未采用。'+row['repair_error'][:90])
    return ''.join(text)


def _describe(row, reference, common):
    if _issue(row):
        return _issue(row)
    if row.get('duplicate_of'):
        return '与 '+row['duplicate_of']+' 的最终摆位相近，合并为同一方向。'
    if not reference or not common:
        return (row.get('notes') or ['缺少同口径对照。'])[0]
    delta={k:row['metrics'][k]['score']-reference['metrics'][k]['score'] for k in common}
    high=max(delta,key=delta.get)
    low=min(delta,key=delta.get)
    parts=[]
    if delta[high]>.01:
        parts.append(f'{LABELS[high]}高 {delta[high]:.1f} 分')
    if delta[low]<-.01:
        parts.append(f'{LABELS[low]}低 {-delta[low]:.1f} 分')
    return '与 '+_name(reference)+' 相比，'+('，'.join(parts) or '可比指标持平')+'。'


def rank(session, pool, passed):
    """Use common inputs only. Hard failures never set weights or compete."""
    brief=session.brief
    if (not session.director or not (brief.get('base_audit') or {}).get('ready')
            or not any(r['layout'].get('rooms') for r in pool)
            or brief.get('_designer_receipt')
            or len(pool)<2 and _cap(brief) not in (2,3)):
        return None
    from design_research import plan_metrics,plan_variants
    for row in pool:
        row.pop('duplicate_of',None)
        row['metrics']=plan_metrics.measure(row['layout'],brief)
    w=_common(passed,brief)
    usable=len(w)>=2 and len(passed)>=2
    baseline={id(r):r['total'] for r in passed}
    for row in passed:
        spatial=_score(row,w)
        if usable:
            geometry=row['report']['soft_scores']['s_geom_total']
            row.update(spatial_score=spatial,spatial_weight=SHARE)
            row['total']+=SHARE*(spatial-geometry)
    distinct=[]
    for row in sorted(passed,key=lambda r:-r['total']):
        match=next((r for r in distinct if not plan_variants.distinct(r['layout'],row['layout'])),None)
        if match and not brief.get('_remodel'):
            row['duplicate_of']=_name(match)
            row.pop('total')
        else:
            distinct.append(row)
    if usable and len(distinct)<2:
        for row in passed:
            row.pop('spatial_weight',None)
            row.pop('spatial_score',None)
            if 'total' in row:
                row['total']=baseline[id(row)]
    return w


def record(session,chosen,pool,w):
    director=session.director
    if not director:
        return
    director.pop('plan_comparison',None)
    if w is None:
        return
    eligible=sorted([r for r in pool if 'total' in r],key=lambda r:-r['total'])
    rows=[]
    runner=next((r for r in eligible if r is not chosen),None)
    for r in pool:
        ok='total' in r
        changes=_changes(pool[0],r)
        delta=('相对首案调整 '+'、'.join(changes[:7])+('等' if len(changes)>7 else '')+'。') if changes else ''
        rows.append(dict(id=_name(r),eligible=ok,total=round(r['total'],2) if ok else None,
                         score=_score(r,w) if ok else None,metrics=r['metrics'],
                         reason=delta+_describe(r,runner if r is chosen else chosen,w),
                         repair=_repair(session.brief,r),layout_hash=lv.exact_layout_hash(r['layout'])))
    message=f'共核对 {len(rows)} 套，{len(eligible)} 套独立方案可选。'
    if eligible:
        message+='推荐 '+_name(chosen)+'。'+chosen.get('tie_reason','')
        causes=Counter(c['reason'] for c in chosen['layout'].get('scene_review',{}).get('checks',[])
                       if c.get('status')=='conflict' and c.get('reason'))
        for reason,count in causes.most_common(2):
            if count>1:
                message+=f'{count} 项场景冲突指向同一原因，{reason}。'
    else:
        message+='仍有硬性冲突，待调整。'
    if len(eligible)==1:
        message+='仅一套可选，不作多案优劣推断。'
    if 'spatial_weight' in chosen:
        message+='空间评价占综合分的 25%。'
    else:
        message+='可比证据不足，沿用原评分。'
    missing=[v for k,v in LABELS.items() if k not in w]
    if missing:
        message+='未参与比较的维度有'+'、'.join(missing)+'。'
    director['plan_comparison']=dict(selected=_name(chosen) if eligible else '',summary=message,
        weights={k:round(100*w.get(k,0),2) for k in LABELS},rows=rows,
        layout_hash=session.locked_layout_hash)


def for_workbench(session):
    """Render from the specific pool snapshot without storing images inside decisions."""
    from use_diagram import uri
    data=(session.director or {}).get('plan_comparison')
    decision=(session.director or {}).get('decision') or {}
    if not data or not decision.get('comparison_hash') or fingerprint(data)!=decision['comparison_hash']:
        return None
    if data['layout_hash']!=session.locked_layout_hash:
        return None
    pool={_name(row):row['layout'] for row in session.brief.get('_pool',[])}
    out=deepcopy(data)
    for row in out['rows']:
        q=pool.get(row['id'])
        if not q or lv.exact_layout_hash(q)!=row['layout_hash']:
            return None
        if q.get('envelope',{}).get('boundary_polygon'):
            diagram=q if q.get('use_review') else dict(q,use_review=dict(checks=[]))
            row['preview']=uri(diagram,scene=True)
    return out
