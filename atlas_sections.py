"""Room-based closet/bed sections, derived only from the current footprints."""
import math
import geometry_reviewer as geo
import layout_validator as lv
from design_research import day_scenes


def _sections(q):
    rooms={r['id']:r for r in q['rooms']}
    items={p['id']:p for p in q['placements']}
    for c in day_scenes._night(q,items,rooms):
        if not c.get('actual_mm') or not c.get('axis') or not c.get('target_mm'):
            continue
        cabinet,bed=(items[k] for k in c['items'])
        axis=lv._normalize(c['axis'])
        normal=(-axis[1],axis[0])
        # Only make an orthogonal cut when the two objects have parallel faces.
        def project(item):
            poly=lv.build_placement_obb(item)
            rect=[(lv._dot(pt,axis),lv._dot(pt,normal)) for pt in poly]
            if any(min(abs(x-u),abs(y-v))>.01 for (x,y),(u,v) in lv._polygon_edges(rect)):
                return
            xs,ys=zip(*rect)
            return min(xs),max(xs),min(ys),max(ys)
        a,b=project(cabinet),project(bed)
        if not a or not b or abs((b[0]-a[1])-c['actual_mm'])>.051:
            continue
        lo,hi=max(a[2],b[2]),min(a[3],b[3])
        if hi-lo<1:
            continue
        s=(lo+hi)/2
        cut=[[x*z+s*u for z,u in zip(axis,normal)] for x in (a[0],b[1])]
        if any(p not in (bed,cabinet) and p.get('room_id')==c['room_id'] and
               geo._clip_box(*cut,lv.build_placement_obb(p))
               for p in items.values()):
            continue
        room=rooms[c['room_id']]
        yield dict(c=c,room=room,cab=cabinet,bed=bed,cut=cut,depth=a[1]-a[0],
                   gap=b[0]-a[1],length=b[1]-a[0])


def _dash(p,tag,a,b,pen='INDEX'):
    n=max(1,math.ceil(math.dist(a,b)/4))
    def at(t):
        return [u+(v-u)*t/n for u,v in zip(a,b)]
    for i in range(n):
        p.line(pen,tag,at(i),at(i+.64))


def _key(p,s,x,y,size):
    poly=s['room']['polygon']
    xs,ys=zip(*poly)
    k=max((max(xs)-min(xs))/size,(max(ys)-min(ys))/size)
    def at(pt):
        return (x+(pt[0]-(max(xs)+min(xs))/2)/k,y+(pt[1]-(max(ys)+min(ys))/2)/k)
    p.poly('INK','room',[at(v) for v in poly])
    for name in ('cab','bed'):
        p.poly('INDEX','object',[at(v) for v in lv.build_placement_obb(s[name])])
    a,b=map(at,s['cut'])
    u,v=lv._normalize(lv._sub(b,a))
    begin,end=(a[0]-u*4,a[1]-v*4),(b[0]+u*4,b[1]+v*4)
    _dash(p,'cut',begin,end,'LINK')
    p.poly('LINK','read',[end,(end[0]-u*3+v,end[1]-v*3-u),(end[0]-u*3-v,end[1]-v*3+u)])
    p.line('TRIAL','mark',(begin[0]-v*2,begin[1]+u*2),(begin[0]+v*2,begin[1]-u*2))


def _object(p,item,x,u,y,nominal,kind):
    h=item['size_mm'].get('height')
    z=y+(h/p.scale if h else nominal)
    for a,b in [((x,y),(x,z)),((x,z),(u,z)),((u,z),(u,y))]:
        if h:
            p.line('INK',kind,a,b)
        else:
            _dash(p,kind,a,b)
    if kind=='cab':
        _dash(p,'edge',(u-1.6,y),(u-1.6,z))
        _dash(p,'plinth',(x,y+4),(u,y+4))
    else:
        _dash(p,'pad',(x,z-4),(u,z-4))
    p.text('INDEX','id',(x+u)/2,y+.54*(z-y),item['id'],2.85,max(8,u-x-2))


def _plot(p,s,x,width,primary):
    k=p.scale
    c=s['c']
    y=92
    room=s['room']
    title=room['id']+'    '+(room.get('name') or '卧室')+'     /     '+s['cab']['id']+'  至  '+s['bed']['id']
    p.text('INK','title-room',x,247,title,4,168,'left')
    p.line('EDGE','rule',(x,237),(x+width,237))
    a=x+(width-s['length']/k)/2
    u=a+s['depth']/k
    v=u+s['gap']/k
    b=a+s['length']/k
    t=u+c['target_mm']/k
    _object(p,s['cab'],a,u,y,128 if primary else 98,'cab')
    _object(p,s['bed'],v,b,y,31 if primary else 24,'bed')
    p.line('WALL','floor',(a-4,y),(b+4,y))
    p.line('EDGE','floor',(a-4,y-1.3),(b+4,y-1.3))
    for i,(l,r) in enumerate([(a,u),(u,v),(v,b)]):
        if r-l>=10:
            p.dim(('cab-depth','clearance','bed-span')[i],(l,y),(r,y),y-12)
    p.dim('combined',(a,y),(b,y),y-23)
    p.box('LEVEL','zone',u,y+1,v-u,6)
    for n in range(int((v-u)/3)):
        l=u+n*3
        step=min(v-l,6)
        p.line('TILE','hatch',(l,y+1),(l+step,y+1+step))
    top=y+57
    p.dim('target',(u,y+8),(t,y+8),top)
    p.text('INDEX','target-label',(u+t)/2,top+12,'试算目标',2.65,26)
    if c['status']=='risk':
        _dash(p,'threshold',(t,y+1),(t,top),'LINK')
        p.box('TRIAL','over',v,y+1,t-v,6)
        if c['gap_mm']>=1:
            p.dim('shortfall',(v,y+8),(t,y+8),y+43)
    color='TRIAL' if c['status']=='risk' else 'INDEX'
    diff=('尚差 '+str(c['gap_mm']) if c['status']=='risk' else '余量 '+f"{s['gap']-c['target_mm']:.1f}")
    p.text(color,'result',x,54,f"共用净距  {s['gap']:.1f} mm     /     试算目标  {c['target_mm']:g} mm     /     {diff} mm",3.35,width,'left')
    if primary:
        _key(p,s,329,178,91)
        p.text('INDEX','key-title',272,247,'剖切位置     /     参见 P-01',3.75,124,'left')
        p.line('EDGE','rule',(272,237),(402,237))
        notes=['箭头由柜指向床，取两者重叠范围中线。',
               '图中绿色斜线为共用使用区，橙色为不足范围。' if c['status']=='risk' else '图中绿色斜线为柜前与床侧共用使用区。',
               '本版平面按同一剖切线量取水平投影。',
               c['detail'],'目标用于方案对照，现场尺寸与开门方式待核。']
        for i,line in enumerate(notes):
            p.text('NOTE','note',272,111-i*14,line,2.7,128,'left')
    else:
        _key(p,s,x+width-36,199,52)
        p.text('NOTE','source',x+42,217,'P-01   /   剖切位置',2.7,69,'left')
        p.text('NOTE','source',x+42,206,'箭头由柜指向床。',2.55,69,'left')
        p.text('NOTE','source',x+42,195,'绿色斜线表示共用区。',2.55,69,'left')


def draw(q,book):
    profiles=sorted(_sections(q),key=lambda r:r['gap']-r['c']['target_mm'])
    if not profiles:
        return
    for i,group in enumerate((profiles[:1],profiles[1:3])):
        if not group:
            continue
        big=len(group)==1
        width=226 if big else 177
        height=max([1]+[r[m]['size_mm'].get('height') or 0 for r in group for m in ('cab','bed')])
        needed=max(max(max(r['length'],r['depth']+r['c']['target_mm']) for r in group)/(width-15),height/128)
        k=next((v for v in (15,20,25,30,40,50,75,100) if v>=needed),None)
        if not k:
            continue
        p=book.page(f'D-{11+i}','卧室床柜净距剖面图','家具使用空间    /    水平净距取自家具外廓，柜床高度待核',k)
        for j,s in enumerate(group):
            _plot(p,s,20+201*j,width,big)
        p.text('NOTE','legend',20,41,'虚线为示意轮廓，未注安装高度。尺寸按毫米取整，净距与差额按未取整值计算。目标为方案试算条件。',2.55,360,'left')
