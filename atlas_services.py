"""Cross-check actual point cards, trial symbols, served objects and wall projections.

Relationship lines are symbolic. No conduits, pipe routes or device ratings are inferred.
"""
from collections import defaultdict
from itertools import zip_longest
import math

from design_research import services, coordination
import geometry_reviewer as gr
from atlas import NAMES
import atlas_details
import atlas_plans
import layout_validator as lv


_EQUIPMENT = {'tv_cabinet','television','tv','washer','washing_machine','dryer','dishwasher',
              'fridge','refrigerator','oven','microwave','range_hood','electric_hob','heater',
              '洗衣机','烘干机','洗碗机','电冰箱','冰箱','烤箱','微波炉','电视柜','电视','油烟机'}
_NAMES = dict(NAMES, television='电视',tv='电视',dryer='烘干机',dishwasher='洗碗机',
              refrigerator='冰箱',oven='烤箱',microwave='微波炉',range_hood='油烟机',
              heater='加热设备',electric_hob='电灶')
_SUBTYPE={'power_socket':'电源','weak_current_socket':'弱电','switch':'开关',
          'wall_light':'壁灯','ceiling_light':'灯位','water_point':'给水','drain_point':'排水'}


def _label(pt):
    if pt['kind']=='drain':
        return '排水'
    return _SUBTYPE.get(pt['point_subtype'],pt['label'])


def _ref(page,code,key):
    if (code,key) not in page.refs:
        page.refs.append((code,key))


def _origin(pt,scope):
    if pt['kind']=='light' or (pt['kind']=='switch' and scope['lighting']):
        return 'E-01'
    return 'W-01' if pt['kind'] in ('water','drain') else 'E-02'


def _note(book,kind,reason,objects):
    keys=list(dict.fromkeys(v for v in objects if v))
    if keys:
        book.diagnostics.append(dict(kind=kind,reason=reason,objects=keys))


def _labelled(p,x,y,value,width,h=2.9,ink='INK'):
    p.text(ink,'label',x,y,value,h,width,'left')


def _pen(pt):
    if not pt:
        return 'LIGHT'
    return 'TRIAL' if pt['source']=='trial' or pt['status']=='risk' else 'CARD'


def _status(pt):
    if pt['source']=='trial':
        return '试排'
    if pt['status']=='risk':
        return '冲突'
    return '卡待核' if pt['status']=='unknown' else '卡片'


def _chunks(rows,capacity):
    if not rows:
        return
    count=math.ceil(len(rows)/capacity)
    stride=math.ceil(len(rows)/count)
    for i in range(count):
        yield ('' if i==0 else '-'+str(i+1)),rows[i*stride:(i+1)*stride]


def _row_page(book,number,title,subtitle,headers,notes):
    p=book.page(number,title,subtitle,1)
    p.refs=[]
    for (x,w,label) in headers:
        _labelled(p,x,244,label,w,3.25,'INDEX')
    p.line('INK','header',(18,235),(402,235))
    p.line('EDGE','legend',(18,65),(402,65))
    for i,note in enumerate(notes):
        _labelled(p,20,55-i*10,note,378,2.75,'NOTE' if i else 'TRIAL')
    return p


def _rows(p,group):
    pitch=min(54,168/len(group))
    for i,row in enumerate(group):
        y=235-pitch*(i+.5)
        p.line('LIGHT','row',(18,y-pitch/2),(402,y-pitch/2))
        yield y,row


def _symbol(page,pt,x,y):
    """Symbols encode the evidence type even on a monochrome print."""
    pen=_pen(pt)
    kind=pt and pt['kind']
    if not pt:
        page.box('EDGE','empty',x-2.9,y-2.9,5.8,5.8)
        page.line('EDGE','slash',(x-2.9,y-2.9),(x+2.9,y+2.9))
    elif kind=='light':
        page.poly(pen,'lamp',[(x+3.2*math.cos(i*math.pi/10),y+3.2*math.sin(i*math.pi/10)) for i in range(20)])
        for d in (-1,1):
            page.line(pen,'beam',(x-d*2.25,y-2.25),(x+d*2.25,y+2.25))
    elif kind=='switch':
        page.box(pen,'contact',x-3,y-3,6,6)
        page.line(pen,'toggle',(x-1.7,y-1.7),(x+1.7,y+1.7))
        page.box(pen,'switch',x+.7,y+.7,1.4,1.4)
    elif kind in ('water','drain'):
        page.poly(pen,'service',[(x-3,y),(x,y+3),(x+3,y),(x,y-3)])
        page.line(pen,'cross',(x-1.5,y),(x+1.5,y))
        if kind=='water':
            page.line(pen,'cross',(x,y+1.5),(x,y-1.5))
    else:
        page.box(pen,'socket',x-3.5,y-3,7,6)
        if pt['point_subtype']=='weak_current_socket':
            page.box(pen,'data',x-1.6,y-1.2,3.2,2.4)
        else:
            for dx in (-1.05,1.05):
                page.line(pen,'pin',(x+dx,y-1.4),(x+dx,y+1.4))


def _link(p,x,y,w,complete):
    if complete:
        p.line('INDEX','link',(x,y),(x+w,y))
        p.poly('INDEX','arrow',[(x+w,y),(x+w-2,y+1),(x+w-2,y-1)])
    else:
        for u in range(0,int(w)-2,4):
            p.line('LIGHT','open',(x+u,y),(x+u+2,y))


def _node(p,x,y,pt,scope,absent='待补点位',key=None):
    _symbol(p,pt,x+3.5,y)
    if pt:
        _ref(p,_origin(pt,scope),pt['id'])
        _labelled(p,x+11,y,pt['id'],36,3.15)
        _labelled(p,x+49,y,_status(pt),19,2.6,_pen(pt))
    else:
        _labelled(p,x+11,y,absent if not key else '无匹配  '+key,55,2.8,'TRIAL')


def _room(book,rid):
    room=next((r for r in book.q['rooms'] if r['id']==rid),{})
    return ((rid or '待核')+'  '+(room.get('name') or '')).strip()


def _equipment_icon(p,item,x,y,wet,points):
    """Plan-oriented thumbnails. Wet outlines carry card positions only."""
    outline=lv.build_placement_obb(item)
    markers=[pt for pt in points if wet and pt and pt['source']=='card' and pt['status']!='risk']
    xx,yy=zip(*outline,*(pt['xy_mm'] for pt in markers))
    u,v=(min(xx)+max(xx))/2,(min(yy)+max(yy))/2
    scale=max(1,(max(xx)-min(xx))/19,(max(yy)-min(yy))/12)
    def project(a):
        return (x+(a[0]-u)/scale,y+(a[1]-v)/scale)
    if not wet:
        atlas_plans.symbol(p,item,project)
        return
    p.poly('INK','fixture/'+item['id'],[project(a) for a in outline])
    for pt in markers:
        x0,y0=project(pt['xy_mm'])
        vectors=((1,-1),(1,1)) if pt['kind']=='drain' else ((0,1),(1,0))
        for dx,dy in vectors:
            p.line(_pen(pt),'interface/'+pt['id'],(x0-dx,y0-dy),(x0+dx,y0+dy))


def _lighting(book):
    d=book.data
    opts=d['options']
    lights={pt['id']:pt for pt in d['points'] if pt['kind']=='light'}
    switches=[pt for pt in d['points'] if pt['kind']=='switch']
    if not opts['lighting'] or not opts['power']:
        return
    rows=[]
    found=set()
    invalid=[]
    missing=[]
    for sw in switches:
        for ref in sw['links'] or [None]:
            lamp=lights.get(ref)
            if lamp:
                found.add(ref)
            else:
                invalid.append(sw['id'])
            rows.append((sw,lamp,ref))
    for ref,lamp in lights.items():
        if ref not in found:
            missing.append(ref)
            rows.append((None,lamp,ref))
    _note(book,'灯控','灯位未关联开关，需核实控制方式及控制对象。',missing)
    _note(book,'灯控','开关缺少可核对的受控灯号。',invalid)
    _note(book,'灯控','开关与受控灯位跨分区，核对服务意图。',
          [pt['id'] for sw,lamp,_ in rows if sw and lamp and sw['room_id']!=lamp['room_id'] for pt in (sw,lamp)])
    for suffix,group in _chunks(rows,10):
        title=f"灯位 {len(lights)} 个    /    有控制关联 {len(found)} 个，含试排    /    缺控制 {len(missing)} 个"
        p=_row_page(book,'E-11'+suffix,'灯具与控制关系图',title,
                    [(20,54,'分区'),(76,72,'开关   /   E-01'),(177,70,'灯具   /   E-01'),
                     (253,64,'关联内容'),(321,79,'复查意见')],
                    ['仅核对灯号和开关编号的双向关系。连线表示已有记录，虚线为缺项，同号多行表示多重关联。',
                     '橙色试排不能作为回路依据。分区为灯具所在区域，跨分区控制需核实用途。'])
        for y,(sw,light,ref) in _rows(p,group):
            _labelled(p,20,y,_room(book,(light or sw).get('room_id')),51)
            _node(p,76,y,sw,opts,'缺控制')
            _link(p,148,y,23,bool(sw and light))
            _node(p,177,y,light,opts,'缺灯号',None if light else ref)
            _labelled(p,253,y,_label(light) if light else '待核',59)
            if not sw:
                note='补控制方式与开关位置'
            elif not light:
                note='校正受控灯号'
            elif light['room_id']!=sw['room_id']:
                note='跨分区，核对意图'
            elif 'risk' in (sw['status'],light['status']):
                note='有冲突，查专项复核单'
            elif 'trial' in (sw['source'],light['source']):
                note='试排关系，需确认'
            else:
                note='卡片关联，安装条件另核'
            _labelled(p,321,y,note,78,2.8,'TRIAL' if not sw or not light else 'NOTE')


def _height(pt,cards,book):
    value=pt['height_mm']
    if not gr.number(value):
        return '标高待核'
    if any(i['code']=='HEIGHT_RANGE' and pt['id'] in i['objects'] for i in book.data['issues']):
        return f'H {value:g} 超范围待核'
    c=cards.get(pt['id'],{})
    suffix='' if c.get('height_datum_confirmed') is True else ' 基准待核'
    return f'H {value:g}'+suffix


def _equipment(q,book,cards,wet):
    opts=book.data['options']
    if not opts['plumbing' if wet else 'power']:
        return
    kinds=('water','drain') if wet else ('socket',)
    categories=services.WET if wet else services.POWER|_EQUIPMENT
    items={i['id']:i for i in q['placements']}
    grouped=defaultdict(lambda: ([],[]))
    orphan=[]
    bad=[]
    for pt in book.data['points']:
        if pt['kind'] not in kinds:
            continue
        col=int(pt['kind']=='drain' or pt['point_subtype']=='weak_current_socket')
        for key in pt['links'] or [None]:
            item=items.get(key)
            if not item or item.get('room_id')!=pt['room_id'] or (wet and item['category'] not in categories):
                orphan.append((key,None if col else pt,pt if col else None))
                bad.append(pt['id'])
            else:
                grouped[key][col].append(pt)
    sub='给排水' if wet else '插座'
    _note(book,sub,'未绑定有效的同区服务对象，核对编号和设备用途。',bad)
    rows=[]
    missing=[[],[]]
    for key,item in items.items():
        if key not in grouped and item['category'] not in categories:
            continue
        pair=grouped[key]
        for i in range(2 if wet else 1):
            if not pair[i] and item['category'] in categories:
                missing[i].append(key)
        if any(pair):
            rows.extend((key,a,b) for a,b in zip_longest(*pair))
        else:
            rows.append((key,None,None))
    _note(book,sub,'未绑定给水点，核对接口条件。' if wet else '未绑定电源插座，核对实际供电需求。',missing[0])
    _note(book,sub,'未绑定排水点，核对设备排放方式。',missing[1])
    if wet:
        _note(book,sub,'核实接口标高及固定基准。',
              [pt['id'] for pt in book.data['points'] if pt['kind'] in kinds and
               (pt['height_mm'] is None or cards.get(pt['id'],{}).get('height_datum_confirmed') is not True
                or not services._datum(cards.get(pt['id'],{})))])
        number,title='W-11','设备给排水接口核对图'
        subtitle='设备索引  P-01    /    水点  W-01    /    卡片安装高度  H    /    同号多行表示多个接口'
        heads=['给水接口','排水接口']
        notes=['框线为设备平面外廓，各行独立缩放。框内外十字为给水，叉号为排水，仅按有效关联卡片投影。',
               'H 取自点位卡，基准须与现场统一。短线只表示关联，未绘管线。异常关联不计入设备接口。']
    else:
        number,title='E-12','电源与弱电服务关系图'
        subtitle='家具设备  P-01    /    点位编号  E-02    /    弱电接口单列'
        heads=['电源插座','弱电接口']
        notes=['线段仅表示同区服务关联。弱电接口按需核对，不能替代电源。橙色试排点需核实可达性和设备接线条件。',
               '按家具及用电设备类别列出潜在需求，具体数量及用途以设备资料为准。点位墙面与标高须另核。']
    for suffix,group in _chunks([(False,*r) for r in rows]+[(True,*r) for r in orphan],9):
        p=_row_page(book,number+suffix,title,subtitle,
                    [(20,32,'分区'),(56,75,'对象编号及名称'),(152,71,heads[0]),(235,71,heads[1]),(318,81,'复核内容')],notes)
        for y,(invalid,key,a,b) in _rows(p,group):
            item=items.get(key)
            if item:
                _ref(p,'P-01',key)
            rid=(a or b)['room_id'] if invalid else item.get('room_id')
            _labelled(p,20,y,_room(book,rid),31)
            name=_NAMES.get(item['category'],item['category']) if item else '对象未匹配'
            if item and not invalid:
                _equipment_icon(p,item,116,y,wet,(a,b))
            _labelled(p,56,y,(key or '无编号')+'   '+name,46 if not invalid else 73)
            _link(p,131,y,16,not invalid and bool(a))
            for i,(x,pt) in enumerate(((152,a),(235,b))):
                if not pt and (invalid or (not wet and i) or key not in missing[i]):
                    _labelled(p,x+11,y,'按需核对' if not wet and i and not invalid and not grouped[key][i] else '—',47,2.7,'NOTE')
                    continue
                _node(p,x,y+3 if wet and pt else y,pt,opts,'待核接口' if wet else '缺电源关联')
                if wet and pt:
                    _labelled(p,x+11,y-4,_height(pt,cards,book),52,2.5,'NOTE')
            if invalid:
                note='对象不符，核对分区及用途' if item else '缺少有效对象编号'
            elif any(t and t['status']=='risk' for t in (a,b)):
                note='点位冲突，复核原始卡片'
            elif wet:
                lacks='、'.join(name for name,keys in zip(['给水','排水'],missing) if key in keys)
                note='补核'+lacks+'接口' if lacks else '核设备参数与标高基准'
            else:
                note='核实供电方式' if key in missing[0] else '核安装面及操作空间'
            _labelled(p,318,y,note,80,2.8,'TRIAL' if invalid or any(key in s for s in missing) else 'NOTE')


def _walls(q,book,cards):
    opts=book.data['options']
    if not opts['power']:
        return
    keys=atlas_details.index(q)
    faces={}
    if opts['elevations']:
        for wall in book.data['elevations']:
            key=next((k for k in keys[wall['room_id']] if math.dist(wall['a'],k['a'])<.1 and
                      math.dist(wall['b'],k['b'])<.1),None)
            if key:
                faces[wall['id']]=(wall,key)
    rows=[]
    absent=[]
    heights=[]
    for pt in book.data['points']:
        if pt['kind'] not in ('socket','switch'):
            continue
        wall,key=faces.get(pt.get('elevation_id'),(None,None))
        if wall:
            pos=coordination._projection(pt['xy_mm'],wall)
            if (not pos or wall['room_id']!=pt['room_id'] or pt.get('wall_id') not in wall['wall_ids']
                    or abs(pos[1]-pt['wall_x_mm'])>.1
                    or not any(a-.1<=pos[1]<=b+.1 for a,b in wall['wall_spans_mm'])):
                wall=key=None
        if not wall and opts['elevations']:
            absent.append(pt['id'])
        card=cards.get(pt['id'],{})
        if (pt['height_mm'] is None or card.get('height_datum_confirmed') is not True
                or not services._datum(card)):
            heights.append(pt['id'])
        rows.append((pt,wall,key))
    _note(book,'点位定位','实墙与立面对应待核。',absent)
    _note(book,'点位定位','安装标高或双向固定基准待核。',heights)
    for suffix,group in _chunks(rows,6):
        p=_row_page(book,'E-13'+suffix,'开关与插座墙面定位核对',
                    '分区立面    /    实墙区段与水平投影    /    安装高度',
                    [(20,65,'点号及类型'),(91,57,'分区及立面'),(154,150,'沿墙投影   /   各行独立缩放'),(317,81,'标高及固定基准')],
                    ['粗线为对应墙段，细线为分区边界。标记只表示水平位置，左端零点和方向按对应室内立面展开。',
                     'H 为卡片安装高度，未确定基准或试排点不得作为施工定位依据。未绑定实墙的点位不画投影。'])
        for y,(pt,wall,key) in _rows(p,group):
            _node(p,20,y+4,pt,opts)
            _labelled(p,31,y-5,_label(pt),42,2.75,'NOTE')
            _labelled(p,91,y+4,(pt['room_id'] or '待核')+'   '+(pt.get('wall_id') or '墙号待查'),56)
            if wall:
                _ref(p,key['code'],pt['room_id'])
                _labelled(p,91,y-5,key['code']+'   '+key['letter']+' 面',53,2.75,'INDEX')
                k=148/wall['length_mm']
                x=154+pt['wall_x_mm']*k
                p.line('EDGE','extent',(154,y),(302,y))
                for a,b in wall['wall_spans_mm']:
                    p.line('INK','span',(154+k*a,y),(154+k*b,y))
                for u in (154,302):
                    p.line('EDGE','stop',(u,y-2),(u,y+2))
                p.poly(_pen(pt),'station',[(x,y),(x-2,y+3),(x+2,y+3)])
                _labelled(p,154,y-6,'0',12,2.6,'NOTE')
                p.text('NOTE','end',302,y-6,f"{wall['length_mm']:.1f}",2.6,36,'right')
                p.text('INDEX','distance',max(179,min(279,x)),y+7,f"X  {pt['wall_x_mm']:.1f}",2.85,43)
            else:
                _labelled(p,154,y,'待核安装位置' if opts['elevations'] else '本次未启用立面',140,2.8,'NOTE')
            _labelled(p,317,y+4,_height(pt,cards,book),80)
            _labelled(p,317,y-5,'平面双基准有记录' if services._datum(cards.get(pt['id'],{})) else '平面双基准待核',78,2.75,'NOTE')


def draw(q,book):
    cards={c['object_id']:c for c in services._cards(q) if isinstance(c.get('object_id'),str)}
    for issue in book.data['issues']:
        if issue['code'] in ('HEIGHT_RANGE','point_id','point_position','point_room','wet_offset',
                             'opening_clash','point_blocked','IN_OPENING','SHARED_POSITION'):
            _note(book,'机电卡片',issue['detail'],issue['objects'])
    _lighting(book)
    _equipment(q,book,cards,False)
    _walls(q,book,cards)
    _equipment(q,book,cards,True)
