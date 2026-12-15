"""Dynamic-use evidence for reviewed layouts. Never substitutes for a mandatory static check."""
import base64
from copy import deepcopy
from itertools import islice
from types import SimpleNamespace

import layout_validator as lv
import spatial_workflow
import use_diagram
from design_research import day_scenes, opening_motion, plan_metrics, seat_motion
from house_bridge import review
from . import day_repair, fingerprint, home_review, layout_search

CREDIT={'clear':1,'conditional':.5,'conflict':0}
MAX_TRIALS=3


def _base(q,omit=None):
    layout=q
    if omit:
        layout=dict(q,placements=[p for p in q['placements'] if p['id']!=omit])
    svg=use_diagram.svg(layout,scene=True)
    return 'data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode('ascii')


def _focus(points):
    x,y=zip(*points)
    pad=520
    return [min(x)-pad,min(y)-pad,max(x)-min(x)+2*pad,max(y)-min(y)+2*pad]


def _visuals(q,clips,openings):
    cache={}
    items={p['id']:p for p in q['placements']}
    for check in openings:
        if check.get('frames'):
            frames=[dict(leaf=seat_motion._svg(points),label=label) for points,label in
                    zip(check['frames'],('关闭','开启一半','完全展开'))]
            clips.append(dict(id=check['id'],kind='opening',title=check['title'],status=check['status'],
                              detail=check['detail'],assumed=check['assumed'],frames=frames,path=[]))
    for clip in clips:
        key=clip.pop('seat',None)
        if key not in cache:
            cache[key]=_base(q,key)
        points=[point for frame in clip['frames'] for k in ('chair','occupant','leaf')
                for point in frame.get(k,[])]
        if key:
            points+=seat_motion._svg(lv.build_placement_obb(items[clip['items'][0]]))
        clip.update(base=cache[key],view_box=use_diagram.view_box(q),focus_box=_focus(points))


def _evidence(brief,q,*,visual=False):
    measures=home_review._measurements(brief)
    checks,clips=seat_motion.review(q,measures,visual=visual)
    openings=opening_motion.review(q)['checks']
    rows=checks+openings
    if visual:
        _visuals(q,clips,openings)
    tested=[c for c in rows if c['status'] in CREDIT]
    score=round(100*sum(CREDIT[c['status']] for c in tested)/len(tested),1) if tested else None
    conflicts=sum(c['status']=='conflict' for c in tested)
    waiting=sum(c['status']=='conditional' for c in tested)
    assumed=any(c.get('assumed') for c in tested)
    status=('conflict' if conflicts else 'conditional' if waiting else
            'unknown' if len(rows)!=len(tested) or not tested else 'clear')
    summary=(f"动态使用复核 {len(tested)}/{len(rows)} 项，冲突 {conflicts} 项，"
             f"有条件通过 {waiting} 项，待核 {len(rows)-len(tested)} 项。")
    if score is not None:
        summary+=f"已测项舒适度试算 {score:g} 分。"
    if assumed:
        summary+='含图面假设，保留原静态复核。'
    return dict(id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),status=status,
                score=score,tested=len(tested),total=len(rows),assumed=assumed,summary=summary,
                checks=checks,openings=openings,clips=clips,trials=[])

def _source(brief):
    return fingerprint([brief.get('text'),brief.get('feedback_constraints'),home_review._measurements(brief),
                        (brief.get('base_audit') or {}).get('base_revision')])


def record(session,chosen,pool):
    plan=session.director
    plan.pop('motion_review',None)
    brief=session.brief
    if not (brief.get('base_audit') or {}).get('ready') or not day_repair._ready(chosen['layout']):
        return
    plans=[]
    for row in pool:
        q=session.locked_layout if row is chosen else row['layout']
        if not day_repair._ready(q):
            continue
        info=_evidence(brief,q,visual=True)
        earlier=row.get('motion_review')
        if (earlier and not brief.get('_designer_receipt') and earlier['layout_hash']==info['layout_hash']
                and earlier.get('source')==_source(brief)):
            info['trials']=deepcopy(earlier['trials'])
        if row is chosen:
            main=info
        plans.append(info)
    if main['total']:
        plan['motion_review']=dict(selected=main['id'],summary=main['summary'],source=_source(brief),
                                   layout_hash=session.locked_layout_hash,plans=plans)


def current(session):
    plan=session.director or {}
    report=plan.get('motion_review')
    q=session.locked_layout
    if (not report or not q or report.get('source')!=_source(session.brief)
            or fingerprint(report)!=(plan.get('decision') or {}).get('motion_hash')
            or report.get('layout_hash')!=session.locked_layout_hash
            or lv.exact_layout_hash(q)!=session.locked_layout_hash
            or report.get('selected')!=q['meta']['candidate_id']):
        return None
    if any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return report


def _index(info):
    return {c['id']:c for c in info['checks']+info['openings']}


def _dominates(old,new):
    """No credit for removing a test, assuming a result or worsening a wait."""
    a,b=_index(old),_index(new)
    if not a or a.keys()!=b.keys():
        return False
    improved=False
    for key,x in a.items():
        y=b[key]
        if x['items']!=y['items'] or x.get('assumed')!=y.get('assumed'):
            return False
        before,after=CREDIT.get(x['status']),CREDIT.get(y['status'])
        if before is None or after is None:
            if before!=after:
                return False
            continue
        if after<before or (after==before and y.get('delay_s',0)>x.get('delay_s',0)):
            return False
        if not x.get('assumed') and after>before:
            improved=True
    return improved


def prefer_tied(ties):
    if not all(r.get('motion_review') and r['motion_review']['layout_hash']==lv.exact_layout_hash(r['layout'])
               for r in ties):
        return
    for row in ties:
        if len(ties)>1 and all(_dominates(peer['motion_review'],row['motion_review'])
                               for peer in ties if row is not peer):
            row['tie_reason']='综合分相同，按已有尺寸复核，动态使用条件更好。'
            return row


def _candidate(brief,q,option):
    edits=option['edits']
    pinned=day_repair._bound(brief,q)
    if pinned.intersection(edits):
        raise ValueError('保留锁定家具与关联设备。')
    t=review.check(SimpleNamespace(brief=brief,locked_layout=q),edits)
    spatial_workflow.check_repair(q,deepcopy(t),False,pinned=pinned)
    return t

def refine(brief,layouts,daily,home,log):
    """Only re-place an explicitly dimensioned pair before the first director review."""
    result={}
    for i,q in enumerate(layouts):
        name=q['meta']['candidate_id']
        if name not in home or name not in daily or not day_repair._ready(q):
            continue
        initial=_evidence(brief,q)
        initial['source']=_source(brief)
        result[name]=initial
        if (layout_search._eligible(brief,q) or not any(
                c['status']=='conflict' and c['id'].startswith('study:') and not c['assumed']
                and c.get('target_mm') for c in initial['checks'])):
            log(name+' '+initial['summary'])
            continue
        from design_research import desk_options
        peers=[v for v in layouts if v is not q and day_repair._ready(v)]
        prior=plan_metrics.measure(q,brief)
        best=None
        for option in islice(desk_options.proposals(brief,q),MAX_TRIALS):
            trial=dict(title=option['title'],adopted=False,reason='另有同等或更优的候选。')
            initial['trials'].append(trial)
            try:
                t=_candidate(brief,q,option)
            except ValueError as exc:
                trial['reason']=str(exc)[:180]
                continue
            info=_evidence(brief,t)
            after=day_scenes.review(brief,t)
            next_home=home_review._evidence(brief,t)
            why=layout_search._compare(brief,q,t,peers,daily[name],after,home[name],next_home,
                                       prior,plan_metrics.measure(t,brief))
            if why or not _dominates(initial,info):
                trial['reason']=why or '未消除使用冲突，或有其他动态条件退步。'
                continue
            if best is None or info['score']>best[0]:
                best=info['score'],trial,t,option,next_home
        if best:
            _,trial,t,option,next_home=best
            note=trial['title']+f"，已测项舒适度从 {initial['score']:g} 提高至 {best[0]:g} 分。"
            trial.update(adopted=True,reason=note)
            layout_search._save_history(q,t,[dict(id=k) for k in option['edits']],note)
            layouts[i]=t
            next_home.update(layout_hash=lv.exact_layout_hash(t),trials=home[name]['trials'],
                             before=home[name]['before'],summary=home[name]['summary']+note)
            home[name]=next_home
            daily[name]=home_review._update_daily(t,daily[name],dict(next_home,summary=note),brief)
            result[name]=dict(_evidence(brief,t),source=initial['source'],trials=initial['trials'])
            log(name+' '+note)
        log(name+' '+result[name]['summary'])
    return result

def for_review(brief,layouts):
    """Compact evidence only, without drawings, animation or client-supplied scoring."""
    results=[]
    for q in layouts:
        if not day_repair._ready(q):
            continue
        report=_evidence(brief,q)
        if not report['total']:
            continue
        fields=('id','title','status','assumed','detail')
        attention=[{k:c[k] for k in fields} for c in report['checks']+report['openings']
                   if c['status']!='clear' or c['id'].startswith('study:')]
        results.append(dict(candidate=report['id'],summary=report['summary'],attention=attention[:16]))
    return results
