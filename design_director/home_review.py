"""Recheck the whole dwelling after linked furniture trials and before approval."""
from copy import deepcopy
from itertools import islice
from types import SimpleNamespace
import re

import layout_validator as lv
from design_research import day_scenes, home_routes, plan_metrics
from house_bridge import review
from . import day_repair, fingerprint

MAX_TRIALS=3


def _measurements(brief):
    """Only accept an explicit, standalone dimension record in the user's brief."""
    if brief.get('study_pairs') is not None:
        return brief['study_pairs']
    values={}
    entry=(r'书桌椅\s*([\w-]+)\s*[/／]\s*([\w-]+)\s+'
           r'椅向\s*([+-][xXyY])\s+退椅\s*(\d+(?:\.\d+)?)\s*(?:毫米|mm)\s+'
           r'就座\s*(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*(?:毫米|mm)')
    for text in [brief.get('text',''),*brief.get('feedback_constraints',[])]:
        for part in re.split('[。；;\n]',text):
            match=re.fullmatch(entry,part.strip(),re.I)
            if match:
                desk,chair,axis,pull,w,d=match.groups()
                values[desk]=dict(desk_id=desk,chair_id=chair,chair_front_axis=axis.lower(),
                                  pullback_mm=float(pull),seated_width_mm=float(w),seated_depth_mm=float(d))
            elif match:=re.fullmatch(r'撤销书桌椅\s*([\w-]+)',part.strip()):
                values.pop(match.group(1),None)
    return list(values.values())


def _evidence(brief,q):
    from design_research import study_pair
    counts=deepcopy((q.get('scene_review') or {}).get('after',{}))
    return dict(id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),
                study=study_pair.review(dict(study_pairs=_measurements(brief)),q),household=home_routes.review(q),
                before=counts,after=counts.copy(),trials=[],summary='按当前家具位置复核。')


def _delays(record):
    # Do not reward missing actors or substituting a different scenario.
    result={}
    for c in record['household']['checks']:
        if c['mode']=='unknown':
            return None
        key=tuple((p['start'],p['end'],p['diameter_mm'],p['speed_mm_s']) for p in c['actors'])
        plan=c.get('planned')
        result[key]=(int(not plan),max(plan['delay_s']) if plan else 0,sum(plan['delay_s']) if plan else 0)
    return result or None


def _dominates(a,b):
    return (a and b and a.keys()==b.keys() and all(a[k]<=b[k] for k in a)
            and any(a[k]<b[k] for k in a))


def prefer_tied(ties):
    """Apply only on strict dominance across the same fully evaluated trips."""
    if len(ties)<2:
        return
    reports=[]
    for r in ties:
        info=r.get('home_review')
        if (not info or info['layout_hash']!=lv.exact_layout_hash(r['layout'])
                or info['id']!=r['layout']['meta']['candidate_id']):
            return
        reports.append(_delays(info))
    for i,report in enumerate(reports):
        if all(_dominates(report,other) for j,other in enumerate(reports) if j!=i):
            row=ties[i]
            # With comparable routes, shorter waits cannot buy a loss of chair clearance.
            seats=[{tuple(c['items']):c for c in r['home_review']['study']['checks']} for r in ties]
            for j,peer in enumerate(seats):
                if peer.keys()!=seats[i].keys():
                    return
                for key,c in peer.items():
                    own=seats[i][key]
                    if own['status']=='risk' and c['status']!='risk':
                        return
                    x,y=own.get('actual_mm'),c.get('actual_mm')
                    if y is not None and (x is None or x<y and own['status']!='pass'):
                        return
            n=sum(not cost[0] for cost in report.values())
            row['tie_reason']=(f'最高分并列。三人同行的 {len(report)} 组试算中有 {n} 组可安排，'
                               '各组的可行性或错峰等待优于或持平于其他同分方案。')
            return row


def _preserve(old,new,before,after):
    prior,now=day_repair._checks(old),day_repair._checks(new)
    if set(prior)!=set(now):
        return None,'全天场景的核查范围改变。'
    # Protect the later arrival of the third person even when a pairwise test passes.
    a,b=_delays(before),_delays(after)
    if a and (not b or a.keys()!=b.keys() or any(b[k]>a[k] for k in a)):
        return None,'三人出行的错峰条件变差或缺少复核依据。'
    index=lambda record:{tuple(c['items']):c for c in record['study']['checks']}
    first,last=index(before),index(after)
    if first.keys()!=last.keys() or any(last[k]['status'] not in ('pass',s['status']) for k,s in first.items()):
        return None,'书桌与书椅的使用条件改变或无法复核。'
    for k,s in first.items():
        limit=s.get('actual_mm')
        if limit is not None and (last[k].get('actual_mm') is None or last[k]['actual_mm']<limit):
            return None,'原有退椅空间缩小或无法复测。'
    return True,''


def _gains(old,new,before,after):
    ok,reason=_preserve(old,new,before,after)
    if not ok:
        return None,reason
    prior,now=day_repair._checks(old),day_repair._checks(new)
    for k,x in prior.items():
        y=now[k]
        if (x['actual_mm'] is not None and x['target_mm'] and y.get('actual_mm') is not None
                and y['actual_mm']>x['actual_mm'] and x['status']=='risk'):
            reason=day_repair._gain(old,new,k)
            if reason:
                return None,reason
            n=y['actual_mm']
            gap=y['target_mm']-n
            result=f"距试算目标仍差 {gap:.1f} mm。" if gap>0 else '已达试算目标。'
            return (new['score'],n-x['actual_mm']),(
                f"{x['title']}由 {x['actual_mm']:g} 增至 {n:g} mm，"+result)
    return None,'已测薄弱位置没有改善，保留现状。'


def _run(brief,q,daily,peers,report):
    from design_research import home_moves
    if day_repair._skip(brief,q,daily):
        return q,report
    session=SimpleNamespace(brief=brief,locked_layout=q)
    base=None
    best=None
    for option in islice(home_moves.proposals(brief,q),MAX_TRIALS):
        edits=option['edits']
        trial=dict(title=option['title'],goal=option['goal'],items=list(edits),status='rejected')
        report['trials'].append(trial)
        if day_repair._bound(brief,q).intersection(edits):
            trial['reason']='保留锁定家具和机电关联物件。'
            continue
        try:
            candidate=review.check(session,edits)
        except ValueError as exc:
            trial['reason']=str(exc)[:160]
            continue
        if base is None:
            base=plan_metrics.measure(q,brief)
        reason=day_repair._guard(q,candidate,brief,peers,base)
        if reason:
            trial['reason']=reason
            continue
        new=day_scenes.review(brief,candidate)
        info=_evidence(brief,candidate)
        gain,why=_gains(daily,new,report,info)
        if gain is None:
            trial['reason']=why
            continue
        trial['reason']='有改善，另一个试排的综合取舍更好。'
        metrics=plan_metrics.measure(candidate,brief)
        weights=plan_metrics.weights(brief)
        delta=sum((metrics[k]['score']-v['score']) * weights[k]
                  for k,v in base.items() if v['score'] is not None)
        rank=(*gain,round(delta,5),-len(edits))
        if best is None or rank>best[0]:
            best=rank,candidate,info,trial,why,new
    if best is None:
        if report['trials']:
            report['summary']='已复核联动调整，保留原摆位。'
        return q,report
    _,t,info,trial,why,new=best
    trial.update(status='adopted',reason=why)
    info.update(trials=report['trials'],before=report['before'],summary=trial['title']+'。'+why)
    lookup={p['id']:p for p in t['placements']}
    moves=[]
    for p in q['placements']:
        if p['id'] in trial['items']:
            other=lookup[p['id']]
            moves.append(dict(id=p['id'],reason=why,before_mm=p['origin_mm'],after_mm=other['origin_mm'],
                              before_angle=p.get('rotation_deg',0),after_angle=other.get('rotation_deg',0)))
    for field in ('use_review','scene_review'):
        if q.get(field) and t.get(field):
            prior=q[field]
            t[field].update(before=prior['before'],initial=prior.get('initial') or prior['checks'])
    t['use_review']['moves']=q['use_review'].get('moves',[])+moves
    if t.get('scene_review'):
        t['scene_review']['transfer']=q['scene_review'].get('transfer')
    t['allocation_notes']=[*q.get('allocation_notes',[]),'已在候选方案中调整 '+info['summary']]
    info['layout_hash']=lv.exact_layout_hash(t)
    return t,info


def _update_daily(q,prior,info,brief):
    revised=day_scenes.review(brief,q)
    rep=deepcopy(prior['repair'])
    rep['reason']+=info['summary']
    rep['after_score']=revised['score']
    if rep.get('after_check'):
        key=rep['after_check']['id']
        rep['after_check']=next(c for c in day_repair._checks(revised).values() if c['id']==key)
    return dict(revised,id=info['id'],layout_hash=lv.exact_layout_hash(q),repair=rep)


def refine(brief,layouts,daily,log):
    records={}
    for i,q in enumerate(layouts):
        if not day_repair._ready(q):
            continue
        info=_evidence(brief,q)
        ident=info['id']
        if ident in daily:
            peers=[v for v in layouts if v is not q and day_repair._ready(v)]
            layouts[i],info=_run(brief,q,daily[ident],peers,info)
            if layouts[i] is not q:
                daily[ident]=_update_daily(layouts[i],daily[ident],info,brief)
        records[ident]=info
        log(ident+' '+info['summary']+info['household']['summary'])
    return records


def tie_note(ties,chosen):
    if len(ties)!=2 or not all(r.get('home_review') for r in ties):
        return ''
    peer=next(r for r in ties if r is not chosen)
    a,b=(row['home_review'] for row in (chosen,peer))
    if not _dominates(_delays(b),_delays(a)):
        return ''
    for x in a['study']['checks']:
        for y in b['study']['checks']:
            if (x['items']==y['items'] and x.get('actual_mm') is not None and y.get('actual_mm') is not None
                    and x['actual_mm']>y['actual_mm'] and y['status']!='pass'):
                return (f"{b['id']} 的错峰安排更短，但 {'、'.join(x['items'])} 图面直退余量"
                        f"由 {a['id']} 的 {x['actual_mm']:g} mm 降至 {y['actual_mm']:g} mm。")
    return ''


def record(session,chosen,pool):
    director=session.director
    director.pop('home_review',None)
    if not (session.brief.get('base_audit') or {}).get('ready') or not day_repair._ready(chosen['layout']):
        return
    plans=[]
    for row in pool:
        q=session.locked_layout if row is chosen else row['layout']
        if not day_repair._ready(q):
            continue
        item=row.get('home_review')
        if (not item or item['layout_hash']!=lv.exact_layout_hash(q)
                or item['id']!=q['meta']['candidate_id']):
            item=_evidence(session.brief,q)
        if row is chosen:
            primary=item
        plans.append(deepcopy(item))
    director['home_review']=dict(layout_hash=session.locked_layout_hash,selected=primary['id'],
        summary='当前草图 '+primary['id']+'。'+primary['household']['summary']+primary['study']['summary'],
        plans=plans,study_source=fingerprint(_measurements(session.brief)))


def current(session):
    director=session.director or {}
    report=director.get('home_review')
    sign=(director.get('decision') or {}).get('home_hash')
    if (not report or fingerprint(report)!=sign or not session.locked_layout
            or report.get('study_source')!=fingerprint(_measurements(session.brief))
            or report['layout_hash']!=session.locked_layout_hash
            or report['selected']!=session.locked_layout['meta']['candidate_id']):
        return None
    if any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return report
