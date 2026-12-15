"""Read-only comparison of one documented interior opening at a time.

Evidence is an explicit input from the project owner, never extracted from
drawings, prompts, previous study results or a candidate's own metadata. Only
measurements leave this module. The alternative envelope is never returned.
"""
from collections import defaultdict
from copy import deepcopy
import math

import geometry_reviewer as gr
import layout_validator as lv
import plan_reader
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director import scenes, usability

LIMIT = 3
ERRORS = (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError)
PARTITION = ('partition', '隔墙', '非承重隔墙')
VERIFIED = ('verified', 'confirmed', 'surveyed')
EXCLUDED = {'kitchen', 'bathroom', 'toilet', 'shaft', 'terrace', 'wet', 'balcony',
            'stairs', 'utility', 'equipment', 'garage', 'outside', '厨房', '卫生间', '阳台', '管井'}


def _locked(obj):
    return (obj.get('action','retain') != 'retain' or obj.get('is_load_bearing') is True
            or obj.get('interior',True) is not True or obj.get('services_clear',True) is not True
            or any(obj.get(k) for k in ('fixed','locked','protected','exterior','is_exterior',
                                        'is_external','structural','fire_rated','services','has_services',
                                        'is_fire_wall','is_shear_wall','is_structural'))
            or any(obj.get(k) in ('exterior','external','structural','shear','column','外墙','承重墙','剪力墙','柱')
                   for k in ('kind','type')))


def _evidence(wall, records, revision):
    if len(records) != 1:
        return '同墙资料重复，无法确认唯一试算条件' if records else '缺少独立复核记录'
    record=records[0]
    source=wall.get('source_ref')
    if not revision or record.get('base_revision') != revision:
        return '隔墙记录与当前底图版本不一致'
    if (not isinstance(source,str) or not source.strip() or source!=record.get('source_ref')
            or wall.get('status') not in VERIFIED or record.get('status')!='verified'):
        return '缺少一致的隔墙来源与已核状态'
    if (_locked(record) or record.get('kind')!='partition' or record.get('is_load_bearing') is not False
            or record.get('interior') is not True or record.get('services_clear') is not True):
        return '内隔墙、结构或管线条件未核清'
    proposed=record.get('proposed_width_mm')
    if (not isinstance(record.get('opening_id'),str) or not record['opening_id'].strip()
            or not gr.number(proposed) or proposed<=0):
        return '缺少有效的通口编号或拟比较宽度'
    return ''


def _strip(a,b,n,near,far):
    return [gr._move(p,n,d) for p,d in ((a,near),(b,near),(b,far),(a,far))]


def _sides(layout,wall,opening,proposed):
    """Require the full new span to face the two named spaces, including at concave notches."""
    env=layout['envelope']
    wid,oid=wall['id'],opening['id']
    if (opening.get('type')!='opening' or opening.get('status')!='confirmed'
            or opening.get('wall_id')!=wid or not gr.walkable(opening) or _locked(opening)
            or opening.get('leafless') is False or opening.get('has_leaf')
            or any(opening.get(k) is not None for k in (
                'hinge_pt','latch_pt','swing_dir','swing_angle_deg','leaf_thickness_mm'))):
        return None,'仅可比较已核实且与本墙对应的无扇通口'
    links=[r for r in layout['connections'] if r['opening_id']==oid]
    if len(links)!=1 or 'outside' in (links[0]['from_room'],links[0]['to_room']):
        return None,'外部入口或缺少唯一的两侧连接关系'
    if _locked(links[0]) or links[0].get('status') in ('design_assumption','unknown','unverified'):
        return None,'通口连接已锁定或仍为图面假设'
    if any(any(obj.get(key) in (wid,oid) for key in ('id','object_id','wall_id','opening_id'))
           for _,obj in layout.get('cards',[])):
        return None,'现有构造卡与墙体或通口绑定，须同步核对'
    owned={links[0]['from_room'],links[0]['to_room']}
    p,q=gr.opening_span(opening)
    if any(opening.get(k) is not None and (not gr.number(opening[k]) or
           abs(opening[k]-math.dist(p,q))>gr.SNAP) for k in ('width_mm','clear_width_mm')):
        return None,'通口已有宽度与两端坐标不一致'
    if proposed<=math.dist(p,q)+gr.EPS:
        return None,'比较宽度须大于现有通口跨度'
    center=[(x+y)/2 for x,y in zip(p,q)]
    along=lv._normalize(lv._sub(q,p))
    n=(-along[1],along[0])
    a,b=[gr._move(center,along,s*proposed/2) for s in (-1,1)]
    if any(lv._point_to_segment_dist(x,wall['start'],wall['end'])>gr.EPS for x in (a,b)):
        return None,'通口偏离墙轴或拟调整范围越过墙端'
    half=wall['thickness_mm']/2
    box=_strip(a,b,n,-half,half)
    approach=_strip(a,b,n,-half-proposed/2,half+proposed/2)
    if not sp._inside(box,env['boundary_polygon']):
        return None,'拟调整范围超出外框'
    if any(sp._collides(box,shape) for obj,shape in gr.obstacles(layout) if obj!=wid):
        return None,'拟调整范围涉及其他墙体或窗'
    for other in env['openings']:
        if other['id']==oid:
            continue
        sector=use_zone._sector(other) if other.get('type')=='door' else None
        if (sp._collides(box,list(gr.opening_span(other))) or
                (sector and use_zone._swing_overlap(approach,sector))):
            return None,'拟调整范围与其他开口或门扇扫掠重叠'
    sides=[]
    for sign in (-1,1):
        face=_strip(a,b,n,sign*half,sign*(half+proposed/2))
        adjacent=[r for r in layout['rooms'] if sp._inside(face,r['polygon'])]
        if len(adjacent)!=1:
            return None,'通口两侧没有完整、可核对的落脚区'
        room=adjacent[0]
        if (_locked(room) or room.get('kind') in EXCLUDED or room.get('status') in ('design_assumption','unknown','unverified')
                or any(k in str(room.get('name','')) for k in ('厨','卫','阳台','管井','设备','楼梯','露台'))):
            return None,'通口涉及锁定房间、厨卫或设备区域，保留现状'
        sides.append(room['id'])
    if set(sides)!=owned:
        return None,'相邻分区与记录的连接关系不符'
    points=[gr._move(center,n,s*(half+proposed/2)) for s in (-1,1)]
    return dict(start=list(a),end=list(b),sides=sides,points=points),''


def _jambs(layout,wall,points):
    """Recover the clear span from the remaining wall solids, not the proposed number."""
    a,b=points
    axis=lv._normalize(lv._sub(b,a))
    left=right=None
    for obj,u,v in gr.solid_segments(layout):
        if obj['id']!=wall['id']:
            continue
        lo,hi=sorted(lv._dot(axis,lv._sub(x,a)) for x in (u,v))
        if hi<=gr.EPS:
            left=hi if left is None else max(left,hi)
        elif lo>=math.dist(a,b)-gr.EPS:
            right=lo if right is None else min(right,lo)
        else:
            return None
    if left is None or right is None or abs(left)>gr.EPS or abs(right-math.dist(a,b))>gr.EPS:
        return None
    return right-left


def _crossing(layout,span,geometry,oid):
    """Require an actual uninterrupted crossing, not an unrelated detour in the same rooms."""
    a,b=geometry['points']
    source,dest=geometry['sides']
    route=dict(id='@partition_probe',from_room=source,to_room=dest,via_openings=[oid],
               target_clear_width_mm=span,polyline=[a,b])
    if sa.route_evidence(layout,route) or gr.route_blocker(route,list(gr.obstacles(layout))):
        return None
    if sp._route(layout,route,a,b)!=[list(a),list(b)]:
        return None
    errors,widths=lv.check_circulation_clear_widths(dict(layout,circulation=[route]))
    return None if errors else widths[route['id']]


def _review(layout):
    result=lv.validate_and_score_layout(layout)
    faults=result.hard_conflicts+sp.use_conflicts(layout)
    measured=usability.run(layout,optimize=False)
    usage=measured.get('use_review',{})
    pairs=scenes.assess(measured)
    faults+=usability.conflicts(usage)+scenes.conflicts(pairs)
    return dict(issues=len(faults),widths=result.min_clear_widths,usage=usage.get('after',{}),
                scenarios=pairs['after'],risks=[r['opening_id'] for r in sa.opening_risks(layout,layout['placements'])],
                passed=[c['id']+':'+','.join(c['sides']) for c in usage.get('checks',[]) if c['status']=='pass'],
                states={c['id']:c['status'] for c in pairs['checks']})


def _regression(before,after):
    if after['issues']:
        return '调整后仍有几何、通行或任务冲突'
    if any(w is not None and (after['widths'].get(k) is None or after['widths'][k]<w)
           for k,w in before['widths'].items()):
        return '已有路径变窄'
    if set(after['risks'])-set(before['risks']) or not set(before['passed'])<=set(after['passed']):
        return '新增开口风险或损失原有家具使用条件'
    ranks={'unknown':0,'conflict':1,'staggered':2,'clear':3}
    if any(ranks.get(after['states'].get(k),-1)<ranks[v] for k,v in before['states'].items()):
        return '已有双人场景退步'
    return ''


def _trial(layout,wall,record,baseline):
    oid=record['opening_id']
    row=dict(wall_id=wall['id'],action='原通口居中拓宽推演',status='blocked',before_mm=None,after_mm=None)
    op=next((x for x in layout['envelope']['openings'] if x['id']==oid),None)
    if not op:
        return dict(row,reason='记录对应的通口不存在')
    row['opening_id']=oid
    geometry,reason=_sides(layout,wall,op,record['proposed_width_mm'])
    if reason:
        return dict(row,reason=reason)
    changed=deepcopy(layout)
    proposal=next(x for x in changed['envelope']['openings'] if x['id']==oid)
    proposal.update(start=geometry['start'],end=geometry['end'])
    for key in ('width_mm','clear_width_mm'):
        if proposal.get(key) is not None:
            proposal[key]=record['proposed_width_mm']
    if not plan_reader.audit_base(changed)['ready']:
        return dict(row,reason='试算副本的开口和空间连接未通过复核')
    first=_jambs(layout,wall,gr.opening_span(op))
    last=_jambs(changed,wall,gr.opening_span(proposal))
    if first is None or last is None:
        return dict(row,reason='无法从两端连续实墙复测当前和拟调整跨度')
    row.update(before_mm=round(first,2),after_mm=round(last,2),rooms=geometry['sides'],
               before_route_mm=_crossing(layout,first,geometry,oid),
               after_route_mm=_crossing(changed,last,geometry,oid))
    if row['after_route_mm'] is None:
        return dict(row,reason='家具、退椅或实体边界妨碍按拟定跨度直接过口')
    if not baseline:
        baseline.update(_review(layout))
    after=_review(changed)
    row.update(before=baseline.copy(),after=after)
    reason=_regression(baseline,after)
    if reason or oid in after['risks']:
        return dict(row,reason=reason or '通口周围仍有家具投影影响')
    return dict(row,status='pass',reason='两端实墙跨度及直行路径通过图面复核。仅供概念比较，原图和出图范围不变。')


def study(layout, *, evidence=None, enabled=True):
    """Compare up to three independently sourced, revision-bound opening hypotheses."""
    walls=layout.get('envelope',{}).get('walls',[])
    result=dict(status='unverified',total=len(walls),eligible=[],unknown=[],protected=[],reasons=[],trials=[])
    records=defaultdict(list)
    reasons=result['reasons']
    revision=layout.get('base_revision')
    restrictions=layout.get('constraints') or {}
    if (enabled is not True or restrictions.get('allow_wall_changes') is False
            or any(restrictions.get(k) for k in ('no_demolition','retain_walls','retain_openings'))):
        result['status']='restricted'
        reasons.append('本次任务保留墙体和开口，不推演拆改。')
    elif isinstance(evidence,list) and evidence:
        if any(not isinstance(v,dict) or not isinstance(v.get('wall_id'),str) for v in evidence):
            reasons.append('隔墙复核记录格式异常，全批待核。')
        else:
            try:
                audit=plan_reader.audit_base(layout)
                if audit['ready'] and revision and audit['base_revision']==revision:
                    for v in evidence:
                        records[v['wall_id']].append(v)
                else:
                    reasons.append('底图几何、连接或版本校验不符。')
            except ERRORS:
                reasons.append('底图资料不完整，无法复验隔墙。')
    else:
        reasons.append('缺少本版独立的隔墙、管线及通口复核记录，保持原墙。')
    baseline={}
    for wall in walls:
        wid=wall['id']
        if _locked(wall):
            result['protected'].append(wid)
            continue
        reason=_evidence(wall,records.get(wid,[]),revision)
        if (wall.get('is_load_bearing') is not False or wall.get('kind',wall.get('type')) not in PARTITION
                or not gr.number(wall.get('thickness_mm')) or wall['thickness_mm']<=0):
            reason='现状墙体类型、承重属性或厚度证据不足'
        if reason:
            result['unknown'].append(wid)
            if records.get(wid):
                reasons.append(wid+' '+reason)
            continue
        result['eligible'].append(wid)
        if len(result['trials'])>=LIMIT:
            continue
        try:
            row=_trial(layout,wall,records[wid][0],baseline)
        except ERRORS:
            row=dict(wall_id=wid,status='blocked',action='原通口居中拓宽推演',reason='几何或活动资料不完整，无法复测',
                     before_mm=None,after_mm=None)
        result['trials'].append(row)
    if result['trials']:
        result['status']='simulated' if any(t['status']=='pass' for t in result['trials']) else 'infeasible'
        reasons.append('仅比较通口跨度与图示通行条件，不改动当前方案，不作为施工或审批依据。')
    elif result['protected'] and not result['unknown'] and enabled is True:
        result['status']='restricted'
    if len(result['eligible'])>LIMIT:
        reasons.append(f'本轮按底图顺序复测前 {LIMIT} 处，其余尚未试算。')
    if records.keys()-{w['id'] for w in walls}:
        reasons.append('存在与本版墙号不对应的记录，未参与试算。')
    return result
