"""Cabinet elevations and sections in model millimetres, with geometric CAD readback."""
from collections import Counter
import math
import ezdxf
from ezdxf.enums import TextEntityAlignment
from design_research import cabinet_sections

LAYERS={'A-CAB-ELEV':50,'A-CAB-PANEL':25,'A-CAB-SECT':35,'A-CAB-DIM':13,'A-CAB-INDEX':18,
        'A-CAB-NODE':25,'A-CAB-TRIAL':35}
APP='CABINETQA'
KEY='cabinet_evidence'


def box(x,y,w,h):
    return [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]


def section(c,bay):
    """Cut through the centre of a real bay. Z values come from the corresponding boards."""
    cut=bay['x_mm']+bay['width_mm']/2
    for p in c['panels']:
        if p['x_mm']<cut<p['x_mm']+p['width_mm']:
            yield p['id'],box(c['front_allowance_mm'],p['z_mm'],p['depth_mm'],p['height_mm'])
    p=c['back_panel']
    if p:
        yield p['id'],box(c['depth_mm']-p['depth_mm'],p['z_mm'],p['depth_mm'],p['height_mm'])


def origin(layout):
    boundary=layout['envelope']['boundary_polygon']
    return max(p[0] for p in boundary)+2000,min(p[1] for p in boundary)


def _group(c,x,y):
    """Generate native drawing objects with cabinet-local, stable identifiers."""
    errors=cabinet_sections.verify(c)
    if errors or c['status']=='blocked' or not c['bays']:
        raise ValueError('柜体记录不闭合，不能绘制 '+c['id']+'。'+'、'.join(errors[:3]))
    name=c['id']
    w,h,d=c['width_mm'],c['height_mm'],c['depth_mm']
    items=[]
    def add(layer,kind,tag,points,text='',height=0):
        pts=[[x+a,y+b] for a,b in points]
        items.append(dict(tag=name+'/'+tag,kind=kind,layer=layer,points=pts,text=text,height=height))
    def note(tag,at,s,size=42,layer='A-CAB-INDEX'):
        add(layer,'TEXT',tag,[at],str(s),size)
    def line(tag,a,b):
        add('A-CAB-DIM','LINE',tag,[a,b])
    def dim(key,a,b,z,label):
        line(key,(a,z),(b,z))
        for i,v in enumerate((a,b)):
            line(key+'/tick'+str(i),(v-16,z-16),(v+16,z+16))
        note(key+'t',((a+b)/2,z+42),label,38,'A-CAB-DIM')
    trial=c['source']=='trial'
    add('A-CAB-TRIAL' if trial else 'A-CAB-ELEV','LWPOLYLINE','elevation',box(0,0,w,h))
    for p in c['panels']:
        add('A-CAB-PANEL','LWPOLYLINE',p['id'],box(p['x_mm'],p['z_mm'],p['width_mm'],p['height_mm']))
    for i,bay in enumerate(c['bays']):
        left,bw=bay['x_mm'],bay['width_mm']
        dim(f'bay{i}',left,left+bw,h+105,f'{bw:g}')
        for k,s in enumerate(bay['sections']):
            size=min(42,bw/6,s['height_mm']/3)
            if size>=18:
                note(f'cell{i}-{k}',(left+bw/2,s['z_mm']+s['height_mm']/2),s['role'],size)
    dim('width',0,w,h+250,f'{w:g}')
    line('height',(-130,0),(-130,h))
    for i,z in enumerate((0,h)):
        line(f'level{i}',(-180,z),(-20,z))
    note('height_txt',(-260,h/2),f'{h:g}',42,'A-CAB-DIM')
    # Cut through the bay with most shelves and label its number, never an invented average.
    cut=max(c['bays'],key=lambda b:len(b['sections']))
    sx=w+560
    for i,(board,pts) in enumerate(section(c,cut)):
        add('A-CAB-SECT','LWPOLYLINE','cut/'+board,[(a+sx,b) for a,b in pts])
    dim('depth',sx,sx+d,h+250,f'{d:g}')
    note('section',(sx+d/2,-130),cut['id']+' 剖面',45)
    note('name',(w/2,-130),name+' 内部立面',45)
    caption='试放校审稿' if trial else ('方案参数待核' if c['status']=='concept' else '设计复核')
    note('status',((sx+d)/2,h+460),f"{c['room_id']}   {name}   {caption}   W{w:g}  D{d:g}  H{h:g}",56)
    # True-size detail fragments. They have their own drawing layer and node index.
    nx=sx+d+650
    t,pl,scribe=c['board_mm'],c['plinth_mm'],c['scribe_mm']
    back=c['back_mm']
    fragments=[
        [(0,0,scribe,260),(scribe,0,t,260),(scribe+t,0,min(215,c['bays'][0]['width_mm']),t)],
        [(0,0,t,pl),(0,pl,280,t)],
        [(260,0,back,260),(260-min(260,c['net_depth_mm']),260-t,min(260,c['net_depth_mm']),t)]]
    captions=[f'侧板 {t:g}   收口 {scribe:g}',f'底座 {pl:g}   底板 {t:g}',f'背板 {back:g}   净深 {c["net_depth_mm"]:g}']
    for i,node in enumerate(c['nodes']):
        offset=(2-i)*730+200
        for j,(a,b,dx,dy) in enumerate(fragments[i]):
            if dx>0 and dy>0:
                add('A-CAB-NODE','LWPOLYLINE',node['id']+f'/{j}',box(nx+a,offset+b,dx,dy))
        note('node'+str(i),(nx+135,offset-100),node['id']+'  '+captions[i],39)
    return items,nx+1500


def geometry(layout,records,*,preview=False):
    x,y=origin(layout)
    data=[]
    for c in records:
        if not preview and (c['source']!='placed' or c.get('trial')):
            raise ValueError('正式立面禁止使用试放柜体')
        items,dx=_group(c,x,y)
        data.extend(items)
        x+=dx
    return data


def setup(doc):
    if APP not in doc.appids:
        doc.appids.new(APP)
    if 'CABCN' not in doc.styles:
        doc.styles.new('CABCN',dxfattribs={'font':'msyh.ttc'})
    for k,weight in LAYERS.items():
        if k not in doc.layers:
            doc.layers.new(k,dxfattribs={'lineweight':weight})
        else:
            doc.layers.get(k).dxf.lineweight=weight


def emit(doc,items,*,app=APP):
    setup(doc)
    model=doc.modelspace()
    for v in items:
        pts=v['points']
        attrs={'layer':v['layer']}
        if v['kind']=='TEXT':
            e=model.add_text(v['text'],dxfattribs=dict(attrs,style='CABCN',height=v['height']))
            e.set_placement(pts[0],align=TextEntityAlignment.MIDDLE_CENTER)
        elif v['kind']=='LINE':
            e=model.add_line(*pts,dxfattribs=attrs)
        else:
            e=model.add_lwpolyline(pts,close=True,dxfattribs=attrs)
        e.set_xdata(app,[(1000,v['tag'])])


def read(entity,*,app=APP):
    kind=entity.dxftype()
    layer=str(entity.dxf.layer)
    tag=''
    if entity.has_xdata(app):
        values=entity.get_xdata(app)
        if values and values[0].code==1000:
            tag=str(values[0].value)
    text=''
    height=0
    layer_record=entity.doc.layers.get(layer) if entity.doc and layer in entity.doc.layers else None
    if (not layer_record or layer_record.is_off() or layer_record.is_frozen()
            or not layer_record.dxf.plot or entity.dxf.invisible
            or tuple(getattr(entity.dxf,'extrusion',(0,0,1)))!=(0,0,1)
            or getattr(entity.dxf,'thickness',0)!=0):
        pts=[]
    elif kind=='LWPOLYLINE' and entity.closed and not entity.has_arc and entity.dxf.elevation==0 and not entity.has_width:
        pts=[list(p) for p in entity.get_points('xy')]
    elif kind=='LINE' and not (entity.dxf.start.z or entity.dxf.end.z):
        pts=[list(p)[:2] for p in (entity.dxf.start,entity.dxf.end)]
    elif (kind=='TEXT' and entity.get_align_enum()==TextEntityAlignment.MIDDLE_CENTER and not entity.dxf.rotation
          and entity.dxf.hasattr('align_point') and not entity.dxf.align_point.z and not entity.dxf.insert.z
          and not entity.dxf.text_generation_flag and entity.dxf.style=='CABCN'):
        pts=[list(entity.dxf.align_point)[:2]]
        text=entity.dxf.text
        height=entity.dxf.height
    else:
        pts=[]
    return dict(tag=tag,kind=kind,layer=layer,points=pts,text=text,height=height)


def compare(expected,actual,*,label='柜体'):
    """Do not infer a pass from a tag alone. Match every vertex, label and board count."""
    errors=[]
    ids=Counter(r.get('tag') for r in actual)
    required={r['tag'] for r in expected}
    if len(ids)!=len(expected) or set(ids)!=required or any(n!=1 for n in ids.values()):
        errors.append(label+'图元数量或编号不符')
    by_id={r.get('tag'):r for r in actual}
    for e in expected:
        a=by_id.get(e['tag'])
        if (not a or any(a.get(k)!=e[k] for k in ('layer','kind','text'))
            or not math.isclose(a.get('height',-1),e['height'],abs_tol=.01)
            or len(a.get('points',[]))!=len(e['points'])
            or any(not math.dist(p,q)<=.01 for p,q in zip(a['points'],e['points']))):
            errors.append(e['tag']+' 缺失或实测不符')
    return errors
