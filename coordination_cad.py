"""Native model-space review sheets. Every coordinate comes from the locked plan."""
from math import dist, ceil
import re
from ezdxf.lldxf import const
import geometry_reviewer as gr
import layout_validator as lv
import joinery_cad as primitives
from design_director import fingerprint
from design_research import coordination

APP='COORDQA'
KEY='coordination'
VIEW='X-CO-VIEW'
# line weight, AutoCAD colour index, print colour
STYLE={
    'INK':(35,7,'#173B43'), 'NOTE':(18,7,'#405D63'), 'LIGHT':(13,8,'#96AAA9'),
    'EDGE':(18,8,'#739095'), 'WALL':(60,7,'#183D42'), 'OPEN':(30,5,'#326587'),
    'TILE':(15,8,'#739C9C'), 'TRIAL':(40,30,'#AA4927'), 'CARD':(40,5,'#215997'),
    'LINK':(20,30,'#B56133'), 'LEVEL':(30,4,'#007569'), 'INDEX':(25,4,'#056D65')}
LAYERS={'X-CO-'+k:v for k,v in STYLE.items()}


def fit(w,h,maxw,maxh):
    minimum=max(w/maxw,h/maxh)
    return next((v for v in (20,25,30,40,50,60,75,100,125,150,200) if v>=minimum),ceil(minimum))


def clean(text):
    return re.sub(r'\s{2,}','   ',str(text).replace('\n',' ').replace('\r',' ')).replace('%%','% %')[:110]


class Sheet:
    """The page uses bottom-left paper coordinates. Geometry is stored full-size in CAD."""
    def __init__(self,number,title,subtitle,scale,corner,d):
        self.scale=scale
        self.number=number
        self.x,self.y=corner[0],corner[1]-297*scale
        self.items=[]
        self.labels=[]
        self.box('INK','frame',9,9,402,279)
        self.line('INK','head',(17,262),(403,262))
        self.line('INK','foot',(17,33),(403,33))
        self.text('INK','title',18,278,title,5.2,226,'left')
        self.text('NOTE','subtitle',18,268,subtitle,2.65,275,'left')
        self.text('INDEX','number',402,278,number+'     /     '+d['candidate'],4.25,82,'right')
        self.text('NOTE','scale',402,268,f'A3      1 : {scale}      mm',2.7,65,'right')
        self.text('TRIAL','warning',18,24,'专业联动校审稿    /    试排待核，禁止用于施工或下单',3.3,200,'left')
        self.text('NOTE','scope',18,15,'分区边界仅用于定位。图中尺寸按毫米计，现场净高、门窗及隐蔽条件须复核。',2.55,235,'left')
        self.text('INK','identity',402,24,'方案版本    '+d['layout_hash'][7:23],2.95,93,'right')
        self.text('NOTE','status',402,15,'室内设计助理    /    跨专业图纸校审',2.6,93,'right')

    def at(self,p):
        return [self.x+p[0]*self.scale,self.y+p[1]*self.scale]

    def add(self,style,kind,tag,pts,text='',h=0):
        tag=self.number+'/'+tag
        if len(tag.encode('utf8'))>220:
            tag=tag[:26]+'-'+fingerprint(tag)[:24]
        self.items.append(dict(tag=tag,kind=kind,layer='X-CO-'+style,points=[self.at(p) for p in pts],
                               text=text,height=h*self.scale))

    def line(self,style,tag,a,b):
        if dist(a,b)*self.scale>=1:
            self.add(style,'LINE',tag,[a,b])

    def poly(self,style,tag,pts):
        if pts[0]==pts[-1]:
            pts=pts[:-1]
        self.add(style,'LWPOLYLINE',tag,pts)

    def box(self,style,tag,x,y,w,h):
        self.poly(style,tag,primitives.box(x,y,w,h))

    def text(self,style,tag,x,y,value,h=2.5,limit=100,align='center',avoid=False):
        s=clean(value)
        # Reserve the full typographic footprint, including lower-case descenders.
        units=sum(1.42 if ord(c)>255 else .87 for c in s)
        h=min(h,limit/max(1,units))
        width=units*h
        x+=width/2 if align=='left' else -width/2 if align=='right' else 0
        def free(x,y):
            return all(abs(x-u)>(width+w)/2+2 or abs(y-v)>(h+t)*.95+1 for u,v,w,t in self.labels)
        if avoid:
            for dx,dy in ((0,0),(0,7),(0,-7),(12,0),(-12,0),(12,7),(-12,-7),(0,14),(0,-14)):
                if free(x+dx,y+dy):
                    x,y=x+dx,y+dy
                    break
        self.labels.append((x,y,width,h))
        self.add(style,'TEXT',tag,[(x,y)],s,h)


def _plan(page,q,data,mode,rows):
    k=page.scale
    outline=q['envelope']['boundary_polygon']
    xs,ys=zip(*outline)
    ox,oy=154-(min(xs)+max(xs))/(2*k),148-(min(ys)+max(ys))/(2*k)
    def xy(p):
        return [ox+p[0]/k,oy+p[1]/k]
    def path(style,tag,poly):
        page.poly(style,tag,[xy(p) for p in poly])
    page.line('LIGHT','panel',(293,42),(293,253))
    path('LIGHT','envelope',outline)
    for i,r in enumerate(data['rooms']):
        path('EDGE',f'room{i}',r['polygon'])
    if mode in ('power','lighting','water'):
        for i,f in enumerate(q.get('placements',[])):
            path('LIGHT',f'item{i}',lv.build_placement_obb(f))
    if mode=='lighting':
        for i,r in enumerate(data['ceiling']):
            path('LEVEL',f'ceiling{i}',r['outline'])
            if r['step_outline']:
                path('LEVEL',f'step{i}',r['step_outline'])
    if mode=='floor':
        for r in data['floors']:
            for j,(a,b) in enumerate(r['seams']):
                page.line('TILE',f"{r['room_id']}/seam{j}",xy(a),xy(b))
    for i,(_,a,b) in enumerate(gr.solid_segments(q)):
        page.line('WALL','wall'+str(i),xy(a),xy(b))
    for n,op in enumerate(q['envelope'].get('openings',[])):
        if op.get('action')!='demolish':
            a,b=gr.opening_span(op)
            page.line('OPEN','opening'+str(n),xy(a),xy(b))
    points={p['id']:p for p in rows}
    if mode=='lighting':
        for i,p in enumerate(rows):
            if p['kind']!='switch':
                continue
            for j,ref in enumerate(p['links']):
                if ref in points and points[ref]['kind']=='light':
                    page.line('LINK',f'link{i}-{j}',xy(p['xy_mm']),xy(points[ref]['xy_mm']))
    for i,p in enumerate(rows):
        x,y=xy(p['xy_mm'])
        if not (15<x<289 and 38<y<258):
            continue  # An invalid card remains in the register, outside the drawing border.
        pen='TRIAL' if p['source']=='trial' else 'CARD'
        tag='point/'+p['id']
        if p['kind']=='light':
            page.poly(pen,tag,[(x-2.6,y),(x,y+2.6),(x+2.6,y),(x,y-2.6)])
        else:
            page.box(pen,tag,x-1.75,y-1.75,3.5,3.5)
        page.text(pen,tag+'/id',x,y+5.6,p['id'],2.55,22,avoid=True)
        page.labels.append((x,y,5.2,2.6))
    for i,r in enumerate(data['rooms']):
        a,b=zip(*r['polygon'])
        center=[(min(a)+max(a))*.5,(min(b)+max(b))*.5]
        if not lv.point_in_polygon(center,r['polygon']):
            center=r['polygon'][0]
        x,y=xy(center)
        page.text('INK',f'area{i}',x,y-(7 if mode=='lighting' else 0),r['id'],2.65,24,avoid=True)
    page.line('INDEX','scale-line',(22,42),(22+1000/k,42))
    for n in range(2):
        x=22+1000*n/k
        page.line('INDEX','tick'+str(n),(x,41),(x,43))
    page.text('INDEX','scale-label',38+1000/k,42,'1000 mm',2.25)
    if mode=='floor':
        tab=['分区     面积 m²     整格     裁切     最小边条']
        for r in data['floors']:
            edge=r['min_edge_mm']
            tab.append(f"{r['room_id']}    {r['area_m2']:.2f}       {r['full_count']}       {r['cut_count']}       "+
                       ('待核' if edge is None else f'{edge:.1f}'))
        total=data['stats']['floor_m2']
        foot=[f'试排区域合计    {total:.2f} m²','网格按净轮廓裁切，未计缝宽。','与房产面积和订货量分开核算。']
    else:
        tab=['点号     分区     用途     关联对象     依据']
        for p in rows:
            link='、'.join(p.get('links',[])) or '—'
            tab.append(f"{p['id']}    {p['room_id'] or '待核'}    {p['label']}    {link}    "+
                       ('试排' if p['source']=='trial' else '卡片')+('  !' if p['status']=='risk' else ''))
        if mode=='lighting':
            tab.extend(f"{r['room_id']}    {r['style']}    下吊 "+('待核' if r['drop_mm'] is None else str(r['drop_mm']))
                       for r in data['ceiling'])
            foot=['菱形为灯位，方形为开关。','连线只表示控制关系，不表示走线。','顶面做法、安装高度与梁位待核。']
        elif mode=='power':
            foot=['插座与家具按编号对应。','橙色为试排，蓝色点位来自卡片。','安装高度和设备接口须逐项核实。']
        else:
            foot=['仅核对点位卡与用水设备。','管线、坡度和接口条件待核。']
            if not rows:
                tab+=['尚无可定位的给排水卡片。','待核对设备、立管和接口资料。','未在空白分区推定厨卫位置。']
    if len(tab)>21:
        tab=tab[:20]+['其余项目见联动数据清单。']
    for i,s in enumerate(tab):
        page.text('INDEX' if not i else 'NOTE','row'+str(i),301,249-8.2*i,s,2.6,100,'left')
    page.line('LIGHT','panel-rule',(301,74),(401,74))
    for i,s in enumerate(foot):
        page.text('INDEX' if not i else 'NOTE','memo'+str(i),301,66-i*9,s,2.7,99,'left')


def _face(page,e,col,row,point_map):
    k=page.scale
    w,h=e['length_mm']/k,e['height_mm']/k
    cx,cy=112+col*196,204-row*110
    x,y=cx-w/2,cy-h/2
    idx=e['id']
    def to(a):
        return x+a[0]/k,y+a[1]/k
    def mark(label,s,dy,pen='NOTE',sz=2.6):
        page.text(pen,idx+'/'+label,cx,cy+dy,s,sz,178)
    a,b=e['a'],e['b']
    title=f"{idx}     /     边长 {e['length_mm']:.1f}     /     "
    title+=('墙段投影' if e.get('wall_spans_mm') else '分区边界，墙体待核')
    mark('title',title,45,'INDEX',3.15)
    mark('dir',f"起点 ({a[0]:.0f}, {a[1]:.0f})    至    ({b[0]:.0f}, {b[1]:.0f})",37)
    page.box('LIGHT',idx+'/extent',x,y,w,h)
    for j,(s,t) in enumerate(e['wall_spans_mm']):
        page.box('LEVEL',idx+'/wall'+str(j),x+s/k,y,(t-s)/k,h)
    for j,(p,q) in enumerate(e['seams']):
        page.line('TILE',idx+'/seam'+str(j),to(p),to(q))
    for j,o in enumerate(e['openings']):
        left=x+o['x_mm']/k
        width=o['width_mm']/k
        sill,height=o.get('sill_mm'),o.get('height_mm')
        tag=idx+'/opening'+str(j)
        if sill is None or height is None:
            for side,u in enumerate((left,left+width)):
                page.line('OPEN',tag+'/edge'+str(side),(u,y),(u,y+h))
        else:
            page.box('OPEN',tag,left,y+sill/k,width,height/k)
        if width>=8:
            page.text('OPEN',tag+'/no',left+width/2,cy,o['id'],2.45,width-1,avoid=True)
    for j,p in enumerate(e['points']):
        x0=x+p['x_mm']/k
        tag=idx+'/ref'+str(j)
        style='TRIAL' if point_map[p['id']]['source']=='trial' else 'CARD'
        if p['z_mm'] is None:
            # A tick OUTSIDE the wall is a horizontal projection, never a zero-height outlet.
            page.line(style,tag,(x0,y-1),(x0,y-4))
        else:
            page.box(style,tag,x0-1.4,y+p['z_mm']/k-1.4,2.8,2.8)
    refs='    '.join(f"{p['id']}  X {p['x_mm']:g}  Z "+('待核' if p['z_mm'] is None else str(p['z_mm']))
                       for p in e['points'])
    ops='    '.join(o['id']+f"  宽 {o['width_mm']:.1f}" for o in e['openings'])
    if refs:
        mark('refs',refs,-38,'TRIAL')
    if ops:
        mark('op',ops,-46 if refs else -38,'OPEN')


def sheets(layout,d):
    if d['layout_hash']!=lv.exact_layout_hash(layout):
        raise ValueError('联动校审稿与布局版本不符')
    options=d['options']
    result=[]
    xs,ys=zip(*layout['envelope']['boundary_polygon'])
    def page(code,title,note,k):
        prev=result[-1].y if result else min(ys)-12000
        result.append(Sheet('CO-'+code,title,note,k,(min(xs),prev-2000),d))
        return result[-1]
    k=fit(max(xs)-min(xs),max(ys)-min(ys),264,204)
    schedule=[
        ('lighting','01','顶面与灯控关系','绿色为顶面范围，连线标明控制对象。未明确用途的区域仅画底图。',('light','switch')),
        ('power','02','插座与设备对应','对照平面家具和立面索引。点位按卡片与试排分列，尚未确认的标高不落图。',('socket','switch','other')),
        ('water','03','给排水定位核对','只定位有资料的点位。底图显示墙段、门窗及已布置的家具。',('water','drain')),
        ('floor','04','地面铺装试排','试算模数 %g × %g mm，网格止于各分区净边。'%tuple(options['floor_tile_mm']),())]
    for mode,number,title,note,kinds in schedule:
        if not {'lighting':options['lighting'] or options['ceiling'],'power':options['power'],
                'water':options['plumbing'],'floor':options['floor']}[mode]:
            continue
        points=[p for p in d['points'] if p['kind'] in kinds]
        _plan(page(number,title,note,k),layout,d,mode,points)
    point_map={p['id']:p for p in d['points']}
    n=0
    for r in d['rooms']:
        group=[e for e in d['elevations'] if e['room_id']==r['id']]
        for i in range(0,len(group),4):
            chunk=group[i:i+4]
            n+=1
            scale=fit(max(e['length_mm'] for e in chunk),max(e['height_mm'] for e in chunk),176,61)
            caption='室内看向墙面，左起为 X，向上为 Z。绿框是有依据的墙段，蓝线为开口，框下短线只标水平投影。'
            tile='    /    墙面 %g × %g'%tuple(options['wall_tile_mm']) if options['walls'] else ''
            p=page(f'E{n:02d}',r['id']+f"    分区展开    /    试算高 {options['height_mm']:g}"+tile,caption,scale)
            p.line('LIGHT','split',(18,149),(402,149))
            p.line('LIGHT','axis',(210,43),(210,251))
            for j,e in enumerate(chunk):
                _face(p,e,j%2,j//2,point_map)
    return result


def draw(doc,layout):
    pages=sheets(layout,coordination.build(layout))
    for e in list(doc.modelspace()):
        if e.dxf.layer.startswith('X-CO-') or e.has_xdata(APP):
            doc.modelspace().delete_entity(e)
    if APP not in doc.appids:
        doc.appids.new(APP)
    for name,(weight,color,_) in LAYERS.items():
        layer=doc.layers.get(name) if name in doc.layers else doc.layers.new(name)
        layer.dxf.lineweight=weight
        layer.dxf.color=color
        layer.dxf.plot=1
        layer.on()
        layer.thaw()
    if VIEW not in doc.layers:
        doc.layers.new(VIEW,dxfattribs={'plot':0})
    # Only generated paper layouts are refreshed. Project layers and tabs stay untouched.
    for page in pages:
        primitives.emit(doc,page.items,app=APP)
        if page.number in doc.layouts:
            tab=doc.layout(page.number)
            tab.delete_all_entities()
        else:
            tab=doc.layouts.new(page.number)
        tab.page_setup(size=(420,297),margins=(0,0,0,0),units='mm',scale=(1,1))
        vp=tab.add_viewport(center=(210,148.5),size=(410,287),view_center_point=page.at((210,148.5)),
                            view_height=287*page.scale,dxfattribs={'layer':VIEW})
        vp.dxf.flags|=const.VSF_LOCK_ZOOM
    if pages:
        doc.layouts.set_active_layout(pages[0].number)
    return pages


def tabs(doc, *, names=None):
    """Read back viewport placements too. Correct model coordinates can still print off sheet."""
    rows=[]
    for tab in doc.layouts:
        if (tab.name not in names if names is not None else not tab.name.startswith('CO-')):
            continue
        # Inactive AutoCAD layouts export both viewport ID and status as zero.
        # Ignore the paper viewport, retain the model viewport and its off flag.
        views=tab.query('VIEWPORT')
        paper=tab.dxf_layout.dxf
        a3=(abs(paper.paper_width-420)<.01 and abs(paper.paper_height-297)<.01
            and paper.plot_paper_units==1 and paper.plot_rotation==0
            and paper.scale_numerator==paper.scale_denominator==1
            and abs(paper.plot_origin_x_offset)<.01 and abs(paper.plot_origin_y_offset)<.01)
        inactive=all(v.dxf.id==0 and v.dxf.status==0 for v in views)
        for v in views:
            if v.dxf.id==1 or (inactive and v.dxf.layer=='VIEWPORTS' and v.dxf.width>420):
                continue
            bad_flags=(const.VSF_TURN_VIEWPORT_OFF | const.VSF_NON_RECTANGULAR_CLIPPING |
                       const.VSF_PERSPECTIVE_MODE | const.VSF_FRONT_CLIPPING | const.VSF_BACK_CLIPPING)
            rows.append(dict(name=tab.name,center=list(v.dxf.center)[:2],width=v.dxf.width,
                height=v.dxf.height,origin=list(v.dxf.view_center_point)[:2],model_height=v.dxf.view_height,
                visible=a3 and (inactive or v.dxf.status>0) and v.dxf.layer==VIEW and not (v.dxf.flags & bad_flags)
                        and not v.dxf.invisible and not v.dxf.view_twist_angle and tuple(v.dxf.view_target_point)==(0,0,0)
                        and not v.frozen_layers and tuple(v.dxf.view_direction_vector)==(0,0,1)))
    return rows


def check_pages(pages,features):
    items=[r for page in pages for r in page.items]
    errors=primitives.compare(items,features.get(KEY,[]),label='专业联动')
    views=features.get('coordination_views',[])
    if len(views)!=len(pages):
        errors.append('校审图视口数量不符')
    for p in pages:
        if not any(v['name']==p.number and v['visible'] and dist(v['center'],[210,148.5])<.01
                   and abs(v['width']-410)<.01 and abs(v['height']-287)<.01
                   and dist(v['origin'],p.at((210,148.5)))<.01
                   and abs(v['model_height']-287*p.scale)<.01 for v in views):
            errors.append(p.number+' 视口位置或比例不符')
    return errors


def verify(session,measured,report):
    d=coordination.build(session.locked_layout)
    digest=fingerprint(d)
    plan=session.director
    if digest!=plan.get('decision',{}).get('coordination_hash') or digest!=fingerprint(plan.get(KEY)):
        return ['联动数据或来源方案版本已变化']
    pages=sheets(session.locked_layout,d)
    errors=check_pages(pages,measured.drawing_features)
    report[KEY]=dict(hash=digest if not errors else None,sheets=[p.number for p in pages],
                     checked=sum(len(p.items) for p in pages),mismatches=len(errors),**d['stats'])
    for issue in d['issues']:
        report['pending_verify'].append(dict(parameter='联动校审 '+'、'.join(issue['objects'][:6]),
                reason=issue['detail'],confirm_owner='专业深化'))
    return errors


def export_book(session,measured,report):
    """Build only from the verified, reopened CAD geometry of the current run."""
    from pathlib import Path
    from hashlib import sha256
    import coordination_pdf
    d=session.director[KEY]
    audit=report[KEY]
    if not report['release_to_human_gate_2'] or audit.get('mismatches') or audit.get('hash')!=fingerprint(d):
        raise ValueError('尚未完成本版联动图纸核验')
    if measured.dwg_layout_hash!=session.locked_layout_hash or measured.insunits!=4:
        raise ValueError('图纸版本或单位错误，不能制作联动校审册')
    src=Path(measured.file_path)
    target=src.with_name('coordination-review.pdf')
    paths={'dwg':src.with_name('drawing.dwg'),'dxf':src}
    hashes={k:sha256(p.read_bytes()).hexdigest() for k,p in paths.items()}
    pages=sheets(session.locked_layout,d)
    book,records=coordination_pdf.render(pages,measured.drawing_features)
    if any(hashes[k]!=sha256(p.read_bytes()).hexdigest() for k,p in paths.items()):
        raise ValueError('制作校审册时图纸已变化，需要重新核验')
    temp=target.with_suffix('.tmp')
    temp.write_bytes(book)
    temp.replace(target)
    audit.update(files=dict(hashes,pdf=sha256(book).hexdigest()),
                 pdf=dict(pages=len(records),format='A3',checked=True))
