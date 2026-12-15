"""Bind cabinet studies to one reviewed plan. Trial positions stay outside production input."""
from copy import deepcopy
from itertools import combinations
import json
import math
import re

import layout_validator as lv
import space_planner as sp
import use_zone
from design_director import usability
from . import storage_fit

REQUEST=(r'全屋定制|定制柜(?:体|深化|设计|立面)?|柜体(?:立面|分格|内部|节点|深化|剖面)|'
         r'柜(?:体)?(?:的|及局部|正面|内部)?(?:立面|正面图|剖面|分格|内部结构|节点)|'
         r'(?:衣|书|鞋|餐边|储物|转角|玄关|台盆|浴室|厨房|橱)柜(?:立面|分格|内部|组合|节点|深化|剖面|设计)|'
         r'转角柜|厨房设备联动|厨卫深化|干湿分(?:区|离)|(?:深化|细化|设计)(?:定制柜|柜体|衣柜|橱柜|收纳柜)')
PREFS=('长挂','短挂','叠放','被褥','书籍','鞋履','餐具','储物')
TOOL='cad_draw_cabinet_elev'


def request(brief, *, automatic=False):
    lines=[*reversed(brief.get('feedback_constraints',[])),brief.get('text','')]
    first=next((v for v in lines if re.search(REQUEST,v)),None)
    if not automatic and (not first or re.search(r'(?:取消|不要|不做|不需要|禁止|无需|停止)(?:做|进行|再做|继续)?(?:'+REQUEST+')',first)):
        return
    text='。'.join(lines)
    prefs=[]
    for clause in re.split(r'[。；，、,;\n]',text):
        for match in re.finditer('|'.join(PREFS),clause):
            if not re.search('不要|不设|无需|不做|取消',clause[:match.start()]):
                prefs.append(match[0])
    draw=any(re.search(r'柜[^，。；,;\n]{0,10}(?:立面|节点|剖面|正面图)',clause)
             and not re.search('不要|不做|不出|无需|取消|禁止',clause) for clause in re.split('[，。；,;\n]',text))
    if re.search('只做预览|试放柜位仅|仅做深化预览|不出(?:图|立面|施工图)|不要(?:出|绘制)柜体',text):
        draw=False
    return dict(preferences=list(dict.fromkeys(prefs)),corner='转角柜' in text,draw=draw and not automatic,
                cabinets=automatic or bool(re.search('柜|全屋定制',text)),
                try_storage=(automatic or bool(re.search('全屋定制|试放|试排|转角柜',text))) and not re.search(
                    r'(?:禁止|不要|无需|不许|不得|不)(?:新增|增加|试放|添加|试排|增设)|只(?:看|核对|做)?(?:已放|已有|现有|诊断)',text))


def wet_records(project,directory):
    """Do not accept project payload claims. Only read a dedicated owner-managed local file."""
    root=directory.parent.parent
    if directory.parent.name!='runs' or root.name!=project.get('id'):
        return
    path=root/'wet_evidence.json'
    try:
        if not path.exists():
            return
        if path.resolve().parent!=root.resolve() or not path.is_file() or path.stat().st_size>262144:
            return []
        values=json.loads(path.read_text(encoding='utf-8-sig'))
        json.dumps(values,allow_nan=False)
        return values if isinstance(values,list) else []
    except (OSError,ValueError,RuntimeError,RecursionError):
        return []


def cabinet(p):
    return usability._kind(p)=='wardrobe' or p.get('category') in (
        'vanity_cabinet','joinery_cabinet','台盆柜','玄关柜','浴室柜','定制柜','书柜','收纳柜')


def configure(brief,scope,records):
    if scope:
        brief['_joinery']=dict(scope,wet_records=records)


def bind(layout,scope):
    # Keep the actual drawing input in the immutable plan identity.
    layout.pop('_joinery',None)
    basis=layout.get('design_basis')
    if isinstance(basis,dict):
        basis.pop('cabinet_study',None)
    if (scope and scope['cabinets']) or TOOL in layout.get('constraints',{}).get('drawing_tools',[]):
        scope=scope or dict(preferences=[])
        layout.setdefault('design_basis',{})['cabinet_study']=dict(preferences=scope['preferences'])
        tools=layout.setdefault('constraints',{}).setdefault('drawing_tools',[])
        if scope.get('draw') and TOOL not in tools:
            tools.append(TOOL)


def _spec(item,layout,trial=False):
    source=deepcopy(item)
    errors=[]
    cards=[v for k,v in layout.get('cards',[]) if k=='joinery_cabinet' and v.get('object_id')==item['id']] if not trial else []
    if len(cards)>1:
        errors.append('同一柜号绑定多张构造卡')
    card=cards[0] if cards else {}
    params=source.get('joinery') or {}
    detail=card.get('joinery') or {}
    if not isinstance(params,dict) or not isinstance(detail,dict):
        errors.append('构造参数格式无效')
        params,detail={},{}
    if any(params[k]!=detail[k] for k in detail.keys()&params.keys() if detail[k] is not None):
        errors.append('布置清单与构造卡的板件参数不一致')
    params={**{k:v for k,v in detail.items() if v is not None},**params}
    if card.get('opening_type'):
        if (params.get('opening_type') or source.get('opening_type') or card['opening_type'])!=card['opening_type']:
            errors.append('柜门形式与构造卡不一致')
        params['opening_type']=card['opening_type']
    source['joinery']=params
    side=str(source.get('front_axis','')).lower()
    expected={'-x':'y','+x':'y','+y':'x','-y':'x'}.get(side)
    if card.get('front_axis') and expected and card['front_axis']!=expected:
        errors.append('构造卡正面宽度轴与平面操作朝向不一致')
    if card.get('height_mm') and source['size_mm'].get('height')!=card['height_mm']:
        errors.append('立面总高与构造卡高度不一致')
    for key,dim in [('width_mm','depth' if expected=='y' else 'width'),
                    ('depth_mm','width' if expected=='y' else 'depth')]:
        if card.get(key) is not None and card[key]!=source['size_mm'].get(dim):
            errors.append('柜体正面宽度或进深与构造卡不一致')
    return source,card,errors


def build_one(item,layout,preferences=(),*,trial=False):
    from . import cabinet_sections as sections
    source,card,errors=_spec(item,layout,trial)
    entry=sections.build(source,trial=trial,preferences=preferences)
    entry.update(source='trial' if trial else 'placed',polygon=lv.build_placement_obb(item),
                 rotation_deg=item.get('rotation_deg',0),front_confirmed=bool(item.get('front_axis')) and not trial)
    if entry['status']!='blocked':
        errors.extend(sections.verify(entry))
    if not trial:
        if not card:
            entry['pending'].append('缺少匹配的柜体构造卡，需核对材质、五金和收口。')
        if card.get('is_provisional_front') or not item.get('front_axis'):
            entry['pending'].append('正面方向未确认，不能据此下单。')
        if entry['pending'] and entry['status']=='specified':
            entry['status']='concept'
    if errors:
        entry['status']='blocked'
        entry.setdefault('errors',[]).extend(errors)
    return entry


def placed(layout):
    prefs=((layout.get('design_basis') or {}).get('cabinet_study') or {}).get('preferences',[])
    return [build_one(p,layout,prefs) for p in layout.get('placements',[]) if cabinet(p)]


def formal(layout):
    """The CAD path regenerates records solely from locked placements. No UI or trial data."""
    active='cabinet_study' in (layout.get('design_basis') or {})
    if not active:
        return None
    records=placed(layout)
    return [r for r in records if r['id'].startswith('J')]


def issues(layout):
    if TOOL not in layout.get('constraints',{}).get('drawing_tools',[]):
        return []
    records=formal(layout)
    if records is None:
        return []
    errors=[]
    for p in layout.get('placements',[]):
        if p['id'].startswith('J')!=cabinet(p):
            errors.append((p['id'],'定制柜体类别与 J 编号不匹配，请核对出图范围'))
    for kind,v in layout.get('cards',[]):
        if kind=='joinery_cabinet' and not any(r['id']==v.get('object_id') for r in records):
            errors.append((v.get('object_id'),'构造卡未绑定到已落位的定制柜'))
    if not records:
        errors.append(('柜体','柜体立面未绑定 J 编号的实际柜体，试放柜位不能作为出图依据'))
    for r in records:
        p=next(p for p in layout['placements'] if p['id']==r['id'])
        _,card,_=_spec(p,layout)
        if r['status']=='blocked':
            errors.append((p['id'],'、'.join(r.get('errors',[])) or '分格尺寸链未闭合'))
        elif not p['size_mm'].get('height') or not p.get('front_axis') or card.get('is_provisional_front'):
            errors.append((p['id'],'出柜体立面需要明确总高和正面朝向'))
        elif not card:
            errors.append((p['id'],'出柜体立面需要对应的构造卡'))
    return [dict(code='JOINERY_ELEVATION',objects=[k],severity='error',hint=f'{k} {v}',overlap_mm=0,
                 owner='木作深化',requirement=dict(text='核对柜体编号、立面尺寸和构造依据')) for k,v in errors]


def _trial_items(q,opt):
    if not opt or opt.get('selected')!=q['meta']['candidate_id']:
        return []
    combined=opt.get('combination') or {}
    # Never assemble independently approved single trials into an untested combination.
    ids=combined.get('room_ids',[])
    hints=[h for h in opt.get('suggestions',[]) if h['room_id'] in ids] if ids else opt.get('suggestions',[])[:1]
    used={p['id'] for p in q['placements']}
    items=[]
    for i,h in enumerate(hints,1):
        name=f'T{i:02}'
        while name in used:
            name='T'+name
        used.add(name)
        p=dict(id=name,room_id=h['room_id'],origin_mm=list(h['origin_mm']),rotation_deg=h['rotation_deg'],
               size_mm=dict(width=h['width_mm'],depth=h['depth_mm']),category='storage_cabinet',
               front_axis='+y',use_space=deepcopy(h['use_space']),joinery=dict(opening_type='open'))
        if any(math.dist(a,b)>.01 for a,b in zip(lv.build_placement_obb(p),h['polygon'],strict=True)):
            raise ValueError('试放外廓与通过复测的柜位不一致')
        items.append(p)
    return items



def _front(p):
    face=str(p.get('front_axis','')).lower()
    if face not in use_zone._EDGES:
        return
    poly=lv.build_placement_obb(p)
    i,j=use_zone._EDGES[face]
    return poly[i],poly[j]


def corners(q,items):
    """Find actual orthogonal returns, check the two operating envelopes separately."""
    out=[]
    for p,r in combinations(items,2):
        if not p.get('room_id') or p.get('room_id')!=r.get('room_id'):
            continue
        a,b=_front(p),_front(r)
        if not a or not b:
            continue
        axes=[lv._normalize(lv._sub(y,x)) for x,y in (a,b)]
        if abs(lv._dot(*axes))>1e-5:
            continue
        # Both participants face into the same interior corner. Project the intersection
        # of their face lines on each tangent and reject distant, unrelated cabinets.
        normals=[(-y,x) for x,y in axes]
        distances=[]
        for face,other,normal in [(a,b,normals[1]),(b,a,normals[0])]:
            limits=[lv._dot(lv._sub(pt,other[0]),normal) for pt in face]
            if max(limits)<-.01 or min(limits)>650.01:
                break
            distances.append(round(min(limits),2))
        if len(distances)!=2 or min(distances)>400:
            continue
        hit=sp._collides(sp._footprint(p),sp._footprint(r))
        rules=[usability.spec(obj) for obj in (p,r)]
        zones=[]
        status='unknown'
        note='缺少柜门外伸、使用面或独立到位依据，转角待核。'
        if hit or min(distances)<-.01:
            status='risk'
            note='两柜外廓重叠。' if hit else '一侧正面伸入相邻柜深度范围，需核对盲区及收口。'
        elif all(rule and rule['extension_mm'] is not None and rule['depth_mm'] and
                 rule['approach_mm'] and obj['front_axis'].lower() in rule['sides']
                 for rule,obj in zip(rules,(p,r))):
            ctx=use_zone.prepare(q)
            for obj,rule in zip((p,r),rules):
                full=dict(rule,span_mm=math.dist(*_front(obj)),sides=[obj['front_axis'].lower()])
                zones.append(usability._check(q,obj,full,ctx))
            if any(c['status']=='blocked' for c in zones):
                status,note='risk','柜前范围受挡或入口到位路线不通。'
            elif all(c['status']=='pass' for c in zones):
                if sp._collides(*(c['polygon'] for c in zones)):
                    status,note='risk','两扇柜前操作面交叠，需要错开使用或后退端部。'
                else:
                    status,note='pass','两柜操作面互不重叠，分别有到位路径。转角留空不计入储物量。'
        out.append(dict(ids=[p['id'],r['id']],room_id=p['room_id'],status=status,
                        setbacks_mm=distances,detail=note))
    return out


def _corner_hints(q):
    """Generate returns along two consecutive interior edges of a convex room corner."""
    remaining=96
    for room in q.get('rooms',[]):
        rid=room['id']
        objs=[p for p in q['placements'] if p.get('room_id')==rid]
        if storage_fit._priority(room,objs) is None or not sp._polygon(room.get('polygon')):
            continue
        poly=room['polygon']
        if sum(lv._cross(a,b) for a,b in lv._polygon_edges(poly))<0:
            poly=list(reversed(poly))
        for i,corner in enumerate(poly):
            a,b=poly[i-1],poly[(i+1)%len(poly)]
            u,v=[lv._normalize(lv._sub(end,corner)) for end in (a,b)]
            if lv._cross(u,v)>-.999999:
                continue
            for depth in (600,350):
                # Keep the first run out of the full operating strip of the second.
                for setbacks in ((650,50),(50,650)):
                    remaining-=1
                    if remaining<0:
                        return
                    hints=[]
                    for j,(axis,end,gap) in enumerate(zip((u,v),(a,b),setbacks)):
                        distance=depth+gap
                        w=min(1200,int((math.dist(corner,end)-distance-50)//50)*50)
                        if w<500:
                            break
                        start=distance+(w if j==0 else 0)
                        base=[x+start*d for x,d in zip(corner,axis)]
                        angle=math.degrees(math.atan2(axis[1],axis[0]))+(180 if j==0 else 0)
                        tmp=dict(origin_mm=base,rotation_deg=angle%360,size_mm=dict(width=w,depth=depth))
                        body=lv.build_placement_obb(tmp)
                        rule=dict(sides=['+y'],mode='all',depth_mm=600,approach_mm=500,extension_mm=0,level='advisory')
                        if not sp._inside(body,poly) or any(sp._collides(body,sp._footprint(p)) for p in q['placements']):
                            break
                        hints.append(dict(room_id=rid,origin_mm=base,rotation_deg=angle%360,width_mm=w,
                            depth_mm=depth,use_space=rule,footprint=body,polygon=body,reason='正交转角分段独立试放'))
                    if len(hints)==2:
                        yield hints


def try_corner(q,brief,review):
    from . import optimization,wet_study
    wet=wet_study.assess(q)
    for i,pair in enumerate(_corner_hints(q)):
        if i>=12:
            break
        result=optimization._probe(q,pair,brief,review,wet)
        if not result:
            continue
        mock=dict(selected=q['meta']['candidate_id'],combination=dict(room_ids=[pair[0]['room_id']]),suggestions=pair)
        items=_trial_items(q,mock)
        links=corners(dict(q,placements=q['placements']+items),items)
        if links and links[0]['status']=='pass':
            return items
    return []


def summary(brief,q,opt,review):
    from . import wet_detail
    scope=brief['_joinery']
    real=[p for p in q.get('placements',[]) if cabinet(p)] if scope['cabinets'] else []
    rows=placed(q) if real else []
    notes=[]
    trial=[]
    if (scope['try_storage'] and not q.get('validation',{}).get('hard_conflicts') and
            not (brief.get('_remodel') or {}).get('frozen') and not (brief.get('_optimization') or {}).get('frozen')):
        if scope['corner'] and len(q.get('placements',[]))<=60 and q.get('connections'):
            trial=try_corner(q,brief,review)
            if trial:
                notes.append('本次转角两柜为同一副本内的独立组合，不能与其他试放柜位叠加。')
        if not trial:
            trial=_trial_items(q,opt)
        for item in trial:
            rows.append(build_one(item,q,scope['preferences'],trial=True))
    test=dict(q,placements=q.get('placements',[])+trial)
    links=corners(test,real+trial)
    if scope['corner'] and not any(c['status']=='pass' for c in links):
        notes.append('现有资料和本轮试排中未找到同时满足转角操作与到位条件的组合。')
    if trial:
        notes.append('试放柜单独编号，未计入已放柜体，也不会进入正式图纸。')
    if scope['cabinets'] and not rows:
        notes.append('当前方案没有可引用的已放柜体或通过复测的试放柜位。')
    if rows:
        notes.append('内部净容积按分格几何计算，未扣五金、衣物空隙及现场误差。板厚、五金、现场收口和顶部余量需复核。')
    check=deepcopy(q)
    source=(brief.get('_scan') or {}).get('source_sha256') or brief.get('parsed_layout',{}).get('meta',{}).get('source_sha256')
    if source:
        check['meta']['source_sha256']=source
    return dict(candidate=q['meta']['candidate_id'],cabinets=rows,corners=links,notes=notes,
                wet=wet_detail.assess(check,evidence=scope.get('wet_records') or []),
                placed_width_mm=sum(r['width_mm'] for r in rows if r['source']=='placed' and r['status']!='blocked'),
                trial_width_mm=sum(r['width_mm'] for r in rows if r['source']=='trial' and r['status']!='blocked'))
