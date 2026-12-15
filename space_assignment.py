"""Bounded search for explicitly unassigned groups and room-based circulation.

The caller supplies a list of objects and sizes. No furniture, dimensions, room
functions or mandatory routes are inferred from the number of detected rooms.
"""
from collections import defaultdict, deque
import math

import geometry_reviewer as gr
import layout_validator as lv
import space_planner as sp


def _network(layout):
    openings={op['id']:gr.opening_span(op) for op in layout['envelope'].get('openings',[]) if gr.walkable(op)}
    graph=defaultdict(list)
    for link in layout.get('connections',[]):
        op=link['opening_id']
        if op in openings:
            a,b=link['from_room'],link['to_room']
            graph[a].append((b,op))
            graph[b].append((a,op))
    return openings,graph


def _chain(graph,start,end):
    queue=deque([(start,[])])
    seen={start}
    while queue:
        node,chain=queue.popleft()
        if node==end:
            return chain
        for nxt,portal in graph[node]:
            if nxt not in seen and (nxt!='outside' or end=='outside'):
                seen.add(nxt)
                queue.append((nxt,chain+[portal]))
    return None


def _area(p):
    sz=p['size_mm']
    return sz['width']*(sz['depth']+(p.get('pullback_mm') or 0))


def _room_info(layout):
    spans,graph=_network(layout)
    rooms={}
    for r in layout.get('rooms',[]):
        rid=r['id']
        poly=r['polygon']
        if not sp._polygon(poly):
            continue
        box=sp._bbox(poly)
        aperture=sum(math.dist(*spans[op]) for _,op in graph[rid])
        window_count=sum(1 for op in layout['envelope'].get('openings',[]) if op.get('type')=='window'
                         and min(lv._point_to_segment_dist(_center(gr.opening_span(op)),a,b)
                                 for a,b in lv._polygon_edges(poly))<400)
        rooms[rid]=dict(area=lv.polygon_area(poly),box=box,polygon=poly,degree=len(graph[rid]),
                        entries=[spans[op] for _,op in graph[rid]],kind=r.get('kind',''),
                        openness=aperture/math.sqrt(lv.polygon_area(poly)),windows=window_count)
    return rooms


def _eligible(group,rooms):
    common=set(rooms)
    for p in group:
        if p.get('room_id'):
            common.intersection_update([p['room_id']])
        if 'room_options' in p:
            options=p['room_options']
            if not isinstance(options,list) or not all(isinstance(k,str) for k in options):
                raise ValueError('允许布置的房间编号必须为清单')
            common.intersection_update(options)
    area=sum(map(_area,group))
    for name in sorted(common):
        room=rooms[name]
        l,b,r,t=room['box']
        if room['area']<area or room['kind'] in ('corridor','passage','circulation'):
            continue
        if all(any(width<=r-l and depth<=t-b for width,depth in
                   [(p['size_mm']['width'],p['size_mm']['depth']),(p['size_mm']['depth'],p['size_mm']['width'])])
               for p in group):
            yield name


def _locate(layout,group,room,info,occupied,variant):
    members=[dict(p,room_id=room) for p in group]
    table,_=sp._dining(members)
    if table or len(members)==1:
        batches=[members]
    else:
        batches=[[p] for p in sorted(members,key=_area,reverse=True)]
    new=[]
    for batch in batches:
        lead=table or batch[0]
        if not table and not lead.get('preferred_center_mm'):
            l,b,r,t=info['box']
            width,depth=(lead['size_mm'][k] for k in ('width','depth'))
            # Try a wall away from the portals first. The normal planner verifies
            # the entire rotated footprint and tries alternative anchors as needed.
            anchors=[((l+r)/2,t-depth/2),((l+r)/2,b+depth/2),
                     (l+width/2,(b+t)/2),(r-width/2,(b+t)/2)]
            def rank(pt):
                return min((lv._point_to_segment_dist(pt,a,c) for a,c in info['entries']),default=0)
            anchors.sort(key=rank,reverse=True)
            chosen=anchors[variant%2]
            lead['preferred_center_mm']=list(chosen)
            if (lead.get('rotation_deg') is None and not lead.get('fixed_rotation')
                    and lead['category'] in ('sofa','desk','沙发','书桌')):
                # Local +Y points into the room from the preferred wall.
                lead['rotation_deg']=min(((t-chosen[1],180),(chosen[1]-b,0),
                                           (chosen[0]-l,270),(r-chosen[0],90)))[1]
        found=sp._fit(layout,batch,occupied+new)
        if not found:
            return None
        if (not table and not group[0].get('preferred_center_mm') and
                lead.get('preferred_center_mm') and len(group)==1):
            # If the first wall crowds an unrequested adjacent passage, try the
            # other wall anchors before committing. Do not rewrite explicit wishes.
            best=len(opening_risks(layout,found))
            if best:
                for trial in anchors:
                    if trial==chosen:
                        continue
                    candidate=dict(lead,preferred_center_mm=list(trial))
                    if group[0].get('rotation_deg') is None and not lead.get('fixed_rotation'):
                        candidate['rotation_deg']=min(((t-trial[1],180),(trial[1]-b,0),
                                                        (trial[0]-l,270),(r-trial[0],90)))[1]
                    other=sp._fit(layout,[candidate],occupied+new)
                    if other and (count:=len(opening_risks(layout,other)))<best:
                        found,best=other,count
                        if not count:
                            break
        new.extend(found)
    return new


def allocate(layout,items):
    """Resolve only groups explicitly delegated for room search. Preserve existing assignments."""
    if not any(p.get('auto_room') is True and not p.get('room_id') for p in items):
        return items
    rooms=_room_info(layout)
    groups=defaultdict(list)
    for i,p in enumerate(items):
        groups[str(p.get('group_id') or '#'+str(i))].append(p)
    order=[]
    reserved=[]
    for key,group in groups.items():
        if any(sp._bad_item(p) for p in group):
            continue
        if any(p.get('origin_mm') is not None or p.get('fixed') or p.get('zone_id') for p in group):
            reserved.extend(p for p in group if sp._point(p.get('origin_mm')))
            continue
        if any(not p.get('room_id') and p.get('auto_room') is not True for p in group):
            continue
        choices=list(_eligible(group,rooms))
        order.append((key,group,choices,sum(map(_area,group))))
    order.sort(key=lambda t:(len(t[2]),-t[3]))
    if len(order)>40:
        raise ValueError('单次自动分区搜索最多支持 40 组，请将其余组指定到明确房间')
    variant=1 if layout.get('allocation_strategy')=='alternative' else 0
    remaining=220
    best={}
    complete=None
    checked=0
    requests=[r for r in layout.get('circulation',[]) if r.get('from_room') and
              (r.get('to_room') or r.get('to_item_room')) and not r.get('polyline')]
    def visit(index,placed):
        nonlocal best,remaining,complete,checked
        if len(placed)>len(best):
            best=placed
        if index==len(order):
            candidate=dict(layout,placements=reserved+list(placed.values()))
            checked+=1
            if checked>12:
                remaining=0
                return False
            for request in requests:
                try:
                    if not route_to_room(candidate,request)[0]:
                        return False
                except (ValueError,TypeError,KeyError,IndexError):
                    return False
            complete=placed
            return True
        if remaining<=0:
            return False
        key,group,choices,area=order[index]
        occupied=reserved+list(placed.values())
        kinds={p['category'] for p in group}
        sleep=bool(kinds & {'bed','single_bed','double_bed','床','单人床','双人床'})
        living=bool(kinds & {'sofa','沙发'})
        dining=bool(kinds & sp._TABLE)
        desk=bool(kinds & {'desk','书桌'})
        def score(rid):
            info=rooms[rid]
            used=sum(_area(p) for p in occupied if p.get('room_id')==rid)
            target=.20 if living else .32 if sleep else .48
            size_cost=abs((area+used)/max(1,info['area'])-target)
            # Rank feasible rooms; hard checks are performed independently below.
            penalty=2 if used else 0
            l,b,r,t=info['box']
            if sleep:
                penalty+=max(0,info['degree']-1)+info['openness']*.4+(0 if info['windows'] else .25)
                penalty+=max(0,area/info['area']-.35)*3
            elif dining or living:
                if living and used and (used+area)/info['area']<.50 and any(
                        p.get('room_id')==rid and p['category'] in sp._TABLE for p in occupied):
                    penalty=0
                penalty-=min(1.3,info['openness'])*.6
                if living:
                    penalty+=.3*max(0,info['degree']-1)
            elif desk:
                # Prefer enough depth for the worker. Only a preference, never
                # certify a chair or access zone the brief did not specify.
                if used and (used+area)/info['area']<.45:
                    penalty=.25
                depth=group[0]['size_mm']['depth']
                penalty+=max(0,2.4-min(r-l,t-b)/depth)+max(0,info['degree']-1)
                if not info['windows']:
                    penalty+=.35
            else:
                penalty+=max(0,info['degree']-2)
            preferred=sum(p['room_options'].index(rid) for p in group if p.get('room_options'))
            return (preferred,penalty+size_cost,rid)
        ranked=sorted(choices,key=score)
        if variant and len(ranked)>1 and index==0 and not any(p.get('room_options') for p in group):
            ranked[0],ranked[1]=ranked[1],ranked[0]
        separate={p['separate_rooms'] for p in group if p.get('separate_rooms')}
        fallback=[]
        for rid in ranked:
            if remaining<=0:
                break
            if any(p.get('room_id')==rid and p.get('separate_rooms') in separate for p in occupied):
                continue
            remaining-=1
            proposal=_locate(layout,group,rid,rooms[rid],occupied,variant)
            if not proposal:
                continue
            # Prefer an allowed room with a clear approach. A projected risk
            # alone is not a reason to drop furniture or modify the brief.
            risks=opening_risks(layout,proposal)
            if risks:
                fallback.append((len(risks),proposal))
                continue
            if visit(index+1,{**placed,**{p['id']:p for p in proposal}}):
                return True
        for _,proposal in sorted(fallback,key=lambda row:row[0]):
            if visit(index+1,{**placed,**{p['id']:p for p in proposal}}):
                return True
        return False
    visit(0,{})
    return [(complete or best).get(p.get('id'),p) for p in items]


def _center(span):
    return tuple((a+b)/2 for a,b in zip(*span))


def allocation_notes(layout):
    """Describe the executed choice, never present the proposed room as the result."""
    groups=defaultdict(list)
    for p in layout.get('placements',[]):
        groups[p.get('group_id') or p['id']].append(p)
    notes=[]
    for label,group in groups.items():
        lead=next((p for p in group if p.get('room_options')),None)
        if not lead or not lead.get('room_id') or lead['room_options'][0]==lead['room_id']:
            continue
        preferred,actual=lead['room_options'][0],lead['room_id']
        table,_=sp._dining(group)
        if table:
            label='餐桌椅组 '+label
        conflict='结合其他组及通行条件选用备选分区'
        room=sp._room(layout,dict(lead,room_id=preferred))
        if not sp._polygon(room):
            conflict='首选分区缺少可用边界'
        elif table or len(group)==1:
            trial=[dict(p,room_id=preferred,origin_mm=None) for p in group]
            if not sp._fit(layout,trial,[]):
                conflict='在首选分区内未找到容纳外廓与操作范围的位置'
        notes.append(f'{label} 从 {preferred} 调整到 {actual}，{conflict}')
    return notes


def route_widths(layout):
    """Track estimated indoor width separately from nominal gaps, never infer leaf clearance."""
    spans,_=_network(layout)
    indoor=layout.get('validation',{}).get('min_clear_widths',{})
    results=[]
    for r in layout.get('circulation',[]):
        via=r.get('via_openings')
        if not isinstance(via,list) or not via or not all(isinstance(k,str) and k in spans for k in via):
            continue
        oid=min(via,key=lambda k:math.dist(*spans[k]))
        results.append(dict(id=r['id'],to_room=r.get('to_room'),opening_id=oid,
                            opening_mm=round(math.dist(*spans[oid]),1),indoor_mm=indoor.get(r['id'])))
    return results


def opening_risks(layout,items):
    """Advisory only. Estimate free strips at both faces using the brief's smallest
    explicit passage target. Never assume a leaf width, a room use or a code minimum.
    Project rotated footprints conservatively. Include moving chairs at full pullback.
    """
    targets=[r.get('target_clear_width_mm') for r in layout.get('circulation',[])]
    targets.append((layout.get('constraints') or {}).get('min_passage_width_mm'))
    width=min((n for n in targets if sp._number(n) and n>0),default=0)
    if not width or not layout.get('connections'):
        return []
    footprints=[(p['id'],sp._footprint(p)) for p in items if not sp._bad_item(p)]
    warnings=[]
    for op,a,b in sp._doors(layout):
        length=math.dist(a,b)
        if length+1e-6<width:
            continue
        u=lv._normalize(lv._sub(b,a))
        n=(-u[1],u[0])
        intervals=[]
        for ident,poly in footprints:
            local=[lv._sub(p,a) for p in poly]
            offset=[lv._dot(p,n) for p in local]
            if min(offset)>=width or max(offset)<=-width:
                continue
            along=[lv._dot(p,u) for p in local]
            lo,hi=max(0,min(along)),min(length,max(along))
            if hi>lo+1e-6:
                intervals.append((lo,hi,ident))
        cursor=largest=0
        for lo,hi,_ in sorted(intervals):
            largest=max(largest,lo-cursor)
            cursor=max(cursor,hi)
        largest=max(largest,length-cursor)
        if largest+1e-6<width:
            ids=[p for _,_,p in intervals]
            warnings.append(dict(opening_id=op['id'],objects=ids,target_mm=width,
                hint=f"{op['id']} 两侧各 {width:g} mm 内有 {'、'.join(ids)} 的家具或退椅投影，需核实能否直行或绕行"))
    return warnings


def _goals(room,entry,clear):
    """Interior points, prioritising the landing just beyond the target portal."""
    poly=room['polygon']
    l,b,r,t=sp._bbox(poly)
    points=[]
    x,y=entry
    inset=max(100,clear/2+10)
    for dx,dy in ((0,1),(1,0),(-1,0),(0,-1)):
        points.append((x+dx*inset,y+dy*inset))
        points.append((x+dx*inset*1.6,y+dy*inset*1.6))
    points.extend((l+fx*(r-l),b+fy*(t-b)) for fx in (.5,.25,.75) for fy in (.5,.25,.75))
    interior=[pt for pt in points if lv.point_in_polygon(pt,poly) and
              min(lv._point_to_segment_dist(pt,a,c) for a,c in lv._polygon_edges(poly))>=min(100,inset/2)]
    return sorted(interior,key=lambda p:math.dist(p,entry))


def route_to_room(layout,route,*,use_landing=False):
    """Join actual openings in graph order. Never silently change a supplied endpoint."""
    start=route.get('from_room')
    target=route.get('to_room')
    if route.get('to_item_room'):
        p=next((p for p in layout['placements'] if p['id']==route['to_item_room']),None)
        if not p or not p.get('room_id'):
            return None,'目标物件尚未落位或所属房间不明确'
        if target and target!=p['room_id']:
            return None,'目标物件与目的房间不一致'
        target=p['room_id']
    rooms={r['id']:r for r in layout.get('rooms',[])}
    if target not in rooms or start not in {*rooms,'outside'} or start==target:
        return None,'必须指定不同且可追溯的起点与目的房间'
    spans,graph=_network(layout)
    chain=_chain(graph,start,target)
    if not chain:
        return None,'无法通过现有开口到达目标房间'
    width=lv.passage_target(layout,route) or 0
    if any(math.dist(*spans[op])<width for op in chain):
        return None,'途经开口图示宽度小于通行目标，门扇实际净宽另核'
    waypoints=[_center(spans[op]) for op in chain]
    if start!='outside':
        if route.get('start_mm') is not None:
            initial=[route['start_mm']]
        else:
            initial=_goals(rooms[start],waypoints[0],width)
        first=next((leg for q in initial if lv.point_in_polygon(q,rooms[start]['polygon'])
                    and (leg:=sp._route(layout,route,q,waypoints[0]))),None)
        if not first:
            return None,'起始房间内无法连接通行口'
        points=first
    else:
        if route.get('start_mm') is not None and math.dist(route['start_mm'],waypoints[0])>1:
            return None,'指定起点与外部入口不一致'
        points=[list(waypoints[0])]
    for end in waypoints[1:]:
        leg=sp._route(layout,route,points[-1],end)
        if not leg:
            return None,'相邻通行口之间没有找到满足目标的路径'
        points.extend(leg[1:])
    dest=rooms[target]
    goals=([route['end_mm']] if route.get('end_mm') is not None else _goals(dest,waypoints[-1],width))
    for goal in goals:
        if not lv.point_in_polygon(goal,dest['polygon']):
            continue
        leg=sp._route(layout,route,points[-1],goal,landing=dest['polygon'] if use_landing else None)
        if leg:
            full=points+leg[1:]
            result=dict(route,polyline=full,start_mm=full[0],end_mm=full[-1],to_room=target,via_openings=chain)
            return result,''
    return None,'目标房间入口附近未找到可到达的室内落点'


def route_evidence(layout,route):
    """A room request cannot pass just because its coordinates describe a clear but unrelated path."""
    if not (route.get('from_room') and (route.get('to_room') or route.get('to_item_room'))):
        return ''
    polyline=route.get('polyline') or []
    rooms={r['id']:r['polygon'] for r in layout.get('rooms',[])}
    start,target=route['from_room'],route.get('to_room')
    if route.get('to_item_room'):
        item=next((p for p in layout['placements'] if p['id']==route['to_item_room']),None)
        if not item or not item.get('room_id') or (target and item['room_id']!=target):
            return '未到达指定家具所在的房间'
        target=item['room_id']
    if target not in rooms or not polyline or not lv.point_in_polygon(polyline[-1],rooms[target]):
        return '终点不在目标房间'
    if start!='outside' and (start not in rooms or not lv.point_in_polygon(polyline[0],rooms[start])):
        return '起点不在指定房间'
    spans,graph=_network(layout)
    order=route.get('via_openings') or _chain(graph,start,target)
    if (not isinstance(order,list) or not order or len(order)>len(spans)
            or not all(isinstance(oid,str) for oid in order) or len(set(order))!=len(order)):
        return '没有可核对的房间连接'
    pos=0
    previous=-1
    for i,op in enumerate(order):
        next_id=next((q for q,k in graph[start] if k==op),None)
        if not next_id:
            return '路径记录与底图连接不一致'
        a,b=spans[op]
        if math.dist(a,b)+1e-6<(lv.passage_target(layout,route) or 0):
            return '途经开口 '+op+' 图示宽度小于通行目标'
        if i==0 and start=='outside' and lv._point_to_segment_dist(polyline[0],a,b)>1:
            return '外部起点不在入口'
        found=False
        for segment in range(pos,len(polyline)-1):
            u,v=polyline[segment:segment+2]
            pt=gr._line_intersection(u,v,a,b)
            if pt is not None:
                distance=math.dist(u,pt)
                if segment==pos and distance<previous-1e-6:
                    continue
                pos,previous=segment,distance
                found=True
                break
        if not found:
            return '未依次经过通行口 '+op
        start=next_id
    return '' if start==target else '通行口序列与目标房间不一致'
