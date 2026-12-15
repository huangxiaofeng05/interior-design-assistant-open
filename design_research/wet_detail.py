"""Read-only kitchen and wet-area coordination on the actual layout.

Only the separate project evidence argument can confirm a room, service target,
niche, wet boundary or proposed screen. Card coordinates are proposed points to
compare against that evidence. Never change fixtures, connections or the shell.
"""
from collections import Counter
from itertools import combinations
import math

import geometry_reviewer as gr
import layout_validator as lv
import plan_reader
import space_assignment as sa
import space_planner as sp
import use_zone
from . import wet_study as wet

PULL = ('pullout', 'pullout_basket', 'pull_out_basket', 'drawer', 'kitchen_cabinet',
        'drawer_cabinet', '拉篮', '抽屉', '地柜', '橱柜')
APPLIANCES = ('dishwasher', 'oven', 'washer', 'washing_machine', 'dryer',
              '洗碗机', '烤箱', '洗衣机', '烘干机')
OPENING = PULL + APPLIANCES + wet.EXTENSION
row = wet._check


def _records(layout, evidence, notes):
    if not evidence:
        return []
    if not isinstance(evidence, list) or len(evidence)>120 or not all(isinstance(r,dict) for r in evidence):
        notes.append('厨卫复核资料格式不完整。')
        return []
    audit = plan_reader.audit_base(layout)
    if not audit['ready'] or not layout.get('base_revision') or layout['base_revision']!=audit['base_revision']:
        notes.append('底图复核未通过或版本发生变化。')
        return []
    rooms = {r['id']:r for r in layout['rooms']}
    counts = Counter(e.get('room_id') for e in evidence)
    accepted = []
    for e in evidence:
        rid, kind = e.get('room_id'), e.get('kind')
        if (rid not in rooms or counts[rid]!=1 or kind not in wet.ROOMS
                or e.get('status') not in wet.SOURCES or e.get('base_revision')!=audit['base_revision']
                or not isinstance(e.get('source_ref'),str) or not e['source_ref'].strip()):
            notes.append('有房间缺少唯一且与底图同版的厨卫用途依据。')
            continue
        given = str(rooms[rid].get('kind','')).lower()
        if given and given not in ('space','unknown','待定',*wet.ROOMS[kind]):
            notes.append(rid+' 现有用途与厨卫记录不一致，暂不推演。')
            continue
        accepted.append((rooms[rid],kind,e))
    return accepted


def _stations(layout,ctx,room,kind,items):
    roles = dict(wet.STATIONS[kind],拉篮或柜门=PULL,设备=APPLIANCES)
    if kind=='kitchen':
        roles['冷藏']=wet.FRIDGE
    checks, found = [], {role:[] for role in roles}
    _,graph = sa._network(layout)
    source = layout if sa._chain(graph,'outside',room['id']) else dict(layout,connections=[])
    for role,categories in roles.items():
        selected = [p for p in items if p['category'] in categories]
        if not selected and role in wet.STATIONS[kind]:
            checks.append(row(role,'unknown','缺少对应设施落位。'))
        for item in selected:
            if item['category'] in OPENING and (item.get('use_space') or {}).get('extension_mm') is None:
                check = row(role+' · '+item['id'],'unknown','缺少开启伸出量。')
                details = []
            else:
                check,details = wet._station(source,ctx,kind,role,item)
            checks.append(check)
            found[role].extend(details or [dict(id=item['id'],status=check['status'])])
    return checks,found


def _sequence(layout,room,found):
    label = '冷藏 → 洗涤 → 备餐 → 烹饪'
    tasks = [found[k] for k in ('冷藏',*wet.STATIONS['kitchen'])]
    if any(len(records)!=1 or records[0]['status']!='pass' for records in tasks):
        return row(label,'unknown','每个工位需要一处可达且开启条件明确的操作点。')
    targets = [records[0]['route']['end_mm'] for records in tasks]
    width = max(records[0]['approach_mm'] for records in tasks)
    line = [targets[0]]
    lengths = []
    for a,b in zip(targets,targets[1:]):
        if math.dist(a,b)<1:
            return row(label,'unknown','工位操作点重合，需核实实际站位。')
        segment = sp._route(layout,dict(target_clear_width_mm=width),a,b,landing=room['polygon'])
        if not segment:
            return row(label,'risk',f'按 {width:g} mm 试算，未找到连通全部操作点的室内路线。')
        lengths.append(sum(math.dist(x,y) for x,y in zip(segment,segment[1:])))
        line.extend(segment[1:])
    total = round(sum(lengths))
    return row(label,'pass',f'按 {width:g} mm 试算，依次操作、离开时收起柜门，四处站位间全程 {total} mm。',
               polyline=line,length_mm=total,legs_mm=[round(n,2) for n in lengths],
               objects=[records[0]['id'] for records in tasks])


def _simultaneous(found):
    """Test the full opening envelope and standing area of each selected face."""
    label = '设备开合与相邻操作'
    rows = [c for group in found.values() for c in group]
    hits = []
    for a,b in combinations(rows,2):
        if a['id']==b['id'] or not a.get('polygon') or not b.get('polygon'):
            continue
        first, second = a.get('extension_polygon'),b.get('extension_polygon')
        if first and second and sp._collides(first,second):
            issue = '伸出区相交'
        elif ((first and sp._collides(first,b['polygon'])) or (second and sp._collides(second,a['polygon']))):
            issue = '伸出区侵入相邻操作面'
        elif sp._collides(a['polygon'],b['polygon']):
            issue = '同时操作范围重叠'
        else:
            continue
        hits.append(f"{a['id']} 与 {b['id']} {issue}")
    if hits:
        return row(label,'risk','、'.join(hits[:8]),pairs=len(hits))
    if (len({c['id'] for c in rows})<2 or any(c['status']!='pass' for c in rows)
            or not any(found.get(role) for role in ('拉篮或柜门','设备','冷藏'))):
        return row(label,'unknown','设备开启尺寸、操作侧或到达路径待核。')
    return row(label,'pass','已核设备的图示伸出区与相邻操作范围无重叠，铰链实际扫掠另核。')


def _niche(item,spec):
    label = '设备预留 · '+item['id']
    space = spec.get('niche_mm') or {}
    delta = {}
    for d in ('width','depth','height'):
        given, need = space.get(d),item['size_mm'].get(d)
        if gr.number(given) and given>0 and gr.number(need) and need>0:
            delta[d] = given-need
    dims = {'width':'宽','depth':'深','height':'高'}
    missing = [dims[k] for k,v in delta.items() if v<0]
    if missing:
        return row(label,'risk','、'.join(missing)+'向预留小于设备外廓。',margin_mm=delta)
    if len(delta)!=3:
        return row(label,'unknown','设备外廓或预留净尺寸缺少宽、深、高中的一项。',margin_mm=delta)
    detail = '，'.join(f'{dims[k]}余 {v:g} mm' for k,v in delta.items())
    return row(label,'pass',detail+'。仅比对尺寸，另核散热与检修。',margin_mm=delta)


def _point(layout,item,spec):
    label = '设备点位 · '+item['id']
    key = spec.get('id')
    local = spec.get('local_xy_mm')
    limit = spec.get('tolerance_mm')
    height = spec.get('height_mm')
    kind = spec.get('point_subtype')
    if not (isinstance(key,str) and key.strip() and gr.point(local) and gr.number(limit) and limit>=0
            and gr.number(height) and height>=0 and isinstance(kind,str) and kind.strip()):
        return row(label,'unknown','需明确点位编号、类型、局部坐标、标高及容差。')
    cards = [card for typ,card in layout.get('cards',[]) if typ=='mep_point' and card.get('object_id')==key]
    if len(cards)!=1:
        return row(label,'unknown','未找到唯一的点位构造卡。')
    label+=' / '+key
    c = cards[0]
    binding = (c.get('linked_object_ids') or {}).get('served_equipment_or_furniture')
    location, h = c.get('point_xy_mm'),c.get('install_height_mm')
    if not (isinstance(binding,list) and item['id'] in binding and gr.point(location)
            and gr.number(h) and h>=0 and c.get('point_subtype')):
        return row(label,'unknown','点位坐标、标高或服务对象绑定待核。')
    if c['point_subtype']!=kind:
        return row(label,'risk','构造卡点位类别与设备资料不一致。')
    delta = sp._turn(*local,item.get('rotation_deg',0))
    goal = [a+b for a,b in zip(item['origin_mm'],delta)]
    xy,z = math.dist(location,goal),abs(h-height)
    status = 'pass' if max(xy,z)<=limit+gr.EPS else 'risk'
    return row(label,status,f'设计点位平面偏差 {xy:.2f} mm，标高偏差 {z:g} mm，资料容差 {limit:g} mm。',
               expected_xy_mm=goal,xy_error_mm=round(xy,3),z_error_mm=z)


def _equipment(layout,items,record):
    specs = record.get('equipment') or []
    if not isinstance(specs,list) or len(specs)>100 or not all(isinstance(e,dict) for e in specs):
        return [row('设备资料','unknown','设备与预留记录格式待核。')]
    checks = []
    index = {p['id']:p for p in items}
    counts = Counter(s.get('id') for s in specs)
    for s in specs:
        key = s.get('id')
        if key not in index or counts[key]!=1:
            checks.append(row('设备资料','unknown','未在当前房间匹配到唯一的设备依据。'))
            continue
        p = index[key]
        checks.append(_niche(p,s))
        points=s.get('points')
        if (not isinstance(points,list) or not 1<=len(points)<=20
                or not all(isinstance(v,dict) and isinstance(v.get('id'),str) for v in points)
                or len({v['id'] for v in points})!=len(points)):
            checks.append(row('设备点位 · '+key,'unknown','点位需求缺失或编号重复。'))
        else:
            checks.extend(_point(layout,p,v) for v in points)
    for p in items:
        if p['category'] in APPLIANCES+wet.FRIDGE and p['id'] not in counts:
            checks.append(row('设备资料 · '+p['id'],'unknown','缺少与设备对应的预留与点位依据。'))
    return checks or [row('设备资料','unknown','设备选型、预留和点位资料待核。')]


def _rect(poly,room):
    if not isinstance(poly,list) or len(poly)!=4 or not all(gr.point(p) for p in poly):
        return False
    for i,p in enumerate(poly):
        prev,nxt=poly[i-1],poly[(i+1)%4]
        u,v=lv._sub(p,prev),lv._sub(p,nxt)
        if (min(math.dist(p,prev),math.dist(p,nxt))<gr.EPS
                or abs(lv._dot(lv._normalize(u),lv._normalize(v)))>gr.EPS):
            return False
    return sp._inside(poly,room['polygon'])


def _through(line,width,area):
    for a,b in zip(line,line[1:]):
        if (gr._clip_box(a,b,area) is not None
                or any(not sp._edge_clear(a,b,c,d,width/2) for c,d in lv._polygon_edges(area))):
            return True
    return False


def _dry(items,found,area):
    dry=[*found['盥洗'],*found['如厕']]
    bodies={p['id']:sp._footprint(p) for p in items}
    wet_ids={r['id'] for r in found['淋浴或浴缸']}
    hits=[k for k in wet_ids if not sp._inside(bodies[k],area)]
    if hits:
        status,detail='risk','、'.join(sorted(hits))+' 外廓超出指定湿区。'
    elif not wet_ids:
        status,detail='unknown','缺少淋浴或浴缸实际落位。'
    else:
        status,detail='pass','图示洗浴外廓在指定湿区内，隔水效果另核。'
    checks=[row('湿区范围',status,detail,polygon=area)]
    for r in dry:
        label='干区到位 · '+r['id']
        face=r.get('polygon')
        if sp._collides(bodies[r['id']],area) or (face and sp._collides(face,area)):
            checks.append(row(label,'risk','器具外廓或使用面与湿区重叠。'))
            continue
        if r['status']!='pass':
            checks.append(row(label,'unknown','缺少可复核的干区到位路线。'))
            continue
        line=r['route']['polyline']
        width=r['approach_mm']
        crossed=_through(line,width,area)
        msg='当前路线进入湿区，需另核绕行。' if crossed else '当前路线避开湿区。'
        checks.append(row(label,'risk' if crossed else 'pass',f'按 {width:g} mm 通行宽度，'+msg,
                          polyline=line,width_mm=width,crossed=crossed))
    return checks


def _screen(layout,room,ctx,items,area,spec):
    """Check the supplied line, never infer a screen from the shower footprint."""
    label='隔断试放'
    if not isinstance(spec,dict):
        return row(label,'unknown','无明确分隔线与厚度，未增设隔断。')
    a,b,t=spec.get('start'),spec.get('end'),spec.get('thickness_mm')
    if (not gr.point(a) or not gr.point(b) or math.dist(a,b)<=gr.EPS or not gr.number(t) or t<=0
            or not any(max(lv._point_to_segment_dist(v,c,d) for v in (a,b))<=gr.EPS
                       for c,d in lv._polygon_edges(area))):
        return row(label,'unknown','候选隔断须有明确厚度，并沿同一条已核湿区边界。')
    ux,uy=lv._normalize(lv._sub(b,a))
    key='_screen_trial'
    while any(p['id']==key for p in layout['placements']):
        key+='_'
    screen=dict(id=key,category='trial_screen',room_id=room['id'],
                origin_mm=[a[0]+uy*t/2,a[1]-ux*t/2],rotation_deg=math.degrees(math.atan2(uy,ux)),
                size_mm=dict(width=math.dist(a,b),depth=t))
    body=sp._footprint(screen)
    obstacles=list(sp._obstacles(layout,layout['placements']))
    if (not wet.use._clear(layout,{key:screen},room['polygon'],obstacles)
            or any(use_zone._swing_overlap(body,sector) for _,sector,_ in ctx[3])):
        return row(label,'risk','候选分隔与房间边界、门扇、器具或既有通行范围冲突。',polygon=body)
    trial=dict(layout,placements=[*layout['placements'],screen])
    checks,found=_stations(trial,ctx,room,'bathroom',items)
    checks.extend(_dry(items,found,area))
    checks.append(wet._doors(trial,ctx,room['id'],items,found))
    failed=[c['label'] for c in checks if c['status']=='risk']
    if failed:
        return row(label,'risk','副本复测仍有冲突，涉及 '+'、'.join(failed[:6])+'。',polygon=body)
    if any(c['status']=='unknown' for c in checks):
        return row(label,'unknown','入口、门扇或器具资料不足，无法确认候选分隔。',polygon=body)
    return row(label,'pass','副本中已核器具操作、干区到位与门扇扫掠通过，仅作试放建议。',polygon=body)


def _review(layout,ctx,room,kind,record):
    items=[p for p in layout.get('placements',[]) if p.get('room_id')==room['id']]
    if len(items)>60:
        raise ValueError('设施超出复核范围')
    checks,found=_stations(layout,ctx,room,kind,items)
    door=wet._doors(layout,ctx,room['id'],items,found)
    if door['status']=='pass' and any(c['status']=='unknown' for c in checks):
        door=row('开门扫掠','unknown','器具或操作面不全，尚不能确认门扇开合。')
    checks.append(door)
    if kind=='kitchen':
        checks.extend([_sequence(layout,room,found),_simultaneous(found)])
    else:
        checks.append(wet._bath(items,found))
        area=record.get('wet_polygon_mm')
        if not _rect(area,room):
            checks.append(row('湿区范围','unknown','缺少位于本房间内的矩形湿区四角坐标，未生成分隔。'))
        else:
            checks.extend(_dry(items,found,area))
            checks.append(_screen(layout,room,ctx,items,area,record.get('screen_mm')))
    checks.extend(_equipment(layout,items,record))
    return dict(room_id=room['id'],kind=kind,status=_status(checks),checks=checks)


def _status(checks):
    states={c['status'] for c in checks}
    if states=={'pass'}:
        return 'ready'
    return 'partial' if states-{'unknown'} else 'unknown'


def assess(layout, *, evidence=None):
    """A local evidence list separate from the candidate is required for this review."""
    rooms,notes=[],[]
    try:
        records=_records(layout,evidence,notes)
        if records:
            ctx=use_zone.prepare(layout)
            if gr.candidate_issues(layout):
                raise ValueError('候选数据无效')
            for room,kind,record in records:
                try:
                    rooms.append(_review(layout,ctx,room,kind,record))
                except wet.ERRORS:
                    notes.append(room['id']+' 设备或定位数据不完整，当前房间待核。')
    except wet.ERRORS:
        notes.append('厨卫原图、设备或定位资料无法核对。')
    checks=[c for room in rooms for c in room['checks']]
    # An invalid second room is not covered by an already reviewed room of the same kind.
    rejected=len(notes)
    missing=[k for k in wet.ROOMS if not any(r['kind']==k for r in rooms)]
    for key in missing:
        notes.append(wet.ROOMS[key][0]+'用途与定位待核，不新增设备、分隔或管线。')
    if rooms:
        notes.append('按平面操作范围试算。未指定时，厨房和卫浴的操作进深分别取 900 和 600 mm，到位宽度取 500 mm。'
                     '设备点位仅比较设计坐标。安装、管线和防水条件需另核。')
    status=_status(checks)
    return dict(status='partial' if (missing or rejected) and status=='ready' else status,rooms=rooms,
                risks=sum(c['status']=='risk' for c in checks),
                unknown=max(len(missing),rejected)+sum(c['status']=='unknown' for c in checks),
                notes=list(dict.fromkeys(notes)))
