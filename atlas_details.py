"""Interior room elevations, wet-area projections and cabinet sections for the A3 book.

Each local horizontal axis follows a clockwise polygon edge. Unmatched edges
and unverified vertical extents must remain distinct from solid wall spans.
"""
from collections import defaultdict
import math
import re

from coordination_cad import fit
from design_research import surfaces
from geometry_reviewer import number
import layout_validator as lv


def _letters(i):
    s=''
    while i:
        i,k=divmod(i-1,26)
        s=chr(65+k)+s
    return s


def index(q):
    """Single source for both the plan callouts and the room drawings."""
    result={}
    for n,r in enumerate(q.get('rooms',[]),1):
        pts=[tuple(p) for p in r['polygon']]
        if pts and pts[-1]==pts[0]:
            pts.pop()
        if surfaces._area(pts)>0:
            pts=pts[:1]+pts[:0:-1]
        result[r['id']]=[
            dict(code=f'EL-{n:02}'+(_letters(i//4+1) if i>=4 else ''),
                 letter=_letters(i+1),a=a,b=b)
            for i,(a,b) in enumerate(surfaces._edges(pts))]
    return result


_WET=re.compile('厨|卫|浴|家政|洗衣|kitchen|bath|laundry|toilet',re.I)
_NAMES={'wardrobe':'衣柜','bed':'床','sofa':'沙发','tv_cabinet':'电视柜','shoe_cabinet':'鞋柜',
        'kitchen':'厨柜','desk':'书桌','shower':'淋浴区','sink':'水槽','basin':'台盆','toilet':'坐便器',
        'washer':'洗衣机','fridge':'冰箱','cabinet':'柜体','nightstand':'床头柜','bench':'长凳'}
_TITLES={'door':'门','opening':'洞口','window':'窗'}


def _project(placements,faces):
    """Associate a fitted unit with both sides of a corner, retaining only actual heights."""
    by_face=defaultdict(list)
    for p in placements:
        poly=lv.build_placement_obb(p)
        candidates=[]
        for i,e in enumerate(faces):
            a,b=e['a'],e['b']
            n=e['length_mm']
            u,v=(b[0]-a[0])/n,(b[1]-a[1])/n
            tx=[(x-a[0])*u+(y-a[1])*v for x,y in poly]
            depths=[(x-a[0])*v-(y-a[1])*u for x,y in poly]
            gap=min(depths)
            if gap < -1 or gap>200 or min(tx)<-1 or max(tx)>n+1:
                continue
            candidates.append((round(gap,1),min(tx)-max(tx),i,max(0,min(tx)),min(n,max(tx))))
        if not candidates:
            continue
        for gap,_,i,x,end in candidates:
            by_face[faces[i]['id']].append(dict(id=p['id'],name=_NAMES.get(p['category'],'家具'),
                  x=x,end=end,gap=gap,height=p['size_mm'].get('height')))
    return by_face


def _level(page,key,x,y,text):
    page.poly('LEVEL',key,[(x,y),(x+1.9,y+2.5),(x+3.8,y)])
    page.line('LEVEL',key+'-line',(x-.8,y),(x+5,y))
    page.text('LEVEL',key+'-text',x+7,y+1.2,text,2.3,19,'left')


def _direction(face):
    (x,y),(u,v)=face['a'],face['b']
    return ('向上看' if u>x else '向下看') if abs(u-x)>abs(v-y) else ('向左看' if v>y else '向右看')


def _keyplan(page,data,e,x,y):
    """Locate the current edge on an unscaled room inset without implying a wall."""
    poly=next(r['polygon'] for r in data['rooms'] if r['id']==e['room_id'])
    X,Y=zip(*poly)
    scale=max((max(X)-min(X))/28,(max(Y)-min(Y))/16)
    def at(pt):
        return (x+(pt[0]-min(X))/scale,y+(pt[1]-min(Y))/scale)
    tag=e['id']+'-key'
    page.poly('EDGE',tag, [at(p) for p in poly])
    a,b=at(e['a']),at(e['b'])
    page.line('LINK',tag+'-edge',a,b)
    n=math.dist(a,b)
    if n>.5:
        u,v=(b[0]-a[0])/n,(b[1]-a[1])/n
        def point(l,offset):
            return ((a[0]+b[0])/2+u*l-v*offset,(a[1]+b[1])/2+v*l+u*offset)
        page.poly('LINK',tag+'-arrow',[point(0,-.25),point(-1.2,-2.35),point(1.2,-2.35)])
    page.text('NOTE',tag+'-title',x,y-4.5,'平面索引  /  示意',2.2,44,'left')


def _silhouette(page,key,p,x,y,w,h):
    """A symbolic outline on paper. Heights are never copied into project data or dimensioned."""
    if w<3.5 or h<12:
        return
    name=p['name']
    tall=name in ('衣柜','柜体','冰箱','淋浴区')
    height=min(h*.78,35 if tall else 10 if name in ('床头柜','坐便器','电视柜','长凳') else 15)
    def dash(ax,ay,bx,by):
        a,b=x+w*ax,y+height*ay
        dx,dy=w*(bx-ax),height*(by-ay)
        n=max(1,math.ceil(math.hypot(dx,dy)/3.8))
        for j in range(n):
            page.line('INDEX',key+'-symbol',(a+dx*j/n,b+dy*j/n),(a+dx*(j+.65)/n,b+dy*(j+.65)/n))
    dash(0,0,0,1)
    dash(0,1,1,1)
    dash(1,1,1,0)
    if name in ('衣柜','柜体','鞋柜','电视柜','厨柜'):
        dash(0,.09,1,.09)
        n=max(1,min(5,round(w/12)))
        for j in range(1,n):
            dash(j/n,.09,j/n,1)
    elif name in ('床','沙发'):
        dash(0,.55,1,.55)
        dash(0,.19,1,.19)
        dash(.07,.19,.07,0)
        dash(.93,.19,.93,0)
        if name=='沙发':
            dash(.12,0,.12,.8)
            dash(.88,0,.88,.8)
    elif name in ('洗衣机','冰箱','台盆','水槽','书桌'):
        dash(0,.78,1,.78)
    if w>10 and height>7:
        page.text('INDEX',key+'-tag',x+w*.5,y+height*.36,p['id'],2.35,w-1)


def _view(page,data,e,letter,left,low,width,gear,wet):
    k=page.scale
    w,h=e['length_mm']/k,e['height_mm']/k
    panel=left+width-51
    x=left+14+(width-81-w)/2
    y=low+24+(64-h)/2
    def at(xz):
        return x+xz[0]/k,y+xz[1]/k
    tag=e['id']
    page.line('EDGE',tag+'-split',(left,low+95),(left+width,low+95))
    page.text('INDEX',tag+'-letter',left,low+101,letter+'   /   '+_direction(e),3.25,39,'left')
    page.text('NOTE',tag+'-id',left+width,low+101,tag+'   /   '+('墙线投影' if e['wall_spans_mm'] else '分区参考'),2.45,85,'right')
    # Pale edges mark a coordinate frame only; heavy base lines mark traced wall spans.
    page.box('LIGHT',tag+'-frame',x,y,w,h)
    for i,(a,b) in enumerate(e['wall_spans_mm']):
        page.line('WALL',tag+'-wall'+str(i),at((a,0)),at((b,0)))
        page.line('EDGE',tag+'-top'+str(i),at((a,e['height_mm'])),at((b,e['height_mm'])))
    tile=wet and e.get('tile_mm')
    if tile:
        for i,(a,b) in enumerate(e['seams']):
            page.line('TILE',tag+'-seam'+str(i),at(a),at(b))
    page.dim(tag+'-length',(x,y),(x+w,y),y-7)
    page.dim(tag+'-height',(x,y),(x,y+h),x-5,'y')
    details=[]
    if tile:
        details.append(('INDEX',f'墙砖试排  {tile[0]:g}×{tile[1]:g}'))
    for j,op in enumerate(e['openings']):
        name=op['id'];  left_mm=op['x_mm'];  span=op['width_mm']
        a=x+left_mm/k
        b=a+span/k
        sill,high=op.get('sill_mm'),op.get('height_mm')
        known=number(sill) and number(high) and 0<=sill<sill+high<=e['height_mm']
        code=tag+'-op'+str(j)
        details.append(('OPEN',name+'  '+_TITLES.get(op['type'],'洞口')+f'   W{span:.0f}'))
        details.append(('NOTE' if known else 'TRIAL',f'底 {sill:g}   高 {high:g}' if known else '底标高或洞高待核'))
        if known:
            z=y+sill/k
            page.box('OPEN',code,a,z,b-a,high/k)
            if op['type']=='window':
                page.line('EDGE',code+'-diag',(a,z),(b,z+high/k))
        else:
            z=y
            for i,X in enumerate([a,b]):
                for j2 in range(0,math.ceil(h),4):
                    page.line('OPEN',code+f'-{i}-{j2}',(X,y+j2),(X,y+min(h,j2+2)))
        if b-a>13:
            page.text('OPEN',code+'-label',(a+b)/2,z+(.5*high/k if known else .87*h),name,2.65,b-a-2)
        if span/k>=10:
            page.dim(code+'-width',(a,y+h),(b,y+h),y+h+5)
    for i,p in enumerate(gear):
        key=tag+'-eq'+str(i)
        a=x+p['x']/k
        width_mm=p['end']-p['x']
        H=p['height']
        present=number(H) and 0<H<=e['height_mm']
        details.append(('NOTE',p['id']+'  '+p['name']+f'   W{width_mm:.0f}'))
        if present:
            page.box('INK',key,a,y,width_mm/k,H/k)
        else:
            _silhouette(page,key,p,a,y,width_mm/k,h)
            page.line('INDEX',key,(a,y-1.7),(a+width_mm/k,y-1.7))
        details.append(('NOTE',f"X {p['x']:.0f}   "+(f'H {H:g}' if present else '高度待核')))
    points={p['id']:p for p in data['points']}
    for i,p in enumerate(e.get('points',[])):
        source=points[p['id']]['source']
        color='CARD' if source=='card' else 'TRIAL'
        px=x+p['x_mm']/k
        z=p['z_mm']
        if number(z) and 0<=z<=e['height_mm']:
            py=y+z/k
            page.box(color,tag+'-pt'+str(i),px-1,py-1,2,2)
        else:
            page.line(color,tag+'-pt'+str(i),(px,y),(px,y+2.5))
        details.append((color,('卡片 ' if source=='card' else '试排 ')+p['id']+f"   X{p['x_mm']:.0f}"))
        details.append(('NOTE',f'Z {z:g}' if number(z) else '安装标高待核'))
    _level(page,tag+'-base',panel+1,low+17,'±0.000')
    height=e['height_mm']
    _level(page,tag+'-h',panel+1,low+85,f'+{height/1000:.3f}')
    if not details:
        details.append(('NOTE','饰面及设备待确认' if e['wall_spans_mm'] else '无实墙依据'))
    if len(details)<=4:
        _keyplan(page,data,e,panel+1,low+30)
    for i,(style,text) in enumerate(details[:10]):
        if i==9 and len(details)>10:
            text=f'另有 {len(details)-9} 项详平面及清单'
        page.text(style,tag+'-reg'+str(i),panel+1,low+75-5.7*i,text,2.4,49,'left')
    page.text('NOTE',tag+'-line-meta',left,low+5,
              f"立面展开  {e['length_mm']:.0f}     /     墙线投影  {sum(b-a for a,b in e['wall_spans_mm']):.0f}     /     洞口  {len(e['openings'])} 处",
              2.35,width-1,'left')


def _rooms(q,book):
    faces=defaultdict(list)
    for e in book.data['elevations']:
        faces[e['room_id']].append(e)
    labels=index(q)
    if not faces:
        return
    for r in q['rooms']:
        rid=r['id']
        name=r.get('name') or rid
        wet=bool(_WET.search(name+' '+r.get('kind','')))
        equipment=[p for p in q.get('placements',[]) if p.get('room_id')==rid]
        placed=_project(equipment,faces[rid])
        if len(labels[rid])!=len(faces[rid]):
            raise ValueError(rid+' 立面与平面索引数量不一致')
        for start in range(0,len(faces[rid]),4):
            group=faces[rid][start:start+4]
            slots=labels[rid][start:start+4]
            n=len(group)
            widths=[190]*4
            for i in range(0,n,2):
                if i+1<n:
                    a,b=[e['length_mm'] for e in group[i:i+2]]
                    extra=max(-57,min(57,109*(a-b)/(a+b)))
                    widths[i],widths[i+1]=190+extra,190-extra
            scale=max(fit(e['length_mm'],e['height_mm'],widths[i]-81,64) for i,e in enumerate(group))
            subtitle=rid+'   /   详 EL-00 立面索引     ·     '+('净高按项目资料展开' if book.data['options'].get('height_source')!='default' else '净高为试算值')
            page=book.page(slots[0]['code'],name+'立面展开图',subtitle,scale)
            for i,(e,slot) in enumerate(zip(group,slots)):
                left=16 if i%2==0 else 24+widths[i-1]
                low=151 if i<2 else 45
                _view(page,book.data,e,slot['letter'],left,low,widths[i],placed[e['id']],wet)
            if n<=2:
                _summary(page,r,faces[rid],labels[rid],placed)
            page.line('EDGE','legend-rule',(16,44),(404,44))
            page.text('NOTE','legend',16,39,
                '深线为墙线投影，浅框为分区参考。蓝色虚线标示待核洞口。绿色家具虚线为示意，非安装高度。X 从本面左端起算。',2.35,280,'left')
            page.text('LEVEL','datum',404,39,'标高以本层完成面为零，单位 m。其余尺寸为 mm。',2.35,101,'right')


def _summary(page,room,faces,labels,placed):
    page.text('INDEX','title-list',16,134,'相邻面展开索引    /    '+room['id'],3.5,155,'left')
    for i,text in enumerate(('视向','图号','展开长度','洞口','近墙设备')):
        page.text('NOTE','col'+str(i),[16,74,135,205,290][i],120,text,2.65,50,'left')
    for j,(e,l) in enumerate(zip(faces[:6],labels)):
        y=109-10*j
        page.line('LIGHT','rule'+str(j),(16,y+5),(404,y+5))
        row=(l['letter']+'   '+_direction(e),l['code'],f"{e['length_mm']:.0f}",
             '、'.join(op['id'] for op in e['openings']) or '—','、'.join(p['id'] for p in placed[e['id']]) or '—')
        for i,txt in enumerate(row):
            page.text('INK',f'cell{j}-{i}',[16,74,135,205,290][i],y,txt,2.65,[49,55,62,81,104][i],'left')


def _centre_chain(page,xy,group,a,b,w,h):
    """Chain to equipment centres, merging tight dimensions into the adjacent interval."""
    for axis,n in enumerate((w,h)):
        start=(a,b)[axis]
        centres=[sum(p[axis] for p in lv.build_placement_obb(item))/4 for item in group]
        chain=[start]
        for c in sorted(centres):
            if min(c-chain[-1],start+n-c)>=11*page.scale:
                chain.append(c)
        if len(chain)==1:
            continue
        chain.append(start+n)
        for j,(x,y) in enumerate(zip(chain,chain[1:])):
            key='centre-'+str(axis)+'-'+str(j)
            edge=xy((a+w,b+h))[1-axis]
            def ref(u):
                return (edge+7,xy((a,u))[1]) if axis else (xy((u,b))[0],edge+7)
            page.dim(key,ref(x),ref(y),edge+12,'xy'[axis])


def _wet_rooms(q,book):
    """Enlarged room plans in the same orientation as the floor plan, with equipment centres."""
    from atlas_plans import symbol
    labels=index(q)
    serial=0
    for room in q['rooms']:
        rid=room['id']
        name=room.get('name') or rid
        if not _WET.search(name+' '+room.get('kind','')):
            continue
        equipment=[p for p in q.get('placements',[]) if p.get('room_id')==rid]
        if not equipment:
            continue
        poly=room['polygon']
        X,Y=zip(*poly)
        a,b,w,h=min(X),min(Y),max(X)-min(X),max(Y)-min(Y)
        k=fit(w,h,158,151)
        dx,dy=117-w/(2*k),145-h/(2*k)
        def xy(p):
            return dx+(p[0]-a)/k,dy+(p[1]-b)/k
        faces=[e for e in book.data['elevations'] if e['room_id']==rid]
        for first in range(0,len(equipment),6):
            serial+=1
            group=equipment[first:first+6]
            ref=labels[rid][0]['code'] if faces and book.data['options'].get('elevations') else 'P-01'
            page=book.page(f'D-{serial:02}',name+'设备放大定位图',rid+'   /   详 '+ref+'   ·   设备定位与点位卡对应关系',k)
            page.line('EDGE','division',(214,42),(214,251))
            page.text('INDEX','basis',16,250,'01    设备平面与分区净轮廓',3.55,142,'left')
            page.text('NOTE','basis-note',16,240,'坐标原点为分区外包框左下角。X 向右，Y 向上。',2.7,173,'left')
            page.poly('LIGHT','boundary',[xy(p) for p in poly])
            for f in faces:
                ax,ay=f['a']
                vx,vy=[(zz-tt)/f['length_mm'] for tt,zz in zip(f['a'],f['b'])]
                def edge(x,off=0):
                    return xy((ax+x*vx-off*vy,ay+x*vy+off*vx))
                for n,(l,r) in enumerate(f['wall_spans_mm']):
                    page.line('WALL',f['id']+'-face'+str(n),edge(l),edge(r))
                for op in f['openings']:
                    x=op['x_mm']; u=x+op['width_mm']
                    page.line('OPEN',op['id']+'-ref',edge(x),edge(u))
                    if (u-x)/k>12:
                        page.text('OPEN',op['id']+'-label',*edge((x+u)/2,3.8*k),op['id'],2.5,(u-x)/k-1)
            page.dim('w',(dx,dy),(dx+w/k,dy),dy-12)
            page.dim('h',(dx,dy),(dx,dy+h/k),dx-12,'y')
            _centre_chain(page,xy,group,a,b,w,h)
            page.line('INDEX','axis1',(dx-2,dy),(dx+3,dy))
            page.line('INDEX','axis2',(dx,dy-2),(dx,dy+3))
            page.text('INDEX','origin',dx-4,dy-4,'0',2.4,4)
            for p in equipment:
                symbol(page,p,xy)
            page.text('INDEX','register',226,250,'02    设备定位表',3.55,130,'left')
            page.text('NOTE','register-ref',226,240,'X、Y 为设备外廓中心至原点的投影距离。W、D 取设备自身宽深。',2.7,176,'left')
            cols=[226,254,289,314,338,361,383]
            for j,title in enumerate(('编号','设备','X','Y','W','D','H')):
                page.text('NOTE','col'+str(j),cols[j],227,title,2.6,20,'left')
            for i,p in enumerate(group):
                y=214-i*22
                tag=p['id']
                coords=lv.build_placement_obb(p)
                cx,cy=[sum(col)/len(col) for col in zip(*coords)]
                px,py=xy((cx,cy))
                page.box('INDEX',tag+'-centre',px-.8,py-.8,1.6,1.6)
                page.text('INDEX',tag+'-ref',px,py-3.7,tag,2.55,14)
                size=p['size_mm']
                values=[tag,_NAMES.get(p['category'],'设备'),f'{cx-a:.1f}',f'{cy-b:.1f}',
                        f"{size['width']:g}",f"{size['depth']:g}",str(size.get('height') or '待核')]
                page.line('LIGHT',tag+'-row',(226,y+7),(404,y+7))
                for j,v in enumerate(values):
                    page.text('INK' if j else 'INDEX',tag+'-c'+str(j),cols[j],y,v,2.75,21,'left')
                cards=[c['id'] for c in book.data['points'] if c.get('source')=='card' and tag in c['links']]
                note=('已关联卡片   '+'  /  '.join(cards)) if cards else '未关联点位卡，接口按现场条件和设备资料复核。'
                page.text('NOTE' if cards else 'TRIAL',tag+'-note',226,y-8,note,2.45,176,'left')
            page.line('EDGE','row-end',(226,89),(404,89))
            page.text('INDEX','survey',226,78,'03    安装前核对',3.55,122,'left')
            page.text('NOTE','survey-1',226,66,'设备外廓只表示平面占位，图中中心点不可用作开孔或接驳位置。',2.65,176,'left')
            page.text('NOTE','survey-2',226,56,'现场墙厚、面层、立管及检修净空须与设备安装资料逐一对应。',2.65,176,'left')
            page.text('NOTE','survey-3',226,46,'调整柜体及设备后，同步检查相邻洞口、立面和给排水点位。',2.65,176,'left')
            page.text('NOTE','key',16,44,'上方及右侧尺寸链取主要设备中心。深线为墙线投影，蓝线为开口。设备图例示意。',2.55,189,'left')


def _joinery(q,book):
    """Use only placed, dimensioned units with matching construction cards."""
    from design_research import joinery
    import joinery_cad
    cards={v.get('object_id') for t,v in q.get('cards',[]) if t=='joinery_cabinet'}
    for i,c in enumerate(joinery.formal(q) or [],1):
        item=next(p for p in q['placements'] if p['id']==c['id'])
        if (c['status']=='blocked' or c['id'] not in cards or not c.get('front_confirmed')
                or not c.get('bays') or not item['size_mm'].get('height')):
            book.diagnostics.append(dict(kind='定制柜体',reason='柜体依据不全，未出剖面。',objects=[c['id']]))
            continue
        w,h,d=c['width_mm'],c['height_mm'],c['depth_mm']
        scale=next((k for k in [5,10,15,20,25,30,40,50,75,100] if w+d<=220*k and h<=158*k),
                   fit(w+d,h,218,156))
        page=book.page(f'J-{i:02}',c['id']+' 柜体剖立面图',c['room_id']+'   /   净格、板件与剖切关系',scale)
        x=35+(220-(w+d)/scale)/2
        sx=x+w/scale+28
        y=146-h/(2*scale)
        page.box('INK','body',x,y,w/scale,h/scale)
        for p in c['panels']:
            page.box('EDGE',p['id'],x+p['x_mm']/scale,y+p['z_mm']/scale,p['width_mm']/scale,p['height_mm']/scale)
        cut=max(c['bays'],key=lambda v:len(v['sections']))
        for j,bay in enumerate(c['bays']):
            start=x+bay['x_mm']/scale
            end=start+bay['width_mm']/scale
            if end-start>=11:
                page.dim('bay'+str(j),(start,y+h/scale),(end,y+h/scale),y+h/scale+7)
                for sec in bay['sections']:
                    if sec['height_mm']/scale>=8:
                        page.text('INDEX' if bay==cut else 'NOTE','shelf', (start+end)/2,
                                   y+(sec['z_mm']+sec['height_mm']/2)/scale,sec['role'],2.4,end-start-1)
        for board,outline in joinery_cad.section(c,cut):
            page.poly('INK','cut-'+board,[(sx+u/scale,y+v/scale) for u,v in outline])
        page.dim('width',(x,y),(x+w/scale,y),y-10)
        page.dim('depth',(sx,y),(sx+d/scale,y),y-10)
        page.dim('height',(x,y),(x,y+h/scale),x-9,'y')
        page.text('INDEX','frontal',x+w/(2*scale),48,'内部立面',3.2,40)
        page.text('INDEX','section',sx+d/(2*scale),48,cut['id']+' 剖面',3.2,48)
        page.text('INDEX','caption',303,243,'构件尺寸与剖切依据',3.5,99,'left')
        for j,(label,key) in enumerate([('板厚','board_mm'),('背板','back_mm'),('侧收口','scribe_mm'),
                                       ('底座','plinth_mm'),('净深','net_depth_mm'),('前沿预留','front_allowance_mm')]):
            v=221-15*j
            page.text('NOTE','key'+str(j),303,v,label,2.9,45,'left')
            page.text('INK','value'+str(j),400,v,str(c[key]),2.9,45,'right')
            page.line('LIGHT','row'+str(j),(303,v-6),(400,v-6))
        page.text('NOTE','view',303,115,'剖切位置为 '+cut['id']+' 的净宽中线。',2.8,98,'left')
        page.text('TRIAL','status',303,95,'自动分格及板件参数仍需核对。' if c['status']=='concept' else '现场净空与连接方式待核。',2.7,98,'left')
        page.text('NOTE','limit',303,75,'五金、开孔及收口按厂家深化资料复核。',2.7,98,'left')


def draw(q,book):
    if book.data['options'].get('elevations'):
        _rooms(q,book)
    _wet_rooms(q,book)
    _joinery(q,book)
