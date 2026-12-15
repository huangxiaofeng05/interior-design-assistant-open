"""Orthogonal plan evidence from image pixels, in the EXIF-corrected source frame.

This is a candidate generator. Line weight alone cannot establish structure,
the number of parallel lines cannot establish the type of glazing, and a gap
between endpoints cannot prove that the route through it is passable.
"""
import math
from statistics import median

from PIL import Image, ImageOps, ImageDraw


def _xy(vertical,u,v):
    return [round(float(n),2) for n in ((v,u) if vertical else (u,v))]


def _points(row):
    return row['start_px'],row['end_px']


def _runs(mask,length):
    import numpy as np
    edges=np.diff(np.pad(mask.astype('int8'),((0,0),(1,1))),axis=1)
    ys,xs=edges.nonzero()
    take=xs[1::2]-xs[::2]>=length
    return [(int(y),int(a),int(b)-1) for y,a,b in zip(ys[::2][take],xs[::2][take],xs[1::2][take])]


def _connected(mask,t,solids):
    """Recover long strokes connected to a structural seed. Leave detached chains out."""
    import numpy as np
    min_len=max(9,round(1.54*t))
    images=[]
    for array in (mask,mask.T):
        rows=_runs(array,min_len)
        if len(rows)>40000:
            raise ValueError('底图线条过密，未提取结构轮廓')
        kept=np.zeros(array.shape,dtype='uint8')
        for y,a,b in rows:
            kept[y,a:b+1]=255
        images.append(kept)
    h,v=images
    # Merge very small gaps before connected component extraction.
    active=(h|v.T)>0
    pad=max(1,round(.52*t))
    for _ in range(2):
        summed=np.cumsum(np.pad(active,((0,0),(pad+1,pad))),axis=1,dtype=np.int32)
        active=(summed[:,2*pad+1:]>summed[:,:-2*pad-1]).T
    region=Image.fromarray(active.astype('uint8')*255).copy()
    for row in solids:
        a,b=_points(row)
        mid=tuple(round((a[i]+b[i])/2) for i in (0,1))
        if not (0<=mid[0]<region.width and 0<=mid[1]<region.height):
            continue
        if region.getpixel(mid)==255:
            ImageDraw.floodfill(region,mid,128)
    keep=np.asarray(region)==128
    return h.astype(bool)&keep,v.astype(bool)&keep.T


def _outline(h,t):
    """Build the two supported skylines; ignore isolated marks shorter than a wall."""
    import numpy as np
    cols=h.any(axis=0).nonzero()[0]
    if not len(cols):
        return []
    start,end=int(cols[0]),int(cols[-1])
    if end-start<t*4 or np.any(np.diff(cols)>2*t):
        return []
    heights=[np.argmax(h[:,cols],axis=0),h.shape[0]-1-np.argmax(h[::-1,cols],axis=0)]
    outline=[]
    for invert,values in enumerate(heights):
        yy=np.interp(np.arange(start,end+1),cols,values)
        n=max(2,round(t*.6))
        yy=np.median(np.lib.stride_tricks.sliding_window_view(np.pad(yy,n,mode='edge'),2*n+1),axis=-1)
        steps=np.where(abs(np.diff(yy))>max(2,t*.33))[0]+1
        merged=[]
        for i,j in zip([0,*steps],[*steps,len(yy)]):
            if j-i<1.6*t:
                continue
            y=round(float(np.median(yy[i:j])),2)
            if merged and abs(merged[-1][-1]-y)<t*.33:
                i=merged.pop()[0]
            merged.append((int(i),int(j),y))
        if not merged:
            return []
        x=start
        chain=[]
        for i,(_,b,y) in enumerate(merged):
            right=end
            if i+1<len(merged):
                nxt,_,following=merged[i+1]
                # A tiny unsupported jag at a corner is snapped to the outer run.
                right=start+(nxt if (y>following)==bool(invert) else b)
            if right<=x:
                return []
            chain.extend([[x,y],[right,y]])
            x=right
        outline.extend(reversed(chain) if invert else chain)
    return outline


def _channels(slice_mask,t):
    """Candidates in a perpendicular cut through parallel linework."""
    import numpy as np
    ink=np.flatnonzero(slice_mask)
    if not len(ink):
        return
    cuts=np.where(np.diff(ink)>1)[0]+1
    lines=[]
    for chunk in np.split(ink,cuts):
        lo,hi=int(chunk[0]),int(chunk[-1])
        if hi-lo+1>max(2,.31*t):
            continue
        lines.append((lo+hi)/2)
    i=0
    while i<len(lines)-1:
        j=i
        while (j+1<len(lines) and lines[j+1]-lines[i]<=1.29*t and
               lines[j+1]-lines[j]<=1.25*t):
            j+=1
        width=lines[j]-lines[i]
        if width>=.36*t:
            yield (lines[j]+lines[i])/2,width,j-i+1
            i=j+1
        else:
            i+=1


def _parallel(mask,t,vertical):
    import numpy as np
    tracks=[]
    active=[]
    for u in np.flatnonzero(mask.any(axis=0)):
        u=int(u)
        active=[r for r in active if u-r[-1][0]<=max(2,.20*t)]
        for centre,width,bands in _channels(mask[:,u],t):
            matches=[r for r in active if r[-1][0]<u and abs(centre-r[-1][1])<.23*t
                     and abs(width-r[-1][2])<.35*t and (bands>=4)==(r[-1][3]>=4)]
            if matches:
                track=min(matches,key=lambda r:abs(centre-r[-1][1]))
            else:
                track=[]
                tracks.append(track)
                active.append(track)
            track.append((u,centre,width,bands))
    for track in tracks:
        start,end=track[0][0],track[-1][0]
        mid=median(r[1] for r in track)
        width=median(r[2] for r in track)
        if len(track)<max(1.09*t,1.12*width) or len(track)<.72*(end-start):
            continue
        bands=round(median(r[3] for r in track))
        kind='glazing' if bands>=4 else 'paired'
        yield dict(start_px=_xy(vertical,start,mid),end_px=_xy(vertical,end,mid),
                   confidence='high' if bands>=4 else 'candidate',
                   width_px=round(width,2),bands=bands,kind=kind)


def _box(segment):
    a,b=_points(segment)
    h=segment['width_px']/2
    dx,dy=(h,0) if a[0]==b[0] else (0,h)
    return a[0]-dx,a[1]-dy,b[0]+dx,b[1]+dy


def _solid_walls(strips):
    """One nearly square dark block can be sampled twice, once along each axis."""
    walls=[]
    for stroke in strips:
        x,y,u,v=_box(stroke)
        for other in walls:
            a,b,c,d=_box(other)
            intersection=max(0,min(u,c)-max(x,a))*max(0,min(v,d)-max(y,b))
            if intersection>.84*max((u-x)*(v-y),(c-a)*(d-b)):
                other.setdefault('evidence_ids',[other['id']]).append(stroke['id'])
                break
        else:
            walls.append(dict(stroke,kind='solid',confidence='high'))
    return walls


def _clip_parallel(strip,solids,t):
    """Remove the part of a double stroke already covered by dark, solid geometry."""
    a,b=_points(strip)
    axis=int(a[0]==b[0])
    v=a[1-axis]
    parts=[(a[axis],b[axis])]
    for box in solids:
        if not box[1-axis]<=v<=box[3-axis]:
            continue
        p,q=box[axis],box[axis+2]
        free=[]
        for l,r in parts:
            if r<p or q<l:
                free.append((l,r))
            else:
                if l<p:
                    free.append((l,p))
                if q<r:
                    free.append((q,r))
        parts=free
    for l,r in parts:
        if r-l>=.92*t:
            yield dict(strip,start_px=_xy(axis,l,v),end_px=_xy(axis,r,v))


def _gaps(lines,outline,t):
    """Breaks between neighboring ends are clues, not proof of passage."""
    import layout_validator as lv
    boxes=[_box(line) for line in lines]
    gaps=[]
    for axis in (0,1):
        centres=[]
        # Prefer long centreline coordinates to BBox edges.
        for line in sorted(lines,key=lambda r:-math.dist(*_points(r))):
            a,b=_points(line)
            if a[1-axis]==b[1-axis]:
                centres.append(a[1-axis])
        edges=[a[1-axis] for a,b in zip(outline,outline[1:]+outline[:1]) if a[1-axis]==b[1-axis]]
        seen=[]
        for v in centres+edges:
            if any(abs(v-c)<.59*t for c in seen):
                continue
            seen.append(v)
            spans=[]
            for box in boxes:
                if box[1-axis]-.62*t<=v<=box[3-axis]+.62*t:
                    spans.append((box[axis],box[axis+2]))
            right=None
            for a,b in sorted(spans):
                if right is not None and 1.85*t<=a-right<=13*t:
                    # A jamb should be a wall end or a return, not a point halfway
                    # along an unrelated wall in another part of the flat.
                    ends=[[],[]]
                    for line,box in zip(lines,boxes):
                        if box[1-axis]-.62*t<=v<=box[3-axis]+.62*t:
                            near=min(abs(box[1-axis]-v),abs(box[3-axis]-v))
                            if near<=.80*t:
                                if abs(box[axis+2]-right)<.50*t:
                                    ends[0].append(line)
                                if abs(box[axis]-a)<.50*t:
                                    ends[1].append(line)
                    p,q=_xy(axis,right,v),_xy(axis,a,v)
                    points=[p,q,_xy(axis,(right+a)/2,v)]
                    if (all(ends) and all(lv.point_in_polygon(pt,outline) for pt in points)
                            and not any(math.dist(p,o['start_px'])<t and math.dist(q,o['end_px'])<t for o in gaps)):
                        gaps.append(dict(id='GP'+str(len(gaps)+1).zfill(2),kind='gap',
                                         start_px=p,end_px=q,width_px=round(a-right,2),
                                         confidence='candidate',between=[group[0]['id'] for group in ends]))
                if right is None or b>right:
                    right=b
    return gaps


def _fit_outline(polygon,lines,t):
    """Tolerate subpixel differences at outer edges, never fit distant evidence."""
    import layout_validator as lv
    if not polygon or len(polygon)>300:
        return []
    poly=[list(pt) for pt in polygon]
    for line in lines:
        for pt in _points(line):
            if lv.point_in_polygon(pt,poly):
                continue
            edges=lv._polygon_edges(poly)
            dist,i=min((lv._point_to_segment_dist(pt,a,b),i) for i,(a,b) in enumerate(edges))
            if dist>.5*t:
                return []
            a,b=edges[i]
            k=int(a[1]==b[1])
            a[k]=b[k]=pt[k]
    if not all(lv.point_in_polygon(pt,poly) for line in lines for pt in _points(line)):
        return []
    # Re-entrant contours can self-intersect if large sections are hidden.
    from plan_reader import _polygon
    try:
        _polygon(poly)
        return poly
    except ValueError:
        return []


def extract_linework(path,evidence):
    """Extract pixel candidates. The only input evidence is the reader's coarse scan."""
    import numpy as np
    from plan_reader import _checksum
    if _checksum(path)!=evidence.get('sha256'):
        raise ValueError('像素证据与底图来源不一致')
    with Image.open(path) as raw:
        if raw.width*raw.height>50_000_000:
            raise ValueError('底图超过自动扫描上限')
        gray=ImageOps.exif_transpose(raw).convert('L')
    if list(gray.size)!=evidence.get('size_px'):
        raise ValueError('像素证据与当前底图宽高不一致')
    solids=_solid_walls(evidence.get('strips',[]))
    result=dict(walls=list(solids),windows=[],openings=[],boundary_px=[],issues=[])
    if not solids:
        result['issues'].append('缺少可用于建立线宽尺度的粗实线，需另核外框和双线')
        return result
    s=max(1,max(gray.size)/2048)
    if s>1:
        gray=gray.resize(tuple(max(1,round(i/s)) for i in gray.size),Image.Resampling.LANCZOS)
    t=max(3,min(48,median(r['width_px'] for r in solids)/s))
    if sum(gray.histogram()[:90])>gray.width*gray.height/2:
        gray=ImageOps.invert(gray)
    anchors=[dict(start_px=[x/s for x in r['start_px']],end_px=[x/s for x in r['end_px']]) for r in solids]
    h,v=_connected(np.asarray(gray)<216,t,anchors)
    result['boundary_px']=[[round(c*s,2) for c in p] for p in _outline(h,t)]
    solid_boxes=[_box(r) for r in solids]
    for vertical,mask in enumerate((h,v)):
        for strip in _parallel(mask,t,vertical):
            glazing=strip['kind']=='glazing'
            group=result['windows'] if glazing else result['walls']
            for key in ('start_px','end_px'):
                strip[key]=[round(c*s,2) for c in strip[key]]
            strip['width_px']=round(strip['width_px']*s,2)
            for segment in _clip_parallel(strip,solid_boxes,t*s):
                segment['id']=('GL' if glazing else 'PW')+str(len(group)+1).zfill(2)
                group.append(segment)
                if len(group)>300:
                    result['boundary_px']=[]
                    result['issues'].append('双线过密，未建立可靠外框')
                    return result
    all_lines=result['walls']+result['windows']
    result['boundary_px']=_fit_outline(result['boundary_px'],all_lines,t*s)
    if not result['boundary_px']:
        # Portrait scans or runs interrupted by a flank entry can be more
        # reliable along the orthogonal axis. Swap axes, then restore winding.
        side=[[round(y*s,2),round(x*s,2)] for x,y in reversed(_outline(v,t))]
        result['boundary_px']=_fit_outline(side,all_lines,t*s)
    if result['boundary_px']:
        result['openings']=_gaps(all_lines,result['boundary_px'],t*s)
    if not result['boundary_px']:
        result['issues'].append('无法用连续的长线建立外轮廓')
    if not result['windows']:
        result['issues'].append('未检出连续四线窗框，不能将其余双线或间隙视为已确认的通行口')
    return result
