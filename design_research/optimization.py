"""Bounded post-layout search. Keep a measured change or retain the original plan."""
from collections import Counter
from copy import deepcopy
from itertools import combinations, islice
import math
import re

from design_director import alternatives, usability, scenes
import layout_validator as lv
import space_planner as sp
from spatial_workflow import alternative_key
from . import household, remodel
from .space_options import _locks

REQUEST=(r'主动(?:空间|布局|设计|家具)?优化|主动(?:试排|改排)|优化家具组合|家具组合优化|异形空间(?:利用|优化)|'
         r'收纳(?:容量|柜宽|总宽|试排|优化|核算)|(?:优化|核算|检查|测算|试放|试排)(?:全屋)?收纳|'
         r'(?:厨卫|厨房|卫生间)(?:精细规划|优化|试排|诊断|复核)|(?:优化|检查|复核)(?:厨房|卫生间|厨卫)|缩短(?:长辈|老人)(?:动线|步行|路线)|减少错峰')
LENGTH=re.compile(r'(?:可用收纳柜宽|收纳柜总宽|收纳总宽|收纳柜宽|可用柜宽|收纳目标)'
                  r'(?:度|合计|目标|为|至少|达到|不低于|不得低于|不少于|希望|必须|约|总计|\s|[：:])*'
                  r'(\d+(?:\.\d+)?)\s*(毫米|厘米|米|mm|cm|m)(?![²³23a-z])',re.I)
LIMIT=12
ROUNDS=2


def request(brief, *, automatic=False):
    if not (brief.get('base_audit') or {}).get('ready'):
        return
    sources=[*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]
    trigger=next((s for s in sources if re.search(REQUEST,s) or LENGTH.search(s)),None)
    if not automatic and (not trigger or re.search(remodel.NEG+r'(?:做|进行|再做|启用|考虑)?(?:'+REQUEST+')',trigger)):
        return
    text='。'.join(sources)
    target=None
    required=False
    for clause in re.split('[，,。；;！\n]',text):
        if re.search('取消(?:原有|原)?(?:收纳|柜宽)(?:目标|要求|限制)',clause):
            break
        match=LENGTH.search(clause)
        if match and not re.search('不要求|不用|无需|取消|不要|不设',clause):
            n=float(match[1])*{'毫米':1,'mm':1,'厘米':10,'cm':10,'米':1000,'m':1000}[match[2].lower()]
            if 0<n<=1000000:
                target=round(n,2)
                required=bool(re.search('必须|至少|不得低于|不少于|不低于|硬性',clause))
            break
    frozen=bool(re.search(remodel.FREEZE+'|只核算|只做检查|仅检查|仅核算|只做诊断|不改变家具位置',text))
    general=automatic or bool(re.search('主动|家具组合|异形空间',trigger))
    if not general and not re.search('优化|试排|试放|缩短|减少错峰',text):
        frozen=True
    return dict(target_mm=target,required=required,frozen=frozen,general=general,
                wet=general or bool(re.search('厨卫|厨房|卫生间',text)),
                storage=(general or target is not None or '收纳' in trigger) and not bool(
                    re.search(remodel.NEG+r'(?:新增|添加|试放|试排|增设|建议)(?:任何)?(?:收纳|柜)',text)),
                elder=bool(re.search(r'(?:长辈|老人)[^。；，]{0,10}(?:少走|便捷|缩短|动线|步行|距离)|缩短(?:长辈|老人)',text)),
                wait_first=bool(re.search('错峰优先|减少错峰|不增加等待|等待时间优先',text)),
                rows={})


def configure(brief,scope,raw,options):
    scope=deepcopy(scope)
    scope['pinned']=sorted(_locks(brief,raw))
    for q in options:
        if scope['elder']:
            q['design_basis']['elder_access']=True
    brief['_optimization']=scope


def metrics(q):
    from . import wet_study
    wet=wet_study.assess(q)
    kitchens=[r for r in wet['rooms'] if r['kind']=='kitchen']
    use=q.get('use_review',{}).get('after',{})
    info=q.get('scene_review',{})
    scenes=info.get('after',{})
    waits=[max(c.get('delay_s') or [0]) for c in info.get('checks',[]) if c['status'] in ('clear','staggered')]
    elder=household.diagnose(q,[])['metrics']['elder_mm']
    return dict(elder_mm=elder,pass_count=use.get('passed',0),clear=scenes.get('clear',0),
                staggered=scenes.get('staggered',0),conflict=scenes.get('conflict',0),
                delay_s=round(max(waits),3) if waits else None,
                wet_risks=wet['risks'] if wet['rooms'] else None,
                work_mm=kitchens[0].get('work_mm') if len(kitchens)==1 else None)


def _preserve(q,t,brief,extra=False,*,landing=None):
    """Do not replace any verified result with absent data or a different scenario."""
    if t['validation']['hard_conflicts']:
        return '复查未通过'
    if any(t.get(k)!=q.get(k) for k in ('base_revision','envelope','rooms','connections','constraints',
                                         'cards','zones','planning_requirements')):
        return '底图或任务发生变化'
    if t.get('circulation')!=q.get('circulation'):
        if not landing:
            return '底图或任务发生变化'
        from .route_options import verified_change
        if not verified_change(brief,q,t,landing):
            return '原路线任务、门洞或室内落点未通过复核'
    if not {c['opening_id'] for c in t.get('opening_risks',[])}<={c['opening_id'] for c in q.get('opening_risks',[])}:
        return '开口风险增加'
    widths=t['validation']['min_clear_widths']
    if any(w is not None and (widths.get(k) is None or widths[k]<w) for k,w in q['validation']['min_clear_widths'].items()):
        return '既有通道变窄'
    def passed(layout):
        return {(v['id'],tuple(v['sides'])) for v in layout.get('use_review',{}).get('checks',[]) if v['status']=='pass'}
    if not passed(q)<=passed(t):
        return '损失已通过的使用要求'
    def activities(layout):
        return {v['id']:v for v in layout.get('scene_review',{}).get('checks',[])}
    old,new=activities(q),activities(t)
    for k,c in old.items():
        if (k not in new or c['requests']!=new[k]['requests']
                or alternatives.RANK[c['status']]>alternatives.RANK[new[k]['status']]
                or (c['status']!='unknown' and new[k]['status']=='unknown')
                or (c['status']=='unknown' and new[k]['status']=='conflict')):
            return '原有双人场景退步'
    if any(new[k]['status']!='clear' for k in new.keys()-old.keys()):
        return '新增场景未能同时通过'
    if not extra:
        if t['validation']['soft_scores']['s_geom_total']<q['validation']['soft_scores']['s_geom_total']:
            return '几何评分降低'
        lost=alternatives._lost_preference(q,t,brief)
        if lost:
            return lost
    a,b=(household.diagnose(l,[])['metrics'] for l in (q,t))
    if any(b['elder_paths'].get(k,math.inf)>n for k,n in a['elder_paths'].items()):
        return '长辈到位路径退步'
    if a['sleep_crossings'] is not None and (b['sleep_crossings'] is None or b['sleep_crossings']>a['sleep_crossings']):
        return '新增卧室穿行或缺少证据'
    return ''


def _priority_groups(q,scope):
    """Focus on the actual participants or blockers, not a fixed furniture order."""
    hints={}
    checks=q.get('use_review',{}).get('checks',[])
    for c in checks:
        if c['status']=='blocked':
            for ident in [c['id'],*c.get('blockers',[])]:
                hints.setdefault(ident,'疏通 '+c['id']+' 的使用侧')
    rows=q.get('scene_review',{}).get('checks',[])
    for c in rows:
        if c['status']=='conflict':
            for ident in c['objects']:
                hints.setdefault(ident,'改善双人活动冲突')
    if scope['elder']:
        for p in q['placements']:
            if p.get('resident')=='elder' and usability._kind(p)=='bed':
                hints.setdefault(p['id'],'缩短入口到长辈床侧的行程')
    for c in sorted(rows,key=lambda x:-max(x.get('delay_s') or [0])):
        if c['status']=='staggered':
            for ident in c['objects']:
                hints.setdefault(ident,'减少双人错峰等待')
    for p in q['placements']:
        if p['id'] in hints:
            continue
        if any(x.get('room_id')==p.get('room_id') and x['id'] in hints for x in q['placements']):
            hints[p['id']]='调整同区家具组合，改善操作空间'
    return hints


def _attached(p,room):
    """Keep at least one complete short bed edge on a room edge. No structural inference."""
    poly=lv.build_placement_obb(p)
    short=min(p['size_mm'][k] for k in ('width','depth'))
    return any(math.dist(a,b)<=short+1e-4 and any(
        max(lv._point_to_segment_dist(v,c,d) for v in (a,b))<1 for c,d in lv._polygon_edges(room))
        for a,b in lv._polygon_edges(poly))


def _free(group,pinned):
    return all(p['id'] not in pinned and p.get('room_id') and not any(p.get(k) for k in
               ('fixed','locked','zone_id','joinery','structural','plumbed','anchored'))
               and p.get('movable') is not False and (p.get('movable') is True or p.get('solver_positioned') is True)
               for p in group)


def _placements(q,group):
    room=sp._room(q,group[0])
    if not sp._polygon(room):
        return
    ids={p['id'] for p in group}
    blocks=list(sp._obstacles(q,[p for p in q['placements'] if p['id'] not in ids]))
    candidates=[]
    seen=set()
    for change in usability._poses(q,group):
        if any(usability._kind(p)=='bed' and not _attached(p,room) for p in change.values()):
            continue
        if not usability._clear(q,change,room,blocks):
            continue
        sig=tuple((k,tuple(round(n) for n in sp._bbox(sp._footprint(p))),
                   0 if usability._kind(p)=='bed' and not p.get('use_space') else p['rotation_deg']) for k,p in change.items())
        if sig in seen:
            continue
        seen.add(sig)
        candidates.append(change)
    # Sample both local adjustments and different orientations/edges.
    if len(candidates)<=LIMIT:
        yield from candidates
    else:
        yield from candidates[:3]
        for i in range(LIMIT-3):
            yield candidates[3+round(i*(len(candidates)-4)/(LIMIT-4))]


def _proposals(q,scope,pinned,wet):
    from . import wet_study
    items={p['id']:p for p in q['placements']}
    wet_ids={room['room_id'] for room in wet['rooms']}
    if scope['wet'] and (wet['risks'] or any(room.get('work_mm') for room in wet['rooms'])):
        for a in wet_study.proposals(q,limit=4):
            p=items[a['id']]
            if not p.get('group_id') and _free([p],pinned) and (not p.get('fixed_rotation') or
                    p.get('rotation_deg',0)==a['rotation_deg']):
                yield {p['id']:dict(p,origin_mm=a['origin_mm'],rotation_deg=a['rotation_deg'])},a['reason']
    streams=[]
    visited=set()
    for ident,goal in _priority_groups(q,scope).items():
        p=items.get(ident)
        if not p or ident in visited or p.get('room_id') in wet_ids:
            continue
        if not scope['general'] and not scope['wait_first'] and not (
                (scope['elder'] and p.get('resident')=='elder') or
                (scope['storage'] and usability._kind(p)=='wardrobe')):
            continue
        g=p.get('group_id')
        group=[v for v in items.values() if g and v.get('group_id')==g] if g else [p]
        visited.update(v['id'] for v in group)
        if (not _free(group,pinned) or not all(v.get('room_id')==p.get('room_id') for v in group)
            or any(not usability._kind(v) and v['category'] not in sp._TABLE|sp._CHAIR for v in group)):
            continue
        streams.append((_placements(q,group),goal))
        if len(streams)>=3:
            break
    if not streams:
        return
    # Keep a budget for the diagnosis with highest priority.
    first,reason=streams[0]
    for change in islice(first,6):
        yield change,reason
    while streams:
        for generator,goal in streams[:]:
            change=next(generator,None)
            if change:
                yield change,goal
            else:
                streams.remove((generator,goal))


def _trial(q,change):
    draft=deepcopy(q)
    for k in ('validation','use_review','scene_review'):
        draft.pop(k,None)
    for p in draft['placements']:
        if p['id'] in change:
            v=change[p['id']]
            p.update(origin_mm=list(v['origin_mm']),rotation_deg=v['rotation_deg'])
    return sp.refresh_advice(draft)


def _impact(old,new,scope,wet_gain,work_saved):
    use=new['pass_count']-old['pass_count']
    clear=new['clear']-old['clear']
    solved=old['conflict']-new['conflict']
    walk=old['elder_mm']-new['elder_mm'] if (scope['elder'] and old['elder_mm'] and new['elder_mm']) else 0
    wait=(old['delay_s'] or 0)-(new['delay_s'] or 0)
    if wait<-.001 and (scope['wait_first'] or not (walk>=100 or clear or solved or use or wet_gain)):
        return
    if not (wet_gain or work_saved>0 or use or clear or solved or walk>=100 or wait>=.1):
        return
    return (use,solved,clear,wet_gain,work_saved,walk,wait)


def _work_gain(a,b):
    after={r['room_id']:r for r in b['rooms']}
    saved=0
    for room in a['rooms']:
        other=after.get(room['room_id'],{})
        if room.get('work_mm'):
            if not other.get('work_mm') or other['work_mm']>room['work_mm']:
                return -1
            saved+=room['work_mm']-other['work_mm']
        passes={c['label'] for c in other.get('checks',[]) if c['status']=='pass'}
        if any(c['label'] not in passes for c in room['checks'] if c['status']=='pass'):
            return -1
    return saved


def _longer_route(old,new):
    def lengths(q):
        for c in q.get('use_review',{}).get('checks',[]):
            points=c.get('route',{}).get('polyline',[])
            if points:
                yield (c['id'],tuple(c['sides'])),sum(math.dist(a,b) for a,b in zip(points,points[1:]))
    updated=dict(lengths(new))
    return any(updated.get(k,math.inf)>n+1 for k,n in lengths(old))


def _baseline(q):
    data=metrics(q)
    return dict(candidate=q['meta']['candidate_id'],attempts=0,accepted=0,moves=[],before=data,after=data,notes=[])


def improve(q,brief,review,seen):
    from . import wet_study
    scope=brief['_optimization']
    row=_baseline(q)
    notes=row['notes']
    pinned=alternatives.locked_ids(brief,q)|{card.get('object_id') for _,card in q.get('cards',[])}
    pinned.update(c.get('to_item_room') for c in q.get('circulation',[]) if c.get('fixed'))
    if scope['frozen'] or (brief.get('_remodel') or {}).get('frozen'):
        notes.append('按要求只做诊断，保留全部摆位。')
        return q,row
    if (q['validation']['hard_conflicts'] or not q.get('rooms') or not q.get('placements')
            or len(q['placements'])>60 or q.get('unplaced_items') or q.get('unresolved_routes')):
        notes.append('清单或校审条件不满足本轮局部试排，保留原方案。')
        return q,row
    refused=Counter()
    visited={alternative_key(q)}
    for _ in range(ROUNDS):
        best=None
        wet=wet_study.assess(q)
        old=row['after']
        for change,goal in islice(_proposals(q,scope,pinned,wet),LIMIT):
            trial=_trial(q,change)
            key=alternative_key(trial)
            if key in seen or key in visited:
                continue
            visited.add(key)
            row['attempts']+=1
            t=review(trial)
            why=_preserve(q,t,brief)
            if why:
                refused[why]+=1
                continue
            wet2=wet_study.assess(t)
            saved=_work_gain(wet,wet2)
            if saved<0 or wet2['risks']>wet['risks'] or wet2['unknown']>wet['unknown']:
                refused['厨卫使用条件退步']+=1
                continue
            new=metrics(t)
            rank=_impact(old,new,scope,wet['risks']-wet2['risks'],saved)
            if rank and not any(rank[:-1]) and _longer_route(q,t):
                refused['不能以绕远换取少等']+=1
                continue
            if not rank:
                refused['没有足够改善或等待增加']+=1
                continue
            if best is None or rank>best[0]:
                best=rank,t,new,goal,change
        if not best:
            break
        rank,t,new,goal,change=best
        moves=[dict(id=p['id'],reason=goal,before_mm=p['origin_mm'],after_mm=change[p['id']]['origin_mm'],
                    before_angle=p.get('rotation_deg',0),after_angle=change[p['id']]['rotation_deg'])
               for p in q['placements'] if p['id'] in change]
        row['moves'].extend(moves)
        row['accepted']+=1
        row['after']=new
        if t.get('use_review'):
            first=q['use_review']
            t['use_review'].update(before=first['before'],initial=first['initial'] or first['checks'],moves=first['moves']+moves)
        if t.get('scene_review') and q.get('scene_review'):
            first=q['scene_review']
            t['scene_review'].update(before=first['before'],initial=first['initial'] or first['checks'],transfer=first.get('transfer'))
        q=t
    if not row['accepted']:
        notes.append('未找到符合条件且有明确改善的摆位，保留原方案。')
    if row['before']['delay_s'] is not None and (row['after']['delay_s'] or 0)>row['before']['delay_s']:
        notes.append('这次改排缩短了行程或改善使用条件，但最长错峰等待增加。')
    if refused:
        notes.append('未采用的主要原因包括'+'、'.join(f'{k}（{v} 次）' for k,v in refused.most_common(3))+'。')
    return q,row


def refine(brief,layouts,review,log):
    from . import storage_fit
    scope=brief['_optimization']
    used={alternative_key(q) for q in layouts}
    result=[]
    for q in layouts:
        improved,row=improve(q,brief,review,used)
        used.add(alternative_key(improved))
        if scope['required'] and not improved['validation']['hard_conflicts']:
            count=storage_fit.assess(improved,scope['target_mm'])
            if count['gap_mm']:
                report=improved['validation']
                report['hard_conflicts'].append(dict(code='STORAGE_WIDTH_REQUIRED',severity='error',
                    owner='空间规划师',objects=[i['id'] for i in count['items']],overlap_mm=0,
                    requirement=dict(text='复查明确指定的可用柜宽下限'),
                    hint=f"可用柜宽不足 {count['gap_mm']:g} mm，请实际配置可达且有开合依据的柜体，试放建议不计入。"))
                report['status']='FAIL'
        scope['rows'][row['candidate']]=dict(key=lv.exact_layout_hash(improved),row=row)
        log(f"{row['candidate']} 主动复测 {row['attempts']} 次，采纳 {row['accepted']} 轮，调整 {len(row['moves'])} 件次。")
        result.append(improved)
    return result


def _row(scope,q):
    saved=scope['rows'].get(q['meta']['candidate_id'])
    if saved and saved['key']==lv.exact_layout_hash(q):
        return saved['row']
    row=_baseline(q)
    row['notes'].append('摆位或复查证据更新，已按本版重测，旧版改排不参与对照。')
    return row


def for_review(brief,layouts):
    from . import storage_fit,wet_study
    scope=brief['_optimization']
    return [dict(_row(scope,q),storage=storage_fit.assess(q,scope['target_mm']),wet=wet_study.assess(q))
            for q in layouts]


def _probe(q,hints,brief,review,wet):
    """Probe exactly this set, including all new cabinet activities, in a disposable copy."""
    from . import wet_study
    trial=_trial(q,{})
    used={p['id'] for p in q['placements']}
    ids=[]
    for i,hint in enumerate(hints):
        ident=f'zz_storage_trial_{i}'
        while ident in used:
            ident+='_'
        ids.append(ident)
        item={k:hint[k] for k in ('room_id','origin_mm','rotation_deg','use_space')}
        item.update(id=ident,category='storage_cabinet',front_axis='+y',
                    size_mm=dict(width=hint['width_mm'],depth=hint['depth_mm']))
        trial['placements'].append(item)
    checked=review(sp.refresh_advice(trial))
    if _preserve(q,checked,brief,extra=True):
        return
    by_id={}
    for c in checked.get('use_review',{}).get('checks',[]):
        if c['status']=='pass':
            by_id.setdefault(c['id'],c)
    if not all(i in by_id for i in ids):
        return
    after=wet_study.assess(checked)
    if _work_gain(wet,after)<0 or after['risks']>wet['risks'] or after['unknown']>wet['unknown']:
        return
    beds=[p['id'] for p in q['placements'] if usability._kind(p)=='bed']
    activities=[]
    for ident in ids:
        for dest in beds+[v for v in ids if v!=ident]:
            scenario=dict(id='trial',label='柜前驻留与另一人到位',level='advisory',allow_staggered=False,
                          max_delay_s=scenes.DELAY,actors=[scenes._person(ident,ident),scenes._person('outside',dest)])
            activity=scenes._check(checked,scenario,by_id)
            if activity['status']!='clear':
                return
            label=by_id[dest]['room_id']+' 试放柜' if dest in ids else dest
            activities.append(dict(cabinet=by_id[ident]['room_id'],destination=label,
                                   status='clear',minimum_mm=round(activity['minimum_mm'],2)))
    return checked,[by_id[i]['polygon'] for i in ids],activities


def _suggestions(q,brief,review):
    from . import storage_fit,wet_study
    out=[]
    wet=wet_study.assess(q)
    for hint in storage_fit.proposals(q,limit=12):
        if any(v['room_id']==hint['room_id'] for v in out):
            continue
        probe=_probe(q,[hint],brief,review,wet)
        if not probe:
            continue
        result={k:hint[k] for k in ('room_id','origin_mm','rotation_deg','width_mm','depth_mm','reason','use_space')}
        out.append(dict(result,polygon=hint['footprint'],operation=probe[1][0],activities=probe[2]))
        if len(out)==3:
            break
    return out


def _combine(q,hints,brief,review,storage):
    from . import storage_fit,wet_study
    wet=wet_study.assess(q)
    target=storage['target_mm']
    if target and not storage['gap_mm']:
        return
    options=[]
    for size in range(2,len(hints)+1):
        for group in combinations(hints,size):
            result=_probe(q,group,brief,review,wet)
            if not result:
                continue
            checked,_,activities=result
            total=sum(v['width_mm'] for v in group)
            measured=storage_fit.assess(checked,target)
            if measured['usable_mm']+1e-4<storage['usable_mm']+total:
                continue
            ids=[h['room_id'] for h in group]
            options.append(dict(room_ids=ids,total_mm=total,usable_mm=measured['usable_mm'],
                gap_mm=measured['gap_mm'],activities=activities,
                notes=[f"同一副本内复查 {len(ids)} 处试放柜位，保留原方案使用侧、通行净宽和双人活动。",
                       "仅按无外伸柜门估算，未计入当前草图。"]))
    if options:
        if target:
            return min(options,key=lambda v:(v['gap_mm'],len(v['room_ids']),v['total_mm']))
        return max(options,key=lambda v:v['total_mm'])


def summary(brief,selected,pool,review):
    from . import storage_fit,wet_study
    scope=brief['_optimization']
    key=selected['meta']['candidate_id']
    layouts=[selected if r['layout']['meta']['candidate_id']==key else r['layout'] for r in pool]
    data=dict(selected=key,rows=[_row(scope,q) for q in layouts],
              storage=storage_fit.assess(selected,scope['target_mm']),wet=wet_study.assess(selected),
              suggestions=[],notes=['比较各方案局部改排前后的使用情况。错峰按已测场景中的最长单次等待统计。'])
    if (scope['storage'] and not scope['frozen'] and not selected.get('validation',{}).get('hard_conflicts')
            and selected.get('rooms') and len(selected.get('placements',[]))<=60):
        data['suggestions']=_suggestions(selected,brief,review)
        if data['suggestions']:
            data['combination']=_combine(selected,data['suggestions'],brief,review,data['storage'])
            data['notes'].append('仅合并复测通过的柜位可一起考虑。试放均未写入草图和出图数据。')
        else:
            data['notes'].append('本轮未找到通过复测的额外柜位。')
    return data
