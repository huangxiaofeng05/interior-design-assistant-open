"""Infer conservative rectangular free-space candidates from an orthogonal plan.

Coordinate convention: EXIF-oriented pixels, with +Y down. Transitional spans
are open joins between free-space patches, never proof of a door or occupancy.
Keep the original linework, including short unmatched obstructions, unchanged.
"""
import math
from statistics import median

import numpy as np
from PIL import Image, ImageDraw, ImageOps, ImageFilter


def _ranges(arr):
    """Half-open intervals of foreground pixels on a line."""
    changes = np.flatnonzero(np.diff(arr, prepend=False, append=False))
    return zip(changes[::2].tolist(), changes[1::2].tolist())


def _stroke_mask(ink, minimum):
    """Very long observed lines can close a gap missed by pair detection."""
    out = np.zeros_like(ink)
    for src, dst in ((ink, out), (ink.T, out.T)):
        for row in range(src.shape[0]):
            for x0, x1 in _ranges(src[row]):
                if x1 - x0 >= minimum:
                    dst[row, x0:x1] = True
    return out


def _mask(path, linework):
    with Image.open(path) as raw:
        if raw.width*raw.height>50_000_000:
            raise ValueError('图像过大')
        source=ImageOps.exif_transpose(raw).convert('L')
    factor=min(1.,1800/max(source.size))
    w,h=(max(1,round(n*factor)) for n in source.size)
    if factor<1:
        source=source.resize((w,h),Image.Resampling.LANCZOS)
    image=np.asarray(source)
    ink=image<208 if np.median(image)>128 else image>45
    def xy(p):
        return tuple(round(float(a)*factor) for a in p)
    frame=[xy(v) for v in linework['boundary_px']]
    if any(not (0<=x<=w and 0<=y<=h) for x,y in frame):
        raise ValueError('外轮廓超出原图')
    hull=Image.new('L',(w,h))
    ImageDraw.Draw(hull).polygon(frame,fill=1)
    walls=linework.get('walls',[])
    widths=[item['width_px']*factor for item in walls if item.get('width_px')]
    typical=max(3.,float(median(widths))) if widths else max(3.,math.sqrt(np.sum(np.asarray(hull)))/45)
    solids=Image.new('L',(w,h))
    pen=ImageDraw.Draw(solids)
    segments=[]
    for item in [*walls,*linework.get('windows',[])]:
        (x0,y0),(x1,y1)=map(xy,(item['start_px'],item['end_px']))
        depth=max(1.,float(item.get('width_px') or 1)*factor)
        if x0!=x1 and y0!=y1:
            pen.line([(x0,y0),(x1,y1)],fill=1,width=math.ceil(depth)+1)
            continue
        dx,dy=(depth/2,0.) if x0==x1 else (0.,depth/2)
        pen.rectangle((math.floor(min(x0,x1)-dx),math.floor(min(y0,y1)-dy),
                       math.ceil(max(x0,x1)+dx),math.ceil(max(y0,y1)+dy)),fill=1)
        segments.append((x0,y0,x1,y1,depth))
    inside=np.asarray(hull)>0
    blocked=np.asarray(solids)>0
    # Ignore the anti-aliased fringe of a wall that is already represented.
    unexplained=ink & (np.asarray(solids.filter(ImageFilter.MaxFilter(3)))==0)
    blocked |= _stroke_mask(unexplained,max(12,round(typical*3.3)))
    return factor,frame,typical,inside,blocked,ink,segments


def _bands(free, t):
    """Accumulate consecutive scans with similar clear spans. Use their intersection."""
    def sweeps():
        live=[]
        for row in range(free.shape[0]+1):
            upcoming=[]
            if row<free.shape[0]:
                for left,right in _ranges(free[row]):
                    if right-left<t*1.75:
                        continue
                    for i,(a,b,c,d) in enumerate(live):
                        overlap=min(c,right)-max(a,left)
                        if overlap>=.90*max(c-a,right-left):
                            upcoming.append((max(left,a),b,min(right,c),row+1))
                            live.pop(i)
                            break
                    else:
                        upcoming.append((left,row,right,row+1))
            yield from live
            live=upcoming
    return [box for box in sweeps() if box[3]-box[1]>=1.75*t]


def _split(bands, t, ink, segments):
    """Identify internal axes interrupted by a long gap between fixed stubs."""
    result=[]
    for left,top,right,bottom in bands:
        cuts=[]
        if right-left>t*5 and bottom-top>t*3 and right-left<4*(bottom-top):
            for x,y,x1,y1,thick in segments:
                if x!=x1 or min(x-left,right-x)<t*2.5:
                    continue
                if min(abs(max(y,y1)-top),abs(min(y,y1)-bottom))>t:
                    continue
                a=math.floor(x-thick*.5)
                b=math.ceil(x+thick*.5)
                if any(abs(x-u)<t for u,_ in cuts):
                    continue
                columns=np.mean(ink[top:bottom,a:b+1],axis=0)
                separated=np.flatnonzero(columns>.20)
                if len(separated)>=2 and separated[-1]-separated[0]>=.35*t:
                    cuts.append((a,b))
        for a,b in sorted(cuts):
            if a-left>=t*1.75 and right-b>=t*1.75:
                result.append((left,top,a,bottom))
                left=b
        result.append((left,top,right,bottom))
    return result


def _trim(box,ink,t):
    """Clip a protruding frame or service shaft without inventing floor area."""
    x,y,u,v=box
    crop=_stroke_mask(ink[y:v,x:u],max(10,round(t*1.8)))
    if not crop.any():
        return box
    choices=[]
    for axis in (0,1):
        for a,b in _ranges(~crop.any(axis=axis)):
            if b-a<1.75*t:
                continue
            choices.append((x+a,y,x+b,v) if axis==0 else (x,y+a,u,y+b))
    if choices:
        return max(choices,key=lambda q:(q[2]-q[0])*(q[3]-q[1]))
    return None


def _junction(a,b,blocked,t):
    """Passage across a gap must clear its entire depth, not just the centerline."""
    for vertical in (False,True):
        (a0,a1,a2,a3),(b0,b1,b2,b3)=(_transpose(rect,vertical) for rect in (a,b))
        lo,hi=max(a0,b0),min(a2,b2)
        start,end=min(a3,b3),max(a1,b1)
        if hi-lo<1.8*t or not 0<=end-start<=2.2*t:
            continue
        screen=blocked.T if vertical else blocked
        through=~np.any(screen[max(0,start-1):end+1,lo:hi],axis=0)
        for u,v in _ranges(through):
            if v-u<1.8*t:
                continue
            center=(start+end-1)/2
            yield _transpose((lo+u,center,lo+v-1,center),vertical)


def _transpose(rect,swap):
    x0,y0,x1,y1=rect
    return (y0,x0,y1,x1) if swap else rect


def _support(start,end,hints,t):
    """Record supporting gaps from wall detection, never cut a new opening."""
    direction=int(start[0]==end[0])
    i,j=direction,1-direction
    supported=[]
    for hint in hints:
        p,q=hint['start_px'],hint['end_px']
        if not hint.get('id') or p[j]!=q[j] or abs(p[j]-start[j])>t:
            continue
        lo,hi=sorted((p[i],q[i]))
        if min(hi,end[i])-max(lo,start[i])>=.80*(end[i]-start[i]):
            supported.append(hint['id'])
    return supported


def _exterior(box, frame, blocked, t):
    for (x,y),(a,b) in zip(frame,frame[1:]+frame[:1]):
        if x!=a and y!=b:
            continue
        vertical=x==a
        left,top,right,bottom=_transpose(box,vertical)
        area=blocked.T if vertical else blocked
        y0=x if vertical else y
        lo,hi=sorted((y,b) if vertical else (x,a))
        lo,hi=max(lo,left),min(hi,right-1)
        dist=min(abs(top-y0),abs(bottom-1-y0))
        if hi-lo<2*t or dist>t or y0>=area.shape[0]:
            continue
        near=top if abs(top-y0)<abs(bottom-1-y0) else bottom-1
        start,end=sorted((near,y0))
        through=~np.any(area[start:end+1,lo:hi+1],axis=0)
        margin=math.ceil(1.5*t)
        nearby=area[max(0,y0-margin):y0+margin+1,:]
        for u,v in _ranges(through):
            # An unbounded crop edge is not evidence of a front door.
            flanked=nearby[:,max(0,lo+u-margin):lo+u].any() and nearby[:,lo+v:lo+v+margin].any()
            if v-u>=2*t and flanked:
                yield _transpose((lo+u,y0,lo+v-1,y0),vertical)


def _regions(path,linework):
    ratio,frame,t,hull,blocked,ink,segments=_mask(path,linework)
    free=hull&~blocked
    rows=_bands(free,t)
    cols=_bands(free.T,t)
    def reach(rectangles):
        return max((r-l for l,_,r,_ in rectangles),default=0)
    swapped=reach(cols)>reach(rows)
    if swapped:
        cols=_split(cols,t,ink.T,[(y,x,b,a,d) for x,y,a,b,d in segments])
        boxes=[_transpose(rect,True) for rect in cols]
    else:
        boxes=_split(rows,t,ink,segments)
    # Short strokes sometimes belong to edge recesses. They may reduce the
    # usable area or clear aperture but must not create new room partitions.
    trimmed=[_trim(box,ink,t) for box in boxes]
    links=blocked|_stroke_mask(ink,max(10,round(t*1.8)))
    return ratio,frame,t,hull,links,[box for box in trimmed if box]


def detect_spaces(path,linework):
    """Return free rectangles, their candidate joins and unconnected patches.

    Only a scan, not a room detection certificate. If no exterior aperture
    is visible, surface that explicitly and preserve only internal adjacency.
    """
    result=dict(rooms=[],openings=[],connections=[],unresolved_spaces=[],issues=[])
    if len(linework.get('boundary_px') or [])<3:
        result['issues'].append('缺少可靠外轮廓，未推断室内净空')
        return result
    if not linework.get('walls'):
        result['issues'].append('只有外框不足以判别净空与入口')
        return result
    if any(len(linework.get(k,[]))>1000 for k in ('walls','windows','openings','boundary_px')):
        result['issues'].append('图元过密，需分区复核')
        return result
    ratio,frame,t,hull,blocked,boxes=_regions(path,linework)
    if not boxes or len(boxes)>120:
        result['issues'].append('净空区过多或无法分离，需重读墙线')
        return result
    graph={i:set() for i in range(len(boxes))}
    doors=[]
    for i,rect in enumerate(boxes):
        for span in _exterior(rect,frame,blocked,t):
            doors.append((-1,i,span))
        for j,other in enumerate(boxes[:i]):
            for span in _junction(rect,other,blocked,t):
                graph[i].add(j)
                graph[j].add(i)
                doors.append((j,i,span))
        if len(doors)>500:
            result['issues'].append('疑似间隙过多，未自动建立通行图')
            return result
    def area(i):
        a,b,c,d=boxes[i]
        return (c-a)*(d-b)
    seeds=[i for j,i,span in doors if j<0]
    if len(seeds)>1:
        result['issues'].append('发现多个与室外连通的间隙，须核对主入口与阳台门窗')
    if not seeds:
        seeds=[max(graph,key=area)]
        result['issues'].append('无法确认可用外部入口')
    kept=set(seeds)
    while seeds:
        for node in graph[seeds.pop()]-kept:
            kept.add(node)
            seeds.append(node)

    def xy(x,y):
        return [round(x/ratio,2),round(y/ratio,2)]
    ids={-1:'outside'}
    for i,(x0,y0,x1,y1) in enumerate(boxes):
        name='rooms' if i in kept else 'unresolved_spaces'
        rid=('R' if i in kept else 'U')+f'{len(result[name])+1:02d}'
        ids[i]=rid
        zone=dict(id=rid,status='design_assumption',kind='space',polygon_px=[
            xy(x0,y0),xy(x1-1,y0),xy(x1-1,y1-1),xy(x0,y1-1)])
        if i in kept and len(graph[i])>=2 and max(x1-x0,y1-y0)>3*min(x1-x0,y1-y0):
            zone['kind']='circulation'
        result[name].append(zone)
    for a,b,(x,y,u,v) in doors:
        if b not in kept:
            continue
        oid=f"O{len(result['openings'])+1:02d}"
        start,end=xy(x,y),xy(u,v)
        supports=_support(start,end,linework.get('openings',[]),t/ratio)
        basis='外框空隙' if a<0 else ('墙端间隙' if supports else '相邻净空连续')
        result['openings'].append(dict(id=oid,type='opening',status='design_assumption',
                                       start_px=start,end_px=end,support_ids=supports,
                                       evidence=basis+'，门扇及开向未知'))
        result['connections'].append(dict(opening_id=oid,from_room=ids[a],to_room=ids[b],
                                          status='design_assumption'))
    # Diagnostic coverage is a fraction of the gross silhouette. It is not a
    # building area, and even 100% would give no evidence of a door or metric scale.
    result['coverage']=round(sum(area(i) for i in kept)/max(1,int(hull.sum())),4)
    if result['coverage']<.50:
        result['issues'].append('可连通净空覆盖不足外轮廓一半，须重查封闭区域与线段')
    return result
