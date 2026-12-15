"""Deterministic multi-discipline review tied to the selected plan, in mm."""
from copy import deepcopy
from collections import Counter
from math import dist
import re

TOOL = 'cad_draw_coordination'
ALL = r'全屋施工图(?:专业)?(?:联动|深化)|各专业(?:施工图|图纸)?(?:联动|深化)|(?:施工图|图纸)?专业联动|跨专业(?:图纸)?(?:校审|检查|一致性|核对)|全屋机电与饰面'
SCOPES = {
    'ceiling': r'天花(?:图|布置|造型|下吊|深化)|顶面(?:图|布置|造型|设计|深化|与灯光)|吊顶(?:图|布置|造型|设计|深化|下吊)',
    'lighting': r'灯光设计|灯位(?:图|布置|定位|深化)|照明(?:平面|设计|布置)|开关联动|灯控|开关插座|顶面与灯光',
    'power': r'开关联动|灯控|开关插座|插座(?:图|布置|定位|联动|点位)|强弱电(?:布置|定位|点位)|水电定位',
    'plumbing': r'给排水(?:图|布置|定位|点位|联动|深化)|水点(?:图|定位|布置)|排水点(?:位|定位)|水电定位',
    'floor': r'地(?:面|砖)(?:图|铺装|排砖|排版|铺贴)|铺砖图|墙地(?:面|砖)铺装',
    'walls': r'墙(?:面|砖)(?:铺装|铺贴|排砖|排版)|墙地(?:面|砖)铺装',
    'elevations': r'(?:全屋|室内|各房间|各空间|墙面)立面|立面展开|展开立面',
}
CHANGE = r'节点试算|灯位|下吊|吊顶|插座|开关位置|给排水|地漏|水点|灯控|地砖|墙砖|排砖|铺装|展开立面|立面展开|净高|专业联动|顶面造型'
_CANCEL = r'(?:不需要|取消|不要|不用|不做|不出|禁止|无需|停止|跳过|不画|暂不)(?:再|继续)?(?:做|画|出|进行|生成|绘制)?\s*$'
SHORT = {'给排水':'plumbing','插座':'power','顶面':'ceiling','吊顶':'ceiling','灯位':'lighting',
         '地面':'floor','墙面':'walls','立面':'elevations'}


def changes(text):
    return bool(re.search('|'.join([ALL, CHANGE, *SCOPES.values()]), text)
                or re.search(r'(?:取消|只做|不做|只画|不要)(?:顶面|墙面|地面|立面)',text))


def request(brief):
    """Apply explicit instructions in order. A size edit does not enable other trades."""
    opts = dict.fromkeys(SCOPES, False)
    opts.update(floor_tile_mm=[800, 800], wall_tile_mm=[600, 300], height_mm=2600,
                height_source='default', drop_mm=None)
    from design_director.dispatch import trade_sources
    for text in trade_sources(brief):
        for clause in re.split(r'[，,。；;\n]', text):
            if not clause.strip():
                continue
            matches = [(m.start(),k) for k,pat in [('all',ALL),*SCOPES.items()]
                       for m in re.finditer(pat,clause)]
            short=re.search('('+'|'.join(SHORT)+')$',clause.strip())
            if short and not matches and (re.search(_CANCEL,clause.strip()[:short.start()])
                    or re.search(r'(?:只|仅)(?:画|出|做|看)',clause)):
                matches=[(short.start(),SHORT[short[0]])]
            if matches and re.search('(?:只|仅)(?:需要|绘制|生成|出|画|做|看)',clause):
                opts.update(dict.fromkeys(SCOPES,False))
            for pos,key in sorted(matches):
                enabled = not re.search(_CANCEL, clause[:pos])
                if key=='all':
                    opts.update(dict.fromkeys(SCOPES, enabled))
                else:
                    opts[key]=enabled
            for m in re.finditer(r'(地砖|墙砖|地面砖|墙面砖)(?:规格|改为|改成|用|按|为|尺寸|\s)*(\d{2,5})\s*[×xX*乘]\s*(\d{2,5})(?![\d.])\s*(厘米|cm)?',clause):
                key='floor' if m[1].startswith('地') else 'wall'
                opts[key+'_tile_mm']=[int(v)*(10 if m[4] else 1) for v in (m[2],m[3])]
            for m in re.finditer(r'(净高|展开高度|下吊|吊顶下降)(?:改为|改成|为|按|取|约|\s)*(\d+(?:\.\d+)?)\s*(毫米|mm|厘米|cm|米|m)?',clause):
                if m[1]=='净高' and brief.get('_dwelling'):
                    # Room-specific notes or a subsequently withdrawn figure must
                    # never override the common height in the current base.
                    continue
                h=float(m[2])*({'m':1000,'米':1000,'cm':10,'厘米':10}.get(m[3],1))
                if m[1] in ('净高','展开高度'):
                    opts.update(height_mm=round(h,2),height_source='brief')
                else:
                    opts['drop_mm']=round(h,2)
    if not any(opts[k] for k in SCOPES):
        return None
    if '节点试算' in str(brief.get('text','')) or '节点试算' in str(brief.get('feedback_constraints',[])):
        from atlas_craft import trial_inputs
        trials=trial_inputs(brief)
        if trials:
            opts['craft_trials']=trials
    if brief.get('_dwelling'):
        opts=with_height(brief['parsed_layout'],opts)
    for trade,key in [('floor','floor_tile_mm'),('walls','wall_tile_mm')]:
        if opts[trade] and not all(100<=x<=3000 for x in opts[key]):
            raise ValueError('当前排砖试算支持 100 至 3000 毫米的边长')
    if not 1000<=opts['height_mm']<=8000:
        raise ValueError('展开高度超出当前试算范围，请明确毫米或米')
    if not 0<=(opts['drop_mm'] or 0)<=1000:
        raise ValueError('下吊高度超出当前试算范围')
    return opts


def with_height(layout,options):
    from dwelling_vertical import clear_height
    height=clear_height(layout.get('meta',{}))
    if height is None:
        return options
    if options.get('height_source') in ('brief','base') and options.get('height_mm')!=height:
        raise ValueError('立面展开高度与本版室内净高不符，请核对两处数值。')
    return dict(options,height_mm=height,height_source='base')


def bind(layout, options):
    basis=layout.get('design_basis') or {}
    basis.pop('coordination',None)
    tools=layout.setdefault('constraints',{}).setdefault('drawing_tools',[])
    tools[:]=[x for x in tools if x!=TOOL]
    if not options:
        return
    if not layout.get('rooms'):
        raise ValueError('专业联动需要带毫米轮廓的分区，需重读底图')
    tools.append(TOOL)
    layout.setdefault('design_basis',{})['coordination']=deepcopy(with_height(layout,options))


def _projection(p, wall):
    a,b=wall['a'],wall['b']
    length=dist(a,b)
    if length<1:
        return
    vector=[(end-start)/length for start,end in zip(a,b)]
    x=sum((v-start)*u for v,start,u in zip(p,a,vector))
    if -.1<=x<=length+.1:
        x=max(0,min(x,length))
        return (dist(p,[start+x*u for start,u in zip(a,vector)]),x)


def _coordinate(data,layout):
    """Cross-check references and project only onto matching measured wall spans."""
    options=data['options']
    points=data['points']
    sources={p['id']:p for p in layout.get('placements',[])}
    by_id={p['id']:p for p in points}
    for e in data['elevations']:
        e['points']=[]
    def issue(p,code,detail,risk=False,refs=()):
        status='risk' if risk else 'unknown'
        if p['status']!='risk':
            p['status']=status
        data['issues'].append(dict(code=code,objects=[p['id'],*refs],status=status,detail=detail))
    duplicates=Counter(p['id'] for p in points)
    for p in points:
        key=p['id']
        if duplicates[key]>1 or key in sources:
            issue(p,'DUPLICATE_KEY','点号不唯一，无法追溯。',True)
            continue
        for ref in p.get('links',[]):
            if p['kind']=='switch' and not options['lighting']:
                # The point-card checker has already checked against the complete light register.
                continue
            target=by_id.get(ref) if p['kind']=='switch' else sources.get(ref)
            if p['kind'] not in ('switch','water','drain','socket'):
                continue
            if target is None or (p['kind']=='switch' and target.get('kind')!='light'):
                issue(p,'MISSING_TARGET','关联的灯具或设备不存在。',True,[ref])
            elif target.get('room_id') and target['room_id']!=p.get('room_id'):
                issue(p,'CROSS_ROOM','关联对象跨分区，需核对服务范围。',False,[ref])
        z=p.get('height_mm')
        drop=next((c['drop_mm'] or 0 for c in data['ceiling'] if c['room_id']==p.get('room_id')),0)
        if z is not None and p['kind']!='drain' and (z<0 or z>options['height_mm']-drop):
            issue(p,'HEIGHT_RANGE','标高超出地坪与试算顶面范围，复核标高及基准。',options['height_source'] in ('brief','base'))
            continue
        if (p['kind'] not in ('switch','water','socket') and p.get('point_subtype')!='wall_light') or not data['elevations']:
            continue
        xy=p.get('xy_mm')
        if not xy:
            continue
        choices=[]
        for e in data['elevations']:
            if e['room_id']!=p['room_id']:
                continue
            hit=_projection(xy,e)
            if hit and hit[0]<=200:
                offset,x=hit
                supported=any(left-.1<=x<=right+.1 for left,right in e.get('wall_spans_mm',[]))
                holes=[o for o in e.get('openings',[]) if o['x_mm']<=x<=o['x_mm']+o['width_mm']]
                if supported or holes:
                    choices.append((offset,e['id'],x,supported,holes,e))
        if not choices:
            issue(p,'NO_WALL','距有依据墙段超过 200 mm 或落在待核边界，仅保留平面。')
            continue
        choices.sort(key=lambda row:row[:2])
        offset,idx,x,supported,holes,e=choices[0]
        if len(choices)>1 and abs(choices[1][0]-offset)<1:
            issue(p,'WALL_CORNER','转角处存在多个投影面，需核对朝向。')
            continue
        if p.get('wall_id') and p['wall_id'] not in e.get('wall_ids',[]):
            issue(p,'WALL_REF','点位墙号与展开面依据不一致，保留平面待核。',False,[idx])
            continue
        if holes:
            known=all(o.get('sill_mm') is not None and o.get('height_mm') is not None for o in holes)
            if not known or z is None:
                issue(p,'OPENING_UNCERTAIN','点位与开口水平范围重合，缺竖向尺寸，暂不落立面。',False,[idx])
                continue
            if any(o['sill_mm']<=z<=o['sill_mm']+o['height_mm'] for o in holes):
                issue(p,'IN_OPENING','点位落在开口范围内，需移位。',True,[idx])
                continue
        projection=dict(id=key,kind=p['kind'],x_mm=round(x,2),z_mm=z,offset_mm=round(offset,2))
        e['points'].append(projection)
        p.update(elevation_id=idx,wall_x_mm=projection['x_mm'],offset_mm=projection['offset_mm'])
        if z is None:
            issue(p,'Z_UNKNOWN','立面仅索引水平位置，安装高度未定。',False,[idx])
        for other in e['points'][:-1]:
            if z is not None and other['z_mm'] is not None and dist((x,z),(other['x_mm'],other['z_mm']))<1:
                issue(p,'SHARED_POSITION','两个点位投影后同位同高，核实是否同一面板。',True,[other['id'],idx])


def build(layout):
    from . import surfaces, services
    import layout_validator as lv
    opt=layout['design_basis']['coordination']
    data=dict(candidate=layout.get('meta',{}).get('candidate_id','未编号'),layout_hash=lv.exact_layout_hash(layout),
              options=deepcopy(opt),rooms=[dict(id=r['id'],polygon=deepcopy(r['polygon'])) for r in layout['rooms']])
    a=services.design(layout, opt)
    b=surfaces.design(layout, opt)
    for name in ('ceiling','points','floors','elevations','issues','notes'):
        data[name]=a.get(name,[])+b.get(name,[])
    _coordinate(data,layout)
    if data['elevations']:
        data['notes'].append('立面从室内看向各边，投影参考距离 200 mm。展开高度按%s mm 试算，现场净高待核。'%opt['height_mm'])
    data['notes'].append('分区边不是新增墙体。点位卡仅为设计输入，试排不计入实装清单。本组校审图不得用于施工。')
    data['stats']=dict(cards=sum(p['source']=='card' for p in data['points']),
        trial=sum(p['source']=='trial' for p in data['points']),
        projections=sum(len(e['points']) for e in data['elevations']),
        walls=sum(bool(e.get('wall_spans_mm')) for e in data['elevations']),
        floor_m2=round(sum(f['area_m2'] for f in data['floors']),2),
        risks=sum(i['status']=='risk' for i in data['issues']),unknown=sum(i['status']=='unknown' for i in data['issues']))
    return data


def conflicts(layout):
    """Route contradictions in submitted point cards to the existing layout repair loop."""
    if (not (layout.get('design_basis') or {}).get('coordination')
            or not any(kind=='mep_point' for kind,_ in layout.get('cards',[]))):
        return []
    hard={'point_id','point_room','point_target','switch_target','point_overlap',
          'IN_OPENING','MISSING_TARGET','DUPLICATE_KEY','SHARED_POSITION','HEIGHT_RANGE'}
    detail=build(layout)
    out=[]
    covered=set()
    for issue in detail['issues']:
        if issue['code'] not in hard or issue['status']!='risk':
            continue
        keys=tuple(issue['objects'])
        if keys in covered:
            continue
        covered.add(keys)
        out.append(dict(code='COORD_'+issue['code'].upper(),objects=list(keys),owner='专业联动',
            severity='error',overlap_mm=0,hint='、'.join(keys)+' '+issue['detail'],
            requirement=dict(text='核对点位卡、所属分区、控制对象与立面依据，不得自行改写实测资料')))
    return out
