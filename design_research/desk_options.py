"""Bounded, same-room desk/seat proposals. Dimensions must come from the brief.

The director separately rechecks every proposal on a detached layout, including
the household timetable. A longer chair sweep alone cannot certify occupancy.
"""
import math
import re

import layout_validator as lv
import space_planner as sp
from design_director import home_review, layout_search
from house_bridge import avoidance
from . import home_moves, plan_variants, seat_motion, study_pair, wall_options
from .case_studies import ERRORS


LIMIT = 4
MAX_PAIRS = 3


def _poses(room, desk, chair, check, only_chair):
    """Translate a loose chair along its desk. Explicit groups remain rigid."""
    normal = check['axis']
    cross = 0 if normal[0] else 1
    along = 1-cross
    sign = normal[cross]
    edge = cross if sign>0 else cross+2
    desk_box = home_moves._box(desk)
    seat_box = sp._bbox(lv.build_placement_obb(chair))
    mid = (seat_box[along]+seat_box[along+2])/2
    half = check['seated_width_mm']/2
    low, high = desk_box[along]+half, desk_box[along+2]-half
    if low>high:
        return
    targets = [mid] if low<=mid<=high else []
    if not desk.get('group_id'):
        targets += [low,high,(low+high)/2]
    # Sample the existing wall margin, with no rotation or change in desk depth.
    behind = room[edge]+sign*home_moves.WALL_MARGIN-desk_box[edge]
    backs = [0]
    if not only_chair and behind*sign < -1:
        backs.append(behind)
    for y in dict.fromkeys(targets):
        for x in backs:
            edits = {}
            for p, slide in ((desk,0),(chair,y-mid)):
                if not x and abs(slide)<1:
                    continue
                origin = list(p['origin_mm'])
                origin[cross] = round(origin[cross]+x,6)
                origin[along] = round(origin[along]+slide,6)
                edits[p['id']] = dict(origin_mm=origin)
            if edits:
                yield edits


def _occupancy(q, check):
    """Compare full-body sweep and seated occupancy against identical inputs."""
    items = {v['id']:v for v in q['placements']}
    hits = seat_motion._motion(q,check,items)[3]
    return set(hits),set(check['states']['seated']['blockers'])


def _candidates(brief,q):
    audit = brief.get('base_audit') or {}
    if (not audit.get('ready') or not q.get('base_revision') or audit.get('base_revision')!=q['base_revision']
            or q['meta'].get('unit')!='mm' or layout_search._eligible(brief,q)):
        return
    text = '。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if plan_variants._locked('(?:桌椅|座椅|椅子|办公椅|学习桌|写字台)',text):
        return
    rooms = {r['id']:r for r in q['rooms']}
    items = {p['id']:p for p in q['placements']}
    if len(items)!=len(q['placements']):
        return
    groups,_ = wall_options._groups(brief,q,text,rooms)
    groups = {desk['id']:group for _,kind,desk,group,_ in groups if kind=='desk' and len(group)==2}
    if not groups:
        return
    profile = dict(study_pairs=home_review._measurements(brief))
    windows = avoidance._windows(q)
    for row in study_pair.review(profile,q)['checks'][:MAX_PAIRS]:
        if (len(row['items'])!=2 or row.get('missing') or not row.get('target_mm')
                or not row.get('axis') or not row.get('states',{}).get('seated')):
            continue
        did,cid = row['items']
        if {p['id'] for p in groups.get(did,[])}!={did,cid}:
            continue
        desk,chair = items[did],items[cid]
        front = row['chair_front_axis']
        if (str(chair.get('_house_front_axis') or front).lower()!=front
                or lv._dot(study_pair._frame(chair,front)[2],row['axis'])>-1+study_pair.EPS):
            continue
        old,seated = _occupancy(q,row)
        if not old:
            continue
        room = rooms[desk['room_id']]
        name = room.get('name') or room['id']
        only = r'(?:只|仅)(?:允许|可|能)?(?:调整|移动|挪动|改动|重排)\s*'
        if re.search(only+r'(?:书桌(?!椅)|办公桌|学习桌|'+re.escape(did)+')',text,re.I):
            continue
        only_chair = re.search(only+r'(?:书椅|座椅|椅子|'+re.escape(cid)+')',text,re.I)
        for edits in _poses(sp._bbox(room['polygon']),desk,chair,row,only_chair):
            if not home_moves._screen(q,edits,windows):
                continue
            trial = dict(q,placements=[dict(p,**edits.get(p['id'],{})) for p in q['placements']])
            check = next((c for c in study_pair.review(profile,trial)['checks'] if c['id']==row['id']),None)
            if (not check or check.get('missing') or not check.get('states',{}).get('seated')
                    or check['actual_mm']<row['actual_mm']):
                continue
            hits,used = _occupancy(trial,check)
            if not hits<=old or not used<=seated:
                continue
            if hits==old and used==seated and check['actual_mm']==row['actual_mm']:
                continue
            distance = sum(math.dist(items[k]['origin_mm'],pose['origin_mm']) for k,pose in edits.items())
            title = (f'{name}桌椅 {did}、{cid} 联动调整' if did in edits
                     else f'{name}书椅 {cid} 沿桌边移位')
            key = (len(hits),len(used),-check['actual_mm'],distance)
            yield key,dict(title=title,edits=edits),trial


def proposals(brief,q):
    """Return detached pose deltas, preserving locks, existing routes and sizes."""
    try:
        results = sorted(_candidates(brief,q),key=lambda pair:pair[0])
        # Keep the best independent move and the best linked move for each pair.
        used = set()
        for _,option,trial in results:
            ids = frozenset(option['edits'])
            if ids in used:
                continue
            errors,widths = lv.check_circulation_clear_widths(trial)
            if errors or any(sp._number(v) and widths.get(k,0)<v
                             for k,v in q['validation']['min_clear_widths'].items()):
                continue
            used.add(ids)
            yield option
            if len(used)>=LIMIT:
                break
    except ERRORS:
        return
