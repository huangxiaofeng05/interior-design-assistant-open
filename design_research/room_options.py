"""Rigid exchanges between flexible dry rooms. Only solver-delegated groups may move.

Proposals never change a room, service or path. The director separately reviews
all placements, accessibility, the household brief and the current comparison.
"""
from itertools import combinations, islice, product
import re

import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from design_director import alternatives, usability
from house_bridge import avoidance
from . import home_moves, plan_variants as pv, remodel, services, zoning
from .case_studies import ERRORS


LIMIT = 4
MAX_PAIRS = 12
FLEX = re.compile(r'备用|机动|多功能|空房|灵活|待定|未定|flex|spare', re.I)
RESERVED = re.compile(r'卫|浴|厨|家政|管道|洗衣|储藏|入户|玄关|露台|车库|老人房|儿童房|书房|卧|客厅|餐厅|起居|阳台'
                      r'|kitchen|bath|toilet|wet|balcony|living|dining|bedroom|study|utility|shaft|entry', re.I)
KEEP = re.compile(remodel.KEEP_ROOMS + r'|(?:禁止|不(?:得|许|要|能)?|勿|别|不允许|不能)(?:跨房|互换|换区|换卧室|换房间|调换房间)'
                  r'|(?:仅|只)(?:在)?(?:原|本|同一?)房间|保留(?:原有|当前|现有|原)?(?:功能|房间用途|房间分配)')
TERMS = dict(bed='睡眠区|床|卧室', desk='书桌|书椅|办公|学习|书房',sofa='起居|会客|沙发|客厅',
             table='餐桌|餐椅|用餐|餐区|餐厅')


def _available(q,brief,text):
    surveyed=zoning.survey(q)
    rooms={}
    for room in q['rooms']:
        rid=room['id']
        name=room.get('name') or rid
        if (not surveyed[rid]['available'] or any(room.get(k) for k in ('fixed_use','function','usage','purpose'))
                or room.get('kind','space') not in ('space','room','flex','spare','multipurpose')
                or RESERVED.search(name) or pv._locked('(?:'+re.escape(name)+'|'+re.escape(rid)+')',text)):
            continue
        if name!=rid and not FLEX.search(name) and not re.fullmatch(r'(?:房间|空间|room)\s*\w+',name,re.I):
            continue
        rooms[rid]=room
    for p in q['placements']:
        if p['category'] in services.WET or any(p.get(k) for k in ('gas','plumbed','drain','water_supply')):
            rooms.pop(p.get('room_id'),None)
    for card in services._cards(q):
        if services._kind(card) in ('water','drain'):
            rooms.pop(card.get('room_id'),None)
    for req in [*q.get('planning_requirements',[]),*(brief.get('director_assignment') or {}).get('requirements',[])]:
        rooms.pop(req.get('room_id'),None)
    return rooms


def _assignments(brief,q):
    from design_director.day_repair import _bound
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    if (not (brief.get('base_audit') or {}).get('ready') or brief.get('_designer_receipt')
            or not pv._permitted(brief,text) or KEEP.search(text) or home_moves._FROZEN.search(text)
            or q['meta'].get('design_status') in ('selected_for_demo','user_approved')
            or q['meta'].get('unit')!='mm' or not 1<=len(q['placements'])<=60
            or q.get('unplaced_items') or q.get('unresolved_routes')
            or q.get('validation',{}).get('hard_conflicts')):
        return
    bound=_bound(brief,q)
    groups=[]
    seen=set()
    for rid,kind,anchor,group,_ in pv._groups(brief,q,text):
        ids=frozenset(p['id'] for p in group)
        if (ids in seen or ids.intersection(bound) or any(p.get('auto_room') is not True or
                p.get('solver_positioned') is not True or p.get('solver_room') is not True or
                p.get('fixed_room') or p.get('rotation_deg',0)%90 for p in group)):
            continue
        if pv._locked('(?:'+TERMS[kind]+')',text):
            continue
        if any(re.search('(?:仅|只)(?:允许|可|能)?(?:调整|移动|重排|改动|挪动)',line)
               and not re.search(TERMS[kind]+'|'+re.escape(rid),line)
               for line in re.split('[，。；,;\n]',text)):
            continue
        seen.add(ids)
        groups.append((rid,kind,anchor,group))
    if not groups:
        return
    rooms=_available(q,brief,text)
    groups=[g for g in groups if g[0] in rooms]
    for a,b in combinations(groups,2):
        if a[0]==b[0] or a[1]==b[1]:
            continue
        moves=[(a,b[0]),(b,a[0])]
        if _compatible(q,moves):
            yield moves,rooms
    # A spare zone can take a shared function. Never infer a spare room from a blank scan.
    occupied={p['room_id'] for p in q['placements']}
    for g in groups:
        if g[1]!='desk':
            continue
        for rid,room in rooms.items():
            if rid in occupied:
                continue
            if (not re.search('备用|多功能|机动|spare|flex',room.get('name',''),re.I)
                    and room.get('kind') not in ('spare','flex','multipurpose')
                    and not all(rid in (p.get('room_options') or []) for p in g[3])):
                continue
            if _compatible(q,[(g,rid)]):
                yield [(g,rid)],rooms


def _compatible(q,moves):
    """Evaluate separation and room preferences on the final assignment atomically."""
    edits={p['id']:rid for g,rid in moves for p in g[3]}
    trial=dict(q,placements=[dict(p,room_id=edits.get(p['id'],p['room_id'])) for p in q['placements']])
    # The partner being exchanged is no longer occupying its original room.
    for old,new in zip(q['placements'],trial['placements']):
        if old['id'] in edits:
            others=[p for p in trial['placements'] if p['id']!=old['id']]
            if not alternatives._allowed(dict(q,placements=others),old,new):
                return False
    roles=zoning._zones(trial['placements'],['study','elder'])
    for g,rid in moves:
        uses=roles.get(rid,[])
        sleep={'elder','child','sleep'}.intersection(uses)
        if (sleep and {'living','meal'}.intersection(uses)) or ('elder' in uses and 'study' in uses):
            return False
        if len(uses)!=len(set(uses)):
            return False
    def sleeping_rooms(layout):
        return len({p['room_id'] for p in layout['placements'] if p['category'] in pv.KINDS['bed']})
    return sleeping_rooms(trial)>=sleeping_rooms(q)


def _fit(q,group,room,fixed):
    """Rotate and translate the complete group, including every pullback footprint."""
    rid=room['id']
    poly=room['polygon']
    l,b,r,t=sp._bbox(poly)
    blocks=list(sp._obstacles(q,fixed))
    anchor=group[2]
    members=group[3]
    ctx=use_zone.prepare(q)
    probes=0
    offsets=(0,) if any(p.get('fixed_rotation') for p in members) else (0,90,180,270)
    for angle in offsets:
        moved={p['id']:dict(p,room_id=rid,origin_mm=list(sp._turn(*p['origin_mm'],angle)),
                            rotation_deg=(p.get('rotation_deg',0)+angle)%360) for p in members}
        x,y,u,v=sp._bbox([pt for p in moved.values() for pt in sp._footprint(p)])
        if u-x>r-l or v-y>t-b:
            continue
        centre_x,centre_y=(l+r-x-u)/2,(b+t-y-v)/2
        for dx,dy in ((centre_x,b-y),(centre_x,t-v),(l-x,centre_y),(r-u,centre_y),
                      (l-x,b-y),(r-u,b-y),(l-x,t-v),(r-u,t-v)):
            placed={i:dict(p,origin_mm=[round(p['origin_mm'][0]+dx,6),round(p['origin_mm'][1]+dy,6)])
                    for i,p in moved.items()}
            if not usability._clear(q,placed,poly,blocks):
                continue
            risks=sa.opening_risks(q,list(placed.values()))
            if {r['opening_id'] for r in risks}-{r['opening_id'] for r in q.get('opening_risks',[])}:
                continue
            lead=placed[anchor['id']]
            rule=usability.spec(lead)
            if rule:
                # An accompanying seat is part of the assembly. Full seat and route checks follow.
                trial=dict(q,placements=[*fixed,lead])
                sides=use_zone.inspect_item(trial,lead,rule,context=ctx)
                if not (all if rule['mode']=='all' else any)(not s['blockers'] for s in sides):
                    continue
                if probes>=8:
                    return
                probes+=1
                if usability._check(trial,lead,rule,ctx)['status']!='pass':
                    continue
            yield {i:{k:p[k] for k in ('origin_mm','rotation_deg','room_id')} for i,p in placed.items()}


def proposals(brief,q):
    """Bounded candidate edits only. Always run review.check on the complete candidate."""
    try:
        windows=avoidance._windows(q)
        count=0
        for moves,rooms in islice(_assignments(brief,q),MAX_PAIRS):
            ids={p['id'] for g,_ in moves for p in g[3]}
            fixed=[p for p in q['placements'] if p['id'] not in ids]
            choices=[list(islice(_fit(q,g,rooms[rid],fixed),1)) for g,rid in moves]
            for poses in product(*choices):
                edits={key:pose for batch in poses for key,pose in batch.items()}
                trial=avoidance._trial(q,edits)
                if not trial or lv.check_door_swing_collisions(trial) or avoidance._windows(trial).keys()-windows.keys():
                    continue
                title='、'.join(f"{pv.LABEL[g[1]]} {g[0]} → {rid}" for g,rid in moves)
                yield dict(kind='swap',title=title,edits=edits)
                count+=1
                if count>=LIMIT:
                    return
                break
    except ERRORS:
        return


def validate(brief,q,edits):
    """Confine the internal swap entry point to fresh, reproducible group assignments."""
    if not edits or not any(edits==p['edits'] for p in proposals(brief,q)):
        raise ValueError('跨房重排必须匹配当前草案允许的完整家具组及试排位置。')
