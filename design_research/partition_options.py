"""Read-only room relationships and evidence for a separate partition study.

Adjoining room faces and an explicit walkable connection are different facts.
Neither the adjacency graph nor the user's words can qualify a partition.
Only the existing, independently documented opening study can run a trial.
"""
from collections import defaultdict, deque
from itertools import islice
import math
import re

import geometry_reviewer as geo
import layout_validator as lv
import plan_reader
import space_planner as sp
from . import flex_program, partition_study as study, remodel, plan_variants
from .case_studies import WINDOW_SNAP_MM


_KEEP = re.compile('|'.join((remodel.NO_WALL,remodel.FREEZE,remodel.KEEP_ROOMS,
    r'(?:保留|维持|保持|沿用|锁定)(?:现有|原有|当前|所有|全部|原)?(?:现状|结构|户型|墙体|墙位|开口|门窗|通口)',
    r'(?:结构|户型|墙体|墙位|开口|门窗|通口)(?:保持|维持)?(?:原样|不动|不变|不改|保留|锁定)',
    remodel.NEG+remodel.GAP+r'(?:改结构|动结构|借用|借空间|借面积|拆改|动原墙|改动原结构|(?:开|打)(?:洞|孔)|(?:动|改)(?:原有|原)?(?:结构|门窗))',
    r'(?:只|仅)(?:做|需|看|要)?(?:检查|复核|软装|家具|分房|分区|摆位)')))
_EXCLUDED = re.compile(r'厨房|厨区|卫生间|主卫|次卫|公卫|客卫|阳台|露台|楼梯|设备|管井|湿区')
MAX_DETAILS = 5


def _restricted(brief,q,profile):
    info=brief.get('_remodel') or {}
    task=profile['text']
    if (_KEEP.search(task) or remodel.cancelled(brief) or info.get('wall_study') is False
            or info.get('keep_rooms') or info.get('frozen') or info.get('max_tier',2)<2
            or profile['frozen'] or profile['disabled']
            or (q.get('meta') or {}).get('design_status') in ('user_approved','approved','frozen')):
        return True
    constraints=q.get('constraints') or {}
    return (constraints.get('allow_wall_changes') is False
            or any(constraints.get(k) for k in ('no_demolition','retain_walls','retain_openings')))


def _authorized(records,q,profile,relations):
    """A later room lock applies to every record on the affected wall."""
    if not isinstance(records,list) or not records:
        return records
    if any(not isinstance(r,dict) or not isinstance(r.get('wall_id'),str) for r in records):
        return records  # let the independent study reject the entire malformed batch
    endpoints={oid:r['rooms'] for r in relations for oid in r['openings']}
    excluded=set()
    allowed={}
    for record in records:
        wall,opening=record['wall_id'],record.get('opening_id')
        if not isinstance(opening,str):
            continue
        targets='(?:'+re.escape(wall)+'|'+re.escape(opening)+')'
        if wall and opening and plan_variants._locked(targets,profile['text']):
            excluded.add(wall)
        for rid in endpoints.get(opening,()):
            if rid not in allowed:
                allowed[rid]=flex_program.permitted(profile,q,rid,'partition')
            if not allowed[rid]:
                excluded.add(wall)
    return [r for r in records if r['wall_id'] not in excluded]


def _faces(a,b,rooms):
    """Overlay parallel room edges facing opposite sides of a finite span.

    Use the existing drawing association tolerance only to identify a reveal.
    Require positive overlap and unique faces, not a pair of nearby corners.
    """
    length=math.dist(a,b)
    if length<=geo.SNAP:
        return {}
    along=lv._normalize(lv._sub(b,a))
    spans=[]
    cuts=set()
    for rid,room in rooms.items():
        edges=lv._polygon_edges(room['polygon'])
        winding=1 if sum(lv._cross(u,v) for u,v in edges)>0 else -1
        for u,v in edges:
            edge=lv._sub(v,u)
            if math.dist(u,v)<=geo.SNAP or abs(lv._cross(along,edge))>geo.SNAP:
                continue
            side=winding*(1 if lv._dot(edge,along)>0 else -1)
            offsets=[side*lv._cross(along,lv._sub(p,a)) for p in (u,v)]
            if min(offsets)<-geo.SNAP or max(offsets)>WINDOW_SNAP_MM:
                continue
            lo,hi=sorted(lv._dot(along,lv._sub(p,a)) for p in (u,v))
            lo,hi=max(lo,0),min(hi,length)
            if hi-lo>geo.SNAP:
                spans.append((side,rid,lo,hi))
                cuts.update((lo,hi))
    cuts=sorted(cuts)
    overlaps=defaultdict(float)
    for left,right in zip(cuts,cuts[1:]):
        mid=(left+right)/2
        sides={1:set(),-1:set()}
        for side,rid,lo,hi in spans:
            if lo<mid<hi:
                sides[side].add(rid)
        pair=sides[1]|sides[-1]
        if len(sides[1])==len(sides[-1])==1 and len(pair)==2:
            overlaps[tuple(sorted(pair))]+=right-left
    return overlaps


def _path(graph,a,b):
    """An interior graph chain describes connectivity, not walking clearance."""
    queue=deque([(a,[a],[])])
    seen={a}
    while queue:
        rid,rooms,openings=queue.popleft()
        if rid==b:
            return rooms,openings
        for other,oid in sorted(graph[rid]):
            if other not in seen:
                seen.add(other)
                queue.append((other,rooms+[other],openings+[oid]))
    return [],[]


def _relations(q,rooms):
    env=q['envelope']
    walls=defaultdict(set)
    links=defaultdict(list)
    graph=defaultdict(list)
    unresolved=[]
    for wall,a,b in geo.solid_segments(q):
        if (wall.get('action','retain')!='retain' or wall.get('interior') is False
                or any(wall.get(k) for k in ('exterior','is_exterior','is_external'))
                or wall.get('kind',wall.get('type')) in ('external','exterior','外墙')):
            continue
        for pair,overlap in _faces(a,b,rooms).items():
            if overlap>geo.SNAP:
                walls[pair].add(wall['id'])
    openings={o['id']:o for o in env.get('openings',[])}
    grouped=defaultdict(list)
    for c in q.get('connections',[]):
        grouped[c['opening_id']].append(c)
    for oid,rows in grouped.items():
        c=rows[0]
        a,b=c['from_room'],c['to_room']
        if 'outside' in (a,b) and len(rows)==1:
            continue
        op=openings.get(oid)
        if (len(rows)!=1 or a==b or a not in rooms or b not in rooms or not op
                or op.get('action','retain')!='retain' or not geo.walkable(op)):
            unresolved.append(oid)
            continue
        pair=tuple(sorted((a,b)))
        try:
            u,v=plan_reader._span(op)
        except study.ERRORS:
            unresolved.append(oid)
            continue
        if _faces(u,v,rooms).get(pair,0)<math.dist(u,v)-geo.SNAP:
            unresolved.append(oid)
            continue
        links[pair].append(oid)
        graph[a].append((b,oid))
        graph[b].append((a,oid))
    relations=[]
    for pair in sorted(walls.keys()|links.keys()):
        route,via=_path(graph,*pair)
        relations.append(dict(rooms=list(pair),walls=sorted(walls[pair]),
                              openings=sorted(links[pair]),via_rooms=route,via_openings=via))
    return relations,sorted(set(unresolved))


def _revision(brief,q):
    """A session's previous readiness flag is not proof for an edited copy."""
    audit=brief.get('base_audit') or {}
    rev=q.get('base_revision')
    source=(brief.get('parsed_layout') or {}).get('meta',{}).get('source_sha256')
    source=source or (brief.get('_scan') or {}).get('source_sha256')
    if (not rev or audit.get('ready') is False or audit.get('base_revision',rev)!=rev
            or source and source!=q.get('meta',{}).get('source_sha256')):
        return False
    checked=plan_reader.audit_base(q)
    return checked['ready'] and checked['base_revision']==rev


def _label(rooms,rid):
    name=rooms[rid].get('name')
    if not name or str(name).startswith('待定空间'):
        return rid
    return str(name)[:32]


def _row(title,status,detail,items=()):
    return dict(title=title,status=status,detail=detail,items=list(items))


def _context(q,rooms,relations,blocked,sharing):
    """Prefer pairs with an indirect connection or a reported use problem."""
    groups=flex_program.functions(q) if q.get('placements') else {}
    def label(i):
        name=_label(rooms,i)
        roles=groups.get(i,{})
        items=[term for k,term in (('desk','书桌'),('table','餐桌'),('sofa','沙发'),('bed','床')) if k in roles]
        return name+'（有'+'、'.join(items)+'）' if name==i and items else name

    def excluded(r):
        return any(rooms[i].get('kind') in study.EXCLUDED or _EXCLUDED.search(_label(rooms,i))
                   or study._locked(rooms[i]) for i in r['rooms'])

    def rank(r):
        uses=[set(groups.get(i,{})) for i in r['rooms']]
        complementary=all(uses) and uses[0]!=uses[1]
        return (excluded(r),not bool(blocked.intersection(r['rooms'])),not bool(r['walls']),
                not complementary,not all(uses),bool(r['openings']),not bool(r['via_rooms']),r['rooms'])
    for r in sorted(relations,key=rank):
        a,b=r['rooms']
        name='与'.join(label(i) for i in (a,b))
        chain=r['via_rooms']
        fields=[]
        if r['walls']:
            fields.append('两区边线分别对应墙段 '+'、'.join(r['walls'])+' 的两侧')
        if r['openings']:
            fields.append('图示直接联系 '+'、'.join(r['openings'])+'，实际通行条件待核')
        elif chain:
            fields.append('未见直接连接记录，图示经 '+'、'.join(chain[1:-1])+
                          ' 联系，涉及 '+'、'.join(r['via_openings']))
        else:
            fields.append('未核对到室内连接链，不能据此推定有通口')
        for rid in (a,b):
            if rid in blocked:
                fields.append(_label(rooms,rid)+'已有家具使用受阻，暂不计入可借用空间')
        if sharing and chain and not blocked.intersection((a,b)) and not excluded(r):
            for i,j in ((a,b),(b,a)):
                if 'bed' not in groups.get(i,{}) or not set(groups.get(j,{})).intersection(('desk','table')):
                    continue
                if all(flex_program.permitted(sharing,q,rid,'shared') for rid in (i,j)):
                    periods='用餐' if 'table' in groups[j] else '办公'
                    fields.append(f'如分时借用桌面，还需核对实际通行、{periods}和休息时段')
                    break
        yield _row(name+'的现状关系','unknown','。'.join(fields)+'。',
                   [*r['rooms'],*r['walls'],*r['via_openings']])


def _trial_rows(report,rooms):
    for trial in report.get('trials',[]):
        refs=[trial['wall_id']]
        if trial.get('opening_id'):
            refs.append(trial['opening_id'])
        pair=trial.get('rooms') or []
        title='与'.join(_label(rooms,i) for i in pair) or trial['wall_id']
        if trial['status']=='pass':
            detail=(f"现有通口 {refs[-1]} 图示跨度 {trial['before_mm']:g} mm，"
                    f"独立副本对照 {trial['after_mm']:g} mm，副本直行净宽 {trial['after_route_mm']:g} mm。"
                    '仅作概念比选，原方案和出图不变。')
            yield _row(title+'的既有通口对照','pass',detail,[*refs,*pair])
        else:
            yield _row(title+'的既有通口对照','risk',trial['reason']+'，保留原状。',refs)


def _review(brief,q):
    rooms={r['id']:r for r in q['rooms'] if sp._polygon(r.get('polygon'))}
    if len(rooms)<2 or len(rooms)!=len(q['rooms']):
        return dict(status='skipped',summary='缺少两个可对应的室内分区，未作跨区比较。',checks=[],relations=[])
    profile=flex_program.profile(brief)
    restricted=_restricted(brief,q,profile)
    valid=_revision(brief,q)
    relations,unresolved=_relations(q,rooms)
    direct=sum(len(r['openings']) for r in relations)
    paired=sum(bool(r['walls']) for r in relations)
    summary=f'图面对应 {paired} 对墙段两侧分区、{direct} 处室内连接。'
    checks=[]
    info=brief.get('_remodel') or {}
    evidence=info.get('evidence')
    if not restricted and valid and not unresolved and info.get('wall_study') is True and evidence:
        evidence=_authorized(evidence,q,profile,relations)
        restricted=not evidence
    status='unknown'
    if restricted:
        status='skipped'
        summary+='按委托保持原有墙体和通口，仅核对现状。'
    elif not valid or unresolved:
        summary+='底图版本或连接资料待核，保留现状。'
    elif (q.get('validation') or {}).get('hard_conflicts'):
        status='risk'
        summary+='原方案仍有硬性冲突，未比较隔墙方案。'
    elif info.get('wall_study') is True and isinstance(evidence,list) and evidence:
        report=study.study(q,evidence=evidence)
        checks.extend(_trial_rows(report,rooms))
        if checks:
            status='risk' if any(c['status']=='risk' for c in checks) else 'pass'
            summary+=f'仅在副本复核 {len(checks)} 处已有通口，未改变原图。'
        else:
            summary+='现有记录不足以比较通口，保留原状。'
            checks.append(_row('资料与现状对应','unknown','。'.join(report['reasons'][:2])
                               or '没有满足独立证据条件的现有通口。'))
    else:
        summary+='未取得本版可用的独立隔墙证据，保持原界。'
        checks.append(_row('跨区借用的依据','unknown',
                           '相邻不能证明可借用面积。需同版墙号、墙性与厚度来源、管线复核及既有通口与两侧连接记录。'))
    if not valid or unresolved:
        reason='底图版本或现状几何未通过独立复核。' if not valid else ''
        if unresolved:
            reason+='以下连接未能与两侧边线完整对应，未计入图示联通。'+'、'.join(unresolved[:8])+'。'
        checks.append(_row('底图与连接复核','unknown',reason,unresolved))
    blocked={c.get('room_id') for c in q.get('use_review',{}).get('checks',[]) if c.get('status')=='blocked'}
    reviewed={i for row in checks if row['status']=='pass' for i in row['items']}
    others=[r for r in relations if not reviewed.intersection(r['openings'])]
    sharing=profile if valid and not unresolved and not restricted and status!='risk' else None
    checks.extend(islice(_context(q,rooms,others,blocked,sharing),max(0,MAX_DETAILS-len(checks))))
    return dict(summary=summary,status=status,checks=checks,relations=relations,
                wall_pairs=paired,indoor_links=direct,unresolved=unresolved,revision_ok=valid)


def review(brief,q):
    """Return descriptive evidence only. No coordinates or revised geometry."""
    try:
        return _review(brief,q)
    except study.ERRORS:
        return dict(summary='房间、墙段或连接资料不完整，保留现状。',status='unknown',
                    checks=[],relations=[])
