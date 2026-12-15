"""Find an alternative landing, retaining the approach to the original room portal."""
from copy import deepcopy
from itertools import islice
import math
import re

import geometry_reviewer as geo
import layout_validator as lv
import space_assignment as sa
import space_planner as sp

from . import day_scenes, home_moves, wall_options as wall
from .case_studies import ERRORS
from house_bridge import avoidance

NO_MOVE=re.compile(r'(?:(?:保留|维持|固定|锁定|(?:不(?:得|能|要|许)?|禁止|别|无需)(?:改(?:动|变)?|调(?:整)?|移动|挪动)).{0,6}'
                   r'(?:路线|动线|路径|终点|落点)|(?:路线|动线|路径|终点|落点).{0,5}'
                   r'(?:保留|不动|不变|固定|锁定|不改)|(?:不|禁止|别|无需|不要)(?:换墙|转向|换向|旋转|重新规划动线))')


def _editable(brief,q,r):
    if not r.get('to_room') or r.get('to_item_room') or not r.get('via_openings'):
        return False
    if any(r.get(k) for k in ('fixed','locked','pinned','required_endpoint','fixed_end',
                               'fixed_endpoint','user_supplied','keep_endpoint','waypoints')):
        return False
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if NO_MOVE.search(text) or wall.pv._locked(re.escape(r['id']),text):
        return False
    # A path explicitly given in the source model or the commission is never a free landing.
    for source in (brief,brief.get('parsed_layout') or {},q.get('constraints') or {}):
        for original in source.get('circulation',[]) or []:
            if original.get('id')==r['id'] and (original.get('end_mm') or original.get('polyline')):
                return False
    return not sa.route_evidence(q,r)


def _mirror(bed,night,edits):
    """Swap an ungrouped bedside table to the other side without changing its head offset."""
    bp=dict(bed,**edits[bed['id']])
    np=dict(night,**edits[night['id']])
    front=wall.furniture._axis({},bp,wall.furniture._key(bp),wall.furniture._center(bp))
    # The short dimension of the bed is perpendicular to its head/foot axis.
    axis=1-wall._axis(bp,front)[0]
    b,n=home_moves._box(bp),home_moves._box(np)
    near,far=b[axis],b[axis+2]
    if n[axis]>=far:
        delta=near-n[axis+2]-(n[axis]-far)
    elif n[axis+2]<=near:
        delta=far-n[axis]+(near-n[axis+2])
    else:
        return
    result=deepcopy(edits)
    result[night['id']]['origin_mm'][axis]+=delta
    return result


def _shapes(q,brief,room,bed,cabinet):
    rooms={v['id']:v for v in q['rooms']}
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    groups,blocked=wall._groups(brief,q,text,rooms)
    group=next((v[3] for v in groups if v[1]=='bed' and v[2]['id']==bed['id']),None)
    if not group:
        return
    box=sp._bbox(room['polygon'])
    cabinets=list(wall._cabinets(text,room,[cabinet],blocked,box,list(geo.solid_segments(q))))
    if not cabinets:
        return
    for angle,poses in wall._turns(q,box,bed,group):
        variants=[poses]
        if len(group)==2 and not bed.get('group_id'):
            night=next(v for v in group if v['id']!=bed['id'])
            flip=_mirror(bed,night,poses)
            if flip:
                variants.append(flip)
        for edits in variants:
            p=home_moves._box(dict(bed,**edits[bed['id']]))
            across=0 if p[2]-p[0]<p[3]-p[1] else 1
            for cabinet_edit in cabinets:
                c=dict(cabinet,**cabinet_edit[cabinet['id']])
                direction,sign=wall._axis(c,c['front_axis'].lower())
                if direction!=across:
                    continue
                # Move the new bed group towards the opposite wall, keeping its side table.
                bounds=sp._bbox([pt for v in group for pt in sp._footprint(dict(v,**edits[v['id']]))])
                edge=direction+(2 if sign>0 else 0)
                shift=box[edge]-sign*wall.MARGIN-bounds[edge]
                result=deepcopy(edits)
                for pose in result.values():
                    pose['origin_mm'][direction]=round(pose['origin_mm'][direction]+shift,6)
                yield angle,{**result,**cabinet_edit}


def _portal(q,r):
    """Split the last leg at the true threshold, leaving upstream segments unchanged."""
    key=r['via_openings'][-1]
    op=next(o for o in q['envelope']['openings'] if o['id']==key)
    p1,p2=geo.opening_span(op)
    pts=r['polyline']
    for i in range(len(pts)-2,-1,-1):
        hit=geo._line_intersection(pts[i],pts[i+1],p1,p2)
        if hit is not None:
            prefix=deepcopy(pts[:i+1])
            if math.dist(hit,prefix[-1])>geo.EPS:
                prefix.append(list(hit))
            return prefix


def _clear(q,pt,room,radius):
    def outside(poly):
        return (not lv.point_in_polygon(pt,poly)
                and all(lv._point_to_segment_dist(pt,a,b)>=radius-geo.EPS for a,b in lv._polygon_edges(poly)))
    poly=room['polygon']
    if (not lv.point_in_polygon(pt,poly)
            or min(lv._point_to_segment_dist(pt,a,b) for a,b in lv._polygon_edges(poly))<radius-geo.EPS):
        return False
    for op in q['envelope']['openings']:
        if op.get('type')=='door' and geo.walkable(op) and op.get('swing_dir'):
            if not outside(lv.build_door_swing_polygon(op)):
                return False
    return all(outside(sp._footprint(p)) for p in q['placements'])


def _goals(cab,bed,gap,room,entry,width):
    """Test a full-depth landing, then a landing by the accessible end of the closet."""
    a,b=home_moves._box(cab),home_moves._box(bed)
    cross,sign=wall._axis(cab,cab['front_axis'].lower())
    along=1-cross
    end=[0.,0.]
    end[cross]=a[cross+2 if sign>0 else cross]+sign*gap/2
    end[along]=(max(a[along],b[along])+min(a[along+2],b[along+2]))/2
    yield '共用通道中段',end[:]
    end[along]=a[along]+(a[along+2]-a[along])*(.35 if entry[along]<end[along] else .65)
    yield '柜前入口侧',end[:]
    for point in sa._goals(room,entry,width):
        # A landing must be inside the room, away from the threshold, close to the active furniture.
        if (math.dist(entry,point)>=width and math.dist(end,point)<=width
                and abs(point[cross]-end[cross])<width/2):
            yield '室内转身处',list(point)


def _paths(trial,r,room,bed,cab,gap):
    prefix=_portal(trial,r)
    width=lv.passage_target(trial,r)
    if not prefix or not width:
        return
    seen=[]
    for title,goal in _goals(cab,bed,gap,room,prefix[-1],width):
        if not _clear(trial,goal,room,width/2) or any(math.dist(g,goal)<100 for g in seen):
            continue
        leg=sp._route(trial,r,prefix[-1],goal,landing=room['polygon'])
        if not leg:
            continue
        candidate=dict(r,polyline=prefix+leg[1:],end_mm=list(leg[-1]))
        if sa.route_evidence(trial,candidate):
            continue
        errors,widths=lv.check_circulation_clear_widths(dict(trial,circulation=[candidate]))
        if not errors and widths.get(r['id'],0)>=width:
            seen.append(goal)
            yield title,candidate,widths[r['id']]
            if len(seen)>=2:
                return


def _focus(q,brief,check):
    """Keep a room destination and all opening IDs. Rebuild only its final leg."""
    rid=check['room_id']
    room=next(r for r in q['rooms'] if r['id']==rid)
    targets=[r for r in q['circulation'] if r.get('to_room')==rid]
    if len(targets)!=1 or not _editable(brief,q,targets[0]):
        return
    route=targets[0]
    items={p['id']:p for p in q['placements']}
    cid,bid=check['items']
    seen=set()
    windows=avoidance._windows(q)
    for angle,edits in islice(_shapes(q,brief,room,items[bid],items[cid]),100):
        token=tuple((k,*v['origin_mm'],v['rotation_deg']) for k,v in sorted(edits.items()))
        if token in seen:
            continue
        seen.add(token)
        moved={k:dict(items[k],**pose) for k,pose in edits.items()}
        cabinet,bed=moved[cid],moved[bid]
        side=cabinet['front_axis'].lower()
        gap=day_scenes._front_gap(cabinet,side,bed)
        if not gap or gap[0]<=check['actual_mm']:
            continue
        if any(k not in (cid,bid) and (g:=day_scenes._front_gap(cabinet,side,v))
               and g[0]<gap[0] for k,v in moved.items()):
            continue
        probe=dict(q,circulation=[r for r in q['circulation'] if r['id']!=route['id']])
        if not home_moves._screen(probe,edits,windows):
            continue
        trial=dict(q,placements=[moved.get(p['id'],p) for p in q['placements']])
        if not lv.check_circulation_clear_widths(dict(trial,circulation=[route]))[0]:
            continue
        for label,path,width in _paths(trial,route,room,bed,cabinet,gap[0]):
            yield dict(edits=edits,path=path,original=route,check=check,width_mm=width,
                       title=(room.get('name') or rid)+f'床组转向 {angle}°、衣柜换墙 · '+label)


def proposals(brief,q,day):
    from design_director.layout_search import _eligible
    if _eligible(brief,q) or not (brief.get('base_audit') or {}).get('ready'):
        return
    try:
        gaps=[c for s in day['scenes'] if s['id']=='night' for c in s['checks']
              if c.get('gap_mm',0)>0 and c['status']=='risk']
        for check in sorted(gaps,key=lambda c:-c['gap_mm'])[:2]:
            yield from islice(_focus(q,brief,check),4)
    except ERRORS:
        return


def verified_change(brief,q,t,key):
    """Compare the complete route contract; a different path must be a valid last leg."""
    old=q['circulation']
    new=t['circulation']
    pairs=[(a,b) for a,b in zip(old,new) if a!=b]
    if len(old)!=len(new) or len(pairs)!=1:
        return False
    a,b=pairs[0]
    if a['id']!=key or not _editable(brief,q,a):
        return False
    if any(a.get(k)!=b.get(k) for k in (a.keys()|b.keys())-{'end_mm','polyline'}):
        return False
    if not b.get('polyline') or b['polyline'][-1]!=b.get('end_mm') or sa.route_evidence(t,b):
        return False
    prefix=_portal(q,a)
    if not prefix or b['polyline'][:len(prefix)]!=prefix:
        return False
    room=next(r for r in q['rooms'] if r['id']==b['to_room'])
    if not _clear(t,b['end_mm'],room,lv.passage_target(q,a)/2):
        return False
    return not lv.check_circulation_clear_widths(dict(t,circulation=[b]))[0]
