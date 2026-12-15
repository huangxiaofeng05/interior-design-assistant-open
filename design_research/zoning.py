"""Compare residential functions using existing rooms, assigned objects and confirmed constraints."""
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import combinations, product
import math
import re

import layout_validator as lv
import space_planner as sp
import space_assignment as sa
from spatial_workflow import alternative_key
from .case_studies import DESK, ERRORS, windows
from .space_options import BED, SOFA, _locks, _validated

NAMES={'living':'起居','meal':'用餐','sleep':'睡眠','desk':'工作位',
       'elder':'长辈床位','child':'孩子床位','study':'孩子学习位'}
FOCUS={'elder':'长辈少走路','study':'孩子在房内学习','work':'工作与会客分区',
       'apart':'客餐分区','together':'客餐集中','quiet':'减少睡眠区穿行','daylight':'比较床桌邻窗线索'}
BLOCKED={'corridor','passage','circulation','kitchen','bathroom','toilet','wet','balcony',
         'shaft','stairs','utility','storage','terrace','entry','equipment','garage'}
MAX_MAPS=2800
MAX_FITS=24
MAX_REVIEWS=8


def preferences(brief,creative=False,*,only_explicit=False):
    text='。'.join([*reversed(brief.get('feedback_constraints',[])),brief.get('text','')])
    if not (brief.get('base_audit') or {}).get('ready'):
        return
    if re.search(r'(?:不|禁止|无需|别|勿)[^，。；,;\n]{0,6}(?:分房|重分|调整分区|改动分区|改变房间|换房|改分区|功能重组)|(?:房间用途|分区|房间分配|功能布局)(?:不变|固定|保持原样)|保留原分区|只(?:出|做|要)一套',text):
        return
    rules={
        'elder':r'(?:老人|长辈|老人房|祖父母|爷爷|奶奶|外公|外婆).{0,12}(?:少走|近入口|靠近入口|离入户近|就近|短动线|靠近入户)',
        'study':r'(?:孩子|儿童|小孩).{0,12}(?:自己房间|房内|卧室|房中|房里).{0,8}(?:书桌|学习|写作业|读书)|儿童房.{0,8}(?:书桌|学习|写作业)',
        'work':r'居家办公|远程办公|办公与会客分开|工作与会客分开|独立书房|视频会议',
        'apart':r'客餐(?:厅)?(?:分开|分区|分离)|客厅和餐厅分开',
        'together':r'客餐(?:厅)?(?:一体|合并|集中|相连)|客厅和餐厅一起|经常会客|常有客人',
        'quiet':r'动静分区|卧室安静|卧室隐私|减少穿行'}
    clauses=re.split('[，。；,;！\n]',text)
    targets=[]
    for clause in clauses:
        if re.search('不用|不要|不需要|无需|禁止|不考虑|没有|不想',clause):
            continue
        targets.extend(k for k,pat in rules.items() if re.search(pat,clause))
    if creative:
        targets=targets or ['work','quiet']
        if not re.search('客餐|客厅和餐厅|餐厅和客厅|保留餐区|餐桌不动',text):
            targets.extend(['apart','together'])
    if only_explicit:
        return list(dict.fromkeys(targets))
    if not targets and not re.search('自动分房|房间分配|分配房间|功能分区|空间重组|重新分区|空间分区|户型改造|三代同住|分房方案|功能重组',text):
        return
    return list(dict.fromkeys(targets)) or ['work','together','quiet']


def structure(layout):
    groups={'protected':[],'partition':[],'unknown':[]}
    for wall in layout['envelope'].get('walls',[]):
        status=wall.get('status')
        kind=wall.get('kind',wall.get('type'))
        if wall.get('is_load_bearing') is True:
            key='protected'
        elif (wall.get('is_load_bearing') is False and status in ('verified','confirmed','surveyed')
              and kind in ('partition','隔墙','非承重隔墙') and wall.get('source_ref')):
            key='partition'
        else:
            key='unknown'
        groups[key].append(wall['id'])
    return groups


def survey(layout):
    spans,graph=sa._network(layout)
    light=windows(layout)
    out={}
    for r in layout['rooms']:
        rid=r['id']
        chain=sa._chain(graph,'outside',rid)
        centres=[sa._center(spans[op]) for op in (chain or [])]
        kind=str(r.get('kind','')).lower()
        excluded=(not chain or kind in BLOCKED or r.get('fixed') or r.get('locked') or
                  re.search('卫生间|洗手间|厨房|阳台|设备|楼梯|管井|过道|走廊|通行区|过渡区|储物间',str(r.get('name',''))))
        out[rid]=dict(area=round(lv.polygon_area(r['polygon'])/1e6,2),degree=len(graph[rid]),
                      windows=[w[0] for w in light.get(rid,[])],via=chain or [],
                      approach=round(sum(math.dist(a,b) for a,b in zip(centres,centres[1:]))) if chain else None,
                      available=not bool(excluded),assumed=r.get('status')=='design_assumption')
    return out


def prepare(brief,task,payload,creative=False):
    targets=preferences(brief,creative)
    if not targets:
        return task,payload,None
    try:
        base=brief['parsed_layout']
        rooms=survey(base)
        walls=structure(base)
        info=dict(targets=targets,rooms=rooms,walls=walls,checks=0,fits=0,reviews=0,notes=[])
        if creative:
            info['creative']=True
    except ERRORS:
        return task,payload,None
    # One layout can seed several arrangements. Existing mandatory constraints always win.
    task='根据任务书和调研资料，先生成一套完整的基础分区，也可提交确有不同功能分区的备选。\n'+task.partition('\n')[2]
    task+="""
按 zoning 中的目标分配空间。rooms 仅为候选分区，available 表示可继续试算，不能据此断言房间用途。
只对可换房间的物件使用 auto_room:true，省略 room_id 和原点。整套餐桌椅共用 group_id。
已有房间限制用 room_options 列明，固定房间必须写 room_id。按明确需求分室的床位用 separate_rooms。
有原话支持时标记长辈床 resident:elder，儿童床和孩子学习桌 resident:child。不凭尺寸推断家庭身份。
从外部入口到可换房床位的通行任务使用 from_room:outside 与 to_item_room，保留用户净宽要求。
保留所有现状墙、门窗和湿区。分区建议需写明使用代价，不把窗段、洞口或家具当作独立房间的证明。"""
    clean=dict(targets=[FOCUS[t] for t in targets],rooms=rooms,wall_counts={k:len(v) for k,v in walls.items()})
    return task,dict(payload,zoning=clean),info


def _role(item,targets):
    c=item['category']
    who=item.get('resident')
    if c in BED:
        if who=='elder' and 'elder' in targets:
            return 'elder'
        return 'child' if who=='child' and 'study' in targets else 'sleep'
    if c in DESK:
        return 'study' if who=='child' and 'study' in targets else 'desk'
    if c in SOFA:
        return 'living'
    if c in sp._TABLE:
        return 'meal'


def _zones(placements,targets,changes=None):
    rooms=defaultdict(list)
    for p in placements:
        role=_role(p,targets)
        rid=(changes or {}).get(p['id'],p.get('room_id'))
        if role and rid:
            rooms[rid].append(role)
    return {rid:sorted(roles) for rid,roles in sorted(rooms.items())}


def _signature(zones):
    return tuple((k,tuple(v)) for k,v in zones.items())


def _room_for_use(item,room):
    """Discard placements where even the room's bounding box cannot hold a bed and its use side."""
    if item['category'] not in BED:
        return True
    from design_director.usability import spec
    rule=spec(item)
    if not rule or not rule.get('depth_mm'):
        return True
    w,h=item['size_mm']['width'],item['size_mm']['depth']
    l,b,r,t=room['box']
    extra=rule['depth_mm']+(rule.get('extension_mm') or 0)
    for side in rule['sides']:
        a,c=(w+extra,h) if side.endswith('x') else (w,h+extra)
        if (a<=r-l and c<=t-b) or (c<=r-l and a<=t-b):
            return True
    return False


def _features(zones,data):
    def loc(*roles):
        return {k for k,v in zones.items() if set(v).intersection(roles)}
    elder=loc('elder')
    sleep=loc('elder','child','sleep')
    living,dining=loc('living'),loc('meal')
    desk=loc('desk')
    child,study=loc('child'),loc('study')
    # For ordering only. Actual routes and at-use access are checked separately.
    values={}
    if elder and all(data[r]['approach'] is not None for r in elder):
        values['elder']=-max(data[r]['approach'] for r in elder)
    if study and child:
        values['study']=int(study<=child)
    if desk:
        values['work']=sum(4*int(r not in living|dining|sleep)+int(bool(data[r]['windows']))
                           -min(2,max(0,data[r]['degree']-1)) for r in desk)
    if living and dining:
        values['apart']=int(not (living & dining))
        values['together']=int(living==dining)
    if sleep:
        values['quiet']=-sum(max(0,data[r]['degree']-1) for r in sleep)
    return values


def _eligible_groups(brief,base,raw,info):
    items=base['placements']
    locked=_locks(brief,raw)
    locked.update(card.get('object_id') for _,card in base.get('cards',[]))
    for route in base.get('circulation',[]):
        if route.get('fixed'):
            locked.add(route.get('to_item_room'))
    for seed in raw:
        if not isinstance(seed,dict):
            continue
        for route in seed.get('circulation') or []:
            if route.get('fixed') or route.get('polyline') or route.get('end_mm') or route.get('to_room'):
                locked.add(route.get('to_item_room'))
        for p in seed.get('placements') or []:
            if p.get('room_id') or p.get('auto_room') is not True:
                locked.add(p.get('id'))
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    by_group=defaultdict(list)
    for p in items:
        by_group[(bool(p.get('group_id')),p.get('group_id') or p['id'])].append(p)
    rooms=sa._room_info(base)
    groups=[]
    for group in by_group.values():
        here=group[0]['room_id']
        if not info['rooms'][here]['available']:
            continue
        if any(p.get('auto_room') is not True or p.get('movable') is False or p.get('fixed') or
               p.get('zone_id') or p.get('joinery') or p.get('room_id')!=here or p['id'] in locked
               for p in group):
            continue
        table,seats=sp._dining(group)
        if not (table and all((p.get('pullback_mm') or 0)>0 for p in seats)) and not (
                len(group)==1 and group[0]['category'] in BED|SOFA|DESK):
            continue
        role=_role(table or group[0],info['targets'])
        term={'meal':'餐厅|餐区|餐组','living':'起居区|客厅','sleep':'卧室','elder':'长辈房|老人房',
              'child':'儿童房|孩子房','desk':'办公区|书房|书桌','study':'学习区|学习桌|书桌'}[role]
        if re.search('(?:保留|固定|不动|不换|不移动)(?:原有|现有)?(?:'+term+')|(?:'+term+').{0,4}(?:不换|固定|不动|不变)',text):
            continue
        if any(req.get('room_id')==here for req in base.get('planning_requirements',[])):
            continue
        movable=[dict(p,room_id=None) for p in group]
        choices=[k for k in sa._eligible(movable,rooms) if k!=here and info['rooms'][k]['available']
                 and all(_room_for_use(p,rooms[k]) for p in group)]
        if choices:
            groups.append((group,choices))
    return groups,rooms


def _patterns(base,groups,info):
    targets=info['targets']
    items=base['placements']
    original=_zones(items,targets)
    data=info['rooms']
    old=_features(original,data)
    # Rank projected room assignments by window candidates only. The final
    # household check independently verifies whether those are exterior spans.
    def near_windows(changes):
        return sum(bool(data[changes.get(p['id'],p['room_id'])]['windows']) for p in items
                   if p['category'] in BED|DESK)
    if 'daylight' in targets:
        old['daylight']=near_windows({})
    sleep={'elder','sleep','child'}
    original_beds=sum(bool(sleep.intersection(v)) for v in original.values())
    kept={}
    for count in (1,2,3):
        for subset in combinations(groups,count):
            for locations in product(*(choices for _,choices in subset)):
                if info['checks']>=MAX_MAPS:
                    return list(kept.values())
                info['checks']+=1
                changes={p['id']:r for (members,_),r in zip(subset,locations) for p in members}
                occupied=defaultdict(float)
                separate=set()
                for p in items:
                    room=changes.get(p['id'],p['room_id'])
                    occupied[room]+=sa._area(p)
                    tag=p.get('separate_rooms')
                    if tag and (tag,room) in separate:
                        break
                    if tag:
                        separate.add((tag,room))
                else:
                    if any(area>data[k]['area']*1e6+5000 for k,area in occupied.items()):
                        continue
                    zones=_zones(items,targets,changes)
                    if (zones==original or sum(bool(sleep.intersection(v)) for v in zones.values())<original_beds
                            or any('study' in v and 'elder' in v for v in zones.values())
                            or any(sleep.intersection(v) and {'meal','living'}.intersection(v) for v in zones.values())):
                        continue
                    features=_features(zones,data)
                    if 'daylight' in targets:
                        features['daylight']=near_windows(changes)
                    gains=[key for key in targets if key in old and features.get(key,-math.inf)>old[key]]
                    if not gains:
                        continue
                    # No sacrificing an already satisfied family request to create variation.
                    if any(features.get(k,-math.inf)<old[k] for k in ('study','elder','work') if k in old):
                        continue
                    signature=_signature(zones)
                    pieces=[(members,r) for (members,_),r in zip(subset,locations)]
                    key=(len(gains),int('study' in gains),features.get('work',0),sum(bool(data[k]['windows']) for k,v in zones.items()
                         if 'child' in v and 'study' in v),sum(bool(data[k]['windows']) for k,v in zones.items()
                         if sleep.intersection(v)),sum(data[k]['area'] for k,v in zones.items() if 'living' in v),
                         -len(changes),features.get('elder',0))
                    if signature not in kept or key>kept[signature][0]:
                        kept[signature]=(key,signature,gains,pieces)
    return list(kept.values())


def _arrange(base,pieces,rooms,focus):
    out=deepcopy(base)
    for k in ('validation','use_review','scene_review'):
        out.pop(k,None)
    moved={p['id'] for group,_ in pieces for p in group}
    occupied=[p for p in out['placements'] if p['id'] not in moved]
    routes=out.get('circulation',[])
    affected=[r for r in routes if r.get('to_item_room') in moved]
    for r in affected:
        if r.get('fixed') or not r.get('from_room'):
            return
        for name in ('polyline','via_openings','to_room','end_mm'):
            r.pop(name,None)
    for group,rid in sorted(pieces,key=lambda pair:-sum(sa._area(p) for p in pair[0])):
        batch=[]
        for p in group:
            member=dict(p,origin_mm=None,room_id=rid)
            member.pop('preferred_center_mm',None)
            if not p.get('fixed_rotation'):
                member.pop('rotation_deg',None)
            batch.append(member)
        proposal=sa._locate(out,batch,rid,rooms[rid],occupied,0)
        if not proposal:
            return
        if any(p.get('fixed_rotation') and next(q for q in proposal if q['id']==p['id'])['rotation_deg']%360
               !=p.get('rotation_deg',0)%360 for p in group):
            return
        occupied.extend(proposal)
    by_id={p['id']:p for p in occupied}
    out['placements']=[by_id[p['id']] for p in out['placements']]
    sp._check_routes(out)
    if out.get('unresolved_routes'):
        return
    sp.refresh_advice(out)
    out['concept']='比较'+FOCUS[focus]+'。保留现状结构，按新分区复核家具、通行与实际用途。'
    out['design_basis']['concept']=out['concept']
    lv.validate_contract(out)
    return out


def _route_lengths(layout):
    lengths={}
    for r in layout.get('circulation',[]):
        pts=r.get('polyline') or []
        if r.get('from_room')=='outside' and r.get('to_item_room') and len(pts)>1 and not sa.route_evidence(layout,r):
            lengths[r['to_item_room']]=round(sum(math.dist(a,b) for a,b in zip(pts,pts[1:])))
    return lengths


def _usable(base,candidate):
    """Run the same access check as review. Do not pre-commit the reviewer's adjustments."""
    from design_director import usability
    original={p['id']:p.get('room_id') for p in base['placements']}
    changed={p['room_id'] for p in candidate['placements'] if original[p['id']]!=p['room_id']}
    checked=usability.run(candidate)
    report=checked.get('use_review') or {}
    if usability.conflicts(report):
        return False
    if any(c['room_id'] in changed and c['status']!='pass' for c in report.get('checks',[])):
        return False
    return not report.get('moves') or _validated(checked) is not None


def offer(brief,options,raw,info):
    """Retain all submitted options. Supply up to two substantively different assignments."""
    if not info:
        return
    targets=info['targets']
    notes=info['notes']
    try:
        if len(options)>=3:
            notes.append('已有三套候选，仅比较实际功能分区。')
            return
        base=next((c for c in options if c.get('placements') and not c.get('unplaced_items')
                   and not c.get('unresolved_routes') and len(c['placements'])<=60 and _validated(c)),None)
        if not base:
            notes.append('待原方案落位并通过几何检查后，再尝试分房。')
            return
        groups,rooms=_eligible_groups(brief,base,raw,info)
        if not groups:
            notes.append('没有可换房且符合房间限制的家具或整组餐桌椅。')
            return
        patterns=_patterns(base,groups,info)
        if info.get('creative'):
            from .concepts import _relations
            kinds={_relations(c)[0] for c in options}
        seen={_signature(_zones(c.get('placements',[]),targets)) for c in options}
        keys={alternative_key(c) for c in options}
        attempted=set()
        served=set()
        old_len=_route_lengths(base)
        elder={p['id'] for p in base['placements'] if _role(p,targets)=='elder'}
        # Round robin avoids exhausting the fitting budget on one household preference.
        queues=[[v for v in sorted(patterns,key=lambda v:v[0],reverse=True) if focus in v[2]]
                for focus in targets]
        if info.get('creative'):
            # Test the office independently before combining it with a dining room move.
            for focus,queue in zip(targets,queues):
                if focus in ('work','study'):
                    queue.sort(key=lambda v:len(v[3]))
        while any(queues) and len(options)<3 and info['fits']<MAX_FITS and info['reviews']<MAX_REVIEWS:
            for focus,queue in zip(targets,queues):
                if len(options)>=3 or info['fits']>=MAX_FITS or info['reviews']>=MAX_REVIEWS:
                    break
                if focus in served and any(k not in served and q for k,q in zip(targets,queues)):
                    continue
                while queue and (queue[0][1] in seen or queue[0][1] in attempted):
                    queue.pop(0)
                if not queue:
                    continue
                _,signature,gains,pieces=queue.pop(0)
                attempted.add(signature)
                info['fits']+=1
                candidate=_arrange(base,pieces,rooms,focus)
                if not candidate or alternative_key(candidate) in keys:
                    continue
                if info.get('creative') and _relations(candidate)[0] in kinds:
                    continue
                if 'elder' in gains:
                    new_len=_route_lengths(candidate)
                    if not elder or not all(i in old_len and i in new_len for i in elder):
                        continue
                    if max(new_len[i] for i in elder)>=max(old_len[i] for i in elder):
                        continue
                info['reviews']+=1
                if not _validated(candidate) or not _usable(base,candidate):
                    continue
                options.append(candidate)
                if info.get('creative'):
                    kinds.add(_relations(candidate)[0])
                served.update(gains)
                seen.add(signature)
                keys.add(alternative_key(candidate))
        if info['checks']>=MAX_MAPS or info['fits']>=MAX_FITS or info['reviews']>=MAX_REVIEWS:
            notes.append('达到本轮搜索上限，仅比较已核查的分区。')
        if len(options)==1:
            notes.append('未找到通过现有几何与通行检查且有目标改善的不同分区。')
    except ERRORS as exc:
        notes.append('分区资料不完整，保留已生成的方案。'+type(exc).__name__)


def summary(info,layouts,chosen=None):
    """Derive every statement from the current placements, including after a repair."""
    rows=[]
    targets=info['targets']
    for c in layouts:
        cid=c.get('meta',{}).get('candidate_id')
        try:
            data=survey(c)
            items=c.get('placements',[])
            zones=_zones(items,targets)
            lengths=_route_lengths(c)
            functions=[dict(room=rid,uses=[NAMES[r] for r in roles],**data[rid]) for rid,roles in zones.items()]
            beds=[p for p in items if _role(p,targets)=='elder']
            paths=[dict(item=p['id'],room=p['room_id'],mm=lengths.get(p['id'])) for p in beds]
            notes=[]
            if c.get('validation',{}).get('hard_conflicts'):
                notes.append('存在未解决的硬冲突，仅供修改。')
            features=_features(zones,data)
            if 'elder' in targets and not paths:
                notes.append('长辈床位未绑定，无法比较入户距离。')
            if 'study' in targets:
                notes.append({1:'孩子床与学习桌同区。',0:'孩子床与学习桌分区。'}.get(features.get('study'),'孩子床或学习桌未绑定。'))
            if 'work' in targets:
                for rid,roles in zones.items():
                    if 'desk' in roles:
                        adjacent={'meal','living','sleep','child','elder'} & set(roles)
                        notes.append(rid+(' 工作位与其他活动同区。' if adjacent else ' 工作位单独分区，围合与隔音待核。'))
                        if data[rid]['degree']>1:
                            notes.append(rid+' 工作区连接多个开口，复核穿行干扰。')
            if 'apart' in features:
                notes.append('客餐分区。' if features['apart'] else '客餐同区。')
            for rid,roles in zones.items():
                if {'sleep','elder','child'} & set(roles):
                    if not data[rid]['windows']:
                        notes.append(rid+' 睡眠区未匹配到邻窗，需核实。')
                    if data[rid]['degree']>1:
                        notes.append(rid+' 睡眠区连接多个开口，复核穿行。')
            if c.get('opening_risks'):
                notes.append('复核洞口 '+'、'.join(r['opening_id'] for r in c['opening_risks'])+' 的通行。')
            stats=(c.get('use_review') or {}).get('after') or {}
            usage=f"使用侧通过 {stats['passed']}/{stats['total']}" if stats.get('total') else ''
            rows.append(dict(candidate=cid,selected=chosen==cid,functions=functions,paths=paths,notes=notes,usage=usage))
        except ERRORS:
            rows.append(dict(candidate=cid,selected=chosen==cid,functions=[],paths=[],notes=['分区资料不完整，需复核。']))
    return dict(targets=[FOCUS[k] for k in targets],rows=rows,checks=info['checks'],fits=info['fits'],
                reviews=info['reviews'],notes=info['notes'],walls=info['walls'])
