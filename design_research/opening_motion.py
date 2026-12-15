"""Plan-view occupancy during opening. Coordinates and distances in mm.

The three display poses are independent of the continuous sweep tests. A
crossing of two possible sweeps calls for sequencing, not a timed collision.
Only compare furniture, other known moving parts and available paths here.
Wall and shell checks remain the responsibility of the layout validator.
"""
from itertools import combinations
import math

import geometry_reviewer as gr
import layout_validator as lv
import space_planner as sp
import use_zone
from design_director import scenes, usability

_INVALID = (KeyError, AttributeError, TypeError, ValueError, IndexError, ArithmeticError)
_DRAWERS = {'drawer', 'drawer_cabinet', 'pullout', 'pullout_basket', 'pull_out_basket', '拉篮', '抽屉'}
_VERIFIED = {'verified', 'measured', 'confirmed', 'user_provided', 'surveyed'}


def _sector_hit(shape, a, b, margin):
    """Segment vs closed angular sector dilated by a disk.

    Outside the wedge its nearest point lies on one of the radial edges.
    Inside, clip the segment to the wedge and use its exact radial minimum.
    """
    h, radius, planes = shape['sector']
    if any(not sp._edge_clear(a,b,*ray,margin) for ray in shape['rays']):
        return True
    low, high = 0., 1.
    for n in planes:
        x, y = lv._dot(lv._sub(a,h),n), lv._dot(lv._sub(b,h),n)
        if x < 0 and y < 0:
            return False
        if x < 0:
            low = max(low, x/(x-y))
        elif y < 0:
            high = min(high, x/(x-y))
    if low > high:
        return False
    delta = lv._sub(b,a)
    u,v = (gr._move(a,delta,t) for t in (low,high))
    return lv._point_to_segment_dist(h,u,v) < radius + margin - gr.EPS


def _hit(shape, a, b, padding):
    if not sp._near(shape['box'],sp._bbox([a,b]),padding):
        return False
    if 'sector' in shape:
        return _sector_hit(shape,a,b,shape['pad']+padding)
    box = shape['frames'][-1]
    return (gr._clip_box(a,b,box) is not None or
            (padding>0 and any(not sp._edge_clear(a,b,u,v,padding)
                               for u,v in lv._polygon_edges(box))))


def _blocks(shape, poly):
    if not sp._near(shape['box'],sp._bbox(poly)):
        return False
    if 'sector' not in shape:
        return sp._collides(shape['frames'][-1],poly)
    return (lv.point_in_polygon(shape['sector'][0],poly)
            or any(_hit(shape,a,b,0) for a,b in lv._polygon_edges(poly)))


def _overlap(x,y):
    if not sp._near(x['box'],y['box']):
        return False
    for a,b in ((x,y),(y,x)):
        if 'sector' not in b:
            return _blocks(a,b['frames'][-1])
    # Two convex sectors meet at a radial edge, or along the line of centres
    # when both closest features are on the circular arcs.
    for a,b in ((x,y),(y,x)):
        if any(_hit(a,u,v,b['pad']) for u,v in b['rays']):
            return True
    a,r,pa = x['sector']
    b,s,pb = y['sector']
    return (math.dist(a,b) < r+s+x['pad']+y['pad']-gr.EPS
            and all(lv._dot(n,lv._sub(b,a))>=0 for n in pa)
            and all(lv._dot(n,lv._sub(a,b))>=0 for n in pb))


def _leaf(op):
    h,v = op.get('hinge_pt'),op.get('latch_pt')
    angle = op.get('swing_angle_deg')
    thickness = op.get('leaf_thickness_mm')
    if (not gr.point(h) or not gr.point(v) or math.dist(h,v)<=gr.EPS
            or not gr.number(angle,180) or angle<=0
            or thickness is not None and (not gr.number(thickness) or thickness<0)):
        raise ValueError('缺少有效的铰点、门端、角度或门厚记录。')
    sector = use_zone._sector(dict(op,leaf_thickness_mm=0))
    if not sector:
        raise ValueError('缺少开启方向，保留待核。')
    sign = 1 if lv._cross(lv._sub(v,h),sector[2][0])>0 else -1
    frames = [[list(h),list(gr._move(h,sp._turn(*lv._sub(v,h),angle*t*sign),1))]
              for t in (0,.5,1)]
    pad = (thickness or 0)/2
    r = sector[1]+pad
    x,y = h
    return dict(sector=sector,pad=pad,box=(x-r,y-r,x+r,y+r),rays=[frames[0],frames[-1]],
                frames=frames,note=f'旋转 {angle:g}°。',incomplete=not thickness)


def _cabinet(item):
    j = item.get('joinery') or {}
    use = item.get('use_space') or {}
    kind = j.get('opening_type') or item.get('opening_type')
    if item.get('opening_type') and item['opening_type']!=kind:
        raise ValueError('柜体开启类型记录不一致。')
    if kind is None and item.get('category') in _DRAWERS:
        kind = 'drawer'
    spans = [v for v in (j.get('opening_extension_mm'),use.get('extension_mm')) if v is not None]
    if any(not gr.number(v,100000) or v<0 or v!=spans[0] for v in spans):
        raise ValueError('柜体外伸记录无效或相互矛盾。')
    travel = spans[0] if spans else None
    if (kind=='open' and not travel) or (kind=='sliding' and travel==0):
        return None
    if kind not in ('hinged','drawer'):
        if travel==0 and not kind:
            raise ValueError('仅记录外伸 0 mm，开启形式待核。')
        raise ValueError('开启形式或分段行程待核。')
    sides = use.get('sides') or []
    side = item.get('front_axis') or (sides[0] if len(sides)==1 else '')
    if side not in use_zone._EDGES or (sides and side not in sides):
        raise ValueError('需核对柜体正面方向。')
    body = lv.build_placement_obb(item)
    a,b = [body[i] for i in use_zone._EDGES[side]]
    along = lv._normalize(lv._sub(b,a))
    out = (-along[1],along[0])
    width = math.dist(a,b)
    if kind=='drawer':
        if not travel:
            raise ValueError('抽屉缺少有效外伸行程。')
        span = use.get('span_mm',width)
        if span is None:
            span = width
        if not gr.number(span,width) or span<=0:
            raise ValueError('抽屉操作面跨度待核。')
        a = gr._move(a,along,(width-span)/2)
        b = gr._move(a,along,span)
        frames = [[list(a),list(b),list(gr._move(b,out,d)),list(gr._move(a,out,d))]
                  for d in (0,travel/2,travel)]
        return dict(frames=frames,box=sp._bbox(frames[-1]),pad=0,incomplete=False,
                    note=f'沿居中操作面 {span:g} mm 试拉 {travel:g} mm。')

    # A single leaf with a specified hinge at an outer edge, seen facing the
    # cabinet. Keep all dimensions local so the motion follows a moved unit.
    hinge = j.get('hinge_side')
    size = j.get('leaf_width_mm')
    angle = j.get('swing_angle_deg')
    if hinge not in ('left','right') or not gr.number(size,width) or size<=0:
        raise ValueError('平开柜门需标出单扇门宽和面对柜体时的铰链侧。')
    if not gr.number(angle,180) or angle<=0:
        raise ValueError('平开柜门缺少开启角度。')
    projection = size*math.sin(math.radians(min(90,angle)))
    if travel is not None and abs(projection-travel)>1:
        raise ValueError('门宽和角度推算的外伸与柜前记录不一致。')
    left = hinge=='left'
    h = b if left else a
    latch = gr._move(h,along,-size if left else size)
    return _leaf(dict(j,hinge_pt=h,latch_pt=latch,swing_dir='cw' if left else 'ccw'))


def _paths(q):
    for route in q.get('circulation',[]):
        yield route['id'],route,None
    for c in (q.get('use_review') or {}).get('checks',[]):
        if c.get('route') and c.get('status')=='pass':
            yield '到'+c['id'],c['route'],c['id']


def _path_hits(row,shape,routes):
    radius = scenes.DIAMETER/2
    via,blocked,cross = [],[],[]
    for name,route,target in routes:
        points = route['polyline']
        edges = list(zip(points,points[1:]))
        if not any(_hit(shape,a,b,radius) for a,b in edges):
            continue
        ident = row['items'][0]
        if (row['kind']=='door' and ident in (route.get('via_openings') or [])
                and any(gr._line_intersection(a,b,*shape['frames'][0]) is not None
                        for a,b in edges)):
            # Open the crossed door first. The traversing person's path only
            # has to miss the leaf at its final pose, not the whole wedge.
            via.append(name)
            if any(not sp._edge_clear(a,b,*shape['frames'][-1],radius+shape['pad'])
                   for a,b in edges):
                blocked.append(name)
        elif target==ident:
            if _hit(shape,points[-1],points[-1],radius):
                blocked.append(name)
            else:
                via.append(name)
        else:
            cross.append(name)
    row.update(via=via,blocked=blocked,overlaps=cross)


def _describe(row,shape):
    parts = [shape['note']]
    if row['assumed']:
        parts.append('按图面假设试算。')
    for key,phrase in [('conflicts','开启途中占用家具位置'),
                       ('blocked','开启后仍占用通行或操作位置'),
                       ('overlaps','与独立路径共用空间，需错开'),
                       ('paired','与其他开启件共用空间，需错开')]:
        if row[key]:
            parts.append(phrase+' '+'、'.join(row[key])+'。')
    if row['via'] and not row['blocked']:
        order = '先开门后通过' if row['kind']=='door' else '到达后再开启'
        parts.append(f"{len(row['via'])} 条相关路线按{order}复核。")
    if shape['incomplete']:
        parts.append('门厚待核，仅比较门扇轴线。')
    if row['conflicts'] or row['blocked']:
        state = 'conflict'
    elif shape['incomplete']:
        state = 'unknown'
    elif row['paired'] or row['overlaps']:
        state = 'conditional'
    else:
        state = 'clear'
        parts.append('未发现占用冲突。')
    row.update(status=state,detail=''.join(parts),frames=shape['frames'])


def _check(q):
    if (q.get('meta') or {}).get('unit','mm')!='mm':
        raise ValueError
    parts = q.get('placements',[])
    ops = q['envelope'].get('openings',[])
    routes = list(_paths(q))
    if (len(parts)>120 or len(ops)>120 or len(routes)>100
            or sum(len(r['polyline']) for _,r,_ in routes)>2000
            or any(not isinstance(name,str) or not isinstance(r.get('via_openings',[]),list)
                   or gr.route_issue(r) for name,r,_ in routes)):
        raise ValueError
    bodies = {}
    for p in parts:
        use_zone._check_item(p)
        if p['id'] in bodies:
            raise ValueError
        bodies[p['id']] = lv.build_placement_obb(p)

    rows,moving = [],[]
    def add(item,kind,builder):
        ident = item['id']
        if not isinstance(ident,str) or not ident or ident in moving_ids:
            raise ValueError
        moving_ids.add(ident)
        label = '房门' if kind=='door' else '柜体'
        row = dict(id=kind+':'+ident,kind=kind,title=label+' '+ident,items=[ident],
                   status='unknown',assumed=item.get('status') not in _VERIFIED)
        rows.append(row)
        try:
            shape = builder(item)
        except ValueError as exc:
            row['detail'] = str(exc)
            return
        if shape is None:
            row.update(status='clear',detail='按记录无柜前外伸，仅核对外部占位。')
            return
        row['conflicts'] = [k for k,poly in bodies.items()
                            if k!=ident and _blocks(shape,poly)]
        row['paired'] = []
        _path_hits(row,shape,routes)
        moving.append((row,shape))

    moving_ids = set()
    for op in ops:
        if op.get('type')=='door' and op.get('action')!='demolish':
            add(op,'door',_leaf)
    for p in parts:
        if (usability._kind(p)=='wardrobe' or p.get('category') in _DRAWERS
                or p.get('opening_type') or (p.get('joinery') or {}).get('opening_type')
                or (p.get('use_space') or {}).get('extension_mm')):
            add(p,'cabinet',_cabinet)
    for (first,x),(second,y) in combinations(moving,2):
        if _overlap(x,y):
            first['paired'].append(second['items'][0])
            second['paired'].append(first['items'][0])
    for row,shape in moving:
        _describe(row,shape)
    return rows


def review(q):
    """Read-only advisory trial at the same disk diameter as automatic scenes."""
    try:
        rows = _check(q)
    except _INVALID:
        rows = [dict(id='opening:input',title='开启资料',kind='unknown',items=[],
                     status='unknown',assumed=True,detail='构件、通行路径或计量资料不完整，或超出本轮复核范围。')]
    return dict(diameter_mm=scenes.DIAMETER,checks=rows)
