"""Wet room setting-out elevation sheets in the same local axes as the room index."""
from collections import defaultdict
import math

from atlas_details import _direction, _WET, _project, index
from coordination_cad import fit
from geometry_reviewer import number
import layout_validator as lv

EPS = .01


def _focus(q, book):
    """Choose window returns and the main installation wall. Include every backed point."""
    if not book.data['options'].get('elevations'):
        return
    slots = index(q)
    faces = defaultdict(list)
    for e in book.data['elevations']:
        faces[e['room_id']].append(e)
    points = {p['id']: p for p in book.data['points']}
    for room in q['rooms']:
        rid = room['id']
        if not _WET.search((room.get('name') or '')+' '+(room.get('kind') or '')):
            continue
        if len(faces[rid]) != len(slots[rid]):
            raise ValueError(rid+' 立面数量与分区索引不符')
        equipment = [p for p in q['placements'] if p.get('room_id') == rid]
        projected = _project(equipment, faces[rid])
        eligible = []
        for e, slot in zip(faces[rid], slots[rid]):
            if math.dist(slot['a'], e['a']) > EPS or math.dist(slot['b'], e['b']) > EPS:
                raise ValueError(e['id']+' 立面方向与分区索引不符')
            if not e['wall_spans_mm'] or not e['wall_ids']:
                continue
            gear = sorted(projected[e['id']], key=lambda v:v['x'])
            confirmed = [p for p in e['points'] if points[p['id']]['source'] == 'card']
            window = any(o['type'] == 'window' for o in e['openings'])
            if gear or confirmed or window:
                eligible.append((e, slot, gear, bool(confirmed or window)))
        # Avoid another copy of all four views. A side return gets its own page only
        # if there is a window, a point card or an equipment face not yet shown.
        covered = {p['id'] for _,_,gear,on in eligible if on for p in gear}
        def rank(row):
            e,_,gear,_ = row
            missing = [p for p in gear if p['id'] not in covered]
            return (len(missing), sum(p['end']-p['x'] for p in missing), len(gear),
                    sum(y-x for x,y in e['wall_spans_mm']))
        focus = max(eligible, key=rank, default=None)
        for row in eligible:
            e,slot,gear,on = row
            if on or row is focus and rank(row)[0]:
                yield room,e,slot,gear


def _dash(p,style,key,a,b):
    steps = max(1, math.ceil(math.dist(a,b)/4))
    def pt(t):
        return [x+(y-x)*t/steps for x,y in zip(a,b)]
    for i in range(steps):
        p.line(style,key,pt(i),pt(i+.59))


def _location(p,room,e,gear):
    xs,ys=zip(*room['polygon'])
    k=max((max(xs)-min(xs))/54,(max(ys)-min(ys))/39)
    def at(pair):
        return (369+(pair[0]-(min(xs)+max(xs))/2)/k,228+(pair[1]-(min(ys)+max(ys))/2)/k)
    p.poly('NOTE','plan',[at(v) for v in room['polygon']])
    for item in gear:
        p.poly('EDGE','plan-'+item['id'],[at(v) for v in lv.build_placement_obb(item)])
    a,b=at(e['a']),at(e['b'])
    length=math.dist(a,b)
    u,v=(b[0]-a[0])/length,(b[1]-a[1])/length
    def loc(d,offset):
        return (a[0]+u*d-v*offset,a[1]+v*d+u*offset)
    p.line('LINK','face',a,b)
    p.box('INDEX','left',a[0]-.7,a[1]-.7,1.4,1.4)
    p.line('INDEX','view',loc(length/2,-10),loc(length/2,-2))
    p.poly('INDEX','view-tip',[loc(length/2,-1),loc(length/2-1.4,-4),loc(length/2+1.4,-4)])


def _grid_runs(e):
    """The horizontal and vertical guides are the actual visible grout lines."""
    xguide,zguide=set(),set()
    for (x,z),(u,v) in e.get('seams',[]):
        if abs(u-x)<EPS:
            xguide.add(x)
        elif abs(v-z)<EPS:
            zguide.add(z)
    return sorted(xguide),sorted(zguide)


def _chain(p,tag,positions,start,offset,origin,axis='x'):
    # No extension is moved to make a tight string look wider. Short spans
    # remain in the coordinate register or a combined projection.
    marks=sorted(set(positions))
    if len(marks)<2:
        return
    delta=(10 if axis=='x' else 6)*p.scale
    def pos(value):
        n=origin+value/p.scale
        return (n,start) if axis=='x' else (start,n)
    left=marks[0]
    for right in marks[1:]:
        if right-left<delta or 0<marks[-1]-right<delta:
            continue
        p.dim(tag,pos(left),pos(right),offset,axis)
        left=right


def _known(op,height):
    z,h=op.get('sill_mm'),op.get('height_mm')
    return number(z) and number(h) and 0<=z<z+h<=height+EPS


def _wall(p,e,gear,ceiling_known):
    k=p.scale
    w,h=e['length_mm'],e['height_mm']
    ax=127-w/(2*k)
    ay=151-h/(2*k)
    def x(t):return ax+t/k
    def y(t):return ay+t/k
    p.box('LIGHT','extent',ax,ay,w/k,h/k)
    p.dim('axis-width',(ax,y(h)),(x(w),y(h)),y(h)+16)
    p.dim('axis-height',(ax,ay),(ax,y(h)),ax-14,'y')
    # A traced segment is not necessarily as long as the room edge on the key plan.
    for a,b in e['wall_spans_mm']:
        p.line('WALL','wall',(x(a),ay),(x(b),ay))
        p.line('NOTE','wall-head',(x(a),y(h)),(x(b),y(h)))
        for m in (a,b):
            p.line('EDGE','edge',(x(m),ay),(x(m),y(h)))
    for a,b in e.get('seams',[]):
        p.line('TILE','seam',(x(a[0]),y(a[1])),(x(b[0]),y(b[1])))
    xmarks,zmarks=_grid_runs(e)
    holes=e['openings']
    zcut=None
    for op in holes:
        left=op['x_mm']
        right=left+op['width_mm']
        tag='op-'+op['id']
        if _known(op,h):
            z=op['sill_mm']
            top=z+op['height_mm']
            p.box('OPEN',tag,x(left),y(z),(right-left)/k,(top-z)/k)
            if op['type']=='window':
                p.line('OPEN',tag+'-glass',(x(left),y(top-.27*(top-z))),(x(left+.27*(right-left)),y(top)))
            if zcut is None:
                zcut=[z,top]
        else:
            for m in (left,right):
                _dash(p,'OPEN',tag,(x(m),ay),(x(m),y(h)))
            z,top=0,h
        if (right-left)/k>12 and (top-z)/k>12:
            p.text('OPEN',tag+'-id',x((left+right)/2),y((z+top)/2),op['id'],2.9,(right-left)/k-2,avoid=True)
    # Dimensional strings for openings, or actual split tiles when the wall has no opening.
    horizontal=[s for op in holes for s in (op['x_mm'],op['x_mm']+op['width_mm'])]
    if not horizontal:
        horizontal=xmarks
    if horizontal:
        _chain(p,'opening-chain' if holes else 'tile-chain',[0,*horizontal,w],y(h),y(h)+7.5,ax)
    if zmarks:
        _chain(p,'tile-rise',[0,*zmarks,h],x(w),x(w)+12,ay,'y')
    if zcut:
        marks=[0,*zcut]
        if ceiling_known:
            marks.append(h)
        _chain(p,'opening-rise',marks,ax,ax-4.5,ay,'y')
    # This band always represents a horizontal footprint, never an assumed installation height.
    for item in gear:
        l,r=x(item['x']),x(item['end'])
        z=ay-5.7
        p.box('INDEX','band-'+item['id'],l,z-1.7,r-l,3.4)
        if r-l>=9:
            p.text('INDEX','unit-'+item['id'],(l+r)/2,z,item['id'],2.22,r-l-1,avoid=True)
    centers=[(item['x']+item['end'])/2 for item in gear]
    if centers:
        _chain(p,'equipment-centres',[0,*centers,w],ay-7.4,ay-17,ax)
    levels=[]
    for pt in e['points']:
        z=pt['z_mm']
        u=x(pt['x_mm'])
        if number(z) and 0<=z<=h:
            p.box('CARD','pt-'+pt['id'],u-1.1,y(z)-1.1,2.2,2.2)
            levels.append(z)
        else:
            p.line('LINK','pending-'+pt['id'],(u,ay),(u,ay+2.6))
    if levels:
        _chain(p,'point-rise',[0,*levels],x(w),x(w)+23,ay,'y')


def _register(p,room,e,slot,gear,points,equipment,ceiling_known):
    def note(tag,y,line,color='NOTE',height=2.65,width=150):
        p.text(color,tag,249,y,line,height,width,'left')
    _location(p,room,e,equipment)
    note('direction',246,slot['code']+'   /   '+slot['letter']+' 面    '+_direction(e),'INDEX',3.5,83)
    note('axis',235,'方框为本面左端，箭头为观察方向。',width=84)
    note('room',224,room['id']+'    '+e['id'],width=83)
    note('length',213,'墙段投影合计   %.1f mm'%sum(b-a for a,b in e['wall_spans_mm']),width=83)
    p.line('EDGE','sep-1',(248,201),(403,201))
    note('title-fin',193,'01    墙面分格与洞口投影','INDEX',3.15)
    material=e.get('tile_mm')
    origin=e.get('origin_mm')
    if material and origin:
        note('finish',183,f"墙砖试排  {material[0]:g} × {material[1]:g}     整格 {e['full_count']}    裁格 {e['cut_count']}    计入 {e['tiled_area_m2']:.2f} m²",
             'INK')
        note('origin',174,f'网格基点   X {origin[0]:.1f}    Z {origin[1]:.1f}    /    负值为分区边界外延。')
    else:
        note('finish',183,'本面未绘饰面试排，实际分格需按已核墙段和材料另定。')
        note('origin',174,'浅线为分区参考，深线为实墙投影。')
    holes=e['openings']
    for i,op in enumerate(holes[:2]):
        h=e['height_mm']
        known=_known(op,h)
        elevations=(f"底 {op['sill_mm']:g}    高 {op['height_mm']:g}" if known else '底或高待核，投影列留白')
        note('opening',164-i*9,f"{op['id']}    左 {op['x_mm']:.1f}    宽 {op['width_mm']:.1f}    {elevations}",'OPEN' if known else 'TRIAL')
    if not holes:
        note('opening',164,'未匹配到本面洞口。')
    if len(holes)>2:
        note('more-openings',146,f'余 {len(holes)-2} 处详门窗表与 A-03。')
    else:
        spans='   '.join(f'{a:.1f} ~ {b:.1f}' for a,b in e['wall_spans_mm'])
        note('wall-limits',146,'墙段 '+'、'.join(e['wall_ids'])+'    X 投影    '+spans)
    p.line('EDGE','sep-2',(248,140),(403,140))
    note('title-eq',131,'02    设备与点位定位','INDEX',3.15)
    lines=[]
    for item in gear:
        height=f"    物件高 {item['height']:g}" if number(item['height']) else ''
        lines.append(('INK',f"{item['id']}   {item['name']}    左 {item['x']:.1f}    右 {item['end']:.1f}    中 {(item['x']+item['end'])/2:.1f}"+height))
    for item in e['points']:
        pt=points[item['id']]
        source='试排' if pt['source']=='trial' else '卡片'
        z=item.get('z_mm')
        info='Z 待核' if not number(z) else f'Z {z:g}'
        lines.append(('TRIAL' if source=='试排' else 'CARD',
                      f"{pt['id']}   {pt['label']}    {source}   X {item['x_mm']:.1f}    {info}   {'、'.join(pt['links'])}"))
    if not e['points']:
        lines.append(('TRIAL','本面无已定位机电点，设备接口和标高待核。'))
    for i,(style,line) in enumerate(lines[:5]):
        if i==4 and len(lines)>5:
            line=f'另有 {len(lines)-4} 项。完整对象详 S 系列清单。'
        note('device',119-i*9,line,style)
    p.line('EDGE','sep-3',(248,75),(403,75))
    note('height-info',66,'展开高度按'+('项目高度资料。' if ceiling_known else '方案试算值，现场净高待复核。'),'NOTE' if ceiling_known else 'TRIAL')
    note('datum',56,'以本面左端为 X 零点，地面完成面为 Z 零点，单位 mm。')
    note('caution',46,('绿色条带为设备水平投影。中心尺寸不可用于接口开孔。' if gear else '洞口投影仅供定位，收口及安装间隙待现场复尺。'))


def draw(q,book):
    points={v['id']:v for v in book.data['points']}
    objects={v['id']:v for v in q['placements']}
    known=book.data['options'].get('height_source') in ('brief','base','project')
    for n,(room,e,slot,gear) in enumerate(_focus(q,book),1):
        w,h=e['length_mm'],e['height_mm']
        k=fit(w,h,155,136)
        title=(room.get('name') or room['id'])+' '+slot['letter']+' 面放大定位图'
        p=book.page(f'EL-D{n:02}',title,'展开面  /  '+slot['code']+'     分区轴线与墙段、洞口和设备水平投影',k)
        p.refs=[(slot['code'],room['id'])]
        p.refs.extend(('A-03',op['id']) for op in e['openings'])
        p.refs.extend(('P-01',item['id']) for item in gear)
        p.line('EDGE','divider',(240,42),(240,253))
        p.text('INDEX','main',19,248,'放大立面    /    '+slot['code']+'  ·  '+slot['letter'],3.25,130,'left')
        p.text('NOTE','main-info',232,248,'图中净高'+('据项目资料' if known else '为试算值'),2.8,65,'right')
        _wall(p,e,gear,known)
        _register(p,room,e,slot,gear,points,[objects[v['id']] for v in gear],known)
        p.text('NOTE','legend',19,46,'浅框为分区边界，粗线为墙段投影。洞口资料不全时以蓝虚线标出水平范围。',2.75,210,'left')
