"""Editable layouts and independent entity/dimension readback for a residential atlas."""
from math import dist,isclose
from pathlib import Path
import ezdxf
from ezdxf.lldxf import const

import coordination_cad as co
import joinery_cad as native


APP='ROOMATLAS'
DIM='A-ATLAS-DIM'


def drawing(book):
    doc=ezdxf.new('R2018')
    doc.units=4
    doc.header['$PROJECTNAME']=book.version
    doc.appids.new(APP)
    for key,(weight,color,_) in co.LAYERS.items():
        doc.layers.new(key,dxfattribs=dict(lineweight=weight,color=color))
    doc.layers.new(DIM,dxfattribs=dict(lineweight=18,color=7))
    doc.layers.new(co.VIEW,dxfattribs={'plot':0})
    model=doc.modelspace()
    for p in book.pages:
        native.emit(doc,p.items,app=APP)
        k=p.scale
        for d in p.dims:
            a,b=d['points']
            override=dict(dimtxt=k*2.15,dimasz=k*1.2,dimexo=k*.8,dimexe=k*1.1,
                          dimtsz=k*.8,dimgap=k*.6,dimdec=0,dimtad=1,dimtxsty='CABCN',
                          dimlfac=1,dimtih=0,dimtoh=0,dimtix=1,dimscale=1)
            obj=model.add_linear_dim(base=d['base'],p1=a,p2=b,angle=90 if d['axis']=='y' else 0,
                dimstyle='Standard',override=override,dxfattribs={'layer':DIM})
            obj.render()
            obj.dimension.set_xdata(APP,[(1000,d['tag'])])
        tab=doc.layouts.new(p.number)
        tab.page_setup(size=(420,297),margins=(0,0,0,0),units='mm',scale=(1,1))
        vp=tab.add_viewport(center=(210,148.5),size=(410,287),view_center_point=p.at((210,148.5)),
                            view_height=287*k,dxfattribs={'layer':co.VIEW})
        vp.dxf.flags|=const.VSF_LOCK_ZOOM
    doc.layouts.set_active_layout(book.pages[0].number)
    if 'Layout1' in doc.layouts:
        doc.layouts.delete('Layout1')
    doc.set_modelspace_vport(height=310*book.pages[0].scale,center=book.pages[0].at((210,148.5)))
    return doc


def _dimension(doc,e,d):
    a=e.dxf
    direction=int(d['axis']=='y')
    points=[list(pt)[:2] for pt in (a.defpoint2,a.defpoint3)]
    n=e.get_measurement()
    labels=[v.plain_text().strip() for v in e.virtual_entities() if v.dxftype() in ('TEXT','MTEXT')]
    layer=doc.layers.get(DIM)
    if (a.layer!=DIM or a.invisible or not layer.dxf.plot or layer.is_off() or layer.is_frozen()
            or a.text not in ('<>','') or a.angle!=direction*90 or not isclose(n,d['value'],abs_tol=.01)
            or any(dist(p,r)>.01 for p,r in zip(points,d['points']))
            or any(abs(pt.z)>.01 for pt in (a.defpoint2,a.defpoint3,a.defpoint))
            or abs(a.defpoint[1-direction]-d['base'][1-direction])>.01
            or len(labels)!=1 or not labels[0].isascii() or not labels[0].isdigit()
            or abs(int(labels[0])-d['value'])>.500001):
        raise ValueError(f"{d['tag']} 尺寸端点、实测值或标注文字不符 {n:g} / {labels}")
    return dict(d,points=points,base=list(a.defpoint)[:2],value=n,display=labels[0])


def verify(book,path):
    doc=ezdxf.readfile(path)
    if doc.units!=4 or doc.header.get('$PROJECTNAME','').lower()!=book.version:
        raise ValueError('图册版本或单位错误')
    expected=[p.number for p in book.pages]
    tabs=sorted((t for t in doc.layouts if t.name!='Model'),key=lambda t:t.dxf_layout.dxf.taborder)
    if expected!=[t.name for t in tabs]:
        raise ValueError('布局缺失、重复或图纸顺序与目录不一致')
    views=co.tabs(doc,names=set(expected))
    if len(views)!=len(expected):
        raise ValueError('视口数量与图页不一致')
    for p,tab in zip(book.pages,tabs):
        invalid=any(e.dxftype()!='VIEWPORT' or
                    (e.dxf.layer==co.VIEW and not e.dxf.flags & const.VSF_LOCK_ZOOM) for e in tab)
        if invalid or not any(v['name']==p.number and v['visible'] and dist(v['center'],[210,148.5])<.01
                and abs(v['width']-410)<.01 and abs(v['height']-287)<.01
                and dist(v['origin'],p.at((210,148.5)))<.01
                and abs(v['model_height']-287*p.scale)<.01 for v in views):
            raise ValueError('图纸视口、位置或比例不符 '+p.number)
    wanted={d['tag']:d for p in book.pages for d in p.dims}
    rows=[]
    dims={}
    for e in doc.modelspace():
        if e.dxftype()=='DIMENSION':
            data=e.get_xdata(APP) if e.has_xdata(APP) else []
            tag=data[0].value if data else ''
            if tag not in wanted or tag in dims:
                raise ValueError('尺寸编号丢失或重复 '+tag)
            dims[tag]=_dimension(doc,e,wanted[tag])
        else:
            rows.append(native.read(e,app=APP))
    if dims.keys()!=wanted.keys():
        raise ValueError('缺少尺寸 '+str(sorted(wanted.keys()-dims.keys())[:5]))
    errors=native.compare([i for p in book.pages for i in p.items],rows,label='工程图册')
    if errors:
        raise ValueError('，'.join(errors[:5]))
    return {r['tag']:r for r in rows},dims
