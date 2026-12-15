"""Read-only household options. Only verified placements on detached copies enter the report."""
from copy import deepcopy
from itertools import islice
from types import SimpleNamespace
import base64
import json
import math

import layout_validator as lv
import space_planner as sp
import use_diagram as ud
from design_research import flex_program as program, plan_metrics, home_routes, storage_fit
from house_bridge import avoidance
from . import day_repair, home_review, scenes, usability, fingerprint


def _scene_loss(old,new):
    # Adding an item can change the first automatically selected desk or cabinet.
    # Replay the original people and destinations rather than silently dropping them.
    checks={}
    for c in new['use_review']['checks']:
        if c['status']=='pass' or c['id'] not in checks:
            checks[c['id']]=c
    rank={'clear':2,'staggered':1,'conflict':0,'unknown':0}
    for prev in (old.get('scene_review') or {}).get('checks',[]):
        if prev['status'] not in ('clear','staggered'):
            continue
        req={k:prev[k] for k in ('id','label','level','allow_staggered','max_delay_s')}
        current=scenes._check(new,dict(req,actors=deepcopy(prev['requests'])),checks)
        if rank[current['status']]<rank[prev['status']]:
            return prev['label']+'的双人活动条件变差。'
        if sum(current.get('delay_s',[]))>sum(prev.get('delay_s',[]))+.001:
            return prev['label']+'的错峰等待增加。'
    return ''


def _loss(brief,q,t,added,baseline):
    if t['validation']['hard_conflicts']:
        return '存在未通过的几何或使用要求。'
    if avoidance._windows(t).keys()-avoidance._windows(q).keys():
        return '新增窗前遮挡风险。'
    widths=t['validation']['min_clear_widths']
    for k,w in q['validation']['min_clear_widths'].items():
        if w is not None and (widths.get(k) is None or widths[k]<w):
            return k+' 的最小净宽下降。'
    passed=lambda v:{(r['id'],tuple(r['sides'])) for r in v['use_review']['checks'] if r['status']=='pass'}
    if not passed(q)<=passed(t):
        return '已有操作面或到位路线受阻。'
    check=next((c for c in t['use_review']['checks'] if c['id']==added['id']),None)
    if not check or check['status']!='pass' or not check.get('route'):
        return '新增家具的操作面或到位路径未通过。'
    reason=_scene_loss(q,t)
    if reason:
        return reason
    after=home_review._evidence(brief,t)
    prior={c['id']:c for c in baseline['household']['checks']}
    now={c['id']:c for c in after['household']['checks']}
    for key,c in prior.items():
        if c.get('planned'):
            measured=now.get(key,{}).get('planned')
            if not measured or max(measured['delay_s'])>max(c['planned']['delay_s']):
                return '已有三人行程无法按原等待上限安排。'
    for a in baseline['study']['checks']:
        other=next((c for c in after['study']['checks'] if c['items']==a['items']),{})
        if (a['status']=='pass' and other.get('status')!='pass'
                or a.get('actual_mm') is not None and (other.get('actual_mm') or 0)<a['actual_mm']):
            return '原桌椅的退让条件变差。'
    return ''


def _preview(q,option):
    return _combined_preview(q,[option])


def _combined_preview(q,options):
    """Overlay the checked pose only. Neither floor-plan data nor titles carry markup."""
    drawing=ud.svg(q,scene=True)
    parts=[]
    for opt in options:
        area=opt.get('operation_mm')
        if area:
            parts.append(ud._poly(area,'#eeab3544','#c7761e',22))
        path=(opt.get('route') or {}).get('polyline')
        if path:
            parts.append(ud._line(path,'#2c70ad',34,True))
    all_items={p['id']:p for p in q['placements']}
    all_items.update({p['id']:p for opt in options for p in opt['placements']})
    for ident in (key for opt in options for key in opt['items']):
        body=lv.build_placement_obb(all_items[ident])
        center=[(a+b)/2 for a,b in zip(body[0],body[2])]
        parts.extend([ud._poly(body,'#0b7667','#075145',28),ud._text(center,ident,126,'white')])
    svg=drawing.removesuffix('</svg>')+''.join(parts)+'</svg>'
    return 'data:image/svg+xml;base64,'+base64.b64encode(svg.encode()).decode()


def _light(t,ident):
    links=plan_metrics._daylight(t)['metrics'].get('links',[])
    link=next((r for r in links if r['item']==ident),None)
    if not link:
        return dict(title='临窗线索',detail='未核实使用点与现有外窗的直达关系，实际亮度待核。'),None
    return (dict(title='临窗线索',detail=f"距 {link['window']} 约 {link['distance_mm']/1000:.2f} m，"
                 f"图面视线 {link['visible']}/3，未核实照度和遮挡高度。"),link['score'])


def _area(q,rid):
    rows=plan_metrics._space(q)['metrics'].get('rooms',[])
    return next((v['free_m2'] for v in rows if v['room_id']==rid),None)


def _existing(q,profile):
    for opt in islice(program.shared(q,profile),1):
        metric,score=_light(q,opt['items'][0])
        opt['metrics'].append(metric)
        yield dict(opt,light=score,loss=0,added_width=0,id='shared-'+opt['items'][0])


def _verified(brief,q,option,baseline,cache=None):
    from house_bridge import review
    p,=option['placements']
    rid=option['room_id']
    trial=deepcopy(q)
    trial['placements'].append(deepcopy(p))
    # Include any applicable mandatory access dimensions without changing the real layout.
    usability.apply_requirements(trial,(brief.get('director_assignment') or {}).get('requirements',[]))
    try:
        candidate=review.check(SimpleNamespace(brief=brief,locked_layout=trial),{})
    except ValueError as e:
        return None,str(e)[:130]
    reason=_loss(brief,q,candidate,p,baseline)
    if reason:
        return None,reason
    check=next(c for c in candidate['use_review']['checks'] if c['id']==p['id'])
    option=dict(option,operation_mm=check['polygon'],route=check['route'])
    before,after=(_area(v,rid) for v in (q,candidate))
    delta=round(before-after,3) if None not in (before,after) else None
    area=('缺少同口径矩形空地，未估算增减。' if delta is None else
          f'{before:g} → {after:g} ㎡，含通行空间。')
    route=option['route']['polyline']
    distance=sum(math.dist(u,v) for u,v in zip(route,route[1:]))/1000
    metrics=[dict(title='房内最大连续矩形空地',detail=area),
             dict(title='入口至使用侧',detail=f'沿试算路径约 {distance:.2f} m。')]
    light=None
    width=0
    if option['kind']=='work':
        metric,light=_light(candidate,p['id'])
        metrics.append(metric)
        private='bed' in program.functions(q)[rid]
        cost=('与睡眠共用房间，夜间通话可能影响休息。' if private else
              '需要错开会客和工作，不能保证独立隔音。')+'照明、插座及椅子实物尺寸另核。'
    else:
        old,new=(storage_fit.assess(v) for v in (q,candidate))
        good=lambda result:{row['id'] for row in result['items'] if row['status']=='pass'}
        if not (good(old)|{p['id']})<=good(new):
            return None,'原柜面或新增柜面未通过全宽操作复核。'
        width=round(new['usable_mm']-old['usable_mm'],1)
        metrics.append(dict(title='试放可用柜面',detail=f"预计增加 {width:g} mm，不计入本版已有柜宽。"))
        cost='仅试放开放式浅柜。改为平开门或抽屉需重算开启空间，现场核对墙面、窗台与插座。'
    if cache is not None:
        cache[(p['id'],)]=candidate
    return dict(option,items=[p['id']],status='pass',metrics=metrics,tradeoff=cost,
                id=option['kind']+'-'+p['id'],light=light,loss=delta,added_width=width),''


def _rank(pr,option):
    order=pr['order']
    kind=option['kind']
    private=option.get('private',False)
    score={'work':1,'storage':1,'shared':2}[kind]
    for interest in order:
        if interest==kind:
            score+=5
        elif interest=='work' and kind=='shared':
            score+=1
        elif interest=='daylight' and kind in ('work','shared') and option['light']:
            score+=4
        elif interest=='elder' and private:
            score-=2
        elif interest=='quiet' and kind=='shared':
            score-=4
        elif interest=='child' and kind=='shared':
            score+=1
    return (score,option['light'] or 0,option['added_width'],
            -(option['loss'] if option['loss'] is not None else math.inf))


def _plan(brief,q,pr,home,cache=None):
    from design_research import flex_fit,partition_options
    groups=program.functions(q)
    result=dict(id=q['meta']['candidate_id'],layout_hash=lv.exact_layout_hash(q),
                zones=program.zones(q,pr),options=[],excluded=[],priorities=pr['labels'],
                partition=partition_options.review(brief,q))
    if pr['frozen'] or len(q['placements'])>60:
        result['summary']='仅复核当前功能与分区，未增设试放。'
        return result
    options=list(_existing(q,pr))
    for kind in ('work','storage'):
        if kind in pr['blocked']:
            continue
        for item in flex_fit.candidates(brief,q,kind):
            rid=item['room_id']
            if not program.permitted(pr,q,rid,kind):
                continue
            if home is None:
                home=home_review._evidence(brief,q)
            verified,reason=_verified(brief,q,item,home,cache)
            if verified:
                options.append(dict(verified,private='bed' in groups[rid]))
            else:
                result['excluded'].append(dict(title=item['title'],reason=reason))
    options.sort(key=lambda x:_rank(pr,x),reverse=True)
    result['options']=options
    if options:
        text=f"可比较 {len(options)} 种独立用法，优先看「{options[0]['title']}」。每次只试一项，原图不变。"
    else:
        text='未找到满足本轮条件的空间借用方式，保留原分区。'
    result['summary']=text
    return result


def _source(brief):
    return fingerprint([brief.get('text'),brief.get('feedback_constraints'),
                        (brief.get('_remodel') or {}).get('evidence'),brief.get('study_pairs')])


def record(session,chosen,pool):
    from . import portfolio
    director=session.director
    director.pop('flex_review',None)
    brief=session.brief
    pr=program.profile(brief)
    if (pr['disabled'] or not (brief.get('base_audit') or {}).get('ready')
            or not day_repair._ready(chosen['layout'])):
        return
    plans=[]
    rows=[]
    main=None
    for r in pool:
        q=session.locked_layout if r is chosen else r['layout']
        if not day_repair._ready(q) or 'total' not in r:
            continue
        home=r.get('home_review')
        if home and home.get('layout_hash')!=lv.exact_layout_hash(q):
            home=None
        cache={}
        data=_plan(brief,q,pr,home,cache)
        if not pr['frozen'] and len(q['placements'])<=60:
            rows.append(portfolio.compare(brief,q,data,home,cache))
        # Polygon helpers may use tuples. Sign and serve the same JSON shape as the saved project.
        plans.append(json.loads(json.dumps(data,ensure_ascii=False,allow_nan=False)))
        if r is chosen:
            main=data
    if main:
        director['flex_review']=dict(selected=main['id'],layout_hash=session.locked_layout_hash,plans=plans,
            source=_source(brief),summary=f"当前草图 {main['id']}，"+main['summary'])
        if any(r['id']==main['id'] for r in rows) and any(len(r['entries'])>1 for r in rows):
            result=portfolio.select(rows,main['id'])
            if result:
                director['flex_review']['portfolio']=json.loads(json.dumps(result,ensure_ascii=False,allow_nan=False))


def current(session,*,preview=False):
    director=session.director or {}
    report=director.get('flex_review')
    if (not report or not session.locked_layout or report['layout_hash']!=session.locked_layout_hash
            or report['source']!=_source(session.brief) or report['selected']!=session.locked_layout['meta']['candidate_id']
            or (director.get('decision') or {}).get('flex_hash')!=fingerprint(report)):
        return None
    layouts={r['layout']['meta']['candidate_id']:r['layout'] for r in session.brief.get('_pool',[])}
    layouts[report['selected']]=session.locked_layout
    if not any(p['id']==report['selected'] and p['layout_hash']==report['layout_hash'] for p in report['plans']):
        return None
    if not preview:
        return report
    out=deepcopy(report)
    for p in out['plans']:
        q=layouts.get(p['id'])
        if not q or lv.exact_layout_hash(q)!=p['layout_hash']:
            return None
        p['base_preview']=ud.uri(q,scene=True)
        for option in p['options']:
            option['preview']=_preview(q,option)
    if 'portfolio' in out:
        from . import portfolio
        portfolio.previews(out,layouts)
    return out
