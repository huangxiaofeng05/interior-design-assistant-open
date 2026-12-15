"""Read-only audit of image measurements against this revision of the plan.

Printed ticks, observed openings, distances between wall faces and model spans
are different quantities. None is a field measurement or an instruction to edit.
"""
from collections import Counter
from math import dist, isfinite
from statistics import median

from geometry_reviewer import opening_span
from opening_registration import register


SIDES = {'top': '上边', 'bottom': '下边', 'left': '左边', 'right': '右边'}
AXES = {'x': ('top', 'bottom'), 'y': ('left', 'right')}


def _number(v):
    return type(v) in (int, float) and isfinite(v)


def _valid(v):
    return _number(v) and v > 0


def _point(p):
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(_number(v) for v in p)


def _issue(code, message, ids=(), level='check'):
    return dict(code=code, ids=list(ids), level=level, message=message)


def _extent(reading, axis):
    a, b = reading.get('start_px'), reading.get('end_px')
    if not (_point(a) and _point(b)) or abs(a[1-axis]-b[1-axis]) > .01 or a[axis]==b[axis]:
        return None
    return sorted((a[axis],b[axis]))


def _axis_readings(reads, axis, issues):
    sides = AXES[axis]
    labels = '、'.join(SIDES[s] for s in sides)
    valid = [(s, reads[s]['value_mm']) for s in sides if s in reads]
    values = [v for _, v in valid]
    result = dict(axis=axis, name='总宽' if axis == 'x' else '总进深',
                  sides=[s for s, _ in valid], values_mm=values, difference_mm=None,
                  basis='、'.join(f'{SIDES[s]} {v:g} mm' for s, v in valid) or labels+'均无有效总标注')
    if len(valid) != 2:
        result['status'] = '缺对边读数'
        return result
    index = int(axis == 'y')
    # The left and right sides can span different wings. A number alone does
    # not establish that two dimension rails cover the same extent.
    a, b = (_extent(reads[s],index) for s in sides)
    if a is None or b is None:
        result['status'] = '缺有效端点'
        return result
    delta = max(abs(x-y) for x, y in zip(a, b))
    result['endpoint_offset_px'] = round(delta, 2)
    result['basis'] += f'，对应端点最大偏移 {delta:g} 像素'
    if delta > 1:
        result['status'] = '量取范围待核'
        issues.append(_issue('total_extent_'+axis, labels+'总标注投影端点不一致，未按同一跨度比较。'))
        return result
    difference = round(abs(values[0]-values[1]), 2)
    result.update(difference_mm=difference, status='读数有差异' if difference else '读数相同')
    if difference:
        issues.append(_issue('total_difference_'+axis,
            f'{labels}{result["name"]}标注相差 {difference:g} mm，须核对量取端点和数字。未自动平均或更换比例。'))
    return result


def _chain(chain, reading):
    """Rebuild sums. Even a balanced OCR swap can disagree with local ticks."""
    segments = chain.get('segments') or []
    side = chain['side']
    axis = int(side in AXES['y'])
    total = (reading or {}).get('value_mm')
    values = [s.get('value_mm') for s in segments
              if _valid(s.get('value_mm')) and s.get('status', 'image_estimate') == 'image_estimate']
    row = dict(side=side, name=SIDES[side], total_mm=total, count=len(segments),
               recognized_count=len(values), sum_mm=None, difference_mm=None,
               suspect_segments=[], status='资料不全')
    if total is None or len(values) < 2 or len(values) != len(segments):
        return row
    amount = sum(values)
    row.update(sum_mm=amount, difference_mm=round(amount-total, 2))
    if row['difference_mm']:
        row['status'] = '不闭合'
        return row
    if (chain.get('total_mm') != total or chain.get('sum_mm', amount) != amount or
            chain.get('difference_mm', 0) or chain.get('status') != 'closed'):
        row['status'] = '记录不符'
        return row
    extent = _extent(reading,axis)
    if not extent or not all(_point(part.get(k)) for part in segments for k in ('start_px', 'end_px')):
        row['status'] = '缺端点'
        return row
    start, end = extent
    left = segments[0]['start_px']
    if abs(left[axis]-start) > 1 or end <= start:
        row['status'] = '端点不符'
        return row
    for index, (part, value) in enumerate(zip(segments, values), 1):
        a, b = part['start_px'], part['end_px']
        if dist(left, a) > .01 or abs(a[1-axis]-b[1-axis]) > .01 or b[axis] <= a[axis]:
            row['status'] = '刻度不连续'
            return row
        left = b
        # Internal resolution check, not a site tolerance. Use the rail's own
        # total and pixel span without replacing any part from the residual.
        gap = b[axis]-a[axis]
        if abs(value*(end-start)/total-gap) > max(2, .05*gap):
            row['suspect_segments'].append(index)
    if abs(left[axis]-end) > 1:
        row['status'] = '端点不符'
    else:
        row['status'] = '局部跨度待核' if row['suspect_segments'] else '闭合'
    return row


def _matching(item, original, scale, origin, *, wall=False):
    """Don't borrow pixel evidence after moving an opening with the same ID."""
    if not (original and _valid(scale) and _point(origin)):
        return False
    a, b = (item.get('start'), item.get('end')) if wall else opening_span(item)
    u, v = original.get('start_px'), original.get('end_px')
    if not all(_point(p) for p in (a, b, u, v)):
        return False
    def project(pt):
        return [(pt[0]-origin[0])*scale, (origin[1]-pt[1])*scale]
    x, y = project(u), project(v)
    if min(max(dist(a,x),dist(b,y)), max(dist(b,x),dist(a,y))) > .02:
        return False
    if wall and _valid(original.get('width_px')):
        width = item.get('thickness_mm')
        return _valid(width) and abs(width-original['width_px']*scale) <= .02
    return True

def _openings(base, scan, chains, issues):
    """Match only original, distinct, position-preserving observations."""
    env = base.get('envelope') or {}
    cal = scan.get('calibration') or {}
    scale, origin = cal.get('estimated_mm_per_pixel'), cal.get('origin_px')
    model_cal = (base.get('meta') or {}).get('scale_calibration') or {}
    if scan and model_cal:
        if (model_cal.get('estimated_mm_per_pixel', model_cal.get('mm_per_pixel')) != scale or
                model_cal.get('origin_px') != origin):
            issues.append(_issue('calibration_changed', '当前比例或原点与识图记录不符，旧门窗定位证据未沿用。'))
            scale = None
    allowed = {c['side'] for c in chains if c['status'] == '闭合'}
    # registration is cached before a reader can amend the geometry. Re-run
    # against reliable chains only; never trust a cached "paired" flag.
    registration = register(dict(scan, chains=[c for c in scan.get('chains', []) if c.get('side') in allowed]))
    walls = {w['id']:w for w in scan.get('walls', [])}
    matched = {w['id'] for w in env.get('walls', []) if
               _matching(w, walls.get(w['id']), scale, origin, wall=True)}
    widths = [w['width_px'] for w in walls.values() if _valid(w.get('width_px'))]
    # Align with the pixel uncertainty used for tick registration.
    limit = round(max(2, .23*(median(widths) if widths else 4))*scale, 1) if _valid(scale) else None
    raw = [*scan.get('windows', []), *scan.get('openings', [])]
    counts = Counter(r['id'] for r in raw)
    originals = {r['id']:r for r in raw if counts[r['id']] == 1}
    observations = {r['id']:r for r in registration['openings']}
    result, gaps, stale, unsupported, conflicts = {}, [], [], [], []
    for op in env.get('openings', []):
        ident = op['id']
        a, b = opening_span(op)
        kind = 'window' if 'window' in str(op.get('type','')) else 'opening'
        rec = result[ident] = dict(kind=kind, status='unknown', wall_ids=[], side=None, segment_index=None,
            reason='无对应的识图证据', estimated_mm=None, dimension_mm=None, delta_mm=None,
            wall_gap_mm=None, wall_delta_mm=None, span_delta_mm=None,
            model_mm=round(dist(a,b),1) if _point(a) and _point(b) else None)
        source = observations.get(ident)
        if not source and not scan:
            continue
        if (not source or (source['kind']=='window') != (kind=='window')
                or not _matching(op, originals.get(ident), scale, origin)
                or not set(source['wall_ids']) <= matched):
            stale.append(ident)
            rec['reason']='本版洞口、相邻墙面或编号无法与原识图记录对应，须重新定位。'
            continue
        for key in ('kind','status','wall_ids','side','segment_index','estimated_mm','dimension_mm',
                    'delta_mm','wall_gap_mm','reason','tolerance_mm','endpoint_delta_px'):
            if key in source:
                rec[key] = source[key]
        width, marked, wall = rec['estimated_mm'], rec['dimension_mm'], rec['wall_gap_mm']
        if wall is not None and marked is not None:
            rec['wall_delta_mm'] = round(wall-marked, 1)
        if wall is not None and width is not None:
            rec['span_delta_mm'] = round(wall-width, 1)
            rec['span_tolerance_mm'] = limit
        if marked is not None and (source['status']=='conflict' or (
                rec['wall_delta_mm'] is not None and abs(rec['wall_delta_mm']) > limit)):
            rec['status']='conflict'
            basis = f"{SIDES[rec['side']]}第 {rec['segment_index']} 段"
            text = f'{ident} 识别跨度 {width:g} mm，{basis}标注 {marked:g} mm'
            if wall is not None:
                text += f'，邻墙间距估读 {wall:g} mm'
            rec['reason'] = text+'。量取端点不同，须核对标注范围，不能直接作为开启净宽。'
            conflicts.append(ident)
        elif rec['span_delta_mm'] is not None and abs(rec['span_delta_mm']) > limit:
            gaps.append(ident)
            rec['reason'] = f'识别跨度 {width:g} mm，邻墙间距估读 {wall:g} mm，墙端及洞口边界待核。'
        elif rec['kind'] != 'junction' and len(rec['wall_ids']) < 2:
            unsupported.append(ident)
    if conflicts:
        main=max(conflicts,key=lambda i:max(abs(result[i]['delta_mm'] or 0),abs(result[i]['wall_delta_mm'] or 0)))
        prefix=f'共 {len(conflicts)} 处跨度与标注需核对。' if len(conflicts)>1 else ''
        issues.append(_issue('opening_dimension',prefix+result[main]['reason'],conflicts,'conflict'))
    if gaps:
        main=max(gaps,key=lambda i:abs(result[i]['span_delta_mm']))
        issues.append(_issue('opening_wall_gap',
            f'有 {len(gaps)} 处洞口与邻墙的量取跨度差异较大。{main} '+result[main]['reason'],gaps))
    if unsupported:
        issues.append(_issue('missing_wall_support',
            f'{len(unsupported)} 处窗或通行口缺两侧墙面定位依据，须核对端点。', unsupported))
    if stale:
        issues.append(_issue('opening_unlinked','部分洞口与初读记录无法对应，未继承旧跨度或邻墙证据。', stale))
    wall_issues=[w['id'] for w in registration['wall_refs'] if w['id'] in matched and w['conflict']]
    if wall_issues:
        issues.append(_issue('wall_dimension','墙长或墙厚估读与对应标注差异较大，请核对端点和墙面定位。',wall_issues,'conflict'))
    return result


def analyze(base, scan=None):
    """Compare an audited millimetre plan with the scan that produced it."""
    meta = base.get('meta') or {}
    issues = []
    if scan and any(meta.get(key) and meta[key] != scan.get(key) for key in ('source_sha256','scan_id')):
        issues.append(_issue('source_mismatch','识图记录与本版来源不同，未使用旧读数。',level='conflict'))
        scan = None
    if not scan and not issues:
        issues.append(_issue('no_scan','缺少同版原图的像素和标注证据，保留原模型尺寸待核。'))
    scan = scan or {}
    read_rows = [r for r in scan.get('reads',[]) if r.get('side') in SIDES
                 and _valid(r.get('value_mm')) and r.get('status','image_estimate')=='image_estimate']
    counts = Counter(r['side'] for r in read_rows)
    reads = {r['side']:r for r in read_rows if counts[r['side']]==1}
    dimensions = [_axis_readings(reads,axis,issues) for axis in AXES]
    if scan and any(d['status'] in ('缺对边读数','缺有效端点') for d in dimensions):
        issues.append(_issue('missing_total','总标注读数或端点缺失、归属不唯一，无法完成对边复核。'))
    raw = [c for c in scan.get('chains',[]) if c.get('side') in SIDES]
    n_chains = Counter(c['side'] for c in raw)
    chains = []
    for c in raw:
        side = c['side']
        row = _chain(c,reads.get(side))
        chains.append(row)
        if n_chains[side] > 1:
            row['status']='多条尺寸链，归属待核'
        if row['status']=='闭合':
            continue
        message = row['name']+'尺寸链'+row['status']
        if row['difference_mm']:
            message += f"，分段和减总标注为 {row['difference_mm']:+g} mm"
        if row['suspect_segments']:
            message += '，请检查第 '+'、'.join(map(str,row['suspect_segments']))+' 段'
        issues.append(_issue('chain_'+side,message+'。未用于门窗标注匹配。',
                             level='conflict' if row['difference_mm'] else 'check'))
    openings = _openings(base,scan,chains,issues)
    closed = sum(c['status']=='闭合' for c in chains)
    unresolved = sum(r['status']=='unknown' for r in openings.values())
    text = (f'同侧尺寸链闭合 {closed}/{len(chains)}，' if chains else '缺尺寸链，')
    text += f'共 {len(openings)} 处洞口及分界，{len(issues)} 组提示。图面估读仍需复尺。'
    return dict(summary=text, dimensions=dimensions, chains=chains, openings=openings, issues=issues,
                source=dict(scan_id=scan.get('scan_id'),source_sha256=scan.get('source_sha256')),
                unlinked_count=unresolved)
