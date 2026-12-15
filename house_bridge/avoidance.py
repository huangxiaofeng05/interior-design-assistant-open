"""Bounded, reversible furniture shifts for the current sketch only."""
import math

import layout_validator as lv
import space_planner as sp
from design_director import alternatives, usability
from . import furniture, review

# The editor's default screening width, not an approval rule or a code requirement.
SCREEN = 700
MAX_SHIFT = 400
MAX_REVIEWS = 3
TALL = {'wardrobe', 'cabSlide', 'cabTall', 'bookshelf', 'shower', 'fridge', 'sideboard'}
SERVICED = ('fixed', 'locked', 'anchored', 'built_in', 'plumbed', 'services', 'gas',
            'drain', 'water_supply', 'pinned', 'joinery', 'zone_id')


def _blocked(s, q):
    ids = alternatives.locked_ids(s.brief, q) | alternatives._blocked(q)
    for p in q['placements']:
        key = furniture._key(p)
        if (p['id'].startswith('J') or any(p.get(k) for k in SERVICED)
                or p.get('movable') is False or key in furniture.SERVICES or key == 'freeBox'
                or not sp._polygon(sp._room(q,p))):
            ids.add(p['id'])
    groups = {p['group_id'] for p in q['placements'] if p.get('group_id') and p['id'] in ids}
    return ids | {p['id'] for p in q['placements'] if p.get('group_id') in groups}


def _windows(q):
    """Project the furniture box onto each glazed segment, including rotated furniture."""
    hits = {}
    for op in q['envelope'].get('openings', []):
        if op.get('type') != 'window' or op.get('action') == 'demolish':
            continue
        a, b = op['start'], op['end']
        length = math.dist(a, b)
        if length < 1:
            continue
        u = lv._normalize(lv._sub(b, a))
        n = (-u[1], u[0])
        sill = op.get('sill_mm')
        for p in q['placements']:
            height = p['size_mm'].get('height')
            if sp._number(height):
                if height <= (sill if sp._number(sill) else 900):
                    continue
            elif furniture._key(p) not in TALL:
                continue
            local = [lv._sub(pt, a) for pt in lv.build_placement_obb(p)]
            sides = [lv._dot(n, pt) for pt in local]
            ends = [lv._dot(u, pt) for pt in local]
            if (max(sides) <= -400 or min(sides) >= 400 or max(ends) <= 0 or min(ends) >= length):
                continue
            hits[p['id'], op['id']] = (u, [-max(ends)-10, length-min(ends)+10])
    return hits


def _risks(q, windows, blocked):
    notes = []
    if windows:
        notes.append('原方案按窗前 400 mm 范围筛查，未知高度按高柜或设备类别推测，窗台与实物高度需复尺。')
        for ident, opening in list(windows)[:6]:
            suffix = '保留原位，核实设备接口和开窗范围。' if ident in blocked else '复核开启与采光。'
            notes.append(f'原位 {ident} 可能遮挡窗 {opening}，'+suffix)
    wet = [p['id'] for p in q['placements'] if furniture._key(p) in {'washer','shower','toilet','vanity','counter'}]
    if wet:
        notes.append('厨卫和洗衣设备 '+ '、'.join(wet[:8]) +' 保持原位。结合点位图复核给排水、地漏及检修空间。')
    return notes


def _shift(q, p, dx, dy):
    x,y = p['origin_mm']
    pose = dict(origin_mm=[round(x+dx,6),round(y+dy,6)], rotation_deg=p.get('rotation_deg',0))
    if not p.get('front_axis'):
        pose['_house_front_axis'] = furniture._axis(q,p,furniture._key(p),furniture._center(p))
    return pose


def _translations(q, p, dx, dy):
    """Keep a group rigid or slide one dining chair along its paired table edge."""
    group = p.get('group_id')
    members = [r for r in q['placements'] if r.get('group_id')==group] if group else [p]
    if any(m.get('room_id') != p.get('room_id') for m in members):
        return
    chairs = [r for r in members if r['category'] in sp._CHAIR]
    tables = [r for r in members if r['category'] in sp._TABLE]
    if chairs and len(tables) != 1:
        return
    if p in chairs and math.hypot(dx,dy) <= 120:
        axis = sp._turn(0,1,p.get('rotation_deg',0))
        if abs(lv._dot(axis,(dx,dy))) < 1:
            seat = {p['id']:_shift(q,p,dx,dy)}
            table = tables[0]
            # Centre the table on the new seat cluster, retaining clearance at the turn.
            if len(chairs)>1:
                move = _shift(q,table,dx/len(chairs),dy/len(chairs))
                yield {**seat,table['id']:move}
            yield seat
    yield {r['id']:_shift(q,r,dx,dy) for r in members}


def _trial(q, edits):
    trial = dict(q, placements=[dict(p,**edits.get(p['id'],{})) for p in q['placements']])
    obstacles = list(sp._obstacles(trial,trial['placements']))
    for p in trial['placements']:
        if p['id'] not in edits:
            continue
        poly = sp._footprint(p)
        if not sp._inside(poly,sp._room(q,p)):
            return None
        box = sp._bbox(poly)
        if any(oid!=p['id'] and sp._near(box,bounds) and sp._collides(poly,other)
               for oid,other,bounds in obstacles):
            return None
    for seat in trial['placements']:
        if seat['category'] in sp._CHAIR and seat.get('group_id'):
            tables = [t for t in trial['placements'] if t['category'] in sp._TABLE
                      and t.get('group_id')==seat['group_id']]
            if len(tables)!=1 or not sp._facing(seat,tables[0]):
                return None
    return trial


def _normal(path, at):
    # The validator lists the obstacle on the positive normal first.
    pts = path['polyline']
    segments = [(a,b) for a,b in zip(pts,pts[1:]) if math.dist(a,b)>1e-6]
    a,b = min(segments,key=lambda seg:lv._point_to_segment_dist(at,*seg))
    x,y = lv._normalize(lv._sub(b,a))
    return -y,x


def _swept_width(q, path):
    """Count retreating chairs as occupied for the entire pullback."""
    furniture_boxes=[]
    for p in q['placements']:
        if p.get('pullback_mm'):
            size=p['size_mm']
            p=dict(p,origin_mm=sp._footprint(p)[0],size_mm=dict(size,depth=size['depth']+p['pullback_mm']))
        furniture_boxes.append(p)
    _, widths = lv.check_circulation_clear_widths(dict(q,circulation=[path],placements=furniture_boxes))
    return widths.get(path['id'],0)


def _preserved(before, after, widths):
    latest=after['validation']['min_clear_widths']
    if any(sp._number(w) and (not sp._number(latest.get(k)) or latest[k]<w) for k,w in widths.items()):
        return False
    def passed(q):
        return {r['id'] for r in q.get('use_review',{}).get('checks',[]) if r['status']=='pass'}
    def risks(q):
        return {r['opening_id'] for r in q.get('opening_risks',[])}
    def scenarios(q):
        return {r['id']:alternatives.RANK[r['status']] for r in q.get('scene_review',{}).get('checks',[])}
    now=scenarios(after)
    return (passed(before)<=passed(after) and risks(after)<=risks(before)
            and all(now.get(k,-1)>=rank for k,rank in scenarios(before).items()))


def propose(s, accept=None):
    """Suggest a single reviewed adjustment, without advancing or mutating the session."""
    q = s.locked_layout
    result = dict(edits={},notes=[],before_mm=None,after_mm=None,target_mm=None,route='')
    notes = result['notes']
    if not q or not q.get('placements') or not q.get('envelope'):
        notes.append('缺少本版布局或家具，暂不试移。')
        return result
    if s.locked_layout_hash and s.locked_layout_hash!=lv.exact_layout_hash(q):
        notes.append('布局版本已变化，请先刷新草图。')
        return result
    blocked = _blocked(s,q)
    windows = _windows(q)
    notes.extend(_risks(q,windows,blocked))
    if (s.brief.get('_dispatch') or {}).get('freeze'):
        notes.insert(0,'任务书已冻结布局。本次仅检查，不移动家具。')
        return result
    items={p['id']:p for p in q['placements']}
    widths = q.get('validation',{}).get('min_clear_widths',{})
    paths = q.get('circulation',[])
    if any(not sp._number(widths.get(r['id'])) for r in paths):
        _, widths = lv.check_circulation_clear_widths(q)
    before = q if q.get('use_review') else usability.run(q,optimize=False)
    budget = MAX_REVIEWS

    def attempt(edits, path=None, target=None):
        nonlocal budget
        if budget<=0 or blocked.intersection(edits):
            return None
        trial=_trial(q,edits)
        if not trial:
            return None
        remaining=_windows(trial)
        if not remaining.keys()<=windows.keys() or (not path and len(remaining)>=len(windows)):
            return None
        if path and _swept_width(trial,path)<target:
            return None
        budget-=1
        try:
            revised=review.check(s,edits)
        except ValueError:
            return None
        if not _preserved(before,revised,widths):
            return None
        value=revised['validation']['min_clear_widths'].get(path['id']) if path else None
        if path and (not sp._number(value) or value<target):
            return None
        if accept is not None and not accept(revised):
            return None
        shifts=[]
        for ident,pose in edits.items():
            dx,dy=lv._sub(pose['origin_mm'],items[ident]['origin_mm'])
            direction=('向右' if dx>0 else '向左') if abs(dx)>=abs(dy) else ('向上' if dy>0 else '向下')
            if min(abs(dx),abs(dy))>1:
                direction='沿斜线移动'
            shifts.append(f'{ident} {direction} {math.hypot(dx,dy):.0f} mm')
        notes.insert(0,'按图面方向，'+'，'.join(shifts)+'。已复核摆位和使用面，尚未应用。')
        return value if path else True

    limits={r['id']:max(SCREEN,lv.passage_target(q,r) or 0) for r in paths}
    narrow=[r for r in paths if widths[r['id']]<limits[r['id']]]
    for path in sorted(narrow,key=lambda r:widths[r['id']])[:4]:
        key=path['id']
        target=limits[key]
        errors, measured=lv.check_circulation_clear_widths(dict(q,circulation=[dict(path,target_clear_width_mm=target)]))
        width=measured[key]
        if not errors or width<=0 or width>=target or not errors[0].get('bottleneck_pt'):
            continue
        if not result['route']:
            result.update(route=key,before_mm=width,after_mm=width,target_mm=target)
        normal=_normal(path,errors[0]['bottleneck_pt'])
        shift=max(10,math.ceil((target-width)/5)*5)
        for dist in (shift,shift+20,shift+50):
            if dist>MAX_SHIFT or not budget:
                break
            for sign,ident in zip((1,-1),errors[0]['objects'][1:]):
                if ident not in items or ident in blocked:
                    continue
                dx,dy=(dist*sign*x for x in normal)
                for edits in _translations(q,items[ident],dx,dy):
                    value=attempt(edits,path,target)
                    if value is not None:
                        notes.insert(1,f'{key} 室内路径采样，建议净宽 {target:g} mm。门扇、转弯和现场净宽另核。')
                        return dict(result,edits=edits,route=key,before_mm=width,after_mm=value,target_mm=target)
    if result['route']:
        notes.insert(0,'现有锁定、房间及退椅限制下，局部试移未达到建议净宽，保留原布局。')
        return result
    for (ident,op),(u,offsets) in windows.items():
        if ident in blocked or not budget:
            continue
        for dist in sorted(offsets,key=abs):
            if abs(dist)>MAX_SHIFT:
                continue
            for edits in _translations(q,items[ident],dist*u[0],dist*u[1]):
                if attempt(edits):
                    notes.insert(1,f'试移后 {ident} 退出 {op} 的窗前投影范围，仍需复核实物开窗。')
                    return dict(result,edits=edits)
    notes.insert(0,'暂未找到兼顾净宽和窗前使用的更优摆位，保留原布局。')
    return result
