"""Ground pre-sketch critique in the approved base, local materials and measured use."""
from copy import deepcopy
import math
import re

import layout_validator as lv
import space_planner as sp
from spatial_workflow import alternative_key
from design_research import concepts
from design_research.case_studies import windows, ERRORS
from design_research.space_options import SOFA, _risks
from . import alternatives, decisions

TRIGGER=r'审美(?:评估|评价|评审|优化|迭代|校审|复核)|优化审美|视觉(?:焦点|优化|构图)|设计美感|美感优化|客餐对齐|客餐对轴'
# Local search settings, never a standard for interior dimensions or aesthetic merit.
MAX_SHIFT=350
MIN_GAIN=20
COLOURS={'M03':'苔绿|绿色','M06':'蓝灰|蓝色','M08':'赤陶|陶土色'}
MATERIALS={**COLOURS,'M02':'浅橡木|橡木|木纹|木色|木质|木饰面',
           'M05':'烟熏木|木纹|木色|木质|木饰面','M01':'暖白|白色','M04':'灰米色','M07':'浅砂色'}
NEG=r'(?:不想要|不要|不用|不使用|不喜欢|避开|避免|禁止|禁用|取消|去掉|拒绝|别用)'


def preferences(clauses,explicit):
    # Most recent feedback comes first, followed by the original brief.
    banned=[]
    desired=None
    for code,pattern in MATERIALS.items():
        for i,line in enumerate(clauses):
            match=re.search(pattern,line)
            if not match:
                continue
            if re.search(NEG+r'.{0,7}$',line[:match.start()]):
                banned.append(code)
            elif (code in COLOURS and re.search('点缀|强调色|软装|配色|织物',line)
                  and not re.search('或|二选一|比较|对比|不要|不用|禁用|避免',line)):
                choice=(i,match.start(),code)
                if desired is None or choice<desired:
                    desired=choice
            break
    text='。'.join(clauses)
    return dict(explicit=explicit,banned=banned,accent=desired[2] if desired else None,
                read_only=bool(re.search(r'只(?:做)?(?:评价|评审|诊断|分析|看建议)|仅(?:评审|评价|分析)|(?:不要|不做|无需|禁止|不允许|取消)(?:自动)?(?:审美优化|返修|修改|调整|迭代)',text)),
                keep_axis=bool(re.search(r'不对齐|不对轴|不要.{0,5}对齐|错落|不对称|保留偏轴|只改(?:颜色|配色|材质|风格)',text)),
                keep_colour=bool(re.search(r'(?:配色|材质|颜色|色板)(?:保持)?不变|不改(?:配色|材质|颜色|色板)|只调整家具',text)))


def finishes(codes,info,layout):
    """Only reviewed local swatches are eligible. Never silently reintroduce a banned one."""
    settings=info.get('visual') or {}
    banned=set(settings.get('banned',[]))
    cid=layout.get('meta',{}).get('candidate_id')
    change=(info.get('accents') or {}).get(cid)
    if change in COLOURS and change==settings.get('accent') and change not in banned:
        codes[-1]=change
    if banned.intersection(codes):
        return [],'原色板涉及用户排除的用材或颜色，暂不派发，按任务书选样。'
    if change==codes[-1]:
        return codes,'以'+concepts.FINISH[change][0]+'作小面积点缀，保留原有墙面与主材。'
    return codes,''


def _centre(item):
    return [sum(a)/4 for a in zip(*lv.build_placement_obb(item))]


def _pair(layout):
    """One unambiguous sofa facing a table in the same zone, projected on its width axis."""
    items=layout['placements']
    pairs=[(p,q) for p in items if p['category'] in SOFA and p.get('room_id')
           for q in items if q['category'] in sp._TABLE and q.get('room_id')==p['room_id']]
    if len(pairs)!=1:
        return
    sofa,table=pairs[0]
    if sofa.get('front_axis','+y') not in ('+y','+Y'):
        return
    a,b=_centre(sofa),_centre(table)
    theta=math.radians(sofa.get('rotation_deg',0))
    u=(math.cos(theta),math.sin(theta))
    dx,dy=lv._sub(b,a)
    if u[0]*dy-u[1]*dx<=0:
        return
    gap=dx*u[0]+dy*u[1]
    return dict(sofa=sofa['id'],table=table['id'],room=sofa['room_id'],offset_mm=round(abs(gap),2),
                sofa_center=a,table_center=b,shift=[round(-gap*x,5) for x in u])


def assess(layout,board):
    """Five evidence lines, no pseudo-precision about taste, illuminance or a finished photograph."""
    result=dict(candidate=board['candidate'],facts={})
    facts=result['facts']
    try:
        items=layout['placements']
        rooms={r['id']:r for r in layout['rooms']}
        living=sorted({p['room_id'] for p in items if p['category'] in SOFA and p.get('room_id') in rooms})
        basis=living or [r for r in board.get('rooms',[]) if r in rooms]
        ratios=[]
        for rid in basis:
            area=lv.polygon_area(rooms[rid]['polygon'])
            if area>0:
                occupied=sum(lv.polygon_area(lv.build_placement_obb(p)) for p in items if p.get('room_id')==rid)
                ratios.append(f'{rid} 约 {area/1e6:.2f} ㎡，家具投影合计占 {occupied/area:.1%}')
        facts['空间比例']='。'.join(ratios) or '缺少可计算的分区边界。'
        pair=_pair(layout)
        if pair:
            result['axis']=pair
            facts['视觉焦点']=(f"{pair['room']} 以沙发 {pair['sofa']} 为参照，餐桌 {pair['table']} "
                            f"偏离沙发中轴约 {pair['offset_mm']:.0f} mm。是否采用对称构图由总监评审。")
        else:
            facts['视觉焦点']='未找到唯一的同区正向客餐组合，不强制对轴。请结合实际视线选择焦点。'
        swatches=board.get('palette',[])
        result['swatches']=[s['id'] for s in swatches]
        facts['材质协调']=('、'.join(f"{m['name']} {m['weight']}%" for m in swatches)+'。需结合现场样板确认色差。'
                          if swatches else board.get('look') or '缺少可核对的色板。')
        light=windows(layout)
        adjacent=[rid+' 与 '+w[0] for rid in basis for w in light.get(rid,[])]
        facts['采光线索']=('关联窗段 '+'、'.join(adjacent)+'。' if adjacent else '主要分区未匹配到相邻窗段。')+'实际照度和遮挡待核。'
        missing=sorted({p['room_id'] for p in items if p['category'] in concepts.BED
                        and p.get('room_id') and not light.get(p['room_id'])})
        facts['设计完整性']=(f"家具落位 {len(items)} 件，待排 {len(layout.get('unplaced_items',[]))} 件，"
                            f"未完成路径 {len(layout.get('unresolved_routes',[]))} 条。"+
                            ('睡眠区 '+'、'.join(missing)+' 的邻窗关系待核。' if missing else '核对现场条件与任务书漏项。'))
    except ERRORS:
        result['incomplete']=True
        for key in ('空间比例','视觉焦点','材质协调','采光线索','设计完整性'):
            facts.setdefault(key,'缺少本版平面依据，暂不评价。')
    return result


def _evidence(row,info):
    layout=row['layout']
    board=concepts.report(info,[layout])['rows'][0]
    ev=assess(layout,board)
    ev['scores']={k:row['review']['dimensions'][k] for k in ('审美','氛围')}
    ev['checks']=dict(usage=layout.get('use_review',{}).get('after'),
                      scenes=layout.get('scene_review',{}).get('after'),
                      widths=row['report'].get('min_clear_widths',{}),
                      geometry=row['report']['soft_scores']['s_geom_total'])
    return ev


def _eligible_group(brief,layout,axis):
    table=next(p for p in layout['placements'] if p['id']==axis['table'])
    group=table.get('group_id')
    members=[p for p in layout['placements'] if p.get('group_id')==group] if group else [table]
    if group:
        _,seats=sp._dining(members)
        if not seats or any(not sp._number(q.get('pullback_mm')) or q['pullback_mm']<=0 for q in seats):
            return []
    locked=alternatives.locked_ids(brief,layout)|alternatives._blocked(layout)
    if any(p['id'] in locked or not p.get('solver_positioned') or
           p.get('room_id')!=axis['room'] for p in members):
        return []
    return [p['id'] for p in members]


def _shift(base,ids,vector):
    trial=deepcopy(base)
    moves=[]
    for p in trial['placements']:
        if p['id'] not in ids:
            continue
        before=p['origin_mm']
        p['origin_mm']=[x+d for x,d in zip(before,vector)]
        if not sp._inside(sp._footprint(p),sp._room(trial,p)):
            return None,[]
        angle=p.get('rotation_deg',0)
        moves.append(dict(id=p['id'],before_mm=before,after_mm=p['origin_mm'],before_angle=angle,
                          after_angle=angle,reason='在原分区内微调餐组，缩小客餐轴线偏移'))
    return sp.refresh_advice(trial),moves


def _geometry_reason(base,trial,used):
    if trial['validation']['hard_conflicts']:
        return '几何、退椅或任务条件未通过'
    if not trial.get('scene_review') or not trial.get('use_review'):
        return '缺少使用面或双人复核结果'
    if _risks(trial)-_risks(base):
        return '增加洞口通行风险'
    passed={(c['id'],tuple(c['sides'])) for c in base['use_review']['checks'] if c['status']=='pass'}
    for c in trial['use_review']['checks']:
        if (c['id'],tuple(c['sides'])) in passed and c['status']!='pass':
            return c['id']+' '+c['label']+' 使用受限'
    for name,label in (('s_geom_total','几何评分'),('daylight_access','窗前检查评分')):
        if trial['validation']['soft_scores'][name]<base['validation']['soft_scores'][name]:
            return label+'下降'
    return alternatives._better(base,trial,used,require_scene_gain=False)


def _alignment(engine,s,row,axis,used,log):
    brief=s.brief
    base=row['layout']
    if not axis or axis['offset_mm']<MIN_GAIN:
        return
    if axis['offset_mm']>MAX_SHIFT:
        log.append('客餐偏移超过局部试排范围，保留原位。')
        return
    if (not base.get('scene_review') or not base.get('use_review') or brief.get('_remodel')
            or brief.get('_space_options') or len(base['placements'])>60):
        log.append('其他专项试排或使用依据不足，保留原位。')
        return
    ids=_eligible_group(brief,base,axis)
    if not ids:
        log.append('餐组受固定位置、路径或退椅条件限制，保留原位。')
        return
    for fraction in (1,.75,.5,.25):
        vector=[d*fraction for d in axis['shift']]
        amount=math.hypot(*vector)
        if amount<MIN_GAIN:
            break
        trial,moves=_shift(base,ids,vector)
        if trial:
            trial=alternatives.review(engine.review_use(s,trial,log=False,optimize=False))
            reason=_geometry_reason(base,trial,used)
        else:
            reason='越出原分区'
        if reason:
            log.append(f'平移 {amount:.0f} mm 未采纳，{reason}。')
            continue
        after=_pair(trial)
        if not after or axis['offset_mm']-after['offset_mm']<MIN_GAIN:
            continue
        old=base['use_review']
        trial['use_review'].update(before=old['before'],initial=old['initial'] or old['checks'],
                                   moves=old['moves']+moves)
        # Preserve any earlier cross-scheme comparison without replaying its old final checks.
        for key in ('before','initial','transfer','trials'):
            if key in base['scene_review']:
                trial['scene_review'][key]=base['scene_review'][key]
        return trial,dict(action='客餐对轴',items=ids,shift_mm=vector,
                          change=f"餐组整体平移约 {amount:.0f} mm，偏轴 {axis['offset_mm']:.0f} → {after['offset_mm']:.0f} mm")


def _reject(old,trial):
    if trial['report']['hard_conflicts']:
        return '总监复审发现必选要求未满足'
    a,b=old['review'],trial['review']
    if set(b['red_flags'])-set(a['red_flags']):
        return '总监复审新增体验风险'
    if b['score']<a['score']:
        return '专业总分下降'
    if any(b['dimensions'][k]<v for k,v in a['dimensions'].items()):
        return '专业分项下降'
    met={r['requirement_id'] for r in a['checks'] if r['status']=='met'}
    if any(r['requirement_id'] in met and r['status']!='met' for r in b['checks']):
        return '原已满足的要求退步'
    return ''


def _proposal(engine,s,row,info,mode,used):
    record=row['aesthetic']
    initial=record['current']
    setting=info['visual']
    if setting['read_only'] or initial.get('incomplete'):
        return
    if mode=='geometry':
        if (info['fixed'] or setting['keep_axis'] or not setting['explicit'] and
                min(initial['scores'].values())>=8):
            return
        return _alignment(engine,s,row,initial.get('axis'),used,record['notes'])
    code=setting['accent']
    if (setting['keep_colour'] or not code or code in setting['banned'] or
            code in initial['swatches']):
        return
    cid=initial['candidate']
    candidate=dict(info,accents={**info.get('accents',{}),cid:code})
    palette=concepts.report(candidate,[row['layout']])['rows'][0]['palette']
    if not palette or palette[-1]['id']!=code:
        return
    info['accents']=candidate['accents']
    old=concepts.FINISH[initial['swatches'][-1]][0] if initial['swatches'] else '原色板停用'
    return deepcopy(row['layout']),dict(action='点缀色',change=old+' → '+concepts.FINISH[code][0])


def refine(engine,s,pool):
    """At most two extra director batches. Only approved local changes reach the scoring pool."""
    info=s.brief['research']['concepts']
    setting=info.get('visual')
    if not setting or s.brief.get('_style_feedback'):
        return
    active=[r for r in pool if r.get('review') and not r['report']['hard_conflicts']]
    for row in active:
        ev=_evidence(row,info)
        row['aesthetic']=dict(before=ev,current=ev,rounds=[],notes=[])
    if setting['read_only']:
        for row in active:
            row['aesthetic']['notes'].append('仅评价，未做自动返修。')
        return
    if not active:
        return
    for mode in ('geometry','accent'):
        # The director may recalculate comparison data. Keep unaccepted trials isolated.
        brief=deepcopy({k:v for k,v in s.brief.items() if k in
                        ('text','feedback_constraints','research','_remodel','_space_options')})
        trial_info=brief['research']['concepts']
        used={alternative_key(r['layout']) for r in active}
        pending=[]
        for row in active:
            try:
                proposal=_proposal(engine,s,row,trial_info,mode,used)
            except ERRORS:
                row['aesthetic']['notes'].append('局部复核资料不足，保留原稿。')
                continue
            if proposal:
                layout,change=proposal
                pending.append((row,layout,change))
                used.add(alternative_key(layout))
        if not pending:
            continue
        engine.log(s,f'审美返修 · {pending[0][2]["action"]}，总监复评 {len(pending)} 份试稿')
        try:
            reviews=engine.adapters.director.review(s.director,brief,[t[1] for t in pending])
        except (ValueError,TimeoutError,ConnectionError) as exc:
            # A missing task propagates to the orchestrator. A failed optional critique
            # must never replace the last independently reviewed layout.
            note='审美复评未获得有效结果，保留上次已评审版本。'
            for row,_,_ in pending:
                row['aesthetic']['notes'].append(note)
            engine.log(s,note+type(exc).__name__)
            break
        for row,layout,change in pending:
            cid=layout['meta']['candidate_id']
            trial=dict(layout=layout,report=layout['validation'])
            decisions.attach_findings(s.director,trial,reviews[cid])
            reason=_reject(row,trial)
            evidence=_evidence(trial,trial_info)
            if not reason and (evidence.get('incomplete') or
                    mode=='accent' and setting['accent'] not in evidence['swatches']):
                reason='缺少本轮改善的可核查依据'
            record=row['aesthetic']
            change.update(accepted=not reason,before=record['current']['scores'],after=evidence['scores'],
                          reason=reason or '复核通过，保留改动')
            record['rounds'].append(change)
            if not reason:
                row.update(trial)
                record['current']=evidence
                if mode=='accent':
                    info.setdefault('accents',{})[cid]=setting['accent']
            engine.log(s,f"{cid} · {change['change']} · {change['reason']}")
