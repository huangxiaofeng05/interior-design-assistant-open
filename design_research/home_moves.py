"""Small, reversible furnishing proposals. All results still need review.check.

Offsets are sampling choices for a sketch, never site clearances. No pose
change can alter a room, a service point, furniture dimensions or a use rule.
"""
import re

import geometry_reviewer as geo
import layout_validator as lv
import space_planner as sp
from design_director import usability
from house_bridge import avoidance
from . import day_scenes, plan_variants as pv, space_options
from .case_studies import ERRORS


LIMIT = 5
MAX_GROUPS = 12
MIN_TRAVEL = 10
WALL_MARGIN = 10
PAIR_GAP = 15
SOFA_MARGIN = 40
_NAMES = {'bed':'卧室|床位|床头柜|床','sofa':'会客区|客餐厅|沙发|茶几',
          'table':'餐区|餐桌椅|客餐厅|餐桌|餐椅|餐凳'}
_FROZEN = re.compile(
    r'(?:只|仅)(?:做|需|要)?(?:分析|诊断|检查|复核|校审|评估)|'
    r'(?:不要|无需|禁止|不做|不允许)(?:自动)?(?:改动|移动|调整|返修|修改)(?=布局|方案|家具|全屋|[，。；,;]|$)|'
    r'(?:保留|保持)(?:原有|当前|现有|所有|原)?家具(?:位置|摆位|布局)')


def _locked(text,room,kind,group):
    ids=[room['id'],room.get('name') or room['id'],*(p['id'] for p in group)]
    term='(?:'+_NAMES[kind]+'|'+'|'.join(map(re.escape,ids))+')'
    # “保留原结构” leaves movable furniture eligible. “保留床头柜位置”
    # binds the entire pair, as does a lock on either member by id.
    if pv._locked(term,text):
        return True
    for clause in re.split(r'[，。；,;\n]',text):
        named=re.search(term,clause,re.I)
        if (named and re.search('保留|保持|维持|沿用',clause)
                and re.search('位置|摆位|摆法|现状|布局|原样',clause)):
            return True
        if re.search('(?:仅|只)(?:允许|可|能)?(?:调整|移动|重排|改动|挪动)',clause) and not named:
            return True
    return False


def _box(p):
    return sp._bbox(sp._footprint(p))


def _shift(group,axis,distances):
    edits={}
    for p,amount in zip(group,distances):
        if abs(amount)<geo.EPS:
            continue
        xy=list(p['origin_mm'])
        xy[axis]=round(xy[axis]+amount,6)
        edits[p['id']]=dict(origin_mm=xy)
    return edits


def _span(box,axis,sign):
    return sorted((sign*box[axis],sign*box[axis+2]))


def _night(check,group,bed,room):
    """Pack the side table against the far side without changing bed ends."""
    normal=check.get('axis')
    if normal not in ([1,0],[-1,0],[0,1],[0,-1]):
        return
    axis=0 if normal[0] else 1
    sign=normal[axis]
    edge=_span(room,axis,sign)[1]-WALL_MARGIN
    outer=_span(_box(bed),axis,sign)[1]
    required=check['target_mm']-check['actual_mm']
    travel=min(required,edge-outer)
    slack={}
    for item in group:
        if item is bed:
            continue
        box=_box(item)
        near,far=_span(box,axis,sign)
        # An explicit group is rigid. A separate nightstand on the advancing
        # side can use spare space between it and the bed, up to the wall.
        delta=0
        if not bed.get('group_id') and near>=outer:
            other=1-axis
            if min(_box(bed)[other+2],box[other+2])<=max(_box(bed)[other],box[other]):
                return
            delta=max(0,near-outer-PAIR_GAP)
        slack[item['id']]=delta
        travel=min(travel,edge-far+delta)
    if travel<MIN_TRAVEL:
        return
    return _shift(group,axis,[sign*max(0,travel-slack.get(p['id'],0)) for p in group])


def _living(q,rid,group,sofa,room):
    """Keep the seating direction, opening up the approach from the entry."""
    local=pv.AXES.get(str(sofa.get('front_axis')).lower())
    if not local:
        return
    normal=sp._turn(*local,sofa.get('rotation_deg',0))
    axis=1 if normal[0] else 0
    apertures={c['opening_id'] for c in q.get('connections',[])
               if rid in (c.get('from_room'),c.get('to_room'))}
    entries=[(a[axis]+b[axis])/2 for o,a,b in sp._doors(q) if o['id'] in apertures]
    if not entries:
        return
    mid=(room[axis]+room[axis+2])/2
    if min(entries)<=mid<=max(entries):
        return
    sign=1 if max(entries)<mid else -1
    edge=_span(room,axis,sign)[1]-SOFA_MARGIN
    low,high=_span(_box(sofa),axis,sign)
    shift=max(0,edge-high)
    distances=[]
    for p in group:
        amount=shift
        if p is not sofa and len(group)==2 and not sofa.get('group_id'):
            # Slide the loose table slightly along the seating frontage,
            # leaving its distance from the front of the sofa unchanged.
            left,right=_span(_box(p),axis,sign)
            half=(right-left)/2
            center=(low+high)/2+shift+(high-low)/10
            amount=max(0,min(center+half,high+shift)-right)
            if left+amount<low+shift or right+amount>high+shift:
                return
        distances.append(sign*amount)
    if max(map(abs,distances))>=MIN_TRAVEL:
        return _shift(group,axis,distances)


def _dining(q,group,box,room):
    """Try a rigid turn with all chair sweeps inside the room."""
    paths=[(a,b) for path in q.get('circulation',[]) for a,b in zip(path['polyline'],path['polyline'][1:])]
    if not paths or len(group)<2 or len(paths)>80:
        return
    def nearest(items):
        return min(space_options._path_distance(_box(p),paths) for p in items)
    original=nearest(group)
    center=[(box[k]+box[k+2])/2 for k in (0,1)]
    for angle in (90,270,180):
        w,h=box[2]-box[0],box[3]-box[1]
        span=(w,h) if angle==180 else (h,w)
        if any(room[k+2]-room[k]<span[k] for k in (0,1)):
            continue
        pivot=[max(room[k]+span[k]/2,min(center[k],room[k+2]-span[k]/2)) for k in (0,1)]
        edits={}
        for p in group:
            local=lv._sub(p['origin_mm'],center)
            rotated=sp._turn(*local,angle)
            edits[p['id']]=dict(origin_mm=[round(a+b,6) for a,b in zip(pivot,rotated)],
                                rotation_deg=(p.get('rotation_deg',0)+angle)%360)
        if nearest([dict(p,**edits[p['id']]) for p in group])>=original+MIN_TRAVEL:
            yield angle,edits


def _screen(q,edits,windows):
    if not edits:
        return False
    trial=avoidance._trial(q,edits)
    if not trial or lv.check_door_swing_collisions(trial):
        return False
    if avoidance._windows(trial).keys()-windows.keys():
        return False
    for p in trial['placements']:
        if p['id'] in edits and not usability._clear(q,{p['id']:p},sp._room(q,p),[]):
            return False
    return True


def _options(brief,q):
    from design_director.day_repair import _bound
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if (brief.get('_designer_receipt') or not pv._permitted(brief,text) or _FROZEN.search(text)
            or q.get('meta',{}).get('unit','mm')!='mm'
            or q.get('meta',{}).get('design_status') in ('user_approved','selected_for_demo')
            or not 0<len(q['placements'])<=60 or q.get('unplaced_items') or q.get('unresolved_routes')
            or (q.get('validation') or {}).get('hard_conflicts')):
        return
    bound=_bound(brief,q)
    rooms={r['id']:r for r in q['rooms']}
    items={p['id']:p for p in q['placements']}
    if len(items)!=len(q['placements']):
        return
    windows=avoidance._windows(q)
    night={c['move_id']:c for c in day_scenes._night(q,items,rooms)
           if c['status']=='risk' and c.get('move_id')}
    sleep,living,dining=[],[],[]
    eligible=[]
    seen=set()
    for rid,kind,p,group,box in pv._groups(brief,q,text):
        if kind=='desk' or (kind=='bed' and p['id'] not in night):
            continue
        ids=frozenset(v['id'] for v in group)
        if ids in seen or ids.intersection(bound) or any(v.get('rotation_deg',0)%90 for v in group):
            continue
        if _locked(text,rooms[rid],kind,group):
            continue
        seen.add(ids)
        eligible.append((rid,kind,p,group,box))
    # Bound collision and door checks before ranking. Known measured gaps
    # come first, even when their room was last in the source drawing.
    eligible.sort(key=lambda row:-night.get(row[2]['id'],{}).get('gap_mm',0))
    for rid,kind,p,group,box in eligible[:MAX_GROUPS]:
        room=sp._bbox(sp._room(q,p))
        name=rooms[rid].get('name') or rid
        if kind=='bed':
            edits=_night(night[p['id']],group,p,room)
            if _screen(q,edits,windows):
                sleep.append(dict(title=name+'床侧重排',edits=edits,goal='增加衣柜前与床侧共用净距'))
        elif kind=='sofa':
            edits=_living(q,rid,group,p,room)
            if _screen(q,edits,windows):
                living.append(dict(title=name+'会客组沿墙调整',edits=edits,goal='让出入口侧连续活动空间'))
        elif kind=='table':
            for angle,edits in _dining(q,group,box,room):
                if _screen(q,edits,windows):
                    dining.append(dict(title=f'{name}桌椅整组转向 {angle}°',edits=edits,
                                       goal='退椅时给既有路线留出更多余量'))
                    break
    if sleep:
        yield sleep[0]
    # Include an isolated change as a control for each combination.
    if sleep and (living or dining):
        second=(living or dining)[0]
        edits={**sleep[0]['edits'],**second['edits']}
        if _screen(q,edits,windows):
            yield dict(title=sleep[0]['title']+'与'+second['title'],edits=edits,
                       goal=sleep[0]['goal']+'，同时'+second['goal'])
    yield from living
    yield from dining
    yield from sleep[1:]


def proposals(brief,q):
    """Yield only pose deltas, never a rewritten or approved layout."""
    try:
        for index,proposal in enumerate(_options(brief,q)):
            if index>=LIMIT:
                break
            yield proposal
    except ERRORS:
        return
