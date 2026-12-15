"""Trace printed measurements back to the frozen room model and linked sheets."""
from collections import defaultdict,Counter
import math
import re

import geometry_reviewer as gr
import layout_validator as lv
from atlas import _num as _label
from coordination_cad import clean

TOL=.01


def _require(condition,message):
    if not condition:
        raise ValueError('图册交叉核对未通过，'+message)


def _same(a,b):
    return len(a)==len(b) and all(math.dist(p,q)<=TOL for p,q in zip(a,b))


def _measure(dimension,mm,where):
    _require(dimension and abs(dimension['value']-mm)<=TOL,where+' 实测尺寸不一致')


def _cells(pages,rows,prefix):
    out={}
    for page in pages:
        if not re.fullmatch(prefix+r'(?:-\d+)?',page.number):
            continue
        values=defaultdict(dict)
        for e in page.items:
            key=e['tag']
            match=re.fullmatch(r'cell(\d+)/(\d+)',key.split('/',1)[1])
            if match:
                i,j=map(int,match.groups())
                if i or not prefix.startswith('S-'):
                    values[i][j]=rows[key]['text']
        for row in values.values():
            obj=row.get(0)
            _require(obj and obj not in out,page.number+' 对象编号重复或缺失')
            out[obj]=(page,row)
    return out


def _check_row(cells,key,expected):
    _require(key in cells,key+' 未列入对应明细表')
    page,row=cells[key]
    for idx,text in expected.items():
        _require(clean(text)==row.get(idx),f"{page.number} {key} 第 {idx+1} 列与模型不符")
    return page


def _origin(page,bounds,center_x):
    x,y=zip(*bounds)
    return (page.x+center_x*page.scale-(min(x)+max(x))/2,
            page.y+148*page.scale-(min(y)+max(y))/2)


def _plan_point(p,point,bounds):
    x,y=_origin(p,bounds,156)
    return x+point[0],y+point[1]


def _at(rows,page,tag,key):
    raw=rows.get(page.number+'/'+tag+'/'+key)
    _require(raw and raw.get('points'),page.number+' '+key+' 图元缺失')
    return raw['points']


def audit(book,rows=None,dims=None):
    """Run on generated entities first and on the independent DXF readback before publishing."""
    pages=book.pages
    q=book.q
    bounds=q['envelope']['boundary_polygon']
    if rows is None:
        rows={i['tag']:i for p in pages for i in p.items}
    if dims is None:
        dims={d['tag']:d for p in pages for d in p.dims}
    cells={k:_cells(pages,rows,k) for k in ('P-01','P-02','A-03','S-01','S-02','S-04')}
    room_names={r['id']:r.get('name') or r['id'] for r in q['rooms']}
    required={'P-01':q['placements'],'P-02':q['placements'],'S-02':q['placements'],
              'S-01':q['envelope'].get('openings',[]),'S-04':book.data['points']}
    required['A-03']=[o for o in required['S-01'] if o.get('action')!='demolish']
    for k,expected in required.items():
        _require(Counter(cells[k].keys())==Counter(o['id'] for o in expected),k+' 索引清单和对象数量不符')
    objects=defaultdict(set)
    for item in q['placements']:
        key=item['id']
        w,d,h=[item['size_mm'].get(k) for k in ('width','depth','height')]
        room=item.get('room_id')
        face=lv.build_placement_obb(item)
        x,y=[(u+v)/2 for u,v in zip(face[0],face[2])]
        plan=_check_row(cells['P-01'],key,{2:f'{w:g} × {d:g}'})
        pos=_check_row(cells['P-02'],key,{1:room or '待核',2:f'{x:.0f}',3:f'{y:.0f}'})
        spec=_check_row(cells['S-02'],key,{1:room_names.get(room,'待核'),3:_label(w),4:_label(d),5:_label(h)})
        for page in (plan,pos):
            expected=[_plan_point(page,p,bounds) for p in face]
            _require(_same(_at(rows,page,'furn',key),expected),page.number+' '+key+' 外廓与定位表不符')
        objects[key].update((plan.number,pos.number,spec.number))
    for obj in required['S-01']:
        key=obj['id']
        a,b=gr.opening_span(obj)
        width=math.dist(a,b)
        schedule=_check_row(cells['S-01'],key,{3:_label(width),4:_label(obj.get('height_mm')),
                 5:_label(obj.get('sill_mm')) if obj.get('type')=='window' else '—'})
        objects[key].add(schedule.number)
        if obj.get('action')=='demolish':
            continue
        x,y=[(u+v)/2 for u,v in zip(a,b)]
        plan=_check_row(cells['A-03'],key,{1:f'{x:.0f}',2:f'{y:.0f}'})
        objects[key].add(plan.number)
        ends=[_plan_point(plan,t,bounds) for t in (a,b)]
        if min(abs(a[i]-b[i]) for i in (0,1))/plan.scale<.01:
            dim=dims.get(plan.number+'/width/'+key)
            _require(dim and (_same(ends,dim['points']) or _same(ends[::-1],dim['points'])),
                     plan.number+' '+key+' 开口端点不符')
            _measure(dim,max(abs(a[i]-b[i]) for i in (0,1)),key)

    by_id={p.number:p for p in pages}
    opts=book.data['options']
    for w in q['envelope'].get('walls',[]):
        objects[w['id']].add('A-01')
    for r in room_names:
        objects[r].update({'F-01','C-01','EL-00'} & by_id.keys())
    point_count=0
    for pt in book.data['points']:
        key=pt['id']
        x,y=pt['xy_mm']
        schedule=_check_row(cells['S-04'],key,{1:pt['label'],2:room_names.get(pt.get('room_id'),'待核'),
            3:_label(x),4:_label(y),5:_label(pt.get('height_mm')),6:'点位卡' if pt['source']=='card' else '试排'})
        objects[key].add(schedule.number)
        kind=pt['kind']
        code=('W-01' if kind in ('water','drain') else
              'E-01' if kind=='light' or (kind=='switch' and opts['lighting']) else 'E-02')
        if code not in by_id:
            continue
        page=by_id[code]
        if any(v['kind']=='图面定位' and key in v['objects'] and v['reason'].startswith(code+' 点位超出')
               for v in book.diagnostics):
            continue
        xy=_at(rows,page,'point',key)
        center=[(max(t)+min(t))/2 for t in zip(*xy)]
        ox,oy=_origin(page,bounds,153)
        _require(math.dist(center,(x+ox,y+oy))<=TOL,code+' '+key+' 符号与点位表不符')
        objects[key].add(code)
        point_count+=1
    if opts.get('elevations'):
        import atlas_details
        faces=atlas_details.index(q)
        lookup={(rid,f['a'],f['b']):f['code'] for rid,entries in faces.items() for f in entries}
        elevations=book.data['elevations']
        _require(len(lookup)==len(elevations),'立面总数与分区边数不一致')
        for e in elevations:
            rid=e['room_id']
            a,b=tuple(e['a']),tuple(e['b'])
            code=lookup.pop((rid,a,b),None)
            _require(code in by_id,rid+' 立面方向或图号不符')
            tag=code+'/'+e['id']
            _measure(dims.get(tag+'-length'),math.dist(a,b),tag)
            _measure(dims.get(tag+'-height'),e['height_mm'],tag)
            objects[rid].add(code)
            objects[e['id']].add(code)
            for j,op in enumerate(e['openings']):
                objects[op['id']].add(code)
                if op['width_mm']/by_id[code].scale>=10:
                    _measure(dims.get(f'{tag}-op{j}-width'),op['width_mm'],tag+' '+op['id'])
    items={p['id']:p for p in q['placements']}
    for page in pages:
        for e in page.items:
            tag=e['tag'].split('/',1)[1]
            if page.number.startswith('EL-') and tag.endswith('-tag') and rows[e['tag']]['text'] in items:
                objects[rows[e['tag']]['text']].add(page.number)
            if page.number.startswith('D-') and tag.endswith('-c0') and tag[:-3] in items:
                key=tag[:-3]
                _require(rows[e['tag']]['text']==key,page.number+' '+key+' 放大平面索引不符')
                for j,k in enumerate(('width','depth'),4):
                    _require(rows[page.number+'/'+key+'-c'+str(j)]['text']==f"{items[key]['size_mm'][k]:g}",
                             page.number+' '+key+' 放大平面尺寸不符')
                objects[key].add(page.number)
    count=0
    for p in pages:
        for code,key in p.refs:
            _require(code!=p.number and code in objects.get(key,()),f'{p.number} 来源图 {code} 未找到对象 {key}')
            count+=1
        for _,key in p.refs:
            objects[key].add(p.number)
        if p.title=='台盆定位与接口复核':
            key=p.refs[0][1]
            for k in ('width','depth'):
                _measure(dims.get(f'{p.number}/{k}/{key}'),items[key]['size_mm'][k],p.number+' '+key)
            from atlas_basin import relation
            for pt in book.data['points']:
                if ('W-01',pt['id']) not in p.refs:
                    continue
                u,v,state=relation(items[key],pt)
                for j,val in ((2,f'{u:.1f}'),(3,f'{v:.1f}'),(5,state)):
                    actual=rows.get(f"{p.number}/point/{pt['id']}/{j}",{}).get('text')
                    _require(actual==val,p.number+' '+pt['id']+' 局部接口投影不符')
    import atlas_craft
    craft=atlas_craft.audit(book,rows,dims)
    return dict(craft=craft,furniture=len(q['placements']),openings=len(required['S-01']),points=point_count,
                faces=len(book.data['elevations']),references=count,
                objects={k:sorted(v) for k,v in objects.items() if v})
