"""Read-only registration of orthogonal plan observations to independent dimension ticks.

No wall, opening, room, calibration or approval is rewritten here. Dimensions refer
to the span between printed ticks, not the field-measured width of an open door.
"""
from collections import Counter
import math
from statistics import median


_SIDES = (('top', 'bottom'), ('left', 'right'))
_SIDE_LABEL = dict(top='上边', bottom='下边', left='左边', right='右边')


def _number(n):
    return type(n) in (int, float) and math.isfinite(n)


def _positive(n):
    return _number(n) and n > 0


def _point(p):
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(_number(v) for v in p)


def _segment(obj):
    """Return the ascending along-axis coordinates, perpendicular ordinate and axis."""
    a, b = obj.get('start_px'), obj.get('end_px')
    if not (_point(a) and _point(b)):
        return None
    i = int(abs(a[1]-b[1]) > abs(a[0]-b[0]))
    low, high = sorted([a[i], b[i]])
    if high <= low or abs(a[1-i]-b[1-i]) > 1e-5:
        return None
    return low, high, a[1-i], i


def _xy(i, along, across):
    return [round(v, 3) for v in ((across, along) if i else (along, across))]


def _wall_data(walls):
    for wall in walls:
        line = _segment(wall)
        if not line or not wall.get('id'):
            continue
        lo, hi, c, axis = line
        width = wall.get('width_px')
        half = width/2 if _positive(width) else 0
        bounds = [(lo, hi), (c-half, c+half)]
        if axis:
            bounds.reverse()
        yield wall['id'], line, bounds, half


def _anchors(line, walls, band):
    """Test nearby wall ends and the faces of perpendicular wall returns."""
    lo, hi, c, axis = line
    tolerance = max(1.5, min(.55*band, .15*(hi-lo)))
    support = []
    for sign, end in ((-1, lo), (1, hi)):
        choices = []
        for ident, wall, bounds, half in walls:
            u, v = bounds[axis]
            p, q = bounds[1-axis]
            # The slab must lie on the expected side and end near this jamb.
            face = v if sign == -1 else u
            if sign*((u+v)/2-end) <= 0 or abs(face-end) > tolerance:
                continue
            normal = min(q, max(p, c))
            displacement = math.hypot(face-end, normal-c)
            if displacement > tolerance:
                continue
            same_axis = wall[3] == axis
            if not same_axis and not half:
                continue
            choices.append((displacement, not same_axis, ident, face, normal))
        if not choices:
            support.append(None)
            continue
        d, perpendicular, ident, face, normal = min(choices)
        support.append(dict(wall_id=ident, basis='face' if perpendicular else 'end',
                            point_px=_xy(axis, face, normal), distance_px=round(d, 3)))
    return support


def _visible(line, boundary, sign, inset):
    """Require exposure on the first exterior face along the full projected interval.

    A recessed facade can still be exterior. A parallel line behind a balcony
    or another wing cannot borrow that facade's dimensions.
    """
    lo, hi, c, axis = line
    if len(boundary) < 3 or not all(map(_point,boundary)):
        return False
    # The contour follows raster edges while jambs follow band centers. Allow
    # one pixel of disagreement at each corner, never a gap inside the span.
    trim = min(1, .1*(hi-lo))
    lo, hi = lo+trim, hi-trim
    intervals = []
    for a,b in zip(boundary, boundary[1:]+boundary[:1]):
        if abs(a[1-axis]-b[1-axis]) > 1e-5:
            continue
        u,v = sorted((a[axis],b[axis]))
        if min(v,hi) <= max(u,lo):
            continue
        d = sign*(a[1-axis]-c)
        if d > inset:
            return False
        if d >= -1.5:
            intervals.append((u,v))
    cursor = lo
    for a,b in sorted(intervals):
        if a > cursor+1e-5:
            return False
        cursor = max(cursor,b)
    return cursor >= hi-1e-5


def _chains(scan):
    """Recheck totals and rail continuity; unreliable chains never provide dimensions."""
    ticks = {}
    for chain in scan.get('chains',[]):
        side = chain.get('side')
        if side not in _SIDE_LABEL:
            continue
        parts = chain.get('segments',[])
        total = chain.get('total_mm')
        lines = [_segment(s) for s in parts]
        if not (chain.get('status') == 'closed' and len(parts) >= 2 and _positive(total)
                and all(_positive(s.get('value_mm')) and s.get('status','image_estimate') == 'image_estimate'
                        for s in parts)
                and sum(s['value_mm'] for s in parts)==total
                and chain.get('sum_mm',total)==total and chain.get('difference_mm',0)==0
                and all(line and side in _SIDES[line[3]] for line in lines)
                and all(abs(a[1]-b[0]) <= .01 and abs(a[2]-b[2]) <= .01
                        for a,b in zip(lines,lines[1:]))):
            continue
        ticks.setdefault(side,[]).extend((i,line,s['value_mm'])
                                         for i,(line,s) in enumerate(zip(lines,parts),1))
    return ticks


def _read_span(line, inset, boundary, ticks, band, scale):
    """Match one visible dimension segment by both endpoints, never by width alone."""
    lo,hi,c,axis = line
    support = []
    # Fit the pixel uncertainty to the local pen width, capped by the object span.
    tolerance = max(1.5, min(.42*band, .14*(hi-lo)))
    for sign,side in zip((-1,1),_SIDES[axis]):
        if not ticks.get(side) or not _visible(line,boundary,sign,inset):
            continue
        for index,(u,v,rail,_),mm in ticks[side]:
            if sign*(rail-c) <= 0 or max(abs(lo-u),abs(hi-v)) > tolerance:
                continue
            support.append(dict(side=side,segment_index=index,dimension_mm=mm,
                                tick_px=[_xy(axis,n,rail) for n in (u,v)],
                                projected_px=[_xy(axis,n,c) for n in (u,v)],
                                endpoint_delta_px=[round(lo-u,3),round(hi-v,3)]))
    result = dict(estimated_mm=round((hi-lo)*scale,1) if scale else None,dimension_mm=None,
                  delta_mm=None,side=None,segment_index=None)
    if len(support) > 1:
        result['ambiguous'] = True
    elif support:
        result.update(support[0])
        if scale:
            result['delta_mm'] = round(result['estimated_mm']-result['dimension_mm'],1)
            result['tolerance_mm'] = round(max(2,.23*band)*scale,1)
    return result


def _discrepancy(row):
    return row.get('delta_mm') is not None and abs(row['delta_mm']) > row['tolerance_mm']


def _wall_refs(walls,boundary,ticks,band,scale):
    """Link exterior wall spans and cross sections separately. Never assign thickness by default."""
    refs = []
    for ident,line,_,half in walls:
        lo,hi,c,axis = line
        length = _read_span(line,half+1.5,boundary,ticks,band,scale)
        cross = []
        if half:
            for end in (lo,hi):
                width = _read_span((c-half,c+half,end,1-axis),1.5,boundary,ticks,band,scale)
                if width['dimension_mm']:
                    cross.append(width)
        if length['dimension_mm'] or cross:
            refs.append(dict(id=ident,length=length if length['dimension_mm'] else None,
                             thickness=cross,conflict=any(_discrepancy(r) for r in [length,*cross])))
    return refs


def _opening(item,kind,walls,boundary,ticks,band,scale):
    line = _segment(item)
    row = dict(id=item['id'],kind=kind,status='unmatched',wall_ids=[],side=None,
               segment_index=None,estimated_mm=None,dimension_mm=None,delta_mm=None)
    if not line:
        return dict(row,reason='缺少有效的正交端点，待核')
    lo,hi,c,axis = line
    row.update(axis='y' if axis else 'x',span_px=[_xy(axis,n,c) for n in (lo,hi)])
    if kind == 'junction':
        return dict(row,reason='开放区域分界，不作为实体门洞定位')
    support = _anchors(line,walls,band)
    ids = list(dict.fromkeys(r['wall_id'] for r in support if r))
    row.update(anchors=support,wall_ids=ids)
    width = item.get('width_px')
    inset = min(width,band*1.6)/2+1.5 if _positive(width) else band/2+1.5
    row.update(_read_span(line,inset,boundary,ticks,band,scale))
    if len(ids)==2:
        a,b = [s['point_px'][axis] for s in support]
        row['wall_gap_mm'] = round((b-a)*scale,1) if scale else None
    source = f"{_SIDE_LABEL[row['side']]}第 {row['segment_index']} 段" if row['side'] else ''
    if _discrepancy(row):
        row.update(status='conflict',reason=f"与{source}相差 {row['delta_mm']:+g} mm，须核对端点及标注范围")
    elif len(ids)==2 and source and scale:
        row.update(status='paired',reason=f'两端邻墙与{source}对应，图示跨度待复尺')
    elif ids or source:
        reason = '缺少可靠比例' if not scale else ('两端邻墙依据不足' if len(ids)<2 else
                 '分段归属不唯一' if row.get('ambiguous') else '未找到同侧可见且两端对应的独立标注')
        row.update(status='partial',reason=reason+'，待核')
    else:
        row['reason']='邻墙及同侧分段均缺少直接依据，待核'
    return row


def register(scan):
    """Return pixel evidence, scope and independent, tentative dimensional differences."""
    scale = (scan.get('calibration') or {}).get('estimated_mm_per_pixel')
    if not _positive(scale):
        scale = None
    walls=list(_wall_data(scan.get('walls',[])))
    boundary=scan.get('boundary_px') or []
    widths=[2*half for _,_,_,half in walls if half]
    if not widths:
        widths=[w['width_px'] for w in scan.get('windows',[]) if _positive(w.get('width_px'))]
    band=median(widths) if widths else 4
    ticks=_chains(scan)
    rows=[]
    for group in ('windows','openings'):
        for item in scan.get(group,[]):
            kind='window' if group=='windows' else 'opening'
            if kind=='opening' and (item.get('type')=='junction' or
                    (item.get('support_ids')==[] and '外框空隙' not in item.get('evidence',''))):
                kind='junction'
            rows.append(_opening(item,kind,walls,boundary,ticks,band,scale))
    # A shared segment is ambiguous; none of the candidates gets to claim it.
    uses=Counter((r['side'],r['segment_index']) for r in rows if r['side'])
    for row in rows:
        if row['side'] and uses[(row['side'],row['segment_index'])]>1:
            for key in ('tick_px','projected_px','endpoint_delta_px','tolerance_mm'):
                row.pop(key,None)
            row.update(status='partial' if row['wall_ids'] else 'unmatched',ambiguous=True,
                       side=None,segment_index=None,
                       reason='多个开口投影到同一分段，归属待核',dimension_mm=None,delta_mm=None)
    refs=_wall_refs(walls,boundary,ticks,band,scale)
    states=Counter(r['status'] for r in rows)
    summary=dict(total=len(rows),paired=states['paired'],partial=states['partial'],
                 unmatched=states['unmatched'],conflicts=states['conflict'],
                 wall_pairs=sum(len(r['wall_ids'])==2 for r in rows),
                 wall_total=len(walls),wall_dimensions=len(refs),
                 wall_conflicts=sum(r['conflict'] for r in refs))
    issues=[r['id']+' '+r['reason'] for r in rows if r['status']=='conflict']
    issues.extend(r['id']+' 墙段回投与分段标注存在差异，须核对墙面和轴线' for r in refs if r['conflict'])
    if not scale:
        issues.append('缺少有效图面比例，保留像素关联，毫米估读与差额待核')
    return dict(scan_id=scan.get('scan_id'),source_sha256=scan.get('source_sha256'),summary=summary,
                openings=rows,wall_refs=refs,issues=issues,
                scope='同侧首个外框面与单个闭合链分段的投影对照。差额为图示跨度估读减分段标注。'
                      '图像线宽、邻墙与窗框均为候选，不能确认门型、开启净宽或承重属性。')


def compact(report):
    """Public workbench summary, without coordinate arrays or mutable links to raw evidence."""
    keys=('id','kind','status','side','segment_index','estimated_mm','dimension_mm','delta_mm',
          'wall_gap_mm','reason')
    return dict(summary=dict(report.get('summary',{})),issues=list(report.get('issues',[])),
                scope=report.get('scope',''),
                openings=[dict({k:r.get(k) for k in keys},wall_ids=list(r['wall_ids']))
                          for r in report.get('openings',[])])
