"""Operation-side checks for preliminary layouts. Never grants approval.

Explicit use_space dimensions travel with the item. The named defaults below
are soft trial assumptions, not a construction standard or client requirement.
"""
from copy import deepcopy
import math
import re

import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from .quantities import _matches

# name, trial depth, centred length. The access test uses a separate disk.
DEFAULTS={'bed':('床侧',550,900),'desk':('书桌前',650,750),
          'sofa':('沙发前',550,900),'wardrobe':('柜前',600,None)}
AXES=('+x','-x','+y','-y')


def record_rule(req,raw):
    """Register category-wide numeric requirements with quoted evidence only."""
    value=raw.get('use_space')
    if value is None:
        return
    if req['proof']!='object' or not req.get('category') or not isinstance(value,dict):
        raise ValueError(req['id']+' 操作空间须对应明确的家具类别')
    rule=deepcopy(value)
    rule['level']='required' if req['priority']=='must' else 'advisory'
    if req['priority']=='must':
        quoted=re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(毫米|厘米|米|mm|cm|m)?',req['source'],re.I)
        dimensions=[float(n)*{'米':1000,'m':1000,'cm':10,'厘米':10}.get(unit.lower(),1) for n,unit in quoted]
        for k in ('depth_mm','span_mm','approach_mm','extension_mm'):
            num=rule.get(k)
            if num is not None and not any(v==num for v in dimensions):
                raise ValueError(req['id']+' 必选操作尺寸缺少原话依据')
    spec(dict(id=req['id'],category=req['category'],size_mm=dict(width=1,depth=1),use_space=rule))
    req['use_space']=rule


def apply_requirements(layout,requirements):
    """The task book takes priority over any omitted or weakened proposal rule."""
    for p in [*layout.get('placements',[]),*layout.get('unplaced_items',[])]:
        applicable=[req for req in requirements if req.get('use_space') and req.get('priority')!='verify'
                    and _matches(p,req['category']) and all(
                        not req.get(k) or p.get(k)==req[k] for k in ('room_id','group_id'))]
        mandatory=[r['use_space'] for r in applicable if r.get('priority')=='must']
        if mandatory:
            if any(other!=mandatory[0] for other in mandatory):
                raise ValueError(p['id']+' 同件家具的操作要求冲突，需合并核实')
            p['use_space']=deepcopy(mandatory[0])
        elif applicable and p.get('use_space') is None:
            p['use_space']=deepcopy(applicable[0]['use_space'])


def _kind(item):
    for name in DEFAULTS:
        if _matches(item,name):
            return name
    if item.get('category') in lv.STORAGE_CATEGORIES or item.get('category') in (
            'cabinet','joinery_cabinet','柜体','储物柜','橱柜','鞋柜','餐边柜','书柜'):
        return 'wardrobe'


def spec(item):
    kind=_kind(item)
    explicit=item.get('use_space')
    if explicit is None and not kind:
        return None
    if explicit is None:
        explicit={}
    if not isinstance(explicit,dict) or set(explicit)-{
        'sides','depth_mm','span_mm','approach_mm','extension_mm','level','mode'}:
        raise ValueError(item['id']+' 操作区字段不合法')
    label,depth,span=DEFAULTS.get(kind,('使用侧',None,None))
    dims=item['size_mm']
    default_sides=['+y']
    if kind=='bed':
        default_sides=['-x','+x'] if dims['depth']>=dims['width'] else ['-y','+y']
    elif item.get('front_axis'):
        default_sides=[str(item['front_axis']).lower()]
    level=explicit.get('level','advisory')
    mode=explicit.get('mode','any')
    if level not in ('advisory','required') or mode not in ('any','all'):
        raise ValueError(item['id']+' 需指定建议或必选，以及任一侧或全部侧')
    sides=explicit.get('sides',default_sides)
    if (not isinstance(sides,list) or not 1<=len(sides)<=4
            or any(s not in AXES for s in sides) or len(set(sides))!=len(sides)):
        raise ValueError(item['id']+' 操作方向无效')
    strict=level=='required'
    if span:
        span=min(span,min(dims['depth'] if side.endswith('x') else dims['width'] for side in sides))
    rule=dict(label=label,level=level,mode=mode,sides=sides,
              depth_mm=explicit.get('depth_mm',None if strict else depth),
              span_mm=explicit.get('span_mm',None if strict else span),
              approach_mm=explicit.get('approach_mm',None if strict else 500),
              extension_mm=explicit.get('extension_mm',None if kind=='wardrobe' else 0))
    for key in ('depth_mm','span_mm','approach_mm','extension_mm'):
        val=rule[key]
        if val is not None and (not sp._number(val,100000) or val<0 or (val==0 and key!='extension_mm')):
            raise ValueError(item['id']+' 操作尺寸无效 '+key)
    return rule


def with_extension(layout,item,rule,zone):
    """Include an in-use drawer in the obstacles for everyone in this scene."""
    if zone.get('extension_polygon'):
        a,b,_,d=zone['extension_polygon']
        heading=math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))
        if lv._cross(lv._sub(b,a),lv._sub(d,a))<0:
            a,b=b,a
            heading+=180
        block=dict(id='extension-'+item['id'],category='extension',origin_mm=list(a),
                   size_mm=dict(width=math.dist(a,b),depth=rule['extension_mm']),rotation_deg=heading)
        layout=dict(layout,placements=layout['placements']+[block])
    return layout


def _entry_path(layout,item,rule,zone):
    """Follow named portals. End at a body-centre point on the actual operating side."""
    request=dict(id='use-'+item['id'],from_room='outside',to_item_room=item['id'],
                 target_clear_width_mm=rule['approach_mm'])
    layout=with_extension(layout,item,rule,zone)
    for goal in zone['goals']:
        path,_=sa.route_to_room(layout,dict(request,end_mm=goal),use_landing=True)
        if path and not sa.route_evidence(layout,path):
            return dict(polyline=path['polyline'],via_openings=path['via_openings'],
                        end_mm=path['end_mm'],target_clear_width_mm=rule['approach_mm'])


def _check(layout,item,rule,context):
    row=dict(id=item['id'],room_id=item.get('room_id'),status='unknown',**rule)
    if rule['mode']=='all':
        row.update(side=rule['sides'][0],label=rule['label']+' '+rule['sides'][0])
    if rule['extension_mm'] is None:
        return dict(row,reason='柜门或抽屉伸出尺寸未提供，开合空间待核')
    if not rule['depth_mm'] or not rule['approach_mm']:
        return dict(row,reason='缺少明确的操作进深或到位路径宽度')
    if not sp._polygon(sp._room(layout,item)):
        return dict(row,reason='没有可核对的所属房间')
    zones=use_zone.inspect_item(layout,item,rule,context=context)
    free=[z for z in zones if not z['blockers']]
    if not free:
        obstacles=sorted({oid for z in zones for oid in z['blockers']})
        return dict(row,status='blocked',reason='操作范围受限，涉及 '+'、'.join(obstacles[:6]),
                    blockers=obstacles,polygon=zones[0]['polygon'],side=zones[0]['side'])
    if not any(link.get('from_room')=='outside' or link.get('to_room')=='outside'
               for link in layout.get('connections',[])):
        return dict(row,reason='操作范围有余地，入口缺少连通依据',polygon=free[0]['polygon'],side=free[0]['side'])
    shortest=(_kind(item)=='bed' and item.get('resident')=='elder' and rule['mode']=='any'
              and (layout.get('design_basis') or {}).get('elder_access') is True)
    proved=[]
    for zone in free:
        path=_entry_path(layout,item,rule,zone)
        if path:
            check=dict(row,status='pass',side=zone['side'],polygon=zone['polygon'],
                        extension_polygon=zone.get('extension_polygon',[]),route=path,
                        reason='操作区未碰撞，入口至使用侧已找到连续路径')
            if not shortest:
                return check
            pts=path['polyline']
            proved.append((sum(math.dist(x,y) for x,y in zip(pts,pts[1:])),check))
    if proved:
        length,best=min(proved,key=lambda pair:pair[0])
        return dict(best,side_lengths_mm={c['side']:round(d) for d,c in proved},
                    reason=f"长辈床位核对 {len(proved)} 个可达侧，选用入口到位路径 {length:.0f} mm 的一侧")
    return dict(row,status='blocked',reason='有操作范围，未找到满足宽度的入口至使用侧路径',
                side=free[0]['side'],polygon=free[0]['polygon'],blockers=[])


def _rules(layout):
    rules={}
    for item in layout.get('placements',[]):
        rule=spec(item)
        if not rule or (not layout.get('rooms') and item.get('use_space') is None):
            continue
        rules[item['id']]=([dict(rule,sides=[s]) for s in rule['sides']] if rule['mode']=='all' else [rule])
    return rules


def _status(checks,risks):
    return dict(total=len(checks),passed=sum(r['status']=='pass' for r in checks),
                risks=len(risks),unknown=sum(r['status']=='unknown' for r in checks))


def _inspect(layout,rules,ctx):
    return [_check(layout,p,rule,ctx) for p in layout['placements'] for rule in rules.get(p['id'],[])]


def conflicts(review):
    return [dict(code='USE_SPACE_REQUIRED',owner='空间规划师',severity='error',overlap_mm=0,
                 objects=[c['id'],*c.get('blockers',[])],hint=c['id']+' '+c['label']+'。'+c['reason'])
            for c in review.get('checks',[]) if c['level']=='required' and c['status']!='pass']


def penalty(review):
    """The ergonomics subscore already accounts for operations. Only score opening risks here."""
    result=review.get('after',{})
    if not result.get('total'):
        return 0
    return min(3,result['risks'])


def _groups(layout,target):
    placed=layout['placements']
    by_id={p['id']:p for p in placed}
    pinned={card.get('object_id') for _,card in layout.get('cards',[])}
    seen=set()
    ids=[target['id'],*target.get('blockers',[])]
    # A desk between the door and a bed can obstruct the approach without
    # overlapping the rectangular working zone itself.
    ids.extend(p['id'] for p in placed if p.get('room_id')==target.get('room_id'))
    for ident in ids:
        p=by_id.get(ident)
        if not p or ident in seen:
            continue
        g=p.get('group_id')
        group=[q for q in placed if q.get('group_id')==g] if g else [p]
        seen.update(q['id'] for q in group)
        if any(q.get('fixed') or q.get('movable') is False or q.get('zone_id') or q['id'] in pinned or
               q.get('room_id')!=target['room_id'] or q.get('joinery') or
               not (q.get('auto_room') is True or q.get('movable') is True or q.get('solver_positioned') is True)
               for q in group):
            continue
        yield group


def _poses(layout,group):
    """Rigidly translate/rotate a complete group inside its current room."""
    room=sp._room(layout,group[0])
    l,b,r,t=sp._bbox(room)
    box=sp._bbox([q for p in group for q in sp._footprint(p)])
    center=((box[0]+box[2])/2,(box[1]+box[3])/2)
    turns=(0,) if any(p.get('fixed_rotation') for p in group) else (0,90,180,270)
    candidates=[]
    for turn in turns:
        w,h=box[2]-box[0],box[3]-box[1]
        if turn%180:
            w,h=h,w
        if w>r-l+1e-6 or h>t-b+1e-6:
            continue
        def axis(lo,hi,origin):
            values={lo+(hi-lo)*v for v in (0,.2,.35,.5,.65,.8,1)}
            if lo<=origin<=hi:
                values.add(origin)
            return sorted(values)
        for x in axis(l+w/2,r-w/2,center[0]):
            for y in axis(b+h/2,t-h/2,center[1]):
                dist=math.dist((x,y),center)
                if turn or dist>1:
                    candidates.append((dist+(250 if turn else 0),turn,x,y))
    for _,turn,x,y in sorted(candidates):
        proposal={}
        for p in group:
            dx,dy=sp._turn(*lv._sub(p['origin_mm'],center),turn)
            proposal[p['id']]=dict(p,origin_mm=[x+dx,y+dy],rotation_deg=(p.get('rotation_deg',0)+turn)%360)
        yield proposal


def _clear(layout,proposal,room,blocks):
    """Fast rejection. Accepted moves are always followed by full application checks."""
    for p in proposal.values():
        shape=sp._footprint(p)
        box=sp._bbox(shape)
        if any(sp._near(box,extent) and sp._collides(shape,poly) for _,poly,extent in blocks):
            return False
        if not sp._inside(shape,room):
            return False
        for path in layout.get('circulation',[]):
            half=max(2,(lv.passage_target(layout,path) or 0)/2)
            points=path['polyline']
            for start,end in zip(points,points[1:]):
                if (sp._near(box,sp._bbox([start,end]),half) and
                        (sp.geometry._clip_box(start,end,shape) is not None or
                         any(not sp._edge_clear(start,end,a,b,half) for a,b in lv._polygon_edges(shape)))):
                    return False
    return True


def _try_move(layout,target,checks,risks,rules,ctx,pinned):
    """Accept only a strict improvement preserving every previously passing side."""
    for group in _groups(layout,target):
        if any(p['id'] in pinned or p.get('locked') for p in group):
            continue
        room=sp._room(layout,group[0])
        if not sp._polygon(room):
            continue
        ids={p['id'] for p in group}
        fixed=[p for p in layout['placements'] if p['id'] not in ids]
        blocks=list(sp._obstacles(layout,fixed))
        tries=0
        for change in _poses(layout,group):
            if not _clear(layout,change,room,blocks):
                continue
            proposed=[change.get(p['id'],p) for p in layout['placements']]
            test=dict(layout,placements=proposed)
            obj=next(p for p in proposed if p['id']==target['id'])
            rule=next(r for r in rules[obj['id']] if r['sides']==target['sides'])
            if not any(not z['blockers'] for z in use_zone.inspect_item(test,obj,rule,context=ctx)):
                continue
            risks2=sa.opening_risks(test,proposed)
            if not {r['opening_id'] for r in risks2}<={r['opening_id'] for r in risks}:
                continue
            if tries>=8:
                break
            tries+=1
            checked=_check(test,obj,rule,ctx)
            if checked['status']!='pass':
                continue
            after=_inspect(test,rules,ctx)
            if any(old['status']=='pass' and new['status']!='pass' for old,new in zip(checks,after)):
                continue
            moves=[dict(id=p['id'],before_mm=p['origin_mm'],after_mm=change[p['id']]['origin_mm'],
                        before_angle=p.get('rotation_deg',0),after_angle=change[p['id']]['rotation_deg'],
                        reason='为 '+target['id']+' '+target['label']+' 留出操作空间及到达路径') for p in group]
            return test,after,risks2,moves


def run(layout,*,optimize=True,pinned=()):
    """Return an independent proposal. Caller must validate again before accepting any move."""
    out=deepcopy(layout)
    out.pop('use_review',None)
    out.pop('scene_review',None)
    rules=_rules(out)
    if not rules:
        return out
    ctx=use_zone.prepare(out)
    risks=sa.opening_risks(out,out['placements'])
    checks=_inspect(out,rules,ctx)
    initial=deepcopy(checks)
    before=_status(checks,risks)
    moves=[]
    if optimize:
        failed=sorted((i for i,c in enumerate(checks) if c['status']=='blocked'),
                      key=lambda i:checks[i]['level']!='required')
        for i in failed[:6]:
            if checks[i]['status']=='pass':
                continue
            result=_try_move(out,checks[i],checks,risks,rules,ctx,pinned)
            if result:
                out,checks,risks,changed=result
                moves.extend(changed)
    if moves:
        out.pop('validation',None)
        sp.refresh_advice(out)
    out['use_review']=dict(before=before,after=_status(checks,risks),moves=moves,checks=checks,
                           initial=initial if moves else [])
    return out
