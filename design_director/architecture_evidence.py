"""Read-only architecture observations derived from existing session records."""
from itertools import islice
from math import ceil, floor, isfinite

from .quantities import _matches


def _finding(level, target, evidence, action, priority=None):
    row = dict(level=level, target=str(target)[:32], evidence=str(evidence)[:180], action=str(action)[:140])
    if priority:
        row['priority'] = priority
    return row


def _number(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _floor(layout):
    env = layout.get('envelope') or {}
    rooms, openings = layout.get('rooms') or [], env.get('openings') or []
    if rooms and openings:
        yield _finding('确定', '平面记录', f'本版记录 {len(rooms)} 个分区、{len(openings)} 个洞口（含窗）。',
                       '对照底图逐个核对围合、开口与实际用途。')
    widths = (layout.get('validation') or {}).get('min_clear_widths') or {}
    routes = layout.get('circulation') or []
    for route in routes[:4]:
        via = route.get('via_openings')
        start, end = route.get('from_room'), route.get('to_room')
        if start and end and via and route.get('polyline'):
            path = ' → '.join(['室外' if start == 'outside' else start, *via, end])
            width = widths.get(route.get('id'))
            detail = f'，路径采样最小净宽约 {width:.0f} mm' if _number(width) else ''
            yield _finding('推测', route.get('id') or end, path + detail + '。', '沿路线核对转角与门扇开启后的净宽。')
    if not routes:
        yield _finding('无法判断', '动线', '当前缺少可追踪的通行路径。', '标出入口和目标房间后复跑路径检查。')


def _dimensions(layout, brief):
    scan, audit = brief.get('_scan') or {}, brief.get('base_audit') or {}
    source = (audit.get('local_scan') or {}).get('scan_id')
    revision = layout.get('base_revision')
    if ((source and scan.get('scan_id') != source) or
            (revision and audit.get('base_revision') and revision != audit['base_revision'])):
        yield _finding('无法判断', '比例', '底图版本或识图记录不一致。', '按本版底图重新识别并核对标注。')
        return
    reads = {r.get('side'): (r.get('value_mm'), r.get('length_px')) for r in scan.get('reads') or []
             if all(_number(r.get(k)) and r[k] > 0 for k in ('value_mm', 'length_px'))}
    used = {o for r in layout.get('circulation') or [] for o in r.get('via_openings') or []}
    used &= {o.get('id') for o in (layout.get('envelope') or {}).get('openings') or []}
    for axis, sides, name in ((0, ('top', 'bottom'), '横向'), (1, ('left', 'right'), '纵向')):
        refs = [reads[k] for k in sides if k in reads]
        if not refs:
            continue
        mm, pixels = refs[0]
        desc = f'图面估读 {mm:g} mm，参照跨度 {pixels:g} px'
        if len(refs) == 2:
            other = refs[1][0]
            desc += f'，对边 {other:g} mm，相差 {abs(mm-other):g} mm'
        yield _finding('推测', name, desc + '。', '核对两端投影线和原标注，复尺后再定尺寸。')
        for item in scan.get('openings') or []:
            a, b = item.get('start_px') or [], item.get('end_px') or []
            if item.get('id') not in used or len(a) != 2 or len(b) != 2 or not all(map(_number, [*a, *b])):
                continue
            span = abs(a[axis] - b[axis])
            if not span or a[1-axis] != b[1-axis]:
                continue
            estimates = [span / px * ref for ref, px in refs]
            bound = f'{floor(min(estimates)/10)/100:.2f}–{ceil(max(estimates)/10)/100:.2f} m'
            if min(estimates) == max(estimates):
                basis = '单一参照' if len(refs) == 1 else '两侧换算一致'
                bound = f'{estimates[0]/1000:.2f} m（{basis}）'
            yield _finding('推测', item['id'], f'图示跨度 {span:g} px ÷ {pixels:g} px × {mm:g} mm，同向参照估算约 {bound}。',
                           '估算未计取点和线宽误差。现场另量开启净宽。')
            break


def _checks(layout, coordination, dwg):
    validation = layout.get('validation') or {}
    for conflict in validation.get('hard_conflicts') or []:
        yield _finding('确定', '、'.join(conflict.get('objects') or []) or '几何',
                       conflict.get('hint') or conflict.get('code') or '检测到硬冲突。', '对照冲突对象调整位置后重跑几何检查。', 'P1')
    for err in dwg.get('errors') or []:
        annotation = err.get('gate') == '5_ANNOTATION_READABILITY'
        yield _finding('确定', '图纸复查', err.get('message') or err.get('code') or '重开检查报错。',
                       '调整标注后按出图比例重开检查。' if annotation else '核对出图版本，修正对应图元后重开复验。',
                       'P3' if annotation else 'P1')
    scenes = (layout.get('scene_review') or {}).get('checks') or []
    for state, result in [('conflict', '模拟出现冲突'), ('staggered', '模拟需错峰')]:
        label = next((s['label'] for s in scenes if s.get('status') == state and s.get('label')), None)
        if label:
            yield _finding('推测', '会车', f'{label}，{result}。', '对照轨迹检查交汇点，留出避让区后重测。', 'P2')
            break
    actions = {'ceiling_levels': '将梁底、吊顶和设备标高叠在同一剖面复核。',
               'wet_unknown': '核实用水设备清单和排水口，再逐项比对接口。',
               'opening_vertical': '逐洞复尺底标高与高度，并核对立面。'}
    meta = layout.get('meta') or {}
    if meta.get('layout_hash') and coordination.get('layout_hash') == meta['layout_hash']:
        for issue in coordination.get('issues') or []:
            if issue.get('code') in actions and issue.get('status') == 'unknown' and issue.get('detail'):
                target = '、'.join((issue.get('objects') or [])[:2]) or ('给排水' if issue['code'] == 'wet_unknown' else '专业协调')
                yield _finding('无法判断', target, issue['detail'], actions[issue['code']], 'P2')
    if validation.get('status') == 'PASS' and validation.get('hard_conflicts') == []:
        count = len(layout.get('placements') or [])
        yield _finding('确定', '几何检查', f'本版含 {count} 件落位对象，几何报告记录 0 项硬冲突。',
                       '结合现场门向复核开启范围、家具操作面和转角。')


def _critique(layout, optimization):
    for item in (layout.get('use_review') or {}).get('checks') or []:
        if item.get('status') == 'pass' and item.get('reason') and item.get('label'):
            yield _finding('确定', item.get('id') or '使用面', f"{item['label']}通过模拟。{item['reason']}。",
                           '保留这处操作面，改排家具后复测到达路径。')
            break
    else:
        for req in layout.get('planning_requirements') or []:
            if req.get('category') and req.get('text') and _number(req.get('min_count')):
                count = sum(_matches(p, req['category']) for p in layout.get('placements') or [])
                yield _finding('确定', req.get('id') or '需求', f"「{req['text']}」同类对象落位 {count} 件，最低数量 {req['min_count']} 件。",
                               '先核数量，再模拟各件同时使用时的操作空间。')
                break
    candidate = (layout.get('meta') or {}).get('candidate_id')
    for row in optimization.get('rows') or []:
        if not candidate or row.get('candidate') != candidate or not row.get('accepted'):
            continue
        a, b = row.get('before') or {}, row.get('after') or {}
        if all(_number(r.get(k)) for r in (a, b) for k in ('elder_mm', 'delay_s')):
            yield _finding('推测', candidate, f"入口到长辈床侧 {a['elder_mm']:g} → {b['elder_mm']:g} mm，"
                           f"模拟最长错峰等待 {a['delay_s']:.1f} → {b['delay_s']:.1f} 秒。",
                           '保留短路线作对照，另试扩大交汇处，比较行程和等待时间。')
            break


def _visual_rows(visual, role):
    if visual.get('status') != 'reviewed' or not any(
            f.get('frame') == role and not f.get('flat') and f.get('sha256') for f in visual.get('frames') or []):
        return []
    return [r for r in visual.get('findings') or [] if r.get('frame') == role and r.get('evidence') and r.get('advice')]


def render_status(visual):
    visual = visual or {}
    return any(f.get('frame') == 'render' for f in visual.get('frames') or []), bool(_visual_rows(visual, 'render'))


def _render(visual):
    for role, name in (('render', '效果图'), ('sketch', '草图')):
        rows = _visual_rows(visual, role)
        if not rows:
            if role == 'render':
                reason = '上传效果图尚无有效评审。' if render_status(visual)[0] else '未记录可核对的上传效果图。'
                yield _finding('无法判断', name, reason, '对照本版平面和有效效果图核对材质、光影与家具位置。')
            continue
        for row in rows[:4 if role == 'render' else 2]:
            target = row.get('target')
            label = name if not target or target == 'whole' else f'{name} {target}'
            yield _finding('推测', label, f"{row.get('aspect') or '画面'} · {row['evidence']}", row['advice'])


def build(session):
    """Return bounded observations only. Do not read or modify earlier skill output."""
    get = session.get if isinstance(session, dict) else lambda k: getattr(session, k, None)
    layout, director = get('locked_layout') or {}, get('director') or {}
    groups = dict(
        floor=_floor(layout),
        dimensions=_dimensions(layout, get('brief') or {}),
        check=_checks(layout, director.get('coordination') or {}, get('last_dwg_report') or {}),
        critique=_critique(layout, director.get('optimization') or {}),
        render=_render((get('sketch_package') or {}).get('visual_review') or {}))
    defaults = {'dimensions': ('尺度', '核对总标注和图上对应的像素跨度。'),
                'check': ('检查', '核对本版几何、专业协调与重开报告。'),
                'critique': ('评图', '对照两版方案复测操作面和会车场景。'),
                'floor': ('路径', '核对入口到房间的连通关系。')}
    groups['check'] = sorted(groups['check'], key=lambda row: row.get('priority', 'P4'))
    result = {key: list(islice(rows, 6)) for key, rows in groups.items()}
    for key, (target, action) in defaults.items():
        if not result[key]:
            result[key].append(_finding('无法判断', target, '当前记录缺少可引用的证据。', action))
    return result
