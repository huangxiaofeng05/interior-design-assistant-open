"""Independent, reversible trials for a temporary desk or a shallow cabinet.

All dimensions below are sketch assumptions in millimetres. Each result is
one alternative, never an instruction to combine pieces or place an order.
"""
import math
import re

import geometry_reviewer as geo
import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director import usability as use
from . import storage_fit as fit, study_pair


# Width along the room edge, body depth, full-width operating depth.
SIZES = {'work': ((900,450,750),(800,400,650)),
         'storage': ((900,300,600),(600,300,600),(500,300,600))}
LABEL = {'work':'临时办公位', 'storage':'浅柜收纳'}
CATEGORY = {'work':'desk', 'storage':'storage_cabinet'}
SHARED = re.compile(r'客厅|起居|餐厅|餐区|多功能|书房|living|lounge|dining|study|office',re.I)
BEDROOM = re.compile(r'卧室|主卧|次卧|客卧|儿童房|客房|bedroom|guest.?room',re.I)
EPS = geo.EPS


def _room_rank(room,placed):
    """Do not infer a dry, usable room from an unnamed empty polygon."""
    label = ' '.join(str(room.get(k,'')) for k in ('name','kind','type','function'))
    if (fit._priority(room,placed) is None or room.get('locked') or room.get('resident')
            or re.search('家政|储藏|机房|管道|洗衣|杂物|库房',label)
            or any(p.get('category') in ('washer','fridge','dryer','洗衣机','冰箱') for p in placed)
            or any(use._kind(p)=='wardrobe' and use.spec(p)['extension_mm'] is None for p in placed)):
        return None
    if any(use._kind(p)=='bed' for p in placed) or BEDROOM.search(label):
        return None if any(p.get('resident') for p in placed) else 1
    if SHARED.search(label) or any(use._kind(p)=='sofa' or p['category'] in sp._TABLE for p in placed):
        return 0


def _intervals(a,b,depth,shapes):
    """Clip each blocker to the trial strip before projecting onto the edge.

    A diagonal walk may leave space for a shallow piece even if its bounding
    box would occupy the entire edge. All final bodies are checked again.
    """
    tangent = lv._normalize(lv._sub(b,a))
    length = math.dist(a,b)
    spans = []
    for shape in shapes:
        local = [(lv._dot(tangent,v),lv._cross(tangent,v)) for v in (lv._sub(pt,a) for pt in shape)]
        if max(y for x,y in local)<=EPS or min(y for x,y in local)>=depth-EPS:
            continue
        xs = [x for x,y in local if 0<=y<=depth]
        for (x,y),(u,v) in lv._polygon_edges(local):
            for z in (0,depth):
                if min(y,v)<z<max(y,v):
                    xs.append(x+(u-x)*(z-y)/(v-y))
        if xs and min(xs)<length and max(xs)>0:
            spans.append((max(0,min(xs)),min(length,max(xs))))
    cursor = 0
    for start,end in sorted(spans)+[(length,length)]:
        if start>cursor:
            yield cursor,start
        cursor = max(cursor,end)


def _reservations(brief,q,ctx):
    # Includes use-side polygons, swept chairs, windows, door openings, measured
    # routes and the paths of individual people in simultaneous-use checks.
    yield from fit._protected(q,ctx)
    for check in study_pair.review(brief,q)['checks']:
        for state in (check.get('states') or {}).values():
            if state:
                yield state['polygon_mm']
    # A door without usable swing data needs space on both sides of its hinge.
    known = {oid for oid,_,_ in ctx[3]}
    for op in q['envelope'].get('openings',[]):
        if op.get('type')=='window' and op.get('action')!='demolish':
            # Match the editor's 400 mm window screen when heights are unknown.
            yield fit._strip(*geo.opening_span(op),400)
    for op,hinge,latch in sp._doors(q):
        if op.get('type')=='door' and op['id'] not in known:
            radius = math.dist(hinge,latch)+(op.get('leaf_thickness_mm') or 0)/2
            yield fit._strip(hinge,hinge,radius,radius)


def _slots(q,kind,ctx,protected):
    _,graph = sa._network(q)
    budget = 600
    for room in q['rooms']:
        rid = room['id']
        items = [p for p in q['placements'] if p.get('room_id')==rid]
        rank = _room_rank(room,items)
        if rank is None or not sa._chain(graph,'outside',rid):
            continue
        poly = ctx[1][rid][0]
        if sum(lv._cross(a,b) for a,b in lv._polygon_edges(poly))<0:
            poly = list(reversed(poly))
        shapes = [*protected,*lv._polygon_edges(poly),*lv._polygon_edges(ctx[0][0])]
        for a,b in lv._polygon_edges(poly):
            if math.dist(a,b)<min(s[0] for s in SIZES[kind]):
                continue
            budget -= 1
            if budget<0:
                return
            tangent = lv._normalize(lv._sub(b,a))
            angle = math.degrees(math.atan2(tangent[1],tangent[0]))%360
            for width,depth,front in SIZES[kind]:
                for left,right in _intervals(a,b,depth+front,shapes):
                    spare = right-left-width
                    if spare<20:  # leave a little placement allowance in the trial
                        continue
                    starts = [left+spare/2]
                    if spare>200:
                        starts.extend((left+30,right-width-30))
                    for i,along in enumerate(starts):
                        pt = geo._move(a,tangent,along)
                        yield (rank,-width,i,-spare,rid,angle,pt,depth,front)


def _item(ident,slot,kind):
    _,negwidth,_,_,rid,angle,origin,depth,front = slot
    rule = dict(sides=['+y'],depth_mm=front,span_mm=-negwidth,approach_mm=500,
                extension_mm=0,mode='all',level='advisory')
    return dict(id=ident,category=CATEGORY[kind],room_id=rid,origin_mm=list(origin),
                rotation_deg=angle,size_mm=dict(width=-negwidth,depth=depth),front_axis='+y',use_space=rule)


def _check(q,p,ctx,protected,passed):
    from house_bridge.mep import check_move
    rule = use.spec(p)
    size = p['size_mm']
    strip = lv.build_placement_obb(dict(p,size_mm=dict(size,depth=size['depth']+rule['depth_mm'])))
    bounds = sp._bbox(strip)
    if (not fit._free(strip,p['room_id'],ctx)
            or any(sp._near(bounds,sp._bbox(shape)) and sp._collides(strip,shape) for shape in protected)):
        return
    trial = dict(q,placements=[*q['placements'],p])
    if any(p['id'] in r['objects'] for r in sa.opening_risks(trial,trial['placements'])):
        return
    checks = use._inspect(trial,use._rules(trial),ctx)
    own = next(c for c in checks if c['id']==p['id'])
    if own['status']!='pass' or not own.get('route'):
        return
    if not passed <= {(c['id'],c['side']) for c in checks if c['status']=='pass'}:
        return
    check_move(q,trial)
    report = lv.validate_and_score_layout(trial)
    old = q['validation']['min_clear_widths']
    if report.hard_conflicts or any(report.min_clear_widths.get(k,0)<w for k,w in old.items() if w is not None):
        return
    return own


def candidates(brief,q,kind):
    """Return at most three detached proposals, one per independently feasible room."""
    results = []
    if (kind not in SIZES or not q or not q.get('rooms') or not q.get('connections')
            or not q.get('placements') or q.get('unplaced_items') or q.get('unresolved_routes')
            or (q.get('validation') or {}).get('hard_conflicts')):
        return results
    try:
        previous = q.get('validation') or {}
        if (previous.get('layout_hash')!=lv.compute_layout_hash(q)
                or not isinstance(previous.get('min_clear_widths'),dict)
                or any(r['id'] not in previous['min_clear_widths'] for r in q.get('circulation',[]))):
            conflicts,widths = lv.check_circulation_clear_widths(q)
            if conflicts:
                return results
            q = dict(q,validation=dict(min_clear_widths=widths))
        ctx = use_zone.prepare(q)
        protected = list(_reservations(brief,q,ctx))
        checks = use._inspect(q,use._rules(q),ctx)
        passed = {(c['id'],c['side']) for c in checks if c['status']=='pass'}
        slots = sorted(_slots(q,kind,ctx,protected))
        names = {r['id']:r.get('name') or r['id'] for r in q['rooms']}
        used = {p['id'] for rows in (q['placements'],q.get('circulation',[]),q['rooms'],
                q['envelope'].get('openings',[]),q['envelope'].get('walls',[])) for p in rows}
        prefix = 'FXW' if kind=='work' else 'FXS'
        number = 1
        taken = set()
        attempts = 0
        for slot in slots:
            rid = slot[4]
            if rid in taken:
                continue
            if len(results)>=3 or attempts>=16:
                break
            attempts += 1
            while prefix+str(number) in used:
                number += 1
            p = _item(prefix+str(number),slot,kind)
            try:
                check = _check(q,p,ctx,protected,passed)
            except fit._ERRORS:
                continue
            if not check:
                continue
            name = LABEL[kind]
            width,depth = p['size_mm']['width'],p['size_mm']['depth']
            detail = (f"假设试放 {width} × {depth} mm，正面全宽预留 {check['depth_mm']} mm，"
                      f"入口到使用面按 {check['approach_mm']} mm 试算。")
            detail += ('桌前预留临时坐席，椅型与退椅范围待核。' if kind=='work'
                       else '按无外伸的开放式浅柜试放，柜门与收口另核。')
            results.append(dict(room_id=rid,kind=kind,placements=[p],title=names[rid]+' · '+name,
                                detail=detail,operation_mm=check['polygon'],route=check['route']))
            taken.add(rid)
            used.add(p['id'])
    except fit._ERRORS:
        return results
    return results
