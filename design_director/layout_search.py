"""Budgeted re-layout of eligible drafts, after local adjustments and before ranking."""
from copy import deepcopy
from itertools import combinations, islice
import math
import re
from types import SimpleNamespace

import layout_validator as lv
import spatial_workflow
from design_research import day_scenes, home_moves, plan_metrics, plan_variants, remodel
from house_bridge import avoidance, review
from house_bridge.optimize import LABELS
from . import day_repair, fingerprint, home_review

# Limits bound the number of geometry and route re-evaluations in an entire batch.
PER_PLAN=4
BATCH=10
RATE=re.compile(r'(?:家具(?:移位|搬移|搬运)|移位费)(?:单价|费用|费)?\s*(?:按|为|[:：])?\s*'
                r'(?:每件\s*(\d+(?:\.\d{1,2})?)\s*元|(\d+(?:\.\d{1,2})?)\s*元\s*[/／每]\s*件)')


def _rate(brief):
    for text in [*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]:
        if re.search('取消移位费|取消家具移位单价|不估价',text):
            break
        prices={float(a or b) for a,b in RATE.findall(text)}
        if prices:
            if len(prices)==1 and max(prices)<1e8 and not re.search('不按|并非|不是|假设|例如|上限|不超过',text):
                return prices.pop()
            break


def _impact(q,edits,rate):
    rooms={r['id']:r.get('name') or r['id'] for r in q['rooms']}
    changes=[]
    touched=set()
    turns=transfers=0
    for p in q['placements']:
        pose=edits.get(p['id'])
        if not pose:
            continue
        first=p['room_id']
        last=pose.get('room_id',first)
        angle=(pose.get('rotation_deg',p.get('rotation_deg',0))-p.get('rotation_deg',0))%360
        dx,dy=[round(a-b,3) for a,b in zip(pose['origin_mm'],p['origin_mm'])]
        if not (angle or dx or dy or first!=last):
            continue
        turns+=int(angle!=0)
        transfers+=int(first!=last)
        touched.update((first,last))
        changes.append(dict(id=p['id'],title=LABELS.get(p['category'],p['category']),
            from_room=rooms[first],to_room=rooms[last],angle=angle if angle<=180 else angle-360,
            dx_mm=dx,dy_mm=dy))
    n=len(changes)
    cost=None if rate is None else round(rate*n,2)
    summary=f'涉及 {len(touched)} 个房间、{n} 件家具，转向 {turns} 件，换房 {transfers} 件。'
    if n:
        summary+=('未指定统一移位单价，仅比较改动量。' if cost is None else
                  f'按委托每件 {rate:g} 元试算移位费 {cost:g} 元，不含拆装和工程费用。')
    return changes,dict(items=n,rooms=len(touched),turns=turns,transfers=transfers,
                        unit_price=rate,cost=cost,summary=summary)


def _gaps(day):
    return {k:c['gap_mm'] for k,c in day_repair._checks(day).items()
            if k[0]=='night' and c.get('gap_mm') is not None}


def _metrics(data,day):
    gaps=_gaps(day)
    return dict(day=day['score'],space=data['space']['score'],comfort=data['comfort']['score'],
                free_m2=data['space']['metrics'].get('free_m2'),
                gap_mm=round(sum(gaps.values()),1) if gaps else None)


def _eligible(brief,q):
    if (brief.get('_designer_receipt') or q['meta'].get('design_status') in ('selected_for_demo','user_approved')
            or (brief.get('_dispatch') or {}).get('freeze')):
        return '仅复核现有摆位，未重排。'
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if (not plan_variants._permitted(brief,text) or home_moves._FROZEN.search(text)
            or re.search('不做全局|不要重排|只做局部|仅做局部|只做微调|不改变家具位置',text)):
        return '按任务书保留本案的家具组合和房间分配。'
    if not day_repair._ready(q) or len(q['placements'])>60:
        return '布局未完成复核或超出本轮搜索范围。'
    return ''


def _screen(brief,q,proposal,fixed):
    edits=proposal['edits']
    changed=set(edits)
    if not edits or fixed & changed:
        raise ValueError('涉及锁定家具、设备接口或机电定位基准。')
    items={p['id']:p for p in q['placements']}
    if changed-items.keys():
        raise ValueError('家具清单发生变化。')
    swap=any('room_id' in pose for pose in edits.values())
    if swap:
        from design_research.room_options import validate
        validate(brief,q,edits)
    for ident,pose in edits.items():
        if (set(pose)-{'origin_mm','rotation_deg','room_id'}
                or any(items[ident].get(flag) for flag in plan_variants.PROTECTED)):
            raise ValueError('家具或设备不适合本次重排。')
    trial=dict(q,placements=[dict(p,**edits.get(p['id'],{})) for p in q['placements']])
    spatial_workflow.check_repair(q,trial,False,pinned=fixed,fixed_rooms=remodel.fixed_rooms(brief,q))
    if not avoidance._trial(q,edits) or lv.check_door_swing_collisions(trial):
        raise ValueError('摆位越界或与门扇、家具、退椅范围冲突。')
    if avoidance._windows(trial).keys()-avoidance._windows(q).keys():
        raise ValueError('增加窗前遮挡风险。')
    return trial


def _preview(q,trial,prior):
    items={p['id']:p for p in trial['placements']}
    rooms={r['id']:r for r in q['rooms']}
    gaps={c['id']:c['gap_mm'] for c in day_scenes._night(trial,items,rooms)
          if c.get('gap_mm') is not None}
    old={k[1]:v for k,v in _gaps(prior).items()}
    loss=int(gaps.keys()!=old.keys() or any(gaps[k]>v for k,v in old.items()))
    improvement=sum(old.values())-sum(gaps.values()) if not loss else 0
    space=plan_metrics._space(trial)['score']
    window=len(avoidance._windows(q))-len(avoidance._windows(trial))
    return (-loss,round(improvement,2),window,space if space is not None else -1)


def _options(brief,q,prior):
    from design_research import living_options,room_options,wall_options
    result=[]
    seen=set()
    fixed=day_repair._bound(brief,q)
    rooms={p['id']:p['room_id'] for p in q['placements']}
    def add(p):
        key=fingerprint(p['edits'])
        if key in seen:
            return
        seen.add(key)
        try:
            trial=_screen(brief,q,p,fixed)
        except ValueError:
            return
        touched={rooms[i] for i in p['edits']}|{v['room_id'] for v in p['edits'].values() if 'room_id' in v}
        rank=_preview(q,trial,prior)
        result.append((rank,touched,p))

    for module in (wall_options,living_options,room_options):
        for p in islice(module.proposals(brief,q),18):
            add(p)
    result.sort(key=lambda v:v[0],reverse=True)
    # Compose only non-overlapping room changes. Recheck the union, including shared routes.
    local=[r for r in result if r[2]['kind']!='swap']
    for (_,left,a),(_,right,b) in combinations(local[:8],2):
        if left.isdisjoint(right):
            add(dict(title=a['title']+'、'+b['title'],kind='combined',edits={**a['edits'],**b['edits']}))
    result.sort(key=lambda v:v[0],reverse=True)
    return [r[2] for r in result]


def _shortlist(options,limit):
    # First take the best preview. Then reserve room to test other changes of direction.
    chosen=options[:1]
    for group in ('swap','turn','wall','combined','regroup'):
        if not any(p['kind']==group for p in chosen):
            pick=next((p for p in options if p['kind']==group),None)
            if pick:
                chosen.append(pick)
    return (chosen+[p for p in options if p not in chosen])[:limit]


def _rank(brief,old,new,a,b,impact,window_gain):
    delta={k:new[k]['score']-v['score'] for k,v in old.items() if v['score'] is not None}
    weights=plan_metrics.weights(brief)
    improvement=sum(weights[k]*n for k,n in delta.items())
    score=b['day']-a['day'] if a['day'] is not None and b['day'] is not None else 0
    gap=a['gap_mm']-b['gap_mm'] if a['gap_mm'] is not None and b['gap_mm'] is not None else 0
    if gap<=0 and window_gain<=0 and score<=0 and improvement<.05:
        return
    return (gap,window_gain,round(score,3),round(improvement,4),
            -impact['transfers'],-impact['items'],-impact['rooms'],-impact['turns'])


def _compare(brief,q,candidate,peers,prior,day,old_home,home,measures,new,*,landing=None):
    reason=day_repair._guard(q,candidate,brief,peers,measures,landing=landing)
    if reason:
        return reason
    if _gaps(prior).keys()!=_gaps(day).keys():
        return '原有柜床净距缺少同口径复核。'
    if any(_gaps(day)[k]>v for k,v in _gaps(prior).items()):
        return '床柜共用净距缺口增大。'
    if prior['score'] is not None and (day['score'] is None or day['score']<prior['score']):
        return '全天场景评分降低或无法复测。'
    reason=day_repair._preserve_checks(prior,day)
    if reason:
        return reason
    ok,reason=home_review._preserve(prior,day,old_home,home)
    if not ok:
        return reason
    def areas(data):
        return {r['room_id']:r['free_m2'] for r in data['space']['metrics'].get('rooms',[])}
    first,last=areas(measures),areas(new)
    if first.keys()!=last.keys() or any(last[k]<v for k,v in first.items()):
        return '某个房间的连续活动空间缩小或复核范围改变。'
    return ''


def _save_history(q,t,changes,reason):
    original={p['id']:p for p in q['placements']}
    revised={p['id']:p for p in t['placements']}
    moves=[]
    for change in changes:
        key=change['id']
        p,v=original[key],revised[key]
        moves.append(dict(id=key,reason=reason,before_mm=p['origin_mm'],after_mm=v['origin_mm'],
            before_angle=p.get('rotation_deg',0),after_angle=v.get('rotation_deg',0),
            before_room=p['room_id'],after_room=v['room_id']))
    for field in ('use_review','scene_review'):
        if q.get(field) and t.get(field):
            prior=q[field]
            t[field].update(before=prior['before'],initial=prior.get('initial') or prior['checks'])
    t['use_review']['moves']=q['use_review'].get('moves',[])+moves
    if t.get('scene_review'):
        t['scene_review']['transfer']=q.get('scene_review',{}).get('transfer')
    t['allocation_notes']=[*q.get('allocation_notes',[]),'已在候选方案中调整 '+reason]


def _describe(a,b,title,window_gain):
    gains=[]
    for key,label,unit in (('gap_mm','床柜净距缺口',' mm'),('free_m2','连续空地合计',' ㎡'),
                            ('comfort','舒适度',' 分'),('day','全天试算',' 分')):
        x,y=a[key],b[key]
        if x is not None and y is not None and x!=y:
            gains.append(f'{label}由 {x:g} 变为 {y:g}{unit}')
    if window_gain:
        gains.append(f'减少 {window_gain} 处窗前投影重叠')
    return title+'。'+('，'.join(gains) if gains else '原有分项未退步，综合空间评价改善')+'。'


def _run(brief,q,peers,prior,old_home,limit):
    rate=_rate(brief)
    measures=plan_metrics.measure(q,brief)
    before=_metrics(measures,prior)
    reason=_eligible(brief,q)
    ident=q['meta']['candidate_id']
    row=dict(id=ident,layout_hash=lv.exact_layout_hash(q),before=before,after=before,
             status='skipped',reason=reason,changes=[],impact=_impact(q,{},rate)[1],trials=[],
             generated=0,attempted=0)
    if reason or limit<=0:
        row['reason']=reason or '全批已达复核次数上限，保留现状。'
        return q,row
    options=_options(brief,q,prior)
    row['generated']=len(options)
    if not options:
        row['reason']='现有锁定、分区、洞口和组合条件下没有可进一步试排的布局。'
        return q,row
    session=SimpleNamespace(brief=brief,locked_layout=q)
    best=None
    for option in _shortlist(options,limit):
        edits=option['edits']
        changes,impact=_impact(q,edits,rate)
        trial=dict(kind=option['kind'],title=option['title'],adopted=False,reason='',
                   metrics=None,impact=impact,changes=changes)
        row['trials'].append(trial)
        row['attempted']+=1
        try:
            candidate=review.check(session,edits,swap=any('room_id' in p for p in edits.values()))
        except ValueError as exc:
            trial['reason']=str(exc)[:180]
            continue
        new=plan_metrics.measure(candidate,brief)
        day=day_scenes.review(brief,candidate)
        after=trial['metrics']=_metrics(new,day)
        home=home_review._evidence(brief,candidate)
        reason=_compare(brief,q,candidate,peers,prior,day,old_home,home,measures,new)
        if reason:
            trial['reason']=reason
            continue
        windows=len(avoidance._windows(q))-len(avoidance._windows(candidate))
        rank=_rank(brief,measures,new,before,after,impact,windows)
        if not rank:
            trial['reason']='未取得足够的可量测改善。'
            continue
        summary=_describe(before,after,trial['title'],windows)
        trial['reason']=summary+'另一个试排改善更多或同等效果下改动更少。'
        if best is None or rank>best[0]:
            best=(rank,candidate,trial,summary)

    if best is None:
        row.update(status='retained',reason='试排未能在保留既有使用条件的同时改善布局，保留原案。')
        return q,row
    from use_diagram import uri
    _,t,trial,reason=best
    trial.update(adopted=True,reason=reason)
    _save_history(q,t,trial['changes'],reason)
    row.update(layout_hash=lv.exact_layout_hash(t),status='adopted',changes=trial['changes'],
               impact=trial['impact'],reason=reason,after=trial['metrics'],previous=uri(q))
    return t,row


def refine(brief,layouts,daily,home,log):
    results={}
    remaining=BATCH
    for index,q in enumerate(layouts):
        key=q['meta']['candidate_id']
        if not day_repair._ready(q) or key not in daily or key not in home:
            continue
        peers=[p for p in layouts if p is not q and day_repair._ready(p)]
        t,row=_run(brief,q,peers,daily[key],home[key],min(PER_PLAN,remaining))
        remaining-=row['attempted']
        results[key]=row
        if t is not q:
            info=home_review._evidence(brief,t)
            previous=home[key]
            info.update(trials=previous['trials'],before=previous['before'],
                        summary=previous['summary']+'全局复核后，'+row['reason'])
            home[key]=info
            daily[key]=home_review._update_daily(t,daily[key],dict(info,summary='全局复核后，'+row['reason']),brief)
            layouts[index]=t
        log(f"{key} 全局重排，初筛 {row['generated']} 个，复核 {row['attempted']} 个。"+row['reason'])
    return results


def record(session,chosen,pool):
    plan=session.director
    plan.pop('layout_search',None)
    if (session.brief.get('_designer_receipt') or not day_repair._ready(chosen['layout'])
            or not (session.brief.get('base_audit') or {}).get('ready')):
        return
    results=[]
    selected=None
    for row in pool:
        q=session.locked_layout if row is chosen else row['layout']
        data=row.get('layout_search')
        if (not data or not day_repair._ready(q) or data['layout_hash']!=lv.exact_layout_hash(q)
                or data['id']!=q['meta']['candidate_id']):
            continue
        if row is chosen:
            selected=data
        results.append(deepcopy(data))
    if selected:
        plan['layout_search']=dict(selected=selected['id'],plans=results,layout_hash=session.locked_layout_hash,
            summary=f"全局重排共复核 {sum(r['attempted'] for r in results)} 个摆位。"+selected['reason'])


def current(session):
    director=session.director or {}
    report=director.get('layout_search')
    sign=(director.get('decision') or {}).get('search_hash')
    if (not report or fingerprint(report)!=sign or not session.locked_layout
            or report['layout_hash']!=session.locked_layout_hash
            or report['selected']!=session.locked_layout['meta']['candidate_id']):
        return None
    if any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return report
