"""A single targeted, reversible comparison of compatible furniture groups."""
from copy import deepcopy
from types import SimpleNamespace

from design_research import plan_variants, plan_metrics, optimization
from .plan_selection import _cap, _common, _score, LABELS
from house_bridge import review


def _edits(brief,base,donor):
    # Match the exact same programme; never transfer labels, requirements or evidence.
    if any(base.get(k)!=donor.get(k) for k in ('base_revision','envelope','rooms','connections')):
        return
    peer={p['id']:p for p in donor['placements']}
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    groups=list(plan_variants._groups(brief,base,text))
    attrs=('category','size_mm','room_id','group_id','rotation_deg','front_axis','resident','pullback_mm')
    for rid,kind,anchor,items,_ in groups:
        if any(p['id'] not in peer or any(p.get(k)!=peer[p['id']].get(k) for k in attrs) for p in items):
            continue
        edits={p['id']:dict(origin_mm=deepcopy(peer[p['id']]['origin_mm'])) for p in items
               if p['origin_mm']!=peer[p['id']]['origin_mm']}
        if not edits:
            continue
        # Do not break a study/bed swap, a dining set or the original pose of a locked partner.
        if len(items)>1:
            old={p['id']:p['origin_mm'] for p in items}
            shifts={tuple(round(a-b,2) for a,b in zip(peer[key]['origin_mm'],xy)) for key,xy in old.items()}
            if len(shifts)!=1:
                continue
        yield rid,edits


def refine(brief,layouts,log):
    """Keep the reference. Try at most two local checks, never a new model call."""
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if len(layouts)<2 or _cap(brief)==0 or not plan_variants._permitted(brief,text):
        return {}
    eligible=[(i,q) for i,q in enumerate(layouts) if q.get('use_review') and
              not q['validation']['hard_conflicts'] and not q.get('unresolved_routes')
              and not q.get('unplaced_items') and len(q['placements'])<=60]
    if len(eligible)<2:
        return {}
    measured={i:dict(metrics=plan_metrics.measure(q,brief)) for i,q in eligible}
    common=_common(list(measured.values()),brief)
    tasks=[]
    for i,q in eligible:
        if i==0:
            continue
        for j,_ in eligible:
            for k,w in common.items():
                gap=measured[j]['metrics'][k]['score']-measured[i]['metrics'][k]['score']
                if gap>=1:
                    tasks.append((gap*w,i,j,k))
    attempts=0
    notes={}
    seen=set()
    for _,i,j,k in sorted(tasks,reverse=True):
        q,donor=layouts[i],layouts[j]
        name,source=(x['meta']['candidate_id'] for x in (q,donor))
        session=SimpleNamespace(brief=brief,locked_layout=q)
        # Prioritize the measured gain in a specific room before spending a full review.
        options=list(_edits(brief,q,donor))
        if k=='space':
            def areas(index):
                rows=measured[index]['metrics']['space']['metrics'].get('rooms',[])
                return {row['room_id']:row['free_m2'] for row in rows}
            current,other=areas(i),areas(j)
            gains={key:other[key]-current[key] for key in other.keys() & current.keys()}
            options=[pair for pair in options if gains.get(pair[0],0)>0]
            options.sort(key=lambda pair:-gains[pair[0]])
        for rid,edits in options:
            if attempts>=2:
                return notes
            key=(i,j,tuple(sorted(edits)))
            if key in seen:
                continue
            seen.add(key)
            trial=dict(q,placements=[dict(p,**edits.get(p['id'],{})) for p in q['placements']])
            if any(not plan_variants.distinct(trial,layouts[r]) for r,_ in eligible if r!=i):
                continue
            attempts+=1
            room=next((r.get('name') or rid for r in q['rooms'] if r['id']==rid),rid)
            start=f'{name} 参考 {source} 调整{room}的 '+'、'.join(edits)+'。'
            log(start)
            notes[name]=start+'复查未取得无损改善，保留原案。'
            try:
                checked=review.check(session,edits)
            except ValueError:
                continue
            if optimization._preserve(q,checked,brief):
                continue
            new=dict(metrics=plan_metrics.measure(checked,brief))
            old=measured[i]
            if any(new['metrics'][d]['score'] is None or
                   new['metrics'][d]['score']<old['metrics'][d]['score'] for d in common):
                continue
            first,last=(m['metrics'][k]['score'] for m in (old,new))
            if last<=first or _score(new,common)<=_score(old,common):
                continue
            notes[name]=start+f'复核后{LABELS[k]}从 {first:g} 提升至 {last:g} 分，采用新版。'
            checked.setdefault('allocation_notes',[]).extend(
                n for n in q.get('allocation_notes',[]) if isinstance(n,str) and '已在候选方案中调整' in n)
            checked['allocation_notes'].append(notes[name])
            layouts[i]=checked
            log(notes[name])
            return notes
    return notes
