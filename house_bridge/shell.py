"""Translate a locked room envelope into HouseSpec centre lines, for display only.

Source coordinates, door constraints and structural flags remain untouched.
Image recognition often emits separate lines on either side of a window.
A door, window or arch therefore participates in the run before intersections
are calculated. Never infer a solid partition from an arbitrary room polygon.
"""
from dataclasses import dataclass
from math import hypot

from dwelling_vertical import clear_height, heights


@dataclass
class _Piece:
    axis: int
    pos: float
    lo: float
    hi: float
    wall: dict = None
    opening: dict = None

    @property
    def thickness(self):
        return float((self.wall or {}).get('thickness_mm') or 120)


def _point(axis, position, along):
    return [round(s, 2) for s in ((along, position) if axis == 0 else (position, along))]


class _Run:
    def __init__(self, piece):
        self.axis = piece.axis
        self.pos = piece.pos
        self.lo, self.hi = piece.lo, piece.hi
        self.pieces = [piece]

    def add(self, piece):
        self.pieces.append(piece)
        self.lo = min(self.lo, piece.lo)
        self.hi = max(self.hi, piece.hi)
        self.pos = max(self.pieces, key=lambda p: (bool(p.wall), (p.hi-p.lo)*p.thickness)).pos

    def gap(self, coord):
        return max(0, self.lo-coord, coord-self.hi)

    def local(self, lo, hi):
        def score(p):
            return min(hi,p.hi)-max(lo,p.lo)
        return max((p for p in self.pieces if p.wall), key=score, default=None)


def _steps(run, pixel):
    """Retain short returns where a jamb steps onto a thinner wall.

    A raster door axis follows its leaf and can be well outside the
    adjoining thin wall. A single line there would erase the step. Only
    split at a real seam, never across another solid or aperture.
    """
    pieces=sorted(run.pieces,key=lambda p:p.lo)
    for i,(a,b) in enumerate(zip(pieces,pieces[1:]),1):
        if bool(a.opening)==bool(b.opening):
            continue
        door,wall=(a,b) if a.opening else (b,a)
        if door.opening.get('type')!='door' or abs(a.pos-b.pos)<=5.5*pixel:
            continue
        if b.lo-a.hi>3*pixel or max(p.hi for p in pieces[:i])>b.lo:
            continue
        # Leave one half thickness on the jamb for the perpendicular cap.
        at=round(door.hi+wall.thickness/2 if a.opening else door.lo-wall.thickness/2,2)
        if not wall.lo<=at<=wall.hi:
            continue
        left,right=_Run(pieces[0]),_Run(b)
        for p in pieces[1:i]:
            left.add(p)
        for p in pieces[i+1:]:
            right.add(p)
        shoulder=right if a.opening else left
        door_host=left if a.opening else right
        low,high=sorted([door_host.pos,wall.pos])
        if high-low<2*pixel:
            continue
        left.hi=right.lo=at
        cap=_Run(_Piece(1-run.axis,at,low,high,wall.wall))
        # Return to the original line after a short projecting wall.
        if len(shoulder.pieces)>1:
            neighbour = shoulder.pieces[1] if a.opening else shoulder.pieces[-2]
            p,q=(wall,neighbour) if a.opening else (neighbour,wall)
            offset=abs(p.thickness-q.thickness)/2
            # Facing edges within one raster pixel describe a flush return.
            # Use that face, so the short connector survives node snapping.
            if (neighbour.wall and offset>2*pixel
                    and abs(abs(p.pos-q.pos)-offset)<=pixel and 0<=q.lo-p.hi<=3*pixel):
                seam=round((p.hi+q.lo)/2,2)
                shoulder.pos=round(wall.pos+(offset if neighbour.pos>wall.pos else -offset),2)
                start,end=sorted([wall.pos,shoulder.pos])
                corner=_Run(_Piece(1-run.axis,seam,start,end,wall.wall))
                toe=_Run(wall)
                toe.lo,toe.hi=sorted([seam,at])
                shoulder.pieces.remove(wall)
                if a.opening:
                    shoulder.lo=seam
                    return [left,cap,toe,corner,right]
                shoulder.hi=seam
                return [left,corner,toe,cap,right]
        if all(abs(p.pos-wall.pos)<=3*pixel for p in shoulder.pieces):
            shoulder.pos=wall.pos
        return [left,cap,right]
    return [run]


def _group(parts, pixel):
    # Work from masonry first. A wide empty opening must not combine two
    # nearby parallel partitions without adjoining both of their ends.
    runs = []
    for p in sorted(parts, key=lambda p:(p.wall is None, p.axis, p.lo, p.pos)):
        matches = []
        for r in runs:
            if r.axis != p.axis:
                continue
            tol = max(1, 5.5*pixel)
            # A scanned passage can be a virtual boundary between two
            # spaces. Follow its axis instead of dragging it onto a distant
            # wall parallel to it, particularly at exterior entrances.
            if p.opening and pixel and p.opening.get('type')!='opening':
                tol = max(tol, 165)
            if abs(p.pos-r.pos) > tol:
                continue
            # An intersecting return can join two visibly offset walls on
            # their own axes. Flattening the step here would let the editor
            # shift a thin continuation to the wrong face after loading.
            if (pixel and p.wall and abs(p.pos-r.pos)>3*pixel and 0<=p.lo-r.hi<=3*pixel
                    and any(t.wall and t.axis!=p.axis
                            and t.lo<=min(r.pos,p.pos) and t.hi>=max(r.pos,p.pos)
                            and max(abs(t.pos-p.lo),abs(t.pos-r.hi))<=t.thickness/2+2*pixel
                            for t in parts)):
                continue
            if max(p.lo-r.hi, r.lo-p.hi) <= (max(120, 22*pixel) if pixel else 1):
                matches.append(r)
        if not matches:
            runs.append(_Run(p))
            continue
        base = min(matches, key=lambda r:abs(r.pos-p.pos))
        base.add(p)
        for other in matches:
            if other is base or abs(other.pos-base.pos) > max(1, 5.5*pixel):
                continue
            for piece in other.pieces:
                base.add(piece)
            runs.remove(other)
    if pixel:
        runs=[s for run in runs for s in _steps(run,pixel)]
        for run in runs:
            a=min(run.pieces,key=lambda p:p.pos)
            b=max(run.pieces,key=lambda p:p.pos)
            if 3*pixel < b.pos-a.pos <= 5.5*pixel:
                # Favour the thicker end when two offset segments describe
                # one partition. A face change should not drag a heavy wall
                # and the short returns at its corners out of position.
                run.pos=round((a.pos*a.thickness+b.pos*b.thickness)/(a.thickness+b.thickness),2)
    return runs


def _joints(runs, pixel):
    # Connect opposite wall faces to the same node. Where a scan only
    # recorded an empty span, extend it to the nearest supporting return.
    for r in runs:
        for end, sign in [('lo',-1), ('hi',1)]:
            u = getattr(r,end)
            edge = min(r.pieces, key=lambda p:abs(getattr(p,end)-u))
            choices = []
            for s in runs:
                if s.axis == r.axis:
                    continue
                margin = max(1, (s.local(r.pos, r.pos) or edge).thickness*.5)
                tol = margin + (3*pixel if pixel else 1)
                if pixel:
                    tol = max(tol, 215 if not edge.opening else 460)
                if abs(u-s.pos) > tol or s.gap(r.pos) > max(1, edge.thickness*.5+3*pixel, 215 if pixel else 0):
                    continue
                if sign*(s.pos-(r.lo+r.hi)/2) <= 0:
                    continue
                choices.append((abs(u-s.pos)+s.gap(r.pos), s.pos))
            if choices:
                setattr(r, end, min(choices)[1])
    if pixel:
        # A projecting aperture can itself have snapped to an adjoining
        # return, while the return snapped to a nearby T. Extend that return
        # to the same junction so both rooms stay enclosed.
        for r in runs:
            for end in (r.lo, r.hi):
                for s in runs:
                    if s.axis != r.axis and end == s.pos and 0 < s.gap(r.pos) <= 215:
                        s.lo, s.hi = min(s.lo,r.pos), max(s.hi,r.pos)


def _make_wall(a,b,source,thickness):
    load = (source or {}).get('is_load_bearing')
    wall = dict(a=a,b=b,t=round(thickness,2),openings=[])
    if isinstance(load, bool):
        wall['bearing'] = load
    # HouseSpec itself marks an unspecified wall as inferred in the
    # properties inspector. Avoid one duplicate map pin per unknown wall.
    return wall


def _passages(run, joints, pixel):
    """Isolate open-plan links from actual masonry on either side."""
    virtual, widths = [], {}
    solids = [p for p in run.pieces if p.wall]
    for p in run.pieces:
        if (not p.opening or p.opening.get('type')!='opening' or p.hi-p.lo<=1500
                or p.opening.get('wall_id') or any(t.hi>p.lo and t.lo<p.hi for t in solids)):
            continue
        virtual.append(p)
        left=max((t for t in solids if t.hi<=p.lo),key=lambda t:t.hi,default=None)
        right=min((t for t in solids if t.lo>=p.hi),key=lambda t:t.lo,default=None)
        # Split at the actual jamb end, except where there already is a
        # closer crossing wall. Never thin a solid to draw a virtual link.
        if left and not any(left.hi-left.thickness/2-pixel<=c<=p.lo for c in joints):
            joints.add(left.hi)
        if right and not any(p.hi<=c<=right.lo+right.thickness/2+pixel for c in joints):
            joints.add(right.lo)
        # Within a pixel per side, a trace difference across an open span
        # need not imply a step. Keep thick piers/explicit walls distinct.
        if (left and right and abs(left.thickness-right.thickness)<=2*pixel+.01
                and all(t.wall.get('status')=='design_assumption'
                        and t.wall.get('is_load_bearing') is None for t in [left,right])):
            widths[left.lo]=widths[right.lo]=(left.thickness+right.thickness)/2
    return virtual,widths


def _passage_width(p, run, runs, lo, hi, common, pixel):
    """Account for the editor's face alignment across a pair of T joints.

    With two returns on the same side, the editor aligns the opposite
    face to the neighbouring wall. Keep that displayed passage centre
    within the same three-pixel uncertainty as the other joins.
    """
    if common is None:
        return p.thickness
    returns=[s for s in runs if s.axis!=run.axis and s.pos in (lo,hi) and s.lo<=run.pos<=s.hi]
    if len(returns)!=2:
        return p.thickness
    if all(s.lo==run.pos for s in returns):
        margin=run.pos-p.pos
    elif all(s.hi==run.pos for s in returns):
        margin=p.pos-run.pos
    else:
        return p.thickness
    return round(max(p.thickness,common-2*max(0,3*pixel+margin)),2)


def _opening(raw, lo, hi, transform, entrance, ceiling):
    typ = raw.get('type')
    out = {'from':round(lo,2),'to':round(hi,2),'type':'hole' if typ == 'opening' else typ}
    if raw.get('id') in entrance:
        out['entry'] = True
    if typ == 'door':
        a,b=transform(raw['hinge_pt']),transform(raw['latch_pt'])
        dx,dy=b[0]-a[0],b[1]-a[1]
        out['hinge'] = 'from' if (dx if abs(dx)>abs(dy) else dy)>0 else 'to'
        # Invert the handedness as well as the Y axis.
        swing = str(raw.get('swing_dir','ccw')).lower()
        turn = -1 if 'ccw' in swing or 'left' in swing else 1
        out['into']=[round(a[0]-turn*dy,2),round(a[1]+turn*dx,2)]
    levels=heights(raw,ceiling)
    for k,v in [('sill_mm','sill'),('head_mm','head')]:
        if levels[k] is not None:
            out[v]=levels[k]
    if None in levels.values() and any(n is not None for n in levels.values()):
        out['unsure']='洞口竖向尺寸未齐，未标明的高度仅供预览。'
    return out


def _interior(poly):
    # Use the widest interior interval of an interior scanline. The centroid
    # of a concave polygon can be outside its room.
    ys = sorted({y for x,y in poly})
    options = []
    for bottom,top in zip(ys,ys[1:]):
        y = (bottom+top)/2
        xs = sorted(x+(u-x)*(y-v)/(w-v) for (x,v),(u,w) in zip(poly,poly[1:]+poly[:1])
                    if min(v,w)<y<max(v,w))
        for a,b in zip(xs[::2],xs[1::2]):
            options.append(((b-a)*(top-bottom), [(a+b)/2,y]))
    return max(options)[1] if options else None


def export(layout, top):
    def transform(p):
        return [round(p[0], 2), round(top-p[1], 2)]
    env=layout['envelope']
    meta=layout.get('meta',{})
    ceiling=clear_height(meta)
    calibration=meta.get('scale_calibration') or {}
    pixel = float(calibration.get('estimated_mm_per_pixel') or 0)
    pixel = min(pixel, 22) if meta.get('scan_id') or calibration.get('design_assumption') else 0
    entrance={c['opening_id'] for c in layout.get('connections',[])
              if 'outside' in (c.get('to_room'),c.get('from_room'))}
    rooms=[]
    for r in layout.get('rooms',[]):
        p=_interior(r.get('polygon') or [])
        if p:
            rooms.append(dict(name=r.get('name') or r['id'],at=transform(p)))
    walls,parts,comments,structs=[],[],[],[]
    raw_walls=[w for w in env.get('walls',[]) if w.get('action')!='demolish']
    if not raw_walls:
        poly=env['boundary_polygon']
        raw_walls=[dict(start=a,end=b) for a,b in zip(poly,poly[1:]+poly[:1])]
        comments.append(dict(at=transform(poly[0]),text='缺少墙线，用轮廓线近似围合，墙厚与墙位待核。'))
    diagonal=[]
    for wall,group in ((True,raw_walls),(False,env.get('openings',[]))):
        for raw in group:
            if raw.get('action')=='demolish':
                continue
            a,b=transform(raw.get('hinge_pt') or raw['start']),transform(raw.get('latch_pt') or raw['end'])
            dx,dy=b[0]-a[0],b[1]-a[1]
            axis = int(abs(dy)>abs(dx))
            if min(abs(dx),abs(dy))>1:
                if wall:
                    walls.append(_make_wall(a,b,raw,raw.get('thickness_mm') or 120))
                else:
                    diagonal.append((a,b,raw))
                continue
            lo,hi=sorted((a[axis],b[axis]))
            pos=round((a[1-axis]+b[1-axis])/2,2)
            p=_Piece(axis,pos,lo,hi,raw if wall else None,None if wall else raw)
            if pixel and wall and p.thickness>=400 and hi-lo < 1.5*p.thickness:
                center=_point(axis,pos,(lo+hi)/2)
                structs.append(dict(kind='column',at=center,w=round(hi-lo if not axis else p.thickness,2),
                                    d=round(p.thickness if not axis else hi-lo,2)))
                comments.append(dict(at=center,text='短粗墙段按柱状投影显示，结构性质待核。'))
            else:
                parts.append(p)
    for a,b,op in diagonal:
        for w in walls:
            x,y=w['a']
            dx,dy=w['b'][0]-x,w['b'][1]-y
            length=hypot(dx,dy)
            if any(abs((u-x)*dy-(v-y)*dx)>length for u,v in [a,b]):
                continue
            start,end=(((u-x)*dx+(v-y)*dy)/length for u,v in [a,b])
            lo,hi=sorted([start,end])
            if lo>=-1 and hi<=length+1:
                detail=_opening(op,max(0,lo),min(hi,length),transform,entrance,ceiling)
                if op['type']=='door':
                    detail['hinge']='from' if start<end else 'to'
                w['openings'].append(detail)
                break
        else:
            raise ValueError('斜向洞口缺少可对齐的墙线，请核对原图。')
    # Scan traces often stop on the faces of a wide pier. Join only traces
    # that enter the pier, leaving the actual column footprint visible.
    for s in structs:
        for axis in (0,1):
            u,v=s['at'][axis],s['at'][1-axis]
            du,dv=(s['w']/2,s['d']/2) if axis==0 else (s['d']/2,s['w']/2)
            for p in parts:
                if p.axis!=axis or abs(p.pos-v)>dv+pixel:
                    continue
                if abs(p.hi-(u-du))<max(250,du):
                    parts.append(_Piece(axis,p.pos,p.hi,u+du,dict(thickness_mm=240)))
                    break
    runs=_group(parts,pixel)
    _joints(runs,pixel)
    for r in runs:
        joints={r.lo,r.hi}
        for s in runs:
            if s.axis!=r.axis and s.lo<=r.pos<=s.hi and r.lo<s.pos<r.hi:
                joints.add(s.pos)
        virtual,widths=_passages(r,joints,pixel) if pixel else ([],{})
        cuts=sorted(joints)
        for lo,hi in zip(cuts,cuts[1:]):
            a,b=_point(r.axis,r.pos,lo),_point(r.axis,r.pos,hi)
            piece=r.local(lo,hi)
            wall=_make_wall(a,b,piece.wall if piece else None,piece.thickness if piece else 120)
            if piece and piece.lo in widths:
                wall['t']=round(widths[piece.lo],2)
            for p in r.pieces:
                if p.opening is not None and lo<=(p.lo+p.hi)/2<hi:
                    opening=_opening(p.opening,max(lo,p.lo),min(hi,p.hi),transform,entrance,ceiling)
                    if p in virtual:
                        # An open-plan circulation boundary has no measured
                        # wall. Use the standard aperture host, never inherit
                        # inferred masonry thickness from the nearest pier.
                        common=widths.get(piece.lo) if piece else None
                        wall.update(t=_passage_width(p,r,runs,lo,hi,common,pixel))
                        wall.pop('bearing',None)
                        opening.setdefault('head',ceiling or 2800)
                        opening['unsure']='开放区域通行边界，仅示意连通关系，非实测墙体。'
                    wall['openings'].append(opening)
            walls.append(wall)
    if walls:
        comments.append(dict(at=min((w['a'] for w in walls), key=lambda p:(p[1],p[0])),
                             text='墙厚及承重推定待复核。未标注的门向、窗台和洞高仅供预览。'
                             + ('图像断线已拼接，宽敞通行区用贯通垭口示意。' if pixel else '')))
    return dict(walls=walls,rooms=rooms,comments=comments,structs=structs)
