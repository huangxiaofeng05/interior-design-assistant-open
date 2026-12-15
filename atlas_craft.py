"""Room-specific detail sheets. Geometry is derived from the frozen model, never from RAG values."""
import math
import re
from collections import Counter

from atlas_basin import projection
import geometry_reviewer as gr

TITLES = dict(B='台盆柜横向剖面与接口', T='门槛两侧完成面与铺装剖面', C='墙地交接分层剖面')
FIELDS = {
    'B': {'counter_height_mm','counter_thickness_mm','panel_mm','bowl_drop_mm'},
    'T': {'outside','drop_mm'},
    'C': {'floor','wall'},
}
STACKS = {'floor','wall','outside'}


def _number(x, name, signed=False):
    if type(x) not in (float,int) or not math.isfinite(x) or (not signed and x <= 0):
        raise ValueError(f'{name} 需要有效毫米值')
    return x


def _label(text):
    if not isinstance(text,str) or not text.strip() or len(text)>30 or re.search(r'[\x00-\x1f]',text):
        raise ValueError('节点名称和来源须为 1 至 30 个可打印字符')
    return text.strip()


def validate(key, kind, data):
    if not isinstance(data,dict) or data.keys() - FIELDS[kind] - {'source','status'}:
        raise ValueError(key+' 节点参数字段不匹配')
    if not data:
        return {}
    if data.get('status') not in ('trial','project'):
        raise ValueError(key+' 缺项目依据或试算标记')
    result = dict(source=_label(data.get('source')),status=data['status'])
    for k in sorted(FIELDS[kind].intersection(data)):
        v = data[k]
        if k in STACKS:
            if not isinstance(v,list) or not 1<=len(v)<=5:
                raise ValueError(key+' 每组须提供 1 至 5 层，由基层外表面至饰面依次列出')
            result[k] = []
            for layer in v:
                if not isinstance(layer,dict) or set(layer)!={'name','mm'}:
                    raise ValueError(key+' 做法层需要名称与厚度')
                result[k].append((_label(layer['name']),_number(layer['mm'],key)))
        else:
            result[k] = _number(v, key, k=='drop_mm')
    return result


def _sum(stack):
    return math.fsum(t for _,t in stack)


def _pages(book):
    q = book.q
    opt = book.data['options']
    basins = [p for p in q['placements'] if p['category']=='basin']
    if opt.get('plumbing') and opt.get('elevations'):
        for i, basin in enumerate(basins,1):
            yield 'B', basin['id'], basin['room_id'], basin, [('P-01',basin['id']),(f'D-{40+i:02}',basin['id'])]
    if not opt.get('floor'):
        return
    wet = {i['room_id'] for i in q['placements'] if i['category'] in ('shower','toilet','bathtub')}
    doors = {o['id']:o for o in q['envelope'].get('openings',[])
             if o.get('type')=='door' and o.get('action')!='demolish'}
    for c in q.get('connections',[]):
        sides = [c['from_room'],c['to_room']]
        rooms = set(sides) & wet
        key = c.get('opening_id')
        if key in doors and len(rooms)==1 and 'outside' not in sides:
            rid, = rooms
            yield 'T',key,rid,doors[key],[('A-03',key),('F-01',rid)]
    if opt.get('walls') and opt.get('elevations'):
        for rid in sorted(wet):
            yield 'C',rid,rid,None,[('F-01',rid),('EL-00',rid)]



def plans(book):
    if book.basic:
        return []
    cfg=(book.q.get('design_basis') or {}).get('craft_nodes',{})
    if not isinstance(cfg,dict):
        raise ValueError('craft_nodes 须按对象编号组织')
    trial=book.data['options'].get('craft_trials',{})
    if set(trial) & set(cfg):
        raise ValueError('同一节点同时有项目参数和任务书试算值，请先核对来源。')
    cfg={**cfg,**trial}
    result, serial, seen = [], Counter(), set()
    for kind,key,rid,item,refs in _pages(book):
        if key in seen:
            raise ValueError('节点对象冲突 '+key)
        seen.add(key)
        serial[kind]+=1
        data=validate(key,kind,cfg.get(key,{}))
        floor=validate(rid,'C',cfg.get(rid,{})) if kind=='T' else data
        n=dict(code=f'D-{kind}{serial[kind]:02}',kind=kind,room=rid,key=key,
               data=data,refs=refs,missing=[],alerts=[],values={},points=[])
        m,a,v=n['missing'],n['alerts'],n['values']
        if kind=='B':
            size=item['size_mm']
            w=size['width']
            v.update(width=w,depth=size['depth'])
            h,t,p,b=[data.get(k) for k in ('counter_height_mm','counter_thickness_mm','panel_mm','bowl_drop_mm')]
            if h is None:
                m.append('台面完成高度')
            else:
                v['height']=h
            if not t or not p:
                m.append('台面及侧板厚度')
            if not b:
                m.append('盆底下挂与安装模板')
            if t and h and t>=h or p and 2*p>=w or b and h and b>=h:
                raise ValueError(key+' 侧板、下挂或台面超过边界，请修订项目参数')
            if p:
                v['inner']=w-2*p
            if h and t:
                v['under']=h-t
            if h and b:
                v['bowl']=h-b
            for point in book.data['points']:
                if (point['kind'] not in ('water','drain') or point['source']!='card'
                        or key not in point['links']):
                    continue
                u,z=projection(item,point['xy_mm'])
                n['points'].append((point['id'],u,z,point.get('height_mm')))
                refs.append(('W-01',point['id']))
                if not (0<=u<=w and 0<=z<=v['depth']) or point['room_id']!=rid:
                    a.append(point['id']+' 超出占位或跨区，保留原点')
                elif p and (u<p or u>w-p):
                    a.append(point['id']+' 落入侧板投影带')
            if not n['points']:
                m.append('原给排水点卡')
            n['scale']=_scale(w/152, (h or size['depth'])/122)
        else:
            if kind=='T':
                v['leaf']=math.dist(*gr.opening_span(item))
                if item.get('start') and item.get('end'):
                    v['span']=math.dist(item['start'],item['end'])
                else:
                    m.append('原洞口两端')
                if 'drop_mm' in data:
                    v['drop']=data['drop_mm']
                else:
                    m.append('两侧完成面高差')
            stacks=[floor.get('floor'),data.get('outside' if kind=='T' else 'wall')]
            n['stacks']=stacks
            n['floor_source']=floor.get('source')
            for label,stack in zip(('floor','outside' if kind=='T' else 'wall'),stacks):
                if stack:
                    v[label]=round(_sum(stack),6)
                else:
                    m.append({'floor':'室内地面分层','wall':'墙面分层','outside':'门外地面分层'}[label])
            n['scale']=1 if m else _scale((v['floor']+v.get('outside',0)+abs(v.get('drop',0)))/109,
                                          v.get('wall',0)/82)

            if kind=='T' and not m:
                v['base_delta']=round(v['outside']-v['floor']-v['drop'],6)
        if kind=='T':
            n['loc']=gr.opening_span(item)
        elif kind=='C':
            spans=[(b-a,e,a,b) for e in book.data['elevations'] if e['room_id']==rid
                   for a,b in e['wall_spans_mm'] if b>a]
            if spans:
                _,e,a,b=max(spans,key=lambda s:s[0])
                def xy(x):
                    return [u+(v-u)*x/e['length_mm'] for u,v in zip(e['a'],e['b'])]
                n['loc']=[xy(a),xy(b)]
                n['face']=e['id']
            else:
                m.append('可定位的墙段')
        n['status']='试算' if 'trial' in (data.get('status'),floor.get('status')) else (
            '待核' if m else '项目参数')
        result.append(n)
    consumed=seen | {n['room'] for n in result if n['kind']=='T'}
    if set(cfg)-consumed:
        raise ValueError('节点参数没有对应的出图对象或专业范围 '+str(sorted(set(cfg)-consumed)))
    return result


def _scale(*ratios):
    for k in (2,3,4,5,8,10,12,15,20,25,30,50,75,100):
        if k>=max(ratios):
            return k
    raise ValueError('节点超出图幅范围，请检查毫米单位')


def _dash(p,tag,x,y,u,v):
    length=math.hypot(u-x,v-y)
    count=max(2,math.ceil(length/4))
    def dot(i):
        return x+(u-x)*i/count,y+(v-y)*i/count
    for i in range(count):
        p.line('TILE',tag,dot(i),dot(i+.57))


def _hatch(p,x,y,w,h):
    for i in range(5,math.ceil(w+h),5):
        a,b=max(i-h,0),min(w,i)
        if b-a>.55:
            p.line('LIGHT','hatch',(x+a,y+i-a),(x+b,y+i-b))


def _fmt(x):
    return '待核' if x is None else f'{round(x,2):g}'


def _note(p,x,y,value,color='NOTE',w=154,h=2.85):
    p.text(color,'note',x,y,value,h,w,'left')



def _basin(p,n):
    v,d,k=n['values'],n['data'],p.scale
    w=v['width']/k
    h=v.get('height')
    x=124-w/2
    right=x+w
    if h is None:
        height=v['depth']/k
        y=148-height/2
        p.box('INK','outline',x,y,w,height)
        _dash(p,'mid',124,y-2,124,y+height+2)
        _dash(p,'cut',x-3,148,right+3,148)
        p.dim('depth',(right,y),(right,y+height),right+14,'y')
        for pid,u,z,_ in n['points']:
            if 0<=u<=v['width'] and 0<=z<=v['depth']:
                xx,yy=x+u/k,y+z/k
                p.box('CARD','port/'+pid,xx-1.2,yy-1.2,2.4,2.4)
        caption='设备占位俯视    /    高度缺失，暂不生成竖向构造'
    else:
        height=h/k
        y=148-height/2
        top=y+height
        p.line('INK','datum',(x-7,y),(right+7,y))
        p.line('WALL','counter',(x,top),(right,top))
        p.dim('height',(right,y),(right,top),right+14,'y')
        caption='沿设备局部宽度剖视    /    台面上表面至完成地面'

        if 'under' in v:
            t=d['counter_thickness_mm']/k
            p.box('INK','slab',x,top-t,w,t)
            _hatch(p,x,top-t,w,t)
        lower=y+v.get('under',h)/k
        if 'inner' in v and 'under' in v:
            thick=d['panel_mm']/k
            for j,edge in enumerate((x,right-thick)):
                p.box('INK','side'+str(j),edge,y,thick,lower-y)
                _hatch(p,edge,y,thick,lower-y)
            if v['inner']/k>=9:
                p.dim('inner',(x+thick,y),(right-thick,y),y-10)
        else:
            for edge in [x,right]:
                _dash(p,'unknown',edge,y,edge,lower)
        if 'bowl' in v:
            z=y+v['bowl']/k
            _dash(p,'low',x,z,right,z)
            p.line('TRIAL','leader',(x-6,z),(x,z))
            p.text('TRIAL','fall',x-8,z,'盆底',2.65,19,'right')
        for pid,u,z,level in n['points']:
            if level is not None and 0<=u<=v['width'] and 0<=level<=h:
                xx,yy=x+u/k,y+level/k
                p.box('CARD','port/'+pid,xx-1.2,yy-1.2,2.4,2.4)
    p.dim('width',(x,y),(right,y),y-20)
    _note(p,22,229,caption,'INK',206,3)
    _note(p,22,54,'方框标识原点卡投影。接口标高、方向及完成面零点尚需现场核实。','NOTE',208)
    _note(p,22,43,'设备宽度仅用于占位与横剖推演，未生成台面开孔及加工尺寸。','TRIAL',208)
    lines=[('外廓    W '+_fmt(v['width'])+'    D '+_fmt(v['depth'])+'    H '+_fmt(h),'INK'),
           ('台面厚    '+_fmt(d.get('counter_thickness_mm'))+'        侧板厚    '+_fmt(d.get('panel_mm')),'NOTE'),
           ('两侧板内净宽    '+_fmt(v.get('inner'))+'        台下净高    '+_fmt(v.get('under')),'NOTE'),
           ('盆底高    '+_fmt(v.get('bowl'))+'        核对存水弯及抽屉范围','NOTE'),
           ('原点卡    /    局部 U、V 与标高','INDEX')]
    for pid,u,z,level in n['points'][:4]:
        lines.append((f'{pid}    U {_fmt(u)}    V {_fmt(z)}    H {_fmt(level)}','CARD'))
    if not n['points']:
        lines.append(('无对应给排水卡，未按设备中心猜测接口。','TRIAL'))
    if len(n['points'])>4:
        lines.append(('其余接口见台盆定位续页。','NOTE'))
    return lines



def _bands(p,x,y,length,stack,tag,vertical=False):
    # Stack order is from the support towards the visible face.
    sizes=[t/p.scale for _,t in stack] if p.scale!=1 else [13.0]*len(stack or [None])
    d=0
    for j,t in enumerate(sizes):
        color='LEVEL' if j==len(sizes)-1 else 'EDGE'
        if vertical:
            box=x+d,y,t,length
        else:
            box=x,y+d,length,t
        p.box(color,tag+str(j),*box)
        if j%2==0:
            _hatch(p,*box)
        d+=t
    return d


def _layers(p,n):
    v,k=n['values'],p.scale
    gate=n['kind']=='T'
    a,b=n['stacks']
    schematic=k==1
    def depth(stack):
        return 13*len(stack or [None]) if schematic else _sum(stack)/k
    bottom=depth(a)
    side=depth(b)
    if gate:
        # The viewing direction is from the door towards the wet room.
        drop=0 if schematic else v['drop']/k
        base=(175 if schematic else 147)-(max(drop,0)+min(drop-side,-bottom))/2
        other=base+drop
        _bands(p,44,other-side,79,b,'out')
        _bands(p,126,base-bottom,79,a,'in')
        p.line('WALL','floor-line',(126,base),(205,base))
        p.line('WALL','outside-line',(44,other),(123,other))
        _dash(p,'interface',124.5,min(base-bottom,other-side)-9,124.5,max(base,other)+12)
        p.text('INDEX','left',77,other+10,'门外侧',3,40)
        p.text('INDEX','right',166,base+10,'湿区侧',3,40)
        if not schematic:
            if side>=8:
                p.dim('outside',(44,other-side),(44,other),31,'y')
            if abs(drop)>=8:
                p.dim('drop',(123,other),(126,base),112,'y')
        caption='交接处留白仅表示分界，收口宽度、门底净空和止水条件另核。'

    else:
        base=(119 if schematic else 80)+bottom
        boundary=56+side
        _bands(p,56,base,209-base,b,'wall',True)
        _bands(p,boundary,base-bottom,205-boundary,a,'in')
        p.line('WALL','floor-line',(boundary,base),(205,base))
        p.line('WALL','wall-line',(boundary,base),(boundary,209))
        p.line('LIGHT','substrate',(56,base-bottom),(boundary,base-bottom))
        p.line('LIGHT','substrate',(56,base-bottom),(56,base))
        if not schematic and side>=8:
            p.dim('wall',(56,209),(boundary,209),220)
        caption='剖切范围仅示交接关系。防水连续性、边缝及收边须按选定系统另核。'
    if not schematic and bottom>=8:
        p.dim('floor',(205,base-bottom),(205,base),218,'y')
    _note(p,22,232,'关系示意    /    未确认各层时不按比例绘制' if schematic else '剖切局部    /    两端截短，厚度见分层表','INDEX',204)
    _note(p,22,55,caption,'NOTE',206)
    _note(p,22,43,'右栏依次列出基层外表面至完成面的各层。缺项不得据图推算。','TRIAL',207)

    lines=[]
    if gate:
        lines.append(('门扇投影    '+_fmt(v['leaf'])+'      原洞口图示    '+_fmt(v.get('span')),'INK'))
        lines.append(('湿区降差    '+_fmt(v.get('drop'))+'      基层相对门外    '+_fmt(v.get('base_delta')),'NOTE'))
    for title,stack in [('湿区地面',a),('门外地面' if gate else '相邻墙面',b)]:
        lines.append((title+'    /    合计 '+(_fmt(_sum(stack)) if stack else '待核'),'INDEX'))
        if not stack:
            lines.append(('厚度及层次未提供，阴影不指定材料。','TRIAL'))
        for i,(label,mm) in enumerate(stack or [],1):
            lines.append((f'{i:02}    {label}    /    {_fmt(mm)}','INK'))
    return lines


def _render(book,n):
    key=n['key']
    status=n['status']
    title=TITLES[n['kind']]
    if n['kind']=='B' and 'height' not in n['values']:
        title='台盆柜剖面条件与接口投影'
    subject=n['room'] if key==n['room'] else n['room']+'    /    '+key
    p=book.page(n['code'],title,subject+'    /    '+status+'    ·    局部构造校审',n['scale'])
    p.refs=list(n['refs'])
    p.line('EDGE','partition',(239,41),(239,252))
    _note(p,22,249,'01    节点关系    /    '+key,'INDEX',200,3.8)
    _note(p,248,249,'02    参数与依据    /    mm','INDEX',151,3.8)
    lines=_basin(p,n) if n['kind']=='B' else _layers(p,n)
    if n['scale']==1 and n.get('loc'):
        from atlas_nodes import _key
        poly=next(r['polygon'] for r in book.data['rooms'] if r['id']==n['room'])
        _key(p,poly,*n['loc'],54,90,53,41)
        _note(p,94,104,'定位参照    /    '+n.get('face',key),'INDEX',134,3)
        _note(p,94,91,'橙线为图示门扇，左右并列不代表地坪等高。' if n['kind']=='T'
              else '橙线为模型中选取的连续墙段，基层仍待复核。','NOTE',135)
        _note(p,94,78,'按分区平面原方向绘制，局部示意不可量取。','NOTE',135)
    for i,(value,color) in enumerate(lines):
        p.text(color,'record'+str(i),248,234-i*9.7,value,2.75,151,'left')
    p.line('EDGE','end',(248,101),(400,101))
    _note(p,248,91,'资料    '+n['data'].get('source','冻结平面，部品构造待补'),'INK')
    if n['kind']=='T':
        _note(p,248,80,'地面    '+str(n['floor_source'] or '待补分层与基准'))
    for j,part in enumerate((n['missing'],n['alerts'])):
        if part:
            reason='、'.join(part)
            _note(p,248,68-j*11,('待核    ' if j==0 else '冲突    ')+reason[:31],'TRIAL',153,2.8)
            book.diagnostics.append(dict(kind='工艺节点',objects=[key],reason=p.number+' '+reason))
    if status=='试算':
        book.diagnostics.append(dict(kind='工艺节点',objects=[key],reason=p.number+' 试算参数需替换为项目依据。'))
    _note(p,248,44,'本页为校审用途，禁止直接用于施工或加工。','TRIAL',152,2.7)
    return p


def draw(book):
    book.craft_specs=plans(book)
    for n in book.craft_specs:
        _render(book,n)



def _canonical(book,n,page):
    """Render the derived geometry again at its registered model-space origin."""
    from copy import copy
    tmp=copy(book)
    tmp.pages=[]
    tmp.diagnostics=[]
    tmp.cursor=page.x
    return _render(tmp,n)


def _equal_points(a,b):
    return len(a)==len(b) and all(math.dist(u,v)<=.01 for u,v in zip(a,b))


def _check_page(model,rows,dims):
    for i in model.items:
        actual=rows.get(i['tag'])
        if (not actual or actual['kind']!=i['kind'] or actual['layer']!=i['layer']
                or actual.get('text','')!=i.get('text','')
                or not _equal_points(i['points'],actual['points'])):
            raise ValueError('工艺节点图元与冻结参数不符 '+i['tag'])
    for d in model.dims:
        actual=dims.get(d['tag'])
        if (not actual or not math.isclose(actual['value'],d['value'],abs_tol=.01)
                or not _equal_points(d['points'],actual['points'])):
            raise ValueError('工艺节点尺寸与冻结参数不符 '+d['tag'])



def _expected(book):
    import layout_validator as lv
    if lv.exact_layout_hash(book.q)!=book.version:
        raise ValueError('节点所依赖的平面或参数已变化，请从新版本重建目录。')
    pages={p.number:p for p in book.pages}
    specs=plans(book)
    codes={n['code'] for n in specs}
    if codes!={k for k in pages if re.fullmatch(r'D-[BCT]\d+',k)}:
        raise ValueError('工艺节点清单与应出范围不一致')
    for n in specs:
        page=pages[n['code']]
        model=_canonical(book,n,page)
        if (page.title,page.scale)!=(model.title,model.scale):
            raise ValueError('工艺节点图名或比例已改变 '+page.number)
        yield n,page,model


def audit(book,rows,dims):
    total=0
    for _,page,model in _expected(book):
        _check_page(model,rows,dims)
        total+=1
    return total


def repair_draft(book):
    """Correct only generated draft entities, never modify inputs, published DWGs or approvals."""
    pending=[]
    for _,page,model in _expected(book):
        keep={'crossref','folio'}
        extras=[r for r in page.items if r['tag'].split('/',1)[1] in keep]
        body=[r for r in page.items if r not in extras]
        if body==model.items and page.dims==model.dims:
            continue
        if ({i['tag'] for i in body} - {i['tag'] for i in model.items}
                or {d['tag'] for d in page.dims} - {d['tag'] for d in model.dims}):
            raise ValueError('发现额外对象，保留现场待核 '+page.number)
        pending.append((page,model,extras))
    for page,model,extras in pending:
        page.items=model.items+extras
        page.dims=model.dims
    audit(book,{i['tag']:i for p in book.pages for i in p.items},
          {d['tag']:d for p in book.pages for d in p.dims})
    return [p.number for p,_,_ in pending]



_PARAMS={'台面高':'counter_height_mm','台面厚':'counter_thickness_mm','侧板厚':'panel_mm',
         '盆底下挂':'bowl_drop_mm','降差':'drop_mm','地面':'floor','墙面':'wall','门外':'outside'}


def trial_inputs(brief):
    """Explicit per-object trial lines only. Never infer dimensions from free prose."""
    settings={}
    for text in [brief.get('text',''),*brief.get('feedback_constraints',[])]:
        for clause in re.split('[；;。\r\n]',text):
            line=clause.strip()
            if not re.match(r'^(取消)?节点试算(?:\s|[：:]|$)',line):
                continue
            parts=re.split(r'[\s，,：:]+',line)
            if parts[0]=='取消节点试算':
                if len(parts)==1:
                    settings.clear()
                else:
                    for key in parts[1:]:
                        settings.pop(key,None)
                continue
            if len(parts)<3:
                raise ValueError('节点试算需指定对象编号和毫米参数')
            key=parts[1]
            dest=settings.setdefault(key,dict(source='任务书试算值，非现场复尺',status='trial'))
            for token in parts[2:]:
                match=re.fullmatch('('+'|'.join(_PARAMS)+')=?(.*)',token)
                if not match:
                    raise ValueError('节点试算参数无法识别 '+token)
                field,raw=_PARAMS[match[1]],match[2]
                if field in STACKS:
                    layers=[]
                    for entry in raw.split('+'):
                        m=re.fullmatch(r'(.+?)@(\d+(?:\.\d+)?)(?:mm|毫米)?',entry)
                        if not m:
                            raise ValueError('节点分层请用 材料名@毫米数，以加号分层')
                        layers.append(dict(name=m[1],mm=float(m[2])))
                    dest[field]=layers
                else:
                    m=re.fullmatch(r'(-?\d+(?:\.\d+)?)(?:mm|毫米)?',raw)
                    if not m:
                        raise ValueError('节点试算数值使用毫米 '+token)
                    dest[field]=float(m[1])
    return settings
