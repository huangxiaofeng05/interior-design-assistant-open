"""Architectural plans on the common A3 atlas. Geometry stays in the approved coordinate frame."""
import math
import geometry_reviewer as gr
import layout_validator as lv
from coordination_cad import fit


_NAMES = dict(sofa='沙发',tv_cabinet='电视柜',shoe_cabinet='鞋柜',coffee_table='茶几',
              bed='床',wardrobe='衣柜',nightstand='床头柜',desk='书桌',desk_chair='书椅',
              basin='台盆',toilet='坐便器',shower='淋浴区',washer='洗衣机',cabinet='储物柜',
              kitchen='操作台',sink='水槽',fridge='冰箱',dining_table='餐桌',bench='长凳',
              dining_chair='餐椅',bookcase='书柜',washing_machine='洗衣机')
_OPEN={'door':'门扇','window':'窗','opening':'洞口','passage':'过道'}


def _frame(a,b):
    length=math.dist(a,b)
    dx,dy=((b[i]-a[i])/length for i in (0,1))
    def at(u,v):
        return a[0]+dx*u-dy*v,a[1]+dy*u+dx*v
    return length,at


def _oval(fn,x,y,rx,ry):
    return [fn(x+rx*math.cos(math.pi*i/12),y+ry*math.sin(math.pi*i/12)) for i in range(24)]


def _rect(fn,x,y,u,v):
    return [fn(x,y),fn(u,y),fn(u,v),fn(x,v)]


def symbol(page,p,xy):
    """Furniture details are schematic. The boundary alone represents the stored footprint."""
    pts=lv.build_placement_obb(p)
    tag='furn/'+p['id']
    page.poly('INK',tag,[xy(v) for v in pts])
    a,b,_,d=pts
    w,h=p['size_mm']['width'],p['size_mm']['depth']
    key=p['category']
    key=next((k for k,v in _NAMES.items() if v==key),key)
    def uv(x,y):
        return xy(tuple(a[i]+(b[i]-a[i])*x+(d[i]-a[i])*y for i in range(2)))
    # Interior graphic templates turn in local coordinates, including rotated poses.
    def at(x,y):
        return uv(1-y,x) if w>h else uv(x,y)
    front=p.get('front_axis')
    def face(x,y):
        if front=='+x':
            return uv(y,1-x)
        if front=='-x':
            return uv(1-y,x)
        if front=='-y':
            return uv(1-x,1-y)
        return uv(x,y)
    def stroke(k,p1,p2):
        page.line('EDGE',tag+'/'+k,p1,p2)
    def path(k,points):
        page.poly('EDGE',tag+'/'+k,points)
    if key=='bed':
        n=2 if min(w,h)>=1350 else 1
        for i in range(n):
            path('pillow'+str(i),_rect(at,(i+.12)/n,.045,(i+.88)/n,.205))
        stroke('throw',at(.02,.26),at(.98,.26))
        stroke('fold',at(.02,.31),at(.98,.31))
        stroke('corner',at(.73,.31),at(.98,.51))
    elif key in ('wardrobe','cabinet','shoe_cabinet','tv_cabinet','bookcase'):
        fn=face if front else at
        if not front:
            fn=lambda x,y:at(y,x)
        span=h if front in ('+x','-x') else w if front else max(w,h)
        n=min(10,max(1,round(span/600)))
        for i in range(1,n):
            stroke('bay'+str(i),fn(i/n,0),fn(i/n,1))
        stroke('face',fn(.03,.89),fn(.97,.89))
        if key=='wardrobe':
            stroke('rail',fn(.12,.45),fn(.88,.45))
            for i in range(n*3):
                u=.12+.74*i/(n*3)
                stroke('coat'+str(i),fn(u,.28),fn(u+.04,.62))
    elif key in ('sofa','bench'):
        fn=face if front else lambda x,y:at(y,x)
        n=min(6,max(1,round(max(w,h)/740)))
        for i in range(n):
            path('seat'+str(i),_rect(fn,.05+.90*i/n,.22,.045+.90*(i+1)/n,.94))
        path('back',_rect(fn,.05,.045,.945,.19))
    elif key in ('desk_chair','dining_chair','chair'):
        path('seat',_rect(face,.08,.26,.92,.89))
        stroke('back',face(.09,.14),face(.91,.14))
    elif key in ('coffee_table','dining_table','desk','nightstand'):
        path('top',_rect(uv,.07,.07,.93,.93))
    elif key in ('sink','basin'):
        path('bowl',_oval(at,.5,.5,.33,.35) if key=='basin' else _rect(uv,.14,.17,.86,.83))
        path('drain',_oval(uv,.5,.5,.055,.055))
    elif key=='toilet':
        path('seat',_oval(at,.5,.37,.40,.31))
        path('bowl',_oval(at,.5,.37,.25,.19))
        path('tank',_rect(at,.08,.72,.92,.92))
    elif key in ('shower','fridge'):
        stroke('diag1',uv(0,0),uv(1,1))
        stroke('diag2',uv(0,1),uv(1,0))
    elif key in ('washer','washing_machine'):
        path('drum',_oval(uv,.5,.5,.38,.38))
        path('rim',_oval(uv,.5,.5,.32,.32))
    elif key=='kitchen':
        path('counter',_rect(uv,.08,.04,.92,.96))


def _opening(page,o,xy):
    a,b=gr.opening_span(o)
    length,at=_frame(a,b)
    tag='open/'+o['id']
    def fn(x,y): return xy(at(x,y))
    if 'window' in o.get('type',''):
        half=min(80,length/5)
        page.poly('OPEN',tag,_rect(fn,0,-half,length,half))
        page.line('OPEN',tag+'/glass',fn(0,0),fn(length,0))
        return
    if o.get('type')=='door' and o.get('hinge_pt') and o.get('latch_pt'):
        sign=1 if any(k in o.get('swing_dir','left') for k in ('left','ccw')) else -1
        angle=math.radians(o.get('swing_angle_deg',90))*sign
        arc=[fn(length*math.cos(i*angle/16),length*math.sin(i*angle/16)) for i in range(17)]
        for i in range(16):
            page.line('EDGE',tag+'/arc'+str(i),arc[i],arc[i+1])
        end=at(length*math.cos(angle),length*math.sin(angle))
        _,leaf=_frame(a,end)
        thick=o.get('leaf_thickness_mm') or 0
        if thick:
            page.poly('OPEN',tag+'/leaf',[xy(p) for p in _rect(leaf,0,-thick/2,length,thick/2)])
        else:
            page.line('OPEN',tag+'/leaf',xy(a),xy(end))
        return
    # An untyped passage has no door leaf; mark its two jambs only.
    for i,x in enumerate((0,length)):
        page.line('OPEN',tag+'/jamb'+str(i),fn(x,-45),fn(x,45))


def _wall_hatch(page,tag,fn,length,half):
    step=3.8*page.scale
    if 2*half<1.25*page.scale:
        return
    for n in range(math.ceil((length+2*half)/step)):
        u=step*(n+.5)-2*half
        left=max(0,-u)
        right=min(2*half,length-u)
        if right-left>page.scale*.4:
            page.line('EDGE',tag+'/h'+str(n),fn(u+left,left-half),fn(u+right,right-half))


def base(page,q,xy,furniture=False,hatch=False):
    """Shared wall, window and furniture underlay. xy maps world mm onto paper mm."""
    env=q['envelope']
    # A host wall may still run through a window. Clip it at the same spans as doors.
    windows=[dict(o,type='opening',passable=True) if 'window' in o.get('type','') else o
             for o in env.get('openings',[])]
    shell=dict(q,envelope=dict(env,openings=windows))
    if not env.get('walls'):
        page.poly('LIGHT','perimeter',[xy(p) for p in env['boundary_polygon']])
    for i,(wall,a,b) in enumerate(gr.solid_segments(shell)):
        tag=f"wall/{wall['id']}/{i}"
        pen='INDEX' if wall.get('action')=='new' else 'WALL'
        half=(wall.get('thickness_mm') or 0)*.5
        if half>0:
            length,at=_frame(a,b)
            page.poly(pen,tag,[xy(p) for p in _rect(at,0,-half,length,half)])
            if hatch:
                _wall_hatch(page,tag,lambda u,v:xy(at(u,v)),length,half)
        else:
            page.line(pen,tag,xy(a),xy(b))
    for o in env.get('openings',[]):
        if o.get('action')!='demolish':
            _opening(page,o,xy)
    if furniture:
        for p in q.get('placements',[]):
            symbol(page,p,xy)


def _bounds(points):
    xx,yy=zip(*points)
    return min(xx),min(yy),max(xx),max(yy)


def _sheet(book,q,code,title,note,chains=False):
    x,y,u,v=_bounds(q['envelope']['boundary_polygon'])
    scale=fit(u-x,v-y,224 if chains else 256,166 if chains else 199)
    page=book.page(code,title,note,scale)
    def xy(p):
        return (156+(p[0]-(x+u)/2)/scale,148+(p[1]-(y+v)/2)/scale)
    page.line('EDGE','guide',(294,39),(294,255))
    return page,xy


def _register(page,title,columns,rows,notes):
    page.text('INDEX','register',302,249,title,3.5,100,'left')
    page.line('INK','rule',(302,242),(402,242))
    for j,(x,head) in enumerate(columns):
        page.text('NOTE','head'+str(j),x,236,head,2.45)
    page.line('EDGE','rule2',(302,231),(402,231))
    count=len(rows)
    if count>25:
        raise ValueError('单页索引超过 25 行，需续页')
    pitch=min(10.5,161/max(1,count))
    for i,row in enumerate(rows):
        y=231-(i+.5)*pitch
        for j,((x,_),value) in enumerate(zip(columns,row)):
            limits=[302]+[(a[0]+b[0])/2 for a,b in zip(columns,columns[1:])]+[402]
            page.text('INDEX' if j==0 else 'INK',f'cell{i}/{j}',x,y,str(value),2.45,
                      min(x-limits[j],limits[j+1]-x)*2-1)
        page.line('LIGHT',f'row{i}',(302,y-pitch/2),(402,y-pitch/2))
    page.line('INDEX','note-rule',(302,67),(402,67))
    for i,t in enumerate(notes):
        page.text('NOTE',f'note{i}',302,61-8*i,t,2.45,100,'left')


def _chunks(rows):
    for start in range(0,max(len(rows),1),25):
        yield start//25,rows[start:start+25]


def _dimension(page,q,xy,locate=False):
    # Three chains per axis. Use true projections; no rounding of shared split points.
    limits=_bounds(xy(p) for p in q['envelope']['boundary_polygon'])
    corners=[xy(p) for p in q['envelope']['boundary_polygon']]
    ops=[list(map(xy,gr.opening_span(o))) for o in q['envelope'].get('openings',[])
         if o.get('action')!='demolish']
    for i,axis in enumerate('xy'):
        start,end=limits[i],limits[i+2]
        def uv(a,b):
            return (a,b) if not i else (b,a)
        for sign in (-1,1):
            edge=limits[1-i+(2 if sign>0 else 0)]
            cuts=[start,end]
            def add(u):
                if start<u<end and min(abs(z-u) for z in cuts)>9:
                    cuts.append(u)
            if locate:
                for w in q['envelope'].get('walls',[]):
                    a,b=xy(w['start']),xy(w['end'])
                    center=(a[1-i]+b[1-i])/2
                    if (w.get('action')!='demolish' and abs(b[i]-a[i])<.01
                            and abs(center-edge)<(limits[3-i]-limits[1-i])*.5):
                        add(a[i])
            else:
                spans=sorted(ops,key=lambda pair:abs(edge-pair[0][1-i]))
                intervals=[]
                for a,b in spans:
                    if abs(a[1-i]-b[1-i])<.01 and abs(edge-a[1-i])<(limits[3-i]-limits[1-i])*.5:
                        low,high=sorted((a[i],b[i]))
                        if any(min(high,r)>max(low,l) for l,r in intervals):
                            continue
                        intervals.append((low,high))
                        add(a[i])
                        add(b[i])
            if len(cuts)==2:
                for a in corners:
                    add(a[i])
            key=axis+str(sign)
            cuts.sort()
            if len(cuts)>2:
                for n,(a,b) in enumerate(zip(cuts,cuts[1:])):
                    page.dim(f'chain{key}/{n}',uv(a,edge),uv(b,edge),edge+sign*10,axis)
            if sign==1:
                page.dim('total'+key,uv(start,edge),uv(end,edge),edge+sign*(20 if not i else 19),axis)


def _original(q):
    env=q['envelope']
    original={k:[dict(o,action='retain') for o in env.get(k,[]) if o.get('action')!='new']
              for k in ('walls','openings')}
    return dict(q,envelope=dict(env,**original))


def _tags(page,xy,entries):
    for op in entries:
        a,b=map(xy,gr.opening_span(op))
        x,y=(a[0]+b[0])/2,(a[1]+b[1])/2
        if abs(a[0]-b[0])>abs(a[1]-b[1]):
            y+=-6 if y>148 else 6
        else:
            x+=8 if x<156 else -8
        page.text('INDEX','tag/'+op['id'],x,y,op['id'],2.45,18,avoid=True)


def _survey(q,book):
    before=_original(q)
    openings=before['envelope']['openings']
    for n,chunk in _chunks(openings):
        page,xy=_sheet(book,q,'A-01'+(f'-{n+1}' if n else ''),'原始结构平面图',
                       '墙体与开口  /  外轮廓投影尺寸  /  现场结构性质待核',True)
        base(page,before,xy,hatch=True)
        _dimension(page,before,xy)
        _tags(page,xy,chunk)
        rows=[]
        for o in chunk:
            length=math.dist(*gr.opening_span(o))
            h=o.get('height_mm')
            rows.append((o['id'],_OPEN.get(o['type'],'开口'),f'{length:.0f}',f'{h:.0f}' if h else '待核'))
        _register(page,'门窗与洞口索引',[(312,'编号'),(336,'类型'),(361,'投影长'),(390,'高度')],rows,
                  ['门扇按铰点至锁边绘制。','分段尺寸为轮廓与开口投影，','按模型取整，复尺后再定位。'])
    env=q['envelope']
    changed=[o for k in ('walls','openings') for o in env.get(k,[]) if o.get('action') in ('new','demolish')]
    if not changed:
        return
    for n,chunk in _chunks(changed):
        page,xy=_sheet(book,q,'A-02'+(f'-{n+1}' if n else ''),'拆改平面图','橙色拆除范围  /  青色新建范围')
        base(page,q,xy)
        rows=[]
        for o in chunk:
            a,b=gr.opening_span(o)
            demo=o['action']=='demolish'
            page.line('TRIAL' if demo else 'INDEX','change/'+o['id'],xy(a),xy(b))
            rows.append((o['id'],'拆除' if demo else '新建',f'{math.dist(a,b):.0f}'))
        _tags(page,xy,chunk)
        _register(page,'改动索引',[(316,'编号'),(350,'动作'),(386,'线长')],rows,
                  ['承重性质、结构许可与隐蔽条件','须由相关专业核实。'])


def _datum(page,xy):
    # The point register, furniture and openings all reference the same model origin.
    x,y=xy((0,0))
    if not (21<x<277 and 43<y<242 and _free(page,x+7,y+5,9,4)):
        return
    page.line('INDEX','x',(x,y),(x+12,y))
    page.line('INDEX','y',(x,y),(x,y+12))
    page.text('INDEX','origin',x+7,y+5,'0,0',2.5)


def _plan(q,book,locate):
    code='P-02' if locate else 'P-01'
    for n,chunk in _chunks(q['placements']):
        page,xy=_sheet(book,q,code+(f'-{n+1}' if n else ''),
                       '平面尺寸定位图' if locate else '家具布置平面图',
                       '墙轴投影尺寸  /  家具中心坐标' if locate else '家具与设备外廓  /  编号对应右侧索引',locate)
        base(page,q,xy,furniture=True,hatch=not locate)
        rows=[]
        for p in chunk:
            a,_,b,_=lv.build_placement_obb(p)
            center=[(u+v)/2 for u,v in zip(a,b)]
            x,y=xy(center)
            page.text('INDEX','tag/'+p['id'],x,y,p['id'],2.35,18,avoid=True)
            size=p['size_mm']
            if locate:
                rows.append((p['id'],p.get('room_id') or '待核',f'{center[0]:.0f}',f'{center[1]:.0f}'))
            else:
                rows.append((p['id'],_NAMES.get(p['category'],p['category']),f"{size['width']:g} × {size['depth']:g}"))
        if locate:
            _dimension(page,q,xy,True)
            _datum(page,xy)
            _register(page,'家具中心定位',[(311,'编号'),(334,'分区'),(361,'X'),(389,'Y')],rows,
                      ['基点采用户型模型原点。','图面向右为 X 正向，向上为 Y 正向。','中心坐标按毫米取整。'])
        else:
            _room_names(page,q,xy)
            _register(page,'家具及设备明细',[(312,'编号'),(340,'品名'),(381,'宽 × 深')],rows,
                      ['按家具局部坐标列出占地尺寸。','家具细部为图例，设备以选型为准。','中心坐标见 P-02。'])


def _index(q,book):
    from atlas_details import index
    mapping=index(q)
    for n,chunk in _chunks(q.get('rooms',[])):
        page,xy=_sheet(book,q,'EL-00'+(f'-{n+1}' if n else ''),'室内立面索引图',
                       '视向箭头指向展开面  /  按分区编号查阅')
        base(page,q,xy,hatch=True)
        rows=[]
        for r in chunk:
            rid=r['id']
            refs=mapping.get(rid,[])
            codes=list(dict.fromkeys(s['code'] for s in refs))
            x,y,u,v=_bounds(xy(p) for p in r['polygon'])
            page.text('INK','room/'+rid,(x+u)/2,(y+v)/2,rid,2.8,16,avoid=True)
            for face in refs:
                a,b=xy(face['a']),xy(face['b'])
                length,at=_frame(a,b)
                sign=-1 if lv.point_in_polygon(at(length/2,-.1),[xy(p) for p in r['polygon']]) else 1
                for frac in (.5,.45,.55,.4,.6,.35,.65,.3,.7,.25,.75,.2,.8,.15,.85,.1,.9):
                    j=length*frac
                    tx,ty=at(j,sign*5.2)
                    if _free(page,tx,ty,3.2,3.5):
                        break
                tag='arrow/'+rid+face['letter']
                page.poly('INDEX',tag,[at(j,.5*sign),at(j+1.2,sign*2.8),at(j-1.2,sign*2.8)])
                page.text('INDEX',tag+'/letter',tx,ty,face['letter'],2.4,10)
            rows.append((rid,r.get('name') or rid,' / '.join(codes) or '待核'))
        _register(page,'分区与展开页',[(312,'编号'),(338,'分区'),(381,'图号')],rows,
                  ['字母对应展开面。','短边同样按房间轮廓索引。','分区边界以模型为准，现场待核。'])


def draw(q,book):
    _survey(q,book)
    _jambs(q,book)
    _plan(q,book,False)
    _plan(q,book,True)
    if book.data['options'].get('elevations'):
        _index(q,book)


def _free(page,x,y,width,height):
    return all(abs(x-u)>(width+w)/2+.5 or abs(y-v)>(height+t*1.3)/2+.6 for u,v,w,t in page.labels)


def _room_names(page,q,xy):
    occupied=[_bounds(xy(p) for p in lv.build_placement_obb(obj)) for obj in q['placements']]
    for op in q['envelope'].get('openings',[]):
        if op['type']=='door' and op.get('action')!='demolish':
            occupied.append(_bounds(xy(p) for p in lv.build_door_swing_polygon(op)))
    for r in q.get('rooms',[]):
        name=r.get('name') or r['id']
        outline=[xy(p) for p in r['polygon']]
        x,y,u,v=_bounds(outline)
        width=min(25,len(name)*3.9)+1
        cx,cy=(x+u)/2,(y+v)/2
        rank=[]
        for i in range(1,20):
            for j in range(1,20):
                tx,ty=x+(u-x)*i/20,y+(v-y)*j/20
                if any(l-width/2<tx<rr+width/2 and b-2.6<ty<t+2.6 for l,b,rr,t in occupied):
                    continue
                if all(lv.point_in_polygon(p,outline) for p in
                       [(tx+d,ty+h) for d in (-width/2,width/2) for h in (-2.4,2.4)]):
                    rank.append((math.hypot(tx-cx,ty-cy),tx,ty))
        if rank:
            _,a,b=min(rank)
            page.text('INK','name/'+r['id'],a,b,name,2.8,25)


def _jambs(q,book):
    ops=[op for op in q['envelope'].get('openings',[]) if op.get('action')!='demolish']
    if not ops:
        return
    for n,chunk in _chunks(ops):
        page,xy=_sheet(book,q,'A-03'+(f'-{n+1}' if n else ''),'门窗与洞口定位图',
                       '开口中点定位  /  门扇仅标铰点至锁边，安装洞宽另核',True)
        base(page,q,xy)
        _datum(page,xy)
        rows=[]
        for o in chunk:
            a,b=gr.opening_span(o)
            mx,my=[(u+v)/2 for u,v in zip(a,b)]
            rows.append((o['id'],f'{mx:.0f}',f'{my:.0f}'))
            ax,ay=xy(a)
            bx,by=xy(b)
            u,v=xy((mx,my))
            vertical=abs(ax-bx)<.01
            if vertical or abs(ay-by)<.01:
                for d in (9,-9,14,-14,19,-19):
                    tx,ty=(u+d-4.5,v) if vertical else (u,v+d+2)
                    if _free(page,tx,ty,9,3.5):
                        break
                page.dim('width/'+o['id'],(ax,ay),(bx,by),(u if vertical else v)+d,'y' if vertical else 'x')
                page.labels.append((tx,ty,9,2.8))
                if vertical:
                    u+=-8 if d>0 else 8
                else:
                    v+=-6 if d>0 else 6
            page.text('INDEX','tag/'+o['id'],u,v,o['id'],2.45,18,avoid=True)
        _register(page,'开口中点坐标',[(316,'编号'),(351,'X'),(386,'Y')],rows,
                  ['基点采用户型模型原点。','按图面向右、向上为正向。','门窗与洞口表见 S-01。'])
