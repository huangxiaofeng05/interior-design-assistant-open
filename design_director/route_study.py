"""Compare verified last-leg reroutes with commissioned sizes before director review."""
import base64
from copy import deepcopy
from itertools import islice
from types import SimpleNamespace

import layout_validator as lv
import spatial_workflow
import use_diagram
from design_research import day_scenes, partition_review, plan_metrics, route_options, size_options
from house_bridge import review
from . import day_repair, fingerprint, home_review, layout_search

PER_PLAN=4
BATCH=12


def _source(brief):
    return fingerprint([partition_review.source_hash(brief),brief.get('size_options'),
                        brief.get('text'),brief.get('feedback_constraints')])


def _check(day,ident=None):
    rows=[c for s in day['scenes'] if s['id']=='night' for c in s['checks']
          if c.get('gap_mm') is not None and (not ident or ident==c['id'])]
    return max(rows,key=lambda c:c['gap_mm'],default={})


def _path(q,check):
    return next((r for r in q.get('circulation',[]) if r.get('to_room')==check.get('room_id')),None) if check else None


def _stats(q,day,check,metrics,path):
    return dict(gap_mm=check.get('gap_mm'),clearance_mm=check.get('actual_mm'),target_mm=check.get('target_mm'),
                day=day['score'],free_m2=metrics['space']['metrics'].get('free_m2'),
                geometry=q['validation']['soft_scores']['s_geom_total'],
                width_mm=q['validation']['min_clear_widths'].get(path['id']) if path else None)


def _diagram(q,path,check):
    # Draw the room route separately from the paths used to reach the two pieces.
    svg=use_diagram.svg(q,scene=True)
    layers=[]
    for c in q['use_review']['checks']:
        if c['id'] in check.get('items',[]) and c.get('route'):
            layers.append(use_diagram._line(c['route']['polyline'],'#548370',32,True))
    if path:
        route=path['polyline']
        x,y=route[-1]
        layers.extend((use_diagram._line(route,'#fff',64),use_diagram._line(route,'#0a668d',38),
            f'<circle cx="{x}" cy="{-y}" r="96" fill="#0a668d" stroke="white" stroke-width="24"/>',
            use_diagram._text([x,y-200],path['id'],143,'#024768')))
    svg=svg.removesuffix('</svg>')+''.join(layers)+'</svg>'
    return 'data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode('ascii')


def _options(brief,q,day,limit):
    # Compare one repair family against the other before exploring a second position.
    sizes=iter(size_options.proposals(brief,q))
    paths=iter(route_options.proposals(brief,q,day))
    for _ in range(limit):
        a=next(paths,None)
        b=next(sizes,None)
        if a is None and b is None:
            return
        if a:
            yield a
        if b:
            yield b


def _trial(brief,q,option):
    session=SimpleNamespace(brief=brief,locked_layout=q)
    edits=option['edits']
    pinned=day_repair._bound(brief,q)
    if pinned.intersection(edits):
        raise ValueError('不能调整锁定或关联机电定位的家具。')
    path=option.get('path')
    if path:
        copy=dict(q,circulation=[path if r['id']==path['id'] else r for r in q['circulation']])
        session.locked_layout=copy
        t=review.check(session,edits)
        if not route_options.verified_change(brief,q,t,path['id']):
            raise ValueError('不能核实原有经过的门洞、落点或通行宽度。')
    else:
        t=review.check_selection(session,edits)
    # The transfer checker strips prior validation and normalises the supplied draft.
    spatial_workflow.check_repair(q,deepcopy(t),False,pinned=pinned)
    return t


def _judge(q,t,option,brief,peers,old,new,prior,day,home,after_home,check,updated):
    """Never promote an improvement obtained by dropping a check or narrowing another route."""
    via=option.get('path') or {}
    if (not updated or updated.get('target_mm')!=check.get('target_mm')
            or updated['gap_mm']>=check['gap_mm']):
        return '原柜床缺口没有同口径改善。'
    for item in check['items']:
        use=next((v for v in t['use_review']['checks'] if v['id']==item),{})
        if use.get('status')!='pass' or not use.get('route'):
            return item+' 的使用侧未获得可达路线。'
    reason=layout_search._compare(brief,q,t,peers,prior,day,home,after_home,old,new,landing=via.get('id'))
    losses=[]
    if reason:
        losses.append(reason.rstrip('。'))
    if via:
        name=via['id']
        w,z=[v['validation']['min_clear_widths'][name] for v in (q,t)]
        if z<w:
            losses.append(f'{name} 采样净宽由 {w:g} 降至 {z:g} mm')
    for key,label in [('storage','收纳'),('space','空间利用')]:
        a,b=old[key]['score'],new[key]['score']
        if a is not None and b is not None and b<a:
            losses.append(f'{label}由 {a:g} 降至 {b:g} 分')
    if not losses and (day.get('score') is None or prior.get('score') is None or day['score']<=prior['score']):
        losses.append('全天使用评分未取得可验证的提升')
    return '，'.join(losses)+'。' if losses else ''


def _run(brief,q,peers,day,home,limit):
    check=_check(day)
    path=_path(q,check)
    old=plan_metrics.measure(q,brief)
    before=_stats(q,day,check,old,path)
    row=dict(id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),
             status='skipped',before=before,after=None,attempted=0,trials=[],
             reason=layout_search._eligible(brief,q),sizing=size_options.summary(brief,q))
    if not row['reason'] and not check.get('gap_mm'):
        row['reason']='当前没有可量测的柜床净距缺口，保留原路线。' if check else '缺少同房柜床净距依据，未改动路线。'
    if row['reason']:
        return q,row
    best=None
    for option in islice(_options(brief,q,day,limit),limit):
        source=option.get('source')
        if option.get('path'):
            px,py=option['path']['end_mm']
            source=f"保留原门洞，{option['path']['id']} 室内落点 ({px:.0f}, {py:.0f}) mm。"
        trial=dict(title=option['title'],adopted=False,metrics=None,source=source)
        row['trials'].append(trial)
        row['attempted']+=1
        try:
            t=_trial(brief,q,option)
        except ValueError as exc:
            trial['reason']=str(exc)[:160]
            continue
        alt_day=day_scenes.review(brief,t)
        alt_home=home_review._evidence(brief,t)
        target=option.get('check',check)
        alt_check=_check(alt_day,target['id'])
        metrics=plan_metrics.measure(t,brief)
        segment=option.get('path') or _path(t,target)
        after=trial['metrics']=_stats(t,alt_day,alt_check,metrics,segment)
        why=_judge(q,t,option,brief,peers,old,metrics,day,alt_day,home,alt_home,target,alt_check)
        trial['reason']=why or '通过复查，另有同等或更优的试排。'
        if not alt_check:
            continue
        key=(not why,-alt_check['gap_mm'],after['day'] or 0,after['width_mm'] or 0,
             after['free_m2'] or 0,-len(option['edits']))
        if best is None or key>best[0]:
            best=key,t,option,trial,target,alt_check

    if best is None:
        row['status']='retained' if row['trials'] else 'skipped'
        row['reason']='没有可保留的通行或选型改法，沿用原案。'
        return q,row
    rank,t,option,trial,main,other=best
    original=option.get('original') or _path(q,main)
    revised=option.get('path') or original
    row.update(before=_stats(q,day,main,old,original),after=trial['metrics'],title=trial['title'],
               previous=_diagram(q,original,main),preview=_diagram(t,revised,other))
    if original:
        row['route']=dict(id=original['id'],from_mm=original['end_mm'],to_mm=revised['end_mm'],
                          via=original.get('via_openings',[]),target_mm=lv.passage_target(q,original),
                          before_path=original['polyline'],after_path=revised['polyline'])
    if not rank[0]:
        row.update(status='retained',reason='保留原案。'+trial['title']+'未采用，'+trial['reason'])
        return q,row
    reason=f"{trial['title']}，柜床净距由 {main['actual_mm']:g} 增至 {other['actual_mm']:g} mm。"
    if other['gap_mm']:
        reason+=f"仍差 {other['gap_mm']:g} mm。"
    trial.update(adopted=True,reason=reason)
    _history(q,t,option,reason)
    row.update(status='adopted',reason=reason,layout_hash=lv.exact_layout_hash(t))
    return t,row


def _history(q,t,option,reason):
    ids=[dict(id=k) for k in option['edits']]
    layout_search._save_history(q,t,ids,reason)
    before={p['id']:p for p in q['placements']}
    current={p['id']:p for p in t['placements']}
    for move in t['use_review']['moves'][-len(ids):]:
        k=move['id']
        if before[k]['size_mm']!=current[k]['size_mm']:
            move.update(before_size_mm=before[k]['size_mm'],after_size_mm=current[k]['size_mm'])


def refine(brief,layouts,daily,home,log):
    records={}
    remaining=BATCH
    for idx,q in enumerate(layouts):
        name=q['meta']['candidate_id']
        if not day_repair._ready(q) or name not in daily or name not in home:
            continue
        peers=[p for p in layouts if p is not q and day_repair._ready(p)]
        t,row=_run(brief,q,peers,daily[name],home[name],min(remaining,PER_PLAN))
        remaining-=row['attempted']
        if t is not q:
            info=home_review._evidence(brief,t)
            previous=home[name]
            info.update(trials=previous['trials'],before=previous['before'],summary=previous['summary']+row['reason'])
            home[name]=info
            daily[name]=home_review._update_daily(t,daily[name],dict(info,summary=row['reason']),brief)
            layouts[idx]=t
        records[name]=row
        log(f"{name} 动线与选型复核 {row['attempted']} 次。"+row['reason'])
    return records


def record(session,chosen,pool):
    director=session.director
    director.pop('route_study',None)
    brief=session.brief
    if not (brief.get('base_audit') or {}).get('ready') or not day_repair._ready(chosen['layout']):
        return
    plans=[]
    selected=None
    for row in pool:
        q=session.locked_layout if row is chosen else row['layout']
        if not day_repair._ready(q):
            continue
        report=row.get('route_study')
        if (not report or report['layout_hash']!=lv.exact_layout_hash(q)
                or report['id']!=q['meta']['candidate_id'] or brief.get('_designer_receipt')):
            daily=day_scenes.review(brief,q)
            check=_check(daily)
            stats=_stats(q,daily,check,plan_metrics.measure(q,brief),_path(q,check))
            report=dict(id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),before=stats,after=None,
                        attempted=0,trials=[],status='skipped',reason='仅复核当前版本，未覆盖后续修改。',
                        sizing=size_options.summary(brief,q))
        result=dict(deepcopy(report),partition=partition_review.review(brief,q))
        plans.append(result)
        if row is chosen:
            selected=result
    if selected:
        director['route_study']=dict(selected=selected['id'],layout_hash=session.locked_layout_hash,
                source=_source(brief),plans=plans,summary=selected['reason']+selected['partition']['summary'])


def current(session):
    d=session.director or {}
    report=d.get('route_study')
    if (not report or not session.locked_layout or report.get('source')!=_source(session.brief)
            or fingerprint(report)!=(d.get('decision') or {}).get('route_hash')
            or report['layout_hash']!=session.locked_layout_hash
            or report['selected']!=session.locked_layout['meta']['candidate_id']):
        return None
    if any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return report
