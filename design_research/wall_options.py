"""Bounded bedroom alternatives on the original shell, furniture and route network.

Only poses are proposed. The caller must still run the full geometric, use-side,
household, service and comparative checks on a detached candidate.
"""
import re
from itertools import islice

import geometry_reviewer as geo
import layout_validator as lv
import space_planner as sp
from design_director.day_repair import _bound
from design_director.quantities import _matches
from house_bridge import avoidance, furniture
from . import day_scenes, home_moves as hm, plan_variants as pv, space_options
from .case_studies import ERRORS


MAX_ROOMS = 5
MAX_SCREEN = 100
PER_KIND = 2
LIMIT = 3*PER_KIND
MARGIN = hm.WALL_MARGIN
WALL_SEARCH_MM = 100   # Sketch sampling allowance, not an installation tolerance.


def _axis(p, side):
    direction = sp._turn(*pv.AXES[side], p.get('rotation_deg', 0))
    dim = 0 if direction[0] else 1
    return dim, direction[dim]


def _fit(room, anchor, group, front, angle):
    """Turn the entire group rigidly, put the back on an edge, sample along it."""
    pose = {}
    for p in group:
        dx, dy = lv._sub(p['origin_mm'], anchor['origin_mm'])
        pose[p['id']] = dict(origin_mm=list(sp._turn(dx, dy, angle)),
                             rotation_deg=(p.get('rotation_deg', 0)+angle) % 360)
    obj = dict(anchor, **pose[anchor['id']])
    across, sign = _axis(obj, front)
    along = 1-across
    bound = sp._bbox([v for p in group for v in sp._footprint(dict(p, **pose[p['id']]))])
    start = [room[i]+MARGIN-bound[i] for i in range(2)]
    end = [room[i+2]-MARGIN-bound[i+2] for i in range(2)]
    if any(a>b for a,b in zip(start,end)):
        return
    offset = [0,0]
    offset[across] = (start if sign>0 else end)[across]
    for at in dict.fromkeys([end[along],start[along],(start[along]+end[along])/2]):
        offset[along] = at
        yield {k: dict(origin_mm=[round(x+d,6) for x,d in zip(v['origin_mm'], offset)],
                       rotation_deg=v['rotation_deg']) for k,v in pose.items()}


def _supports(p, side, solids):
    """Require continuous solid backing for a proposed cabinet wall."""
    across, sign = _axis(p, side)
    along = 1-across
    box = hm._box(p)
    back = box[across if sign>0 else across+2]
    spans = []
    for wall,a,b in solids:
        if abs(a[across]-b[across])>geo.EPS:
            continue
        gap = sign*(back-a[across])-(wall.get('thickness_mm') or 0)/2
        if -geo.EPS<=gap<=WALL_SEARCH_MM:
            spans.append(sorted((a[along],b[along])))
    edge = box[along]
    for left,right in sorted(spans):
        if left>edge+geo.EPS:
            break
        edge = max(edge,right)
    return edge>=box[along+2]-geo.EPS


def _locked(text, room, kind, group, blocked):
    if any(p['id'] in blocked or p.get('fixed_rotation') or p.get('rotation_deg',0)%90
           or any(p.get(k) for k in pv.PROTECTED) for p in group):
        return True
    if kind=='bed':
        return hm._locked(text, room, kind, group)
    label = '衣柜|柜体|衣橱|柜子|柜' if kind=='cabinet' else '书桌|书椅|工作区|学习区|办公区'
    term = '(?:'+label+'|'+'|'.join(re.escape(p['id']) for p in group)+')'
    if pv._locked(term,text):
        return True
    for line in re.split('[，。；,;\n]',text):
        named = re.search(term,line,re.I)
        if named and re.search('保留|保持|沿用|原样|不可|禁止|不换|不要换',line):
            return True
        if (re.search('(?:仅|只)(?:允许|可|能)?(?:调整|移动|重排|改动|挪动)',line)
                and not named and (room.get('name') or room['id']) not in line):
            return True
    return False


def _groups(brief, q, text, rooms):
    blocked = _bound(brief,q)
    groups = []
    for row in pv._groups(brief,q,text):
        rid,kind,anchor,group,_ = row
        if kind in ('bed','desk') and not _locked(text,rooms[rid],kind,group,blocked):
            groups.append(row)
    return groups,blocked


def _cabinets(text, room, items, blocked, box, solids):
    for p in items:
        side = str(p.get('front_axis','')).lower()
        if (not _matches(p,'wardrobe') or side not in pv.AXES or p.get('group_id')
                or _locked(text,room,'cabinet',[p],blocked)):
            continue
        for angle in (90,270,180):
            for edits in _fit(box,p,[p],side,angle):
                cabinet = dict(p,**edits[p['id']])
                if _supports(cabinet,side,solids):
                    yield edits


def _turns(q, room, bed, group):
    # When the head is unspecified the editor infers it from the nearest short
    # edge. Preserve that relationship after turning a bedside table with it.
    front = furniture._axis(q,bed,furniture._key(bed),furniture._center(bed))
    for angle in (90,270,180):
        for edits in _fit(room,bed,group,front,angle):
            moved = dict(bed,**edits[bed['id']])
            if furniture._axis(q,moved,furniture._key(bed),furniture._center(moved))==front:
                yield angle,edits


def _raw(brief,q,text,rooms):
    groups,blocked = _groups(brief,q,text,rooms)
    items = {p['id']:p for p in q['placements']}
    if len(items)!=len(q['placements']):
        return
    gaps = {c['room_id']:c['gap_mm'] for c in day_scenes._night(q,items,rooms)
            if c.get('gap_mm')}
    solids = list(geo.solid_segments(q))
    for rid,title,moved,_ in pv._swaps(groups):
        yield 'regroup',(rooms[rid].get('name') or rid)+title,{
            k:dict(origin_mm=p['origin_mm'],rotation_deg=p.get('rotation_deg',0)) for k,p in moved.items()}
    beds = [row for row in groups if row[1]=='bed']
    beds.sort(key=lambda row:-gaps.get(row[0],0))
    combined=[]
    for rid,_,bed,group,_ in beds[:MAX_ROOMS]:
        data = space_options._room_data(q,rid)
        if not data:
            continue
        box,local,_,_ = data
        name = rooms[rid].get('name') or rid
        turns = list(_turns(q,box,bed,group))
        cabinets = list(islice(_cabinets(text,rooms[rid],local,blocked,box,solids),9))
        for angle,edits in turns:
            yield 'turn', name+f'床组转向 {angle}°', edits
        for edits in cabinets:
            yield 'wall', name+'衣柜换墙', edits
        combined.append((name,turns,cabinets))
    # Reserve trials for different rooms before considering more combinations.
    for name,turns,cabinets in combined:
        for angle,beds_edit in turns:
            for cabinet_edit in cabinets:
                yield 'wall',name+f'床组转向 {angle}°并将衣柜换墙',{**beds_edit,**cabinet_edit}


def _overlap(edits,items,boxes):
    """Reject intersecting orthogonal rectangles before the full collision pass."""
    moved={k:hm._box(dict(items[k],**v)) for k,v in edits.items()}
    for key,shape in moved.items():
        for other,p in items.items():
            if key==other or items[key]['room_id']!=p.get('room_id'):
                continue
            if space_options._overlap(shape,moved.get(other,boxes[other])):
                return True
    return False


def proposals(brief,q):
    """Generate independent bedroom trials, with at most two of each type."""
    try:
        text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
        if (brief.get('_designer_receipt') or not pv._permitted(brief,text) or hm._FROZEN.search(text)
                or re.search('(?:不要|不做|禁止|取消|不允许|无需|不)(?:自动)?(?:换墙|转向|换向|旋转|调换|换位|重排)',text)
                or q['meta'].get('unit','mm')!='mm'
                or q['meta'].get('design_status') in ('selected_for_demo','user_approved')
                or not 0<len(q['placements'])<=60 or q.get('unresolved_routes') or q.get('unplaced_items')
                or (q.get('validation') or {}).get('hard_conflicts')):
            return
        rooms={r['id']:r for r in q['rooms']}
        items={p['id']:p for p in q['placements']}
        boxes={k:hm._box(p) for k,p in items.items()}
        windows=avoidance._windows(q)
        found={'turn':[], 'wall':[], 'regroup':[]}
        seen=set()
        for kind,title,edits in islice(_raw(brief,q,text,rooms),MAX_SCREEN):
            if len(found[kind])>=PER_KIND or _overlap(edits,items,boxes):
                continue
            token=tuple((k,*v['origin_mm'],v['rotation_deg']) for k,v in sorted(edits.items()))
            if token in seen:
                continue
            seen.add(token)
            # Exchange in an existing strip may have an off-centre route. Test
            # its full width rather than requiring a centred passage disk.
            screen=dict(q,circulation=[]) if kind=='regroup' else q
            if not hm._screen(screen,edits,windows):
                continue
            if kind=='regroup':
                rid=items[next(iter(edits))]['room_id']
                paths=[r for r in q.get('circulation',[]) if r.get('to_room')==rid]
                trial=dict(q,placements=[dict(p,**edits.get(p['id'],{})) for p in items.values()],
                           circulation=paths)
                if paths and lv.check_circulation_clear_widths(trial)[0]:
                    continue
            found[kind].append(dict(kind=kind,title=title,edits=edits))
        for i in range(PER_KIND):
            for bucket in found.values():
                if len(bucket)>i:
                    yield bucket[i]
    except ERRORS:
        return
