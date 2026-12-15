"""Deterministic CAD tools; DXF is read from a second process opening the saved DWG."""
from pathlib import Path
import os
import shutil
import threading
import uuid
import math
import ezdxf
import layout_validator as lv
from geometry_reviewer import solid_segments, opening_span
from cad_worker import engine_paths, _run
from dwg_reopen_verifier import extract_measured_from_dxf

CAD_LOCK = threading.Lock()
LAYERS = ['A-WALL-EXIST','A-WALL-DEMO','A-WALL-NEW','A-DOOR','A-WINDOW','A-OPENING','A-FURN','A-DIM','A-ANNO','A-CAB-ELEV','A-LIGHT','A-MEP']


def read_source(path, directory):
    path=Path(path)
    if path.suffix.lower()=='.dwg':
        core,_=engine_paths()
        target=Path(directory)/('source-'+uuid.uuid4().hex+'.dxf')
        script=target.with_suffix('.scr')
        script.write_text('(setvar "FILEDIA" 0)\n(command "_.DXFOUT" (getenv "PLAN_DXF") "16")\n_.QUIT\n_N\n',encoding='ascii')
        with CAD_LOCK: _run(core,path,script,Path(directory),dict(os.environ,PLAN_DXF=str(target)))
        path=target
    doc=ezdxf.readfile(path)
    factors={0:1,1:25.4,2:304.8,4:1,5:10,6:1000}
    unit=doc.header.get('$INSUNITS',0)
    if unit not in factors: raise ValueError('底图单位暂不支持，请转换为毫米 DXF')
    scale=factors[unit]
    records=[dict(unit='mm', source_insunits=unit, basis_source='unknown' if unit==0 else 'user_provided')]
    for e in doc.modelspace():
        if e.dxftype()=='LINE': points=[list(e.dxf.start)[:2],list(e.dxf.end)[:2]]
        elif e.dxftype()=='LWPOLYLINE': points=list(e.get_points('xy'))
        elif e.dxftype() in ('TEXT','MTEXT'):
            records.append(dict(type=e.dxftype(),text=e.plain_text(),layer=e.dxf.layer)); continue
        else: continue
        records.append(dict(type=e.dxftype(),layer=e.dxf.layer,points=[[x*scale,y*scale] for x,y in points]))
    if len(records)>15000: raise ValueError('底图实体过多，请提供单层平面')
    return records


def cad_init_sheet(layout):
    doc=ezdxf.new('R2018'); doc.units=4
    doc.header['$PROJECTNAME']=layout['meta']['layout_hash']
    doc.appids.new('PLANSTUDIO')
    for name in LAYERS: doc.layers.new(name)
    return doc


def clear_layer(doc, names):
    for e in list(doc.modelspace()):
        if e.dxf.layer in names: doc.modelspace().delete_entity(e)


def cad_draw_wall_demolition(doc, layout):
    clear_layer(doc,['A-WALL-DEMO'])
    for w in layout['envelope'].get('walls',[]):
        if w.get('action')=='demolish':
            if w.get('is_load_bearing') is not False: raise ValueError('承重或未确认墙体不能拆除')
            doc.modelspace().add_line(w['start'],w['end'],dxfattribs={'layer':'A-WALL-DEMO'})


def cad_draw_wall_opening(doc,layout):
    clear_layer(doc,['A-WALL-EXIST','A-WALL-NEW','A-DOOR','A-WINDOW','A-OPENING'])
    m=doc.modelspace()
    for w,a,b in solid_segments(layout):
        layer='A-WALL-NEW' if w.get('action')=='new' else 'A-WALL-EXIST'
        m.add_line(a,b,dxfattribs={'layer':layer})
    if not layout['envelope'].get('walls'):
        m.add_lwpolyline(layout['envelope']['boundary_polygon'],close=True,dxfattribs={'layer':'A-WALL-EXIST'})
    for o in layout['envelope'].get('openings',[]):
        if 'door' in o.get('type',''):
            m.add_lwpolyline(lv.build_door_swing_polygon(o),dxfattribs={'layer':'A-DOOR'})
        elif o.get('type') in ('window','opening'):
            layer='A-WINDOW' if o['type']=='window' else 'A-OPENING'
            m.add_line(*opening_span(o),dxfattribs={'layer':layer})


def cad_draw_furn_plan(doc,layout):
    clear_layer(doc,['A-FURN'])
    for p in layout.get('placements',[]):
        e=doc.modelspace().add_lwpolyline(lv.build_placement_obb(p),close=True,dxfattribs={'layer':'A-FURN'})
        e.set_xdata('PLANSTUDIO',[(1000,p['id'])])


def cad_draw_cabinet_elev(doc,layout):
    from design_research import joinery
    import joinery_cad
    records=joinery.formal(layout)
    if records is not None:
        failures=joinery.issues(layout)
        if failures:
            raise ValueError(failures[0]['hint'])
        geometry=joinery_cad.geometry(layout,records)
        clear_layer(doc,joinery_cad.LAYERS)
        joinery_cad.emit(doc,geometry)
        return
    clear_layer(doc,['A-CAB-ELEV'])
    x=max(p[0] for p in layout['envelope']['boundary_polygon'])+2000
    for p in layout.get('placements',[]):
        if not p['id'].startswith('J'): continue
        h=p['size_mm'].get('height'); width=p['size_mm']['width']
        if h is None: raise ValueError('柜体立面缺少高度：'+p['id'])
        doc.modelspace().add_lwpolyline([(x,0),(x+width,0),(x+width,h),(x,h)],close=True,dxfattribs={'layer':'A-CAB-ELEV'})
        x+=width+1000


def draw_points(doc,layout,subtype,layer):
    clear_layer(doc,[layer])
    for kind,p in layout.get('cards',[]):
        if kind=='mep_point' and (p.get('point_subtype')=='ceiling_light')==subtype:
            if not p.get('point_xy_mm'): raise ValueError('点位缺少定位坐标')
            doc.modelspace().add_circle(p['point_xy_mm'],40,dxfattribs={'layer':layer})


def cad_draw_ceiling_light(doc,layout): draw_points(doc,layout,True,'A-LIGHT')
def cad_draw_floor_mep(doc,layout): draw_points(doc,layout,False,'A-MEP')


def cad_draw_coordination(doc,layout):
    import coordination_cad
    coordination_cad.draw(doc,layout)


def cad_auto_annotate(doc,layout):
    clear_layer(doc,['A-ANNO','A-DIM'])
    y=min(p[1] for p in layout['envelope']['boundary_polygon'])-500
    x=min(p[0] for p in layout['envelope']['boundary_polygon'])
    spec=layout.get('_annotation',{})
    height=float(spec.get('text_height_mm',80))
    spacing=float(spec.get('row_spacing_mm',180))
    if not 20<=height<=300 or not 1.8*height<=spacing<=2000:raise ValueError('标注字高或行距超出有效范围')
    for i,p in enumerate(layout.get('placements',[])):
        text=f"{p['id']}  {p['size_mm']['width']:g} x {p['size_mm']['depth']:g} mm"
        doc.modelspace().add_text(text,dxfattribs={'layer':'A-ANNO','height':height,'insert':(x,y-i*spacing)})
    if spec.get('note'):
        note=str(spec['note']).replace('\n',' ')[:120]
        doc.modelspace().add_text(note,dxfattribs={'layer':'A-ANNO','height':height,'insert':(x,y-(len(layout.get('placements',[]))+1)*spacing)})


TOOLS={name:fn for name,fn in list(globals().items()) if name.startswith('cad_draw_') or name=='cad_auto_annotate'}


def publish(layout,directory,retry_tools=None,retry=0):
    requested=layout.get('constraints',{}).get('drawing_tools',['cad_draw_furn_plan','cad_draw_wall_opening','cad_auto_annotate'])
    if any(t not in TOOLS for t in requested): raise ValueError('委托图种尚无对应绘图工具')
    root=Path(directory); folder=root/('cad-'+uuid.uuid4().hex); folder.mkdir()
    previous=root/'latest-cad.txt'
    tools=set(requested)
    if retry_tools and previous.exists():
        old=Path(previous.read_text(encoding='utf-8'))
        doc=ezdxf.readfile(old)
        previous_hash=doc.header.get('$PROJECTNAME')
        # AutoCAD serialises PROJECTNAME in upper case. Use the same digest
        # normalisation as extract_measured_from_dxf without folding arbitrary IDs.
        if isinstance(previous_hash,str) and previous_hash.lower().startswith('sha256:'):
            previous_hash=previous_hash.lower()
        if previous_hash!=layout['meta']['layout_hash']: raise ValueError('禁止跨布局版本局部重绘')
        tools=set(retry_tools)
        if 'cad_draw_coordination' in tools and 'cad_draw_coordination' not in requested:
            raise ValueError('当前布局未委托专业联动校审图')
        if 'cad_init_sheet' in tools: tools=set(requested); doc=cad_init_sheet(layout)
        if tools-set(TOOLS): raise ValueError('重绘工具无效')
    else: doc=cad_init_sheet(layout)
    for name in sorted(tools): TOOLS[name](doc,layout)
    return roundtrip(doc,folder,previous)


def roundtrip(doc,folder,previous=None):
    """Run a native save and independent reopen for an already generated document."""
    seed=folder/'source.dxf'; doc.saveas(seed)
    core,_=engine_paths()
    drawing=folder/'drawing.dwg'; dxf=folder/'reopened.dxf'
    create=folder/'create.scr'
    create.write_text('(setvar "FILEDIA" 0)\n(command "_.SAVEAS" "2018" (getenv "PLAN_DWG"))\n_.QUIT\n',encoding='ascii')
    reopen=folder/'reopen.scr'
    reopen.write_text('(setvar "FILEDIA" 0)\n(command "_.DXFOUT" (getenv "PLAN_DXF") "16")\n_.QUIT\n_N\n',encoding='ascii')
    env=dict(os.environ,PLAN_DWG=str(drawing),PLAN_DXF=str(dxf))
    with CAD_LOCK:
        _run(core,seed,create,folder,env)
        if not drawing.is_file(): raise RuntimeError('AutoCAD 未生成 DWG')
        _run(core,drawing,reopen,folder,env)
    if not dxf.is_file(): raise RuntimeError('重开 DWG 未导出 DXF')
    if previous is not None:
        previous.write_text(str(dxf),encoding='utf-8')
    measured=extract_measured_from_dxf(dxf)
    return measured


cad_publish_bundle = publish
