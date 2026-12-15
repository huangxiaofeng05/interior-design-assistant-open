"""Size choices for a measured wardrobe-to-bed deficit. No implicit catalogue.

Accept local width × depth in mm from brief.size_options[item_id] (list of
size dicts), a standalone 备选规格 B1 2000×1450 mm clause, or a continuous
min_width_mm / min_depth_mm in placement.flexibility. Discrete choices take
precedence. Recompute proposals against the same draft before full review.
"""
import math
import re

import space_planner as sp
from house_bridge import avoidance
from . import day_scenes, home_moves, plan_variants, wall_options
from .case_studies import ERRORS

LIMIT=6
_OPTION=re.compile(r'备选规格\s*([\w-]+)\s+(\d+(?:\.\d+)?)\s*[×xX*]\s*(\d+(?:\.\d+)?)\s*(?:毫米|mm)',re.I)
_REVOKE=re.compile(r'(?:撤销|取消|删除|清除)备选规格\s*([\w-]+)',re.I)
_DENY=re.compile(r'(?:不|别|勿|禁止|无需|取消)(?:允许|能|可|要|得|许)?(?:自动)?(?:选型|缩小|缩减|变更尺寸|改尺寸|调整尺寸|更换规格|换规格|换尺寸|改规格|改小|改动家具)|'
                 r'(?:尺寸|规格)(?:固定|不变|不动|不改|锁定)|保留原(?:有)?(?:尺寸|规格)|(?:只|仅)调(?:整)?(?:摆位|位置)|'
                 r'撤销(?:备选规格|选型)|(?:不得|不许|不允许|不要|禁止)(?:减小|变小|改变|调整|修改|缩小).{0,6}(?:尺寸|规格|床|柜)')


def _catalog(brief):
    table=dict(brief.get('size_options') or {})
    other=[]
    for text in [brief.get('text',''),*brief.get('feedback_constraints',[])]:
        for line in re.split(r'[，,。；;\n]',text):
            entry=_OPTION.fullmatch(line.strip())
            if entry:
                name,w,d=entry.groups()
                table[name]=[*table.get(name,[]),dict(width=float(w),depth=float(d))]
            elif revoke:=_REVOKE.fullmatch(line.strip()):
                # Empty list suppresses any continuous alternatives too.
                table[revoke.group(1)]=[]
            else:
                other.append(line)
    return table,other


def _required(q,brief,p):
    for req in [*q.get('planning_requirements',[]),*(brief.get('director_assignment') or {}).get('requirements',[])]:
        if req.get('priority','must')!='must':
            continue
        if req.get('room_id') and req['room_id']!=p['room_id']:
            continue
        ref=req.get('object_id') or req.get('item_id')
        if ref and ref!=p['id']:
            continue
        if ref or req.get('category')==p['category'] or req.get('id') in (p.get('requirement_id'),p['id']):
            yield req


def _eligible(brief,q,text):
    return ((brief.get('base_audit') or {}).get('ready') and not brief.get('_designer_receipt')
            and plan_variants._permitted(brief,text) and not home_moves._FROZEN.search(text)
            and not _DENY.search(text) and q['meta'].get('unit')=='mm'
            and q['meta'].get('design_status') not in ('selected_for_demo','user_approved')
            and 0<len(q.get('placements',[]))<=60 and not q.get('unresolved_routes')
            and not q.get('unplaced_items') and not q.get('validation',{}).get('hard_conflicts'))


def _sizes(brief,q,p,axis,gap,catalog,clauses):
    """Only thin a bed across its short side or reduce cabinet depth."""
    fx=p.get('flexibility') or {}
    name='width' if axis==0 else 'depth'
    other='depth' if axis==0 else 'width'
    base=p['size_mm']
    if p['category'] in plan_variants.KINDS['bed'] and base[name]>=base[other]:
        return
    minimum='min_'+name+'_mm'
    limits=[p,fx,*_required(q,brief,p)]
    evidence=list(clauses)
    for req in limits[2:]:
        evidence.extend(req.get(k,'') for k in ('source','text','acceptance'))
    label='床' if p['category'] in plan_variants.KINDS['bed'] else '衣柜|柜体|衣橱'
    # Unparsed measurements in the original assignment take precedence.
    for line in evidence:
        if not line or _OPTION.fullmatch(line.strip()):
            continue
        if (re.search(label+'|'+re.escape(p['id']),line,re.I)
                and re.search(r'\d\s*(?:[×xX*]|mm|cm|m(?![a-z])|米|公分)|(?:[宽长深]|不少于|至少|不低于)\s*\d{2,}|[一二三四五六七八九十]米',line,re.I)):
            return
    if any(x.get('fixed_size') or x.get('size_locked') or x.get('resizable') is False for x in limits):
        return
    for req in limits[2:]:
        if req.get('size_mm') or req.get(name+'_mm'):
            return
    def allowed(size):
        if any(not sp._number(size[k]) or size[k]<=0 for k in ('width','depth')):
            return False
        for field in ('width','depth'):
            for row in limits:
                for bound in ('min','max'):
                    values=(row.get(f'{bound}_{field}_mm'),(row.get(f'{bound}_size_mm') or {}).get(field))
                    for val in values:
                        if val is not None and (not sp._number(val) or val<=0 or
                                (size[field]<val if bound=='min' else size[field]>val)):
                            return False
        return size[name]<base[name] and size[other]==base[other]

    if p['id'] in catalog:
        entries=catalog[p['id']]
        if not isinstance(entries,list):
            return
        for spec in entries[:32]:
            if (not isinstance(spec,dict) or not {'width','depth'}<=spec.keys()
                    or set(spec)-{'width','depth','height'}
                    or ('height' in spec and spec['height']!=base.get('height'))):
                continue
            new=dict(base,width=spec['width'],depth=spec['depth'])
            if allowed(new):
                yield new,'任务书所列备选规格'
    elif minimum in fx:
        floor=fx[minimum]
        if sp._number(floor) and 0<floor<base[name]:
            # The deficit is displayed to 0.1 mm. Round the change up to whole mm.
            value=max(floor,base[name]-math.ceil(gap))
            new=dict(base,**{name:value})
            if allowed(new):
                yield new,f'清单允许局部{"宽" if axis==0 else "深"}度最小 {floor:g} mm，按净距缺口试算'


def _edits(p,group,direction,size,delta):
    # direction points out of the face being trimmed. Keep its opposite face fixed.
    local=sp._turn(*direction,-p.get('rotation_deg',0))
    shift=delta if min(local)<0 else 0
    def pose(item,amount,dims):
        xy=[round(a-amount*u,6) for a,u in zip(item['origin_mm'],direction)]
        return dict(origin_mm=xy,size_mm=dict(dims))
    edits={p['id']:pose(p,shift,size)}
    along=0 if direction[0] else 1
    near=home_moves._span(home_moves._box(p),along,direction[along])[1]
    for v in group:
        if v is not p and home_moves._span(home_moves._box(v),along,direction[along])[0]>=near:
            edits[v['id']]=pose(v,delta,v['size_mm'])
    return edits


def _options(brief,q):
    catalog,clauses=_catalog(brief)
    text='。'.join(clauses)
    if not _eligible(brief,q,text):
        return
    from design_director.day_repair import _bound
    fixed=_bound(brief,q)
    rooms={r['id']:r for r in q['rooms']}
    items={p['id']:p for p in q['placements']}
    if len(items)!=len(q['placements']):
        return
    beds={p['id']:group for _,kind,p,group,_ in plan_variants._groups(brief,q,text) if kind=='bed'}
    windows=avoidance._windows(q)
    for check in day_scenes._night(q,items,rooms):
        axis=check.get('axis')
        if check.get('status')!='risk' or axis not in ([1,0],[-1,0],[0,1],[0,-1]):
            continue
        cabinet,bed=check['items']
        for ident,kind,group,direction in ((bed,'bed',beds.get(bed),[-x for x in axis]),
                                           (cabinet,'cabinet',[items[cabinet]],axis)):
            p=items[ident]
            room=rooms[p['room_id']]
            if (not group or p.get('group_id') or any(v.get('fixed_size') for v in group)
                    or wall_options._locked(text,room,kind,group,fixed)):
                continue
            local=sp._turn(*direction,-p.get('rotation_deg',0))
            dim=0 if local[0] else 1
            name=('width','depth')[dim]
            found=set()
            choices=list(_sizes(brief,q,p,dim,check['gap_mm'],catalog,clauses))
            # Prefer the smallest sufficient reduction, then the best partial gain.
            def rank(pair):
                reduction=p['size_mm'][name]-pair[0][name]
                return max(0,check['gap_mm']-reduction),reduction
            for size,source in sorted(choices,key=rank):
                reduction=p['size_mm'][name]-size[name]
                if reduction in found:
                    continue
                found.add(reduction)
                edits=_edits(p,group,direction,size,reduction)
                if home_moves._screen(q,edits,windows):
                    noun='床' if kind=='bed' else '衣柜'
                    title=f"{room.get('name') or room['id']}{noun} {ident} 试换 {size['width']:g}×{size['depth']:g} mm"
                    yield dict(title=title,edits=edits,source=source,check=check)


def proposals(brief,q):
    """Suggest detached edits only. The caller must perform full route and use checks."""
    try:
        for i,row in enumerate(_options(brief,q)):
            if i>=LIMIT:
                break
            yield row
    except ERRORS:
        return


def validate(brief,q,edits):
    valid=(isinstance(edits,dict) and edits and
           all(isinstance(v,dict) and sp._point(v.get('origin_mm')) and isinstance(v.get('size_mm'),dict)
               and all(sp._number(v['size_mm'].get(k)) for k in ('width','depth')) for v in edits.values()))
    if not valid or not any(row['edits']==edits for row in proposals(brief,q)):
        raise ValueError('规格、床头柜联动或尺寸依据与本版候选不一致，保留原尺寸。')


def summary(brief,q):
    try:
        catalog,_=_catalog(brief)
        if not catalog and not any(p.get('flexibility') for p in q.get('placements',[])):
            return '未提供可选规格或尺寸下限，保留原尺寸。'
    except ERRORS:
        return '规格清单格式待核，保留原尺寸。'
    count=sum(1 for _ in proposals(brief,q))
    if count:
        return f'依据任务书或家具清单生成 {count} 组规格，需复核动线和使用条件。'
    return '未找到同时符合尺寸授权、锁定条件和柜床净距目标的备选规格，保留原尺寸。'
