"""Complete a draft shortlist with measured, same-room furniture alternatives.

Inputs are the prepared candidates, before the normal use and director reviews.
The original is never edited and no approval or score is inherited by a new pose.
"""
from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict
from itertools import chain
import math
import re

import layout_validator as lv
import space_planner as sp
from design_director import alternatives, scenes, usability
from . import optimization, remodel, space_options as so
from .case_studies import DESK, ERRORS

# Search granularity, not a construction tolerance or a required passage width.
MIN_SHIFT = 300
MAX_TRIALS = 6
KINDS = {'bed': so.BED, 'sofa': so.SOFA, 'desk': DESK, 'table': sp._TABLE}
PAIRS = {'bed': {'nightstand', 'bedside_table', '床头柜'},
         'sofa': {'coffee_table', 'tea_table', '茶几'},
         'desk': {'desk_chair', 'office_chair', '书椅', '办公椅'},
         'table': sp._CHAIR | {'bench', '餐凳', '长凳'}}
LABEL = {'bed': '床位', 'sofa': '会客区', 'desk': '学习区', 'table': '餐区'}
PROTECTED = ('pinned', 'anchored', 'built_in', 'structural', 'gas', 'services',
             'plumbed', 'drain', 'water_supply', 'fixed_position')
LOCK = r'(?:不动|不变|固定|原位|锁定|保留位置|(?:不|别|不要|禁止|勿).{0,4}(?:动|移|挪|调|改))'
AXES = {'+x': (1,0), '-x': (-1,0), '+y': (0,1), '-y': (0,-1)}


def _shape(layout):
    """Use actual footprints. Sequence, item IDs, styles and concept text are irrelevant."""
    by_kind = defaultdict(list)
    for p in layout.get('placements', []):
        cat = p.get('category')
        kind = next((k for k, names in KINDS.items() if cat in names), cat)
        box = sp._bbox(lv.build_placement_obb(p))
        if not all(math.isfinite(x) for x in box):
            raise ValueError('摆位坐标无效')
        # An explicitly directional sofa can face a different wall even if
        # the occupied rectangle is unchanged. Never guess a missing front.
        front = ()
        axis = AXES.get(str(p.get('front_axis')).lower())
        if axis:
            span = p['size_mm']['width' if axis[0] else 'depth']
            front = tuple(span*v/2 for v in sp._turn(*axis,p.get('rotation_deg',0)))
        by_kind[kind].append((box, front))
    return by_kind


def distance(a, b):
    """Symmetric largest nearest footprint displacement (mm) within like categories."""
    def displacement(x,y):
        offset = math.dist(x[0],y[0]) / math.sqrt(2)
        return max(offset,math.dist(x[1],y[1])) if x[1] and y[1] else offset

    def directed(first, second):
        # RMS of opposite corner movements equals the actual shift for a translation.
        return max(min(displacement(x,y) for y in second) for x in first)
    try:
        left, right = _shape(a), _shape(b)
        result = 0
        for kind in left.keys() | right.keys():
            x, y = left[kind], right[kind]
            if len(x) != len(y):
                # A genuinely different furniture program also deserves review.
                result = max(result, *(max(r-l, t-z) for (l,z,r,t),_ in x+y))
            if x and y and sorted(x) != sorted(y):
                result = max(result, directed(x,y), directed(y,x))
        return round(result, 3)
    except ERRORS:
        return 0


def distinct(a, b):
    return distance(a,b) >= MIN_SHIFT


def _permitted(brief, text):
    study = (brief.get('research') or {}).get('concepts') or {}
    if ('base_audit' in brief and not (brief.get('base_audit') or {}).get('ready')
            or brief.get('_remodel') or remodel.cancelled(brief)
            or study.get('fixed') or study.get('single')
            or (brief.get('_dispatch') or {}).get('freeze')
            or (brief.get('_optimization') or {}).get('frozen')):
        return False
    return not re.search('|'.join((remodel.SINGLE, remodel.FREEZE,
        r'(?:仅|只)(?:需|要|看|出|做|给)?(?:一|1)个方案|只做检查|仅检查|不动家具|不动布局',
        r'(?:不要|不做|无需|禁止|取消|不需要).{0,5}(?:优化|备选|试排|多方案|重排)')), text)


def _locked(term,text):
    return re.search(LOCK+r'[^，。；,;\n]{0,8}'+term+'|'+term+r'[^，。；,;\n]{0,8}'+LOCK,text,re.I)


def _groups(brief, q, text):
    """Move entire declared groups. Also bind unambiguous desk/seat, bed and sofa sets."""
    blocked = alternatives.locked_ids(brief,q) | alternatives._blocked(q)
    items = q['placements']
    for r in q['rooms']:
        rid = r['id']
        name = r.get('name') or rid
        term = '(?:' + re.escape(name) + '|' + re.escape(rid) + ')'
        if _locked(term,text):
            continue
        local = [p for p in items if p.get('room_id') == rid]
        for kind, cats in KINDS.items():
            anchors = [p for p in local if p['category'] in cats]
            partners = [p for p in local if p['category'] in PAIRS[kind]]
            companion = '(?:' + '|'.join(sorted(PAIRS[kind])) + ')'
            if partners and _locked(companion,text):
                continue
            for p in anchors:
                gid = p.get('group_id')
                if gid:
                    group = [v for v in items if v.get('group_id') == gid]
                    if any(v.get('room_id') != rid or v['category'] not in cats | PAIRS[kind]
                           for v in group) or any(not v.get('group_id') for v in partners):
                        continue
                else:
                    if partners and (len(anchors) != 1 or any(v.get('group_id') for v in partners)):
                        continue
                    group = [p, *partners]
                if any(v['id'] in blocked or any(v.get(k) for k in PROTECTED) for v in group):
                    continue
                if kind == 'table' and any(v['category'] in sp._CHAIR and
                            (not v.get('pullback_mm') or not sp._facing(v,p)) for v in group):
                    continue
                if not sp._polygon(sp._room(q,p)):
                    continue
                box = sp._bbox([v for obj in group for v in sp._footprint(obj)])
                yield rid, kind, p, group, box


def _shift(group, axis, amount):
    moved = {}
    for p in group:
        origin = list(p['origin_mm'])
        origin[axis] = round(origin[axis]+amount, 6)
        moved[p['id']] = dict(p, origin_mm=origin)
    return moved


def _swaps(groups):
    """Exchange a sleeping and work zone stacked along a wall, keeping their gap."""
    for rid, kind, _, bed, a in groups:
        if kind != 'bed':
            continue
        for room, other, _, desk, b in groups:
            if rid != room or other != 'desk':
                continue
            for axis in (0,1):
                cross = 1-axis
                if min(a[cross+2],b[cross+2]) <= max(a[cross],b[cross]):
                    continue
                if a[axis+2] <= b[axis]:
                    delta, back = b[axis+2]-a[axis+2], a[axis]-b[axis]
                elif b[axis+2] <= a[axis]:
                    delta, back = b[axis]-a[axis], a[axis+2]-b[axis+2]
                else:
                    continue
                yield rid, '睡眠与学习区换位', {**_shift(bed,axis,delta), **_shift(desk,axis,back)}, True


def _slides(q, groups):
    """Slide along a supporting wall. Prefer greater separation from the entrance."""
    for rid, kind, anchor, group, box in groups:
        room = sp._bbox(sp._room(q,anchor))
        links = {c['opening_id'] for c in q.get('connections',[])
                 if rid in (c['from_room'], c['to_room'])}
        doors = [(a,b) for op,a,b in sp._doors(q) if op.get('id') in links]
        base = so._path_distance(box,doors) if doors else None
        bounds = sp._bbox(sp._footprint(anchor))
        if kind == 'table':
            axes = (0,1)
        elif kind == 'bed':
            axes = (0,) if bounds[2]-bounds[0] < bounds[3]-bounds[1] else (1,)
        else:
            axes = (0,) if bounds[2]-bounds[0] > bounds[3]-bounds[1] else (1,)
        choices = []
        for axis in axes:
            lo, hi = room[axis]-box[axis]+80, room[axis+2]-box[axis+2]-80
            for delta in (lo,hi,(lo+hi)/2,lo/2,hi/2):
                if abs(delta) < MIN_SHIFT or not lo <= delta <= hi:
                    continue
                moved = tuple(v+(delta if k%2 == axis else 0) for k,v in enumerate(box))
                gain = so._path_distance(moved,doors)-base if doors else 0
                if gain < -1:
                    continue
                label = LABEL[kind]+('入口侧留空' if gain >= 100 else '沿墙调整')
                choices.append((gain,abs(delta),axis,delta,label))
        for _,_,axis,delta,label in sorted(choices, reverse=True):
            yield rid, label, _shift(group,axis,delta), False


def _checks(q):
    checked = usability.run(q,optimize=False)
    checked['scene_review'] = scenes.assess(checked)
    if usability.conflicts(checked.get('use_review',{})) or scenes.conflicts(checked['scene_review']):
        return None
    return checked


def _candidate(base, change, name, exchange):
    room = sp._room(base,next(iter(change.values())))
    fixed = [p for p in base['placements'] if p['id'] not in change]
    # A recorded route need not be centred in its channel. For an exchange
    # within the original strip, enforce the measured full width in _verified.
    local = dict(base,circulation=[]) if exchange else base
    if not usability._clear(local,change,room,list(sp._obstacles(base,fixed))):
        return
    trial = deepcopy(base)
    for key in ('validation','use_review','scene_review','candidate_id'):
        trial.pop(key,None)
    for p in trial['placements']:
        if p['id'] in change:
            p['origin_mm'] = change[p['id']]['origin_mm']
    trial['meta'].pop('layout_hash',None)
    trial['meta']['design_status'] = 'candidate'
    trial['concept'] = name+'。同室调整 '+'、'.join(change)+'，保持原分区、尺寸与朝向。'
    trial.setdefault('design_basis',{})['concept'] = trial['concept']
    return sp.refresh_advice(trial)


def _verified(base, trial, baseline, brief):
    from house_bridge.mep import check_move
    if so._risks(trial)-so._risks(base) or alternatives._lost_preference(base,trial,brief):
        return False
    check_move(base,trial)
    report = lv.validate_and_score_layout(trial)
    if report.hard_conflicts or report.soft_scores['daylight_access'] < base['validation']['soft_scores']['daylight_access']:
        return False
    trial['validation'] = asdict(report)
    current = _checks(trial)
    # Reuse the planner's route, operating-side, elder and scenario safeguards.
    # Total score is left to the later director comparison.
    return bool(current and not optimization._preserve(baseline,current,brief,extra=True)
                and not sp.use_conflicts(trial))


def _numbered(layouts):
    reserved = {q.get('meta',{}).get('candidate_id') for q in layouts}
    assigned = set()
    for index,q in enumerate(layouts,1):
        meta = q.setdefault('meta',{})
        ident = meta.get('candidate_id')
        if not ident or ident in assigned:
            ident = next('C'+str(i) for i in (index,1,2,3) if 'C'+str(i) not in reserved|assigned)
            meta['candidate_id'] = ident
        assigned.add(ident)
    return layouts


def variants(brief, layouts, limit=3):
    """Return detached drafts, retaining the first and never padding with duplicates."""
    limit = min(3,max(0,int(limit)))
    if not layouts or not limit:
        return []
    out = []
    for q in layouts:
        if all(distinct(q,peer) for peer in out):
            out.append(deepcopy(q))
        if len(out) == limit:
            return _numbered(out)
    text = '。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if not _permitted(brief,text):
        return _numbered(out)
    for source in out[:]:
        if (not source.get('rooms') or not source.get('base_revision') or not source.get('connections')
                or not 1<=len(source.get('placements',[]))<=60 or source.get('unplaced_items')
                or source.get('unresolved_routes') or (source.get('validation') or {}).get('hard_conflicts')):
            continue
        try:
            base = sp.refresh_advice(deepcopy(source))
            groups = list(_groups(brief,base,text))
            if not groups:
                continue
            report = base.get('validation') or {}
            if report.get('status') != 'PASS' or report.get('layout_hash') != lv.compute_layout_hash(base):
                current = so._validated(base)
                if not current:
                    continue
                base['validation'] = asdict(current)
            baseline = _checks(base)
            if not baseline:
                continue
            attempts, served = 0, set()
            for rid, label, move, exchange in chain(_swaps(groups), _slides(base,groups)):
                if attempts >= MAX_TRIALS:
                    break
                if (rid,label) in served:
                    continue
                trial = _candidate(base,move,label,exchange)
                if not trial or not all(distinct(trial,p) for p in out):
                    continue
                attempts += 1
                try:
                    if not _verified(base,trial,baseline,brief):
                        continue
                except ERRORS:
                    continue
                served.add((rid,label))
                out.append(trial)
                if len(out) >= limit:
                    return _numbered(out)
        except ERRORS:
            continue
    return _numbered(out)
