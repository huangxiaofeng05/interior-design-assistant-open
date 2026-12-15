"""Compare bounded, same-room adjustments against measured use in daily scenarios."""
from copy import deepcopy
from itertools import islice
import math
import re
from types import SimpleNamespace

import layout_validator as lv
import space_planner as sp
from design_research import day_scenes, optimization, plan_metrics, plan_variants, services
from house_bridge import avoidance, mep, review
from house_bridge.optimize import LABELS
from . import fingerprint
from .plan_selection import LABELS as DIMENSIONS

# A small draft search, in mm. These are sampling settings, not code requirements.
STEP = 10
MAX_MOVE = 300
MAX_TRIALS = 4
WINDOW_ITEMS = dict(fridge='冰箱',shower='淋浴区',wardrobe='衣柜',cabinet='柜体',
                    bookcase='书柜',sideboard='餐边柜')


def _bound(brief,q):
    fixed=avoidance._blocked(SimpleNamespace(brief=brief),q)
    for card in services._cards(q):
        fixed.update(services._links(card))
        for key in ('datum_ref_x','datum_ref_y'):
            ref=card.get(key)
            if isinstance(ref,dict) and isinstance(ref.get('ref_object_id'),str):
                fixed.add(ref['ref_object_id'])
    return fixed


def _coordination(brief,q):
    """Report unresolved window projections and supplied point evidence, apart from scoring."""
    checks=[]
    fixed=_bound(brief,q)
    items={p['id']:p for p in q['placements']}
    openings={o['id']:o for o in q['envelope'].get('openings',[])}
    for ident,opening in avoidance._windows(q):
        item=items[ident]
        name=WINDOW_ITEMS.get(item['category'],LABELS.get(item['category'],'家具或设备'))
        sill=sp._number(openings[opening].get('sill_mm'))
        height=sp._number(item['size_mm'].get('height'))
        detail='进入窗前 400 mm 的平面筛查范围。'
        if not (sill and height):
            detail+='窗台或实物高度不足以判断遮挡，需复尺。'
        detail+=('本轮保留原位，核对设备接口及窗扇开启。' if ident in fixed
                 else '结合窗扇开启方向和侧方通道复核。')
        checks.append(dict(id='window:'+ident+':'+opening,title=name+'与窗前空间',
                           status='risk' if sill and height else 'unknown',
                           detail=detail,items=[ident,opening]))
    cards=list(services._cards(q))
    evidence=services.design(q,dict(ceiling=False,lighting=bool(cards),power=bool(cards)))
    grouped={}
    for issue in evidence['issues']:
        if issue['code'] in ('water_missing','drain_missing'):
            grouped.setdefault(issue['code'],[]).extend(issue['objects'])
        elif issue['code'] in mep.REVIEW and any(c.get('object_id') in issue['objects'] for c in cards):
            checks.append(dict(id='point:'+str(len(checks)),title='机电点位复核',
                               status=issue['status'],items=issue['objects'],detail=issue['detail']))
    for code,refs in grouped.items():
        label='给水' if code=='water_missing' else '排水'
        checks.append(dict(id=code,title=label+'点位待核',status='unknown',items=refs,
                           detail=f'缺少与所列设备关联的{label}点位卡，未推定接口位置。'))
    summary=f'窗前与机电共 {len(checks)} 组提示，已读取 {len(cards)} 张机电点位卡。'
    return dict(summary=summary,checks=checks)


def _ready(q):
    return (q.get('rooms') and q.get('placements') and q.get('use_review')
            and not q.get('unplaced_items') and not q.get('unresolved_routes')
            and not q['validation']['hard_conflicts'])


def _checks(day):
    return {(s['id'], c['id']): c for s in day['scenes'] for c in s['checks']}


def _moves(brief,q,day):
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    # Preserve linked equipment even when no drawing for that trade was ordered.
    bound=_bound(brief,q)
    groups={}
    for _,_,_,group,box in plan_variants._groups(brief,q,text):
        if any(p['id'] in bound for p in group):
            continue
        for p in group:
            groups[p['id']]=(group,box)
    seen=set()
    proposals=[]
    for key,c in _checks(day).items():
        obj=c.get('move_id')
        direction=c.get('axis')
        if (c['status']!='risk' or obj not in groups or obj not in c['items']
                or direction not in ([1,0],[-1,0],[0,1],[0,-1])
                or c.get('actual_mm') is None or not c.get('target_mm')):
            continue
        gap=c['target_mm']-c['actual_mm']
        if gap<=0:
            continue
        group,box=groups[obj]
        room=sp._bbox(sp._room(q,group[0]))
        axis=0 if direction[0] else 1
        sign=direction[axis]
        end=axis+2 if sign>0 else axis
        # Leave a sampling step before the wall. Irregular boundaries still need full review.
        available=math.floor((room[end]-box[end])*sign/STEP)*STEP-STEP
        limit=min(math.ceil(gap/STEP)*STEP,MAX_MOVE,available)
        for order,amount in enumerate((limit,math.floor(limit/2/STEP)*STEP)):
            ids=tuple(sorted(p['id'] for p in group))
            token=(ids,axis,sign*amount)
            if amount<STEP or token in seen:
                continue
            seen.add(token)
            moved=plan_variants._shift(group,axis,sign*amount)
            edits={i:dict(origin_mm=v['origin_mm']) for i,v in moved.items()}
            proposals.append((order,-amount,key,edits))
    for _,_,key,edits in sorted(proposals,key=lambda x:x[:2]):
        yield key,edits


def _guard(old,new,brief,peers,metrics,*,landing=None):
    reason=optimization._preserve(old,new,brief,landing=landing)
    if reason:
        return reason
    if avoidance._windows(new).keys()-avoidance._windows(old).keys():
        return '新增窗前遮挡风险'
    if any(plan_variants.distinct(old,p) and not plan_variants.distinct(new,p) for p in peers):
        return '与其他候选摆位过近'
    after=plan_metrics.measure(new,brief)
    for key,data in metrics.items():
        a,b=data['score'],after[key]['score']
        if a is not None and (b is None or b<a):
            return DIMENSIONS[key]+'评分降低或无法复测'
    a,b=(optimization.metrics(l) for l in (old,new))
    if a['delay_s'] is not None and (b['delay_s'] is None or b['delay_s']>a['delay_s']):
        return '双人错峰等待增加或无法复测'
    if a['wet_risks'] is not None and (b['wet_risks'] is None or b['wet_risks']>a['wet_risks']):
        return '厨卫使用风险增加或无法复测'
    return ''


def _preserve_checks(before,after):
    old,new=_checks(before),_checks(after)
    if set(old)!=set(new):
        return '场景检查项已改变，无法逐项比较'
    for k,x in old.items():
        y=new[k]
        if x['status']=='pass' and y['status']!='pass':
            return '原已通过的场景受影响'
        if x['status']!='unknown' and y['status']=='unknown':
            return '复测缺少原有依据'
        if x['status']=='unknown' and y['status']=='risk':
            return '出现新的使用风险'
        if x.get('target_mm')!=y.get('target_mm'):
            return '场景目标改变'
        if x.get('timing')=='staggered' and (y.get('timing') not in ('clear','staggered')
                                              or y.get('delay_s',math.inf)>x['delay_s']):
            return '原有场景错峰时间增加或无法复测'
        if x.get('actual_mm') is not None and x.get('target_mm') is not None:
            if y.get('actual_mm') is None or y['actual_mm']<x['actual_mm']:
                return '其他场景净距缩小或缺少复测依据'
    return ''


def _gain(before,after,key):
    reason=_preserve_checks(before,after)
    if reason:
        return reason
    old,new=_checks(before),_checks(after)
    if (after['score'] is None or after['score']<=before['score']
            or new[key]['actual_mm']<=old[key]['actual_mm']):
        return '原问题没有实测改善或全天评分未提高'
    return ''


def _changes(q,edits):
    result=[]
    for p in q['placements']:
        if p['id'] in edits:
            x,y=p['origin_mm']
            u,v=edits[p['id']]['origin_mm']
            result.append(dict(id=p['id'],title=LABELS.get(p['category'],p['category']),
                               dx_mm=round(u-x,2),dy_mm=round(v-y,2)))
    return result


def _report(q,daily,reason):
    repair=dict(status='skipped',attempted=0,reason=reason,changes=[],trials=[],
                before_score=daily['score'],after_score=daily['score'])
    return dict(daily,id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),repair=repair)


def _skip(brief,q,day):
    if brief.get('_designer_receipt'):
        return '只复核本次手动摆位。'
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if (q.get('meta',{}).get('design_status') in ('user_approved','selected_for_demo')
            or not plan_variants._permitted(brief,text)
            or re.search(r'(?:只|仅)(?:做|需|要)?(?:分析|诊断|检查|复核|校审)|(?:不要|无需|禁止|不做|不允许)(?:自动)?(?:改动|移动|调整|返修|修改)',text)):
        return '按本版任务范围只做复核，保留原摆位。'
    if len(q['placements'])>60:
        return '家具数量超过局部试排范围，只做复核。'
    if day['score'] is None or not any(c['status']=='risk' for c in _checks(day).values()):
        return '没有可据此调整的已测风险。'
    return ''


def _optimize(brief,q,peers,limit):
    base=day_scenes.review(brief,q)
    reason=_skip(brief,q,base)
    data=_report(q,base,reason or '未找到有足够余量且允许移动的家具组合，保留原案。')
    if reason:
        return q,data
    repair=data['repair']
    session=SimpleNamespace(brief=brief,locked_layout=q)
    best=None
    measures=None
    for key,edits in islice(_moves(brief,q,base),limit):
        if measures is None:
            measures=plan_metrics.measure(q,brief)
        moves=_changes(q,edits)
        first=moves[0]
        delta=first['dx_mm'] or first['dy_mm']
        axis='X' if first['dx_mm'] else 'Y'
        title='、'.join(edits)+f' 沿 {axis} 轴平移 {delta:+g} mm'
        trial=dict(summary=title,adopted=False,reason='',score=None)
        repair['trials'].append(trial)
        repair['attempted']+=1
        try:
            candidate=review.check(session,edits)
        except ValueError as exc:
            trial['reason']=str(exc)[:180]
            continue
        trial['reason']=_guard(q,candidate,brief,peers,measures)
        if trial['reason']:
            continue
        day=day_scenes.review(brief,candidate)
        trial['score']=day['score']
        trial['reason']=_gain(base,day,key)
        if trial['reason']:
            continue
        old,now=(_checks(d)[key] for d in (base,day))
        before,after,target=old['actual_mm'],now['actual_mm'],now['target_mm']
        detail=(f"{now['title']}从 {before:g} 增至 {after:g} mm，"
                + (f"距试算目标还差 {target-after:.1f} mm。" if after<target else f"达到试算目标 {target:g} mm。"))
        trial['reason']=detail+'另有得分更高或同分且改动更小的试排。'
        rank=(day['score'],-len(moves),-abs(delta))
        if best is None or rank>best[0]:
            best=(rank,candidate,day,trial,moves,detail,old,now)
    if best is None:
        if repair['attempted']:
            repair.update(status='retained',reason='各次试排未同时满足改善目标与原有检查，保留原案。')
        elif not limit:
            repair['reason']='本轮已达到试排次数上限，只做复核。'
        return q,data
    _,candidate,day,trial,moves,detail,old,now=best
    trial.update(adopted=True,reason=detail)
    repair.update(status='adopted',reason=detail,changes=moves,after_score=day['score'],
                  before_check=old,after_check=now)
    # Retain a reversible chain so the workbench can still draw the pre-edit state.
    items={p['id']:p for p in candidate['placements']}
    history=[]
    for p in q['placements']:
        updated=items[p['id']]
        if p['origin_mm']!=updated['origin_mm']:
            history.append(dict(id=p['id'],reason=detail,before_mm=p['origin_mm'],after_mm=updated['origin_mm'],
                                before_angle=p.get('rotation_deg',0),after_angle=updated.get('rotation_deg',0)))
    use=q['use_review']
    candidate['use_review'].update(before=use['before'],initial=use.get('initial') or use['checks'],
                                   moves=use.get('moves',[])+history)
    if q.get('scene_review') and candidate.get('scene_review'):
        original=q['scene_review']
        candidate['scene_review'].update(before=original['before'],initial=original.get('initial') or original['checks'],
                                          transfer=original.get('transfer'))
    candidate['allocation_notes']=list(q.get('allocation_notes',[]))
    candidate['allocation_notes'].append('已在候选方案中调整 '+trial['summary']+'。'+detail)
    return candidate,dict(day,id=data['id'],layout_hash=lv.exact_layout_hash(candidate),repair=repair)


def refine(brief,layouts,log):
    """Operate only on the first draft batch, keeping rejected poses local."""
    reports={}
    remaining=8
    for i,q in enumerate(layouts):
        if not _ready(q):
            continue
        others=[p for p in layouts if p is not q and _ready(p)]
        layouts[i],report=_optimize(brief,q,others,min(remaining,MAX_TRIALS))
        reports[report['id']]=report
        repair=report['repair']
        remaining-=repair['attempted']
        log(f"{report['id']} 全天场景试排 {repair['attempted']} 次。"+repair['reason'])
    return reports


def for_review(brief,layouts):
    """Recompute compact evidence from current placements including manual redraws."""
    rows=[]
    for q in layouts:
        if not _ready(q):
            continue
        day=day_scenes.review(brief,q)
        checks=[{k:c[k] for k in ('title','items','status','detail','actual_mm','target_mm') if k in c}
                for c in _checks(day).values() if c['status']!='pass' and c.get('applicable',True)]
        rows.append(dict(candidate=q['meta']['candidate_id'],summary=day['summary'],
                         attention=checks,coordination=_coordination(brief,q)['checks']))
    return rows


def prefer_tied(ties):
    """Only prefer a peer on the same known checks, with no risk traded for another."""
    if len(ties)<2:
        return
    reports=[]
    for row in ties:
        data=row.get('daily_review')
        if (not data or data.get('score') is None or data['layout_hash']!=lv.exact_layout_hash(row['layout'])
                or data['id']!=row['layout']['meta']['candidate_id']):
            return
        known={k:c for k,c in _checks(data).items() if c['status']!='unknown'}
        if not known:
            return
        reports.append(known)
    scores=[r['daily_review']['score'] for r in ties]
    if scores.count(max(scores))!=1:
        return
    best=scores.index(max(scores))
    win=reports[best]
    for peer in reports:
        if peer.keys()!=win.keys():
            return
        for k,c in peer.items():
            if (c.get('target_mm')!=win[k].get('target_mm') or c.get('items')!=win[k].get('items')
                    or day_scenes._credit(c)>day_scenes._credit(win[k])):
                return
    row=ties[best]
    row['tie_reason']=f"最高分并列，在 {len(win)} 项同口径生活场景检查中逐项未退步，全天试算得分较高。"
    return row


def record(session,chosen,pool):
    """A later redesign or manual edit only gets the current measurements."""
    director=session.director
    director.pop('daily_review',None)
    if not (session.brief.get('base_audit') or {}).get('ready') or not _ready(chosen['layout']):
        return
    plans=[]
    for row in pool:
        q=session.locked_layout if row is chosen else row['layout']
        if not _ready(q):
            continue
        report=row.get('daily_review')
        if not report or report['layout_hash']!=lv.exact_layout_hash(q) or report['id']!=q['meta']['candidate_id']:
            note=('按回传摆位复测，未自动移动家具。' if session.brief.get('_designer_receipt')
                  else '按本版最终摆位重新复测。')
            report=_report(q,day_scenes.review(session.brief,q),note)
        plans.append(dict(deepcopy(report),coordination=_coordination(session.brief,q)))
    director['daily_review']=dict(plans=plans,selected=session.locked_layout['meta']['candidate_id'],
                                  layout_hash=session.locked_layout_hash)


def current(session):
    director=session.director or {}
    report=director.get('daily_review')
    signature=(director.get('decision') or {}).get('daily_hash')
    if not report or fingerprint(report)!=signature or report['layout_hash']!=session.locked_layout_hash:
        return None
    if report['selected']!=session.locked_layout['meta']['candidate_id']:
        return None
    if not any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return None
    return report
