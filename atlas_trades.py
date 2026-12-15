"""Paper-scale trade plans from the same room, point and finish records as the atlas."""
import math

import layout_validator as lv
from coordination_cad import fit
from design_research import services

_WET_NAMES = {'basin':'台盆','washbasin':'台盆','vanity':'台盆','toilet':'坐便器','wc':'坐便器',
              'shower':'淋浴区','shower_zone':'淋浴区','bathtub':'浴缸','washer':'洗衣机',
              'washing_machine':'洗衣机','sink':'水槽','kitchen_sink':'水槽','dishwasher':'洗碗机',
              'bathroom_sink':'台盆','vanity_cabinet':'台盆柜'}


def _box(poly):
    xs,ys=zip(*poly)
    return min(xs),min(ys),max(xs),max(ys)


def _centre(points):
    x,y,u,v=_box(points)
    return ((x+u)/2,(y+v)/2)


def _ring(p,pen,tag,x,y,r):
    p.poly(pen,tag,[(x+r*math.cos(i*math.pi/10),y+r*math.sin(i*math.pi/10)) for i in range(20)])


def _mark(p,k,x,y,pen,tag):
    """Symbols are in paper mm and retain their point anchor at every scale."""
    if k=='grid':
        for a,b in [((-1.9,0),(1.9,0)),((0,-1.9),(0,1.9))]:
            p.line(pen,tag,(x+a[0],y+a[1]),(x+b[0],y+b[1]))
        _ring(p,pen,tag,x,y,1)
    elif k in ('light','wall_light'):
        _ring(p,pen,tag,x,y,2.45)
        for v in (1.72,-1.72):
            p.line(pen,tag,(x-1.72,y+v),(x+1.72,y-v))
        if k=='wall_light':
            p.line(pen,tag,(x-3,y-2.6),(x+3,y-2.6))
    elif k=='switch':
        _ring(p,pen,tag,x,y,1.5)
        p.line(pen,tag,(x+1,y+1),(x+3.2,y+3.2))
        p.line(pen,tag,(x+2.6,y+3.8),(x+3.8,y+2.6))
    elif k=='socket':
        _ring(p,pen,tag,x,y,2.5)
        for u in (-.8,.8):
            p.line(pen,tag,(x+u,y-1),(x+u,y+1))
    elif k=='data':
        p.box(pen,tag,x-2.4,y-2.4,4.8,4.8)
        p.line(pen,tag,(x-2.4,y-2.4),(x+2.4,y+2.4))
    elif k=='water':
        _ring(p,pen,tag,x,y,2.3)
        _ring(p,pen,tag,x,y,.85)
    elif k=='drain':
        p.box(pen,tag,x-2.4,y-2.4,4.8,4.8)
        _ring(p,pen,tag,x,y,1.45)


def _dashes(p,pen,tag,a,b):
    n=max(1,math.ceil(math.dist(a,b)/4))
    def pos(t):
        return [u+(v-u)*t/n for u,v in zip(a,b)]
    for i in range(n):
        p.line(pen,tag,pos(i+.16),pos(i+.84))


def _clip_line(p,pen,tag,a,b,masks):
    # Subtract label clearances from plotted seams without changing the layout.
    active=[(0.,1.)]
    for rect in masks:
        lo,hi=0.,1.
        for k in (0,1):
            delta=b[k]-a[k]
            if abs(delta)<1e-7:
                if not rect[k]<=a[k]<=rect[k+2]:
                    hi=-1
            else:
                z,w=sorted(((rect[k]-a[k])/delta,(rect[k+2]-a[k])/delta))
                lo,hi=max(lo,z),min(hi,w)
        if lo<hi:
            active=[pair for u,v in active for pair in ((u,min(v,lo)),(max(u,hi),v)) if pair[0]<pair[1]]
    def pos(t):
        return [u+(v-u)*t for u,v in zip(a,b)]
    for u,v in active:
        p.line(pen,tag,pos(u),pos(v))


def _collide(a,b):
    return a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1]


class _Drawing:
    def __init__(self,q,book,number,title,subtitle):
        self.q=q
        self.d=book.data
        self.book=book
        self.rooms={r['id']:r for r in q['rooms']}
        a,b,c,d=_box(q['envelope']['boundary_polygon'])
        k=fit(c-a,d-b,245,196)
        self.page=book.page(number,title,subtitle,k)
        self.xy=lambda pt:(153+(pt[0]-(a+c)*.5)/k,148+(pt[1]-(b+d)*.5)/k)
        self.masks=[]
        self.occupied=[]
        self.page.line('EDGE','divider',(286,39),(286,256))
        # Graphic scale stays valid if the page is reduced uniformly.
        metres=next((n for n in (1,2,5,10,20,50,100) if n*1000/k>=18),100)
        step=metres*1000/k
        self.page.line('INK','bar',(18,39),(18+step,39))
        for n in range(3):
            x=18+n*step/2
            self.page.line('INK','bar',(x,37.8),(x,40.2))
        self.page.text('NOTE','zero',18,43,0,2.2)
        self.page.text('NOTE','bar-end',18+step,43,f'{metres} m',2.2)
        self.page.text('NOTE','register',278,40,'平面定位沿用本版户型坐标',2.4,75,'right')

    def base(self):
        import atlas_plans
        atlas_plans.base(self.page,self.q,self.xy,furniture=False)

    def name(self,rid):
        return self.rooms.get(rid,{}).get('name') or rid or '待核'

    def location(self,rid,w=17,h=7):
        poly=[self.xy(point) for point in self.rooms[rid]['polygon']]
        x,y,a,b=_box(poly)
        for dx,dy in ((.5,.5),(.5,.74),(.5,.26),(.3,.5),(.7,.5),(.5,.85),(.5,.15),
                      (.3,.75),(.7,.75),(.3,.25),(.7,.25)):
            u,v=x+dx*(a-x),y+dy*(b-y)
            rect=u-w/2,v-h/2,u+w/2,v+h/2
            if (all(lv.point_in_polygon((s,t),poly) for s in rect[::2] for t in rect[1::2])
                    and not any(_collide(rect,r) for r in self.occupied)):
                return u,v,rect

    def room(self,rid,title,extra='',pen='NOTE'):
        if title.endswith('待定空间 '+rid):
            title=rid
            extra=extra.replace(rid,'').strip()
        width=max(14,min(36,4.1*len(title)+2),min(34,3.2*len(extra)+2))
        location=self.location(rid,width,12 if extra else 7) or self.location(rid,13,7)
        if location:
            x,y,rect=location
            self.occupied.append(rect)
            self.masks.append(rect)
            dbl=extra and rect[3]-rect[1]>8
            if (rect[2]-rect[0]-1)<sum(1.42 if ord(c)>255 else .87 for c in title)*2.15:
                title=rid
            self.page.text(pen,'name/'+rid,x,y+2.3 if dbl else y,title,2.9,rect[2]-rect[0]-1)
            if dbl:
                self.page.text('NOTE','extra/'+rid,x,y-2.5,extra,2.35,rect[2]-rect[0]-1)

    def side(self,title,headers,widths,rows,legend,notes):
        # Continue oversized registers on additional sheets. No entry is dropped.
        p=self.page
        self._table(p,294,251,title,headers,widths,rows[:12])
        y=115
        p.line('INDEX','legend',(294,y+6),(403,y+6))
        p.text('INDEX','legend',294,y,'图例与读图说明',3.1,95,'left')
        for i,(sym,desc,pen) in enumerate(legend):
            y-=10
            if sym=='control':
                _dashes(p,pen,'key',(294,y),(303,y))
            elif sym=='outline':
                p.box(pen,'key',295,y-2,6,4)
            else:
                _mark(p,sym,298,y,pen,'key')
            p.text('NOTE','key',307,y,desc,2.65,96,'left')
        y-=9
        p.line('LIGHT','sep',(294,y),(403,y))
        for note in notes:
            y-=7.2
            if y<36:
                raise ValueError(p.number+' 专业图注超出可用范围')
            p.text('NOTE','note',294,y,note,2.52,109,'left')
        for n,i in enumerate(range(12,len(rows),38),1):
            out=self.book.page(p.number+'-S'+str(n),title+'续表',p.number+'   /   详见对应平面图',1)
            for col in range(2):
                group=rows[i+19*col:i+19*(col+1)]
                if group:
                    self._table(out,25+col*192,248,title,headers,[w*1.53 for w in widths],group)

    def _table(self,p,x,y,title,headers,widths,rows):
        total=sum(widths)
        p.text('INK','list',x,y,title,3.65,total,'left')
        y-=6
        p.line('INDEX','list',(x,y),(x+total,y))
        for j,row in enumerate([headers,*rows]):
            a=x
            for width,value in zip(widths,row):
                pen='INDEX' if j==0 else 'INK' if a==x else 'NOTE'
                p.text(pen,'cell',a+width/2,y-4.35,value,2.53,width-1)
                a+=width
            y-=9
            p.line('EDGE' if not j else 'LIGHT','row',(x,y),(x+total,y))

    def chain(self,rid,coords=()):
        """Dimension from the top edge of rectangular boundaries only."""
        poly=[self.xy(pt) for pt in self.rooms[rid]['polygon']]
        x,y,u,v=_box(poly)
        if u-x<34 or v-y<32 or set(poly)!={(x,y),(x,v),(u,y),(u,v)}:
            return
        values=sorted({x,u,*coords})
        if (values[0]<x or values[-1]>u or
                min(b-a for a,b in zip(values,values[1:]))<10):
            return
        limit=(x+.5,v-9,u-.5,v-.5)
        if any(_collide(limit,rect) for rect in self.occupied):
            return
        self.occupied.append(limit)
        self.masks.append(limit)
        for j,(a,b) in enumerate(zip(values,values[1:])):
            self.page.dim(rid+'/x'+str(j),(a,v),(b,v),v-6.5,'x')


def _floor(q,book):
    g=_Drawing(q,book,'F-01','地面铺装平面图','净轮廓排版    /    分房试铺    /    拼缝与完成面待核')
    p,d,xy=g.page,g.d,g.xy
    rows=[]
    for f in d['floors']:
        rid=f['room_id']
        name=g.name(rid)
        smallest=f['min_edge_mm']
        rows.append((rid,name,f"{f['area_m2']:.2f}",f['full_count'],f['cut_count'],
                     f'{smallest:.0f}' if smallest is not None else '待核'))
        xs,ys=set(),set()
        for a,b in f['seams']:
            if a[0]==b[0]:
                xs.add(a[0])
            if a[1]==b[1]:
                ys.add(a[1])
        if xs:
            g.chain(rid,[xy((x,0))[0] for x in xs])
        g.room(rid,rid+' '+name if name!=rid else rid)
        for a,b in f['seams']:
            _clip_line(p,'TILE','grid/'+rid,xy(a),xy(b),g.masks)
        # Identify a reproducible reference joint within the actual room.
        for x,y in ((x,y) for y in sorted(ys) for x in sorted(xs)):
            u,v=xy((x,y))
            if not any(_collide((u-2,v-2,u+2,v+2),r) for r in g.masks) and lv.point_in_polygon((x,y),f['polygon']):
                _mark(p,'grid',u,v,'INDEX','joint/'+rid)
                break
    g.base()
    tx,ty=d['options']['floor_tile_mm']
    area=sum(f['area_m2'] for f in d['floors'])
    g.side('地面排版统计',('分区','名称','净面积','整格','裁格','边条'),
           [15,26,18,15,15,20],rows,
           [('grid','分区内参考砖缝交点','INDEX'),('outline',f'试排模数   {tx} × {ty} mm','TILE')],
           [f'试铺净面积约 {area:.2f} m²。面积按分区净轮廓计算。',
            '边条列为最小试算宽度，斜边按现场复核。',
            '裁格按网格计数，不含损耗与复用，不能据此采购。',
            '各区分别排版。门槛、湿区坡向及铺贴做法待定。'])


def _ceiling(q,book):
    g=_Drawing(q,book,'C-01','天花布置平面图','反射平面    /    与建筑平面同向    /    仅绘有依据的顶面范围')
    p,xy,d=g.page,g.xy,g.d
    rooms={c['room_id']:c for c in d['ceiling']}
    for key,c in rooms.items():
        p.poly('LEVEL','ceil/'+key,[xy(pt) for pt in c['outline']])
        if c['step_outline']:
            p.poly('INDEX','step/'+key,[xy(pt) for pt in c['step_outline']])
    for beam in q['envelope'].get('beams',[]):
        if beam.get('polygon'):
            p.poly('NOTE','beam',[xy(pt) for pt in beam['polygon']])
    g.base()
    lights=[pt for pt in d['points'] if pt['kind']=='light' and pt.get('point_subtype')!='wall_light']
    for light in lights:
        x,y=xy(light['xy_mm'])
        if 20<x<281 and 39<y<256:
            _mark(p,'light',x,y,'TRIAL' if light['source']=='trial' else 'CARD','light/'+light['id'])
            g.occupied.append((x-5,y-5,x+5,y+5))
    rows=[]
    for rid,room in g.rooms.items():
        c=rooms.get(rid)
        style=c['style'] if c else '待核'
        drop=c and c.get('drop_mm')
        if c:
            g.chain(rid)
        g.room(rid,g.name(rid),rid if not c else rid+'  '+style,'LEVEL' if c else 'NOTE')
        rows.append((rid,g.name(rid),style,'待核' if drop is None else f'{drop:g}',
                     sum(pt['room_id']==rid for pt in lights) or '—'))
    legend=[('outline','顶面范围，内框表示跌级边界','LEVEL')]
    if lights:
        legend.append(('light','顶灯索引，试排用橙色，卡片用蓝色','TRIAL'))
    opt=d['options']
    note=('现场净高待复尺。' if opt.get('height_source')=='default' else
          f"项目净高输入 {opt['height_mm']:g} mm，标高基准待核。")
    g.side('顶面分区表',('分区','名称','形式','下吊','顶灯'),[15,25,32,19,18],rows,legend,
           [note,'下吊为委托要求值，顶灯列仅统计本图点位。',
            '顶面范围按分区轮廓标示，现场梁底与原顶待核。',
            '送回风口、检修位置与设备净空需结合专业资料。'])


def _point_type(point):
    spec=point.get('point_subtype')
    if spec=='weak_current_socket':
        return 'data'
    if spec=='wall_light':
        return 'wall_light'
    return point['kind']


def _anchors(g,points):
    """Keep the drawn symbol at the measured coordinate; shift just the label."""
    known=[]
    for pt in points:
        x,y=g.xy(pt['xy_mm'])
        if not (20<x<281 and 40<y<255):
            g.book.diagnostics.append(dict(kind='图面定位',objects=[pt['id']],
                                           reason=g.page.number+' 点位超出图幅，仅列入表格。'))
            continue
        known.append((pt,x,y))
        g.occupied.append((x-4,y-4,x+4,y+4))
    for pt,x,y in known:
        pen='TRIAL' if pt['source']=='trial' else 'CARD'
        tag='point/'+pt['id']
        _mark(g.page,_point_type(pt),x,y,pen,tag)
        room=g.rooms.get(pt.get('room_id'))
        sign=1 if not room or _centre(room['polygon'])[0]>=pt['xy_mm'][0] else -1
        width=max(12,min(25,len(pt['id'])*2.4+2))
        deltas=[(sign,0),(-sign,0),(0,1),(0,-1),(sign,1),(sign,-1),(-sign,1),(-sign,-1)]
        if room and pt['kind'] in ('socket','switch'):
            l,b,r,t=_box([g.xy(a) for a in room['polygon']])
            if min(abs(x-l),abs(x-r))<.1:
                away=1 if y-b<t-y else -1
                if min(y-b,t-y)<13:
                    away=-away
                deltas.insert(0,(sign,away))
            elif min(abs(y-b),abs(y-t))<.1:
                inward=1 if y-b<t-y else -1
                away=-sign if min(x-l,r-x)>14 else sign
                deltas[:0]=[(away,inward),(-away,inward),(0,inward)]
        chosen=None
        for n in (0,5,10,15):
            for dx,dy in deltas:
                u=x+dx*(4.8+width/2+n)
                v=y+dy*(7+n)
                rect=u-width/2,v-2.4,u+width/2,v+2.4
                if (rect[0]>16 and rect[2]<284 and rect[1]>36 and rect[3]<260
                        and not any(_collide(rect,r) for r in g.occupied)):
                    chosen=(u,v,rect,dx,dy)
                    break
            if chosen:
                break
        if not chosen:
            g.book.diagnostics.append(dict(kind='图面定位',objects=[pt['id']],
                                           reason=g.page.number+' 点号标注位置不足，详见表格。'))
            continue
        u,v,rect,dx,dy=chosen
        if n or (dx and dy):
            g.page.line('EDGE',tag,(x,y),(u-dx*width/2,v-dy*2.4))
        g.occupied.append(rect)
        g.page.text(pen,tag,u,v,pt['id'],2.6,width-1)


def _where(point):
    x,y=point['xy_mm']
    return f'{x:.0f} / {y:.0f}'


def _source(point):
    return '试排' if point['source']=='trial' else '卡片' if point['status']=='pass' else '卡待核'


def _z(point):
    return '待核' if point.get('height_mm') is None else f"{point['height_mm']:g}"


def _setout(g,points):
    """Dimension to the rectangular room reference, never to a guessed service shaft.

    For wall devices the along-wall dimension is meaningful only. Keep the
    text and line inside that room. The right-hand schedule remains exhaustive.
    """
    for point in points:
        rid=point.get('room_id')
        if rid not in g.rooms or point['status']=='risk':
            continue
        poly=[g.xy(v) for v in g.rooms[rid]['polygon']]
        l,b,r,t=_box(poly)
        if set(poly)!={(l,b),(l,t),(r,t),(r,b)}:
            continue
        x,y=g.xy(point['xy_mm'])
        if not (l<=x<=r and b<=y<=t):
            continue
        wall=point['kind'] in ('socket','switch') or _point_type(point)=='wall_light'
        vertical_wall=min(abs(x-l),abs(x-r))<.1
        horizontal_wall=min(abs(y-t),abs(y-b))<.1
        for axis in ('x','y'):
            if wall and not (horizontal_wall if axis=='x' else vertical_wall):
                continue
            offset_points=[]
            if axis=='x':
                for s in sorted((l,r),key=lambda a:abs(a-x)):
                    if abs(x-s)<13:
                        continue
                    for v in [y-7,y+7,y-11,y+11]:
                        if b+2<v<t-5:
                            lo,hi=sorted((x,s))
                            offset_points.append(((s,y),v,(lo-1,v-1,hi+1,v+4.3)))
            else:
                for s in sorted((b,t),key=lambda a:abs(a-y)):
                    if abs(y-s)<13:
                        continue
                    for u in [x+8,x-8,x+11,x-11,x+19,x-19]:
                        if l+9<u<r-2:
                            lo,hi=sorted((y,s))
                            offset_points.append(((x,s),u,(u-8.5,lo-1,u+1,hi+1)))
            for ref,offset,rect in offset_points:
                if any(_collide(rect,k) for k in g.occupied):
                    continue
                g.page.dim('datum/'+point['id']+'/'+axis,ref,(x,y),offset,axis)
                g.occupied.append(rect)
                break


def _electrical(q,book,light):
    d=book.data
    use_switch=not d['options'].get('lighting') or light
    if light:
        g=_Drawing(q,book,'E-01','照明与开关控制图','灯具中心    /    控制对应关系    /    双向定位见右表')
    else:
        g=_Drawing(q,book,'E-02','开关插座平面图' if use_switch else '插座与弱电平面图',
                   '用电设备对应关系    /    安装高度及回路待复核')
    kinds={'light'} if light else {'socket'}
    if use_switch:
        kinds.add('switch')
    points=[pt for pt in d['points'] if pt['kind'] in kinds]
    p,xy=g.page,g.xy
    lights={pt['id']:pt for pt in points if pt['kind']=='light'}
    switches={ref:pt['id'] for pt in points if pt['kind']=='switch' for ref in pt['links']}
    # Dashed control references and furniture outlines are not actual wiring.
    if light:
        for pt in points:
            if pt['kind']=='switch':
                for key in pt['links']:
                    if key in lights:
                        a,b=xy(pt['xy_mm']),xy(lights[key]['xy_mm'])
                        if all(20<x<281 and 40<y<255 for x,y in (a,b)):
                            _dashes(p,'LINK','controls/'+pt['id'],a,b)
    else:
        for item in q.get('placements',[]):
            box=[xy(a) for a in lv.build_placement_obb(item)]
            p.poly('LIGHT','equipment/'+item['id'],box)
            if item['category'] in services.POWER:
                x,y=_centre(box)
                g.occupied.append((x-6,y-3,x+6,y+3))
                p.text('NOTE','ref/'+item['id'],x,y,item['id'],2.6,11)
    g.base()
    _anchors(g,points)
    _setout(g,points)
    for rid in g.rooms:
        g.room(rid,g.name(rid))
    rows=[]
    for pt in points:
        name=pt['id']
        if pt['kind']=='light':
            refs=switches.get(name,'待核')
        else:
            refs='/'.join(pt['links']) or '待核'
        rows.append((name,pt.get('room_id') or '待核',_where(pt),_z(pt),refs,_source(pt)))
    if light:
        legend=[('light','灯位，橙色试排，蓝色点位卡','TRIAL'),
                ('switch','开关，点号对应受控灯位','TRIAL'),
                ('control','虚线表示控制关系，不表示线管走向','LINK')]
        notes=['灯具规格、安装基准与回路待专业复核。']
        title='灯位与控制表'
    else:
        legend=[('socket','电源插座，橙色试排，蓝色点位卡','TRIAL'),
                ('data','弱电插座，按点位卡落图','CARD')]
        if use_switch:
            legend.append(('switch','开关，控制对象按点位卡列示','CARD'))
        notes=['设备编号对应家具平面，弱电资料不全时留空。']
        pending=[s for issue in d['issues'] if issue['code']=='socket_pending' for s in issue['objects'][1:]]
        if pending:
            notes.append('未找到合适插座位置的对象  '+'、'.join(pending[:6]))
        title='电气点位与设备表'
    g.side(title,('点号','分区','X / Y','高度','关联','来源'),
           [16,14,30,15,18,16],rows,legend,
           ['图中尺寸至分区边，X / Y 为模型坐标取整值。',
            '卡待核表示卡片存在缺项或冲突。',*notes])


def _plumbing(q,book):
    from atlas_plans import symbol
    g=_Drawing(q,book,'W-01','给排水与设备定位图','用水设备索引    /    给水与排水接口    /    按已知点位核对')
    p,xy=g.page,g.xy
    equipment=[i for i in q.get('placements',[]) if i['category'] in services.WET]
    points=[pt for pt in g.d['points'] if pt['kind'] in ('water','drain')]
    g.base()
    rows=[]
    for item in equipment:
        key=item['id']
        symbol(p,item,xy)
        box=[xy(a) for a in lv.build_placement_obb(item)]
        x,y=_centre(box)
        g.occupied.append((x-5,y-3,x+5,y+3))
        p.text('INDEX','wet/'+key,x,y,key,2.5,9)
        refs=[('/'.join(pt['id'] for pt in points if pt['kind']==k and key in pt['links']) or '待核')
              for k in ('water','drain')]
        centre=_where(dict(xy_mm=_centre(lv.build_placement_obb(item))))
        rows.append((key,item['room_id'],_WET_NAMES.get(item['category'],item['category']),centre,*refs))
    _anchors(g,points)
    _setout(g,points)
    for rid in g.rooms:
        g.room(rid,g.name(rid))
    for pt in points:
        rows.append((pt['id'],pt.get('room_id') or '待核',pt['label'],_where(pt),_z(pt),_source(pt)))
    if points:
        rows.insert(len(equipment),('点号','分区','类型','接口 X / Y','高度','来源'))
    g.side('用水设备与接口表',('设备','分区','名称','中心 X / Y','给水','排水'),
           [14,14,19,30,16,16],rows,
           [('water','给水点，依据已录入点位卡','CARD'),('drain','排水点，依据已录入点位卡','CARD')],
           [f'已落位用水设备 {len(equipment)} 件，关联专业点位 {len(points)} 个。',
            '中心坐标按设备外廓中点取整，接口位置另核。',
            '点位标注至分区边，缺给排水点位卡时不补位。',
            '现场标高及基准待核，卡待核表示有缺项或冲突。',
            '立管、坡向、管径和接驳需结合专业资料确认。'])


def draw(q,book):
    """Render only the commissioned trades, using one shared coordination pass."""
    scope=book.data['options']
    if scope.get('floor'):
        _floor(q,book)
    if scope.get('ceiling'):
        _ceiling(q,book)
    if scope.get('lighting'):
        _electrical(q,book,True)
    if scope.get('power'):
        _electrical(q,book,False)
    if scope.get('plumbing'):
        _plumbing(q,book)
