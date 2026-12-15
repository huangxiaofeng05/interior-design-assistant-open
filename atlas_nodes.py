"""Jamb sections and folded floor-to-wall layouts from the same registered geometry."""
import math
import geometry_reviewer as gr
import layout_validator as lv
from atlas_plans import _chunks, _wall_hatch
from atlas_details import _WET, index

EPS=.01


def _ref(p,sheet,key):
    if (sheet,key) not in p.refs:
        p.refs.append((sheet,key))


def _txt(p,x,y,s,w,style='NOTE',h=2.6):
    p.text(style,'note',x,y,s,h,w,'left')


def _key(p,poly,a,b,x,y,width,height):
    xs,ys=zip(*poly,a,b)
    k=max((max(xs)-min(xs))/width,(max(ys)-min(ys))/height,.1)
    def xy(pt):
        return (x+(pt[0]-(min(xs)+max(xs))/2)/k,y+(pt[1]-(min(ys)+max(ys))/2)/k)
    p.poly('EDGE','locator',[xy(v) for v in poly])
    u,v=xy(a),xy(b)
    p.line('TRIAL','locator-edge',u,v)
    for r,z in ((u,1.6),(v,.85)):
        p.box('LINK','loc',r[0]-z,r[1]-z,2*z,2*z)


def _supports(a,b,segments):
    """Nearest parallel wall ends on each side, without inferring missing jambs."""
    span=math.dist(a,b)
    if span<EPS:
        return []
    u=lv._normalize(lv._sub(b,a))
    def local(pt):
        v=lv._sub(pt,a)
        return lv._dot(v,u),lv._cross(u,v)
    choices={}
    for wall,v,w in segments:
        t=wall.get('thickness_mm')
        if not t or t<=0:
            continue
        (l,y),(r,z)=sorted([local(v),local(w)])
        if abs(y-z)>.01 or abs(y)>t/2+2:
            continue
        if r<=EPS:
            end,gap=0,max(0,-r)
        elif l>=span-EPS:
            end,gap=1,max(0,l-span)
        else:
            continue
        if gap>min(140,t) or r-l<20:
            continue
        cost=gap+abs(y)
        if end not in choices or cost<choices[end][0]:
            choices[end]=(cost,dict(id=wall['id'],t=t,y=y,l=l,r=r,gap=gap,side=end))
    return [v for _,v in choices.values()]


def _jamb(p,q,datum,x,y):
    o,a,b,span,walls,source=datum
    tag=o['id']
    door=o['type']=='door'
    _ref(p,source,tag)
    k=p.scale
    center=x+69
    start=center-span/(2*k)
    right=center+span/(2*k)
    _txt(p,x,y+40,tag+'    /    '+('门扇闭合位' if door else '窗线水平投影'),122,'INDEX',3.5)
    p.line('LIGHT','r',(x,y+33),(x+188,y+33))
    _key(p,q['envelope']['boundary_polygon'],a,b,x+165,y+15,36,23)
    _txt(p,x+144,y-4,'索引   /   '+source,44,'NOTE',2.45)
    # Preserve measured offsets. A gap is not filled by drawing an imaginary frame.
    for w in walls:
        l=max(x+11,start+w['l']/k)
        r=min(x+125,start+w['r']/k)
        if r-l<.2:
            continue
        h=w['t']/(2*k)
        yc=y+w['y']/k
        p.box('WALL',tag+'-section',l,yc-h,r-l,2*h)
        _wall_hatch(p,tag,lambda u,v:(l+u/k,yc+v/k),(r-l)*k,w['t']/2)
        at=r if w['side'] else l
        p.dim(tag+'-wall-'+w['id'],(at,yc-h),(at,yc+h),x+(135 if w['side'] else 9),'y')
        p.text('INK',tag+'-id',(l+r)/2,y+26,w['id'],2.5,24)
        if w['gap']>.5:
            u1,u2=(right,l) if w['side'] else (r,start)
            p.line('TRIAL','unverified',(u1,y),(u2,y))
    if door:
        hinge,latch=gr.opening_span(o)
        axis=lv._normalize(lv._sub(b,a))
        def project(point):
            shift=lv._sub(point,a)
            return (start+lv._dot(axis,shift)/k,y+lv._cross(axis,shift)/k)
        h1,h2=project(hinge),project(latch)
        p.line('EDGE','opening',(start,y),(right,y))
        p.dim(tag+'-opening',(start,y),(right,y),y+20)
        leaf=o.get('leaf_thickness_mm')
        if leaf and abs(h1[1]-h2[1])<.01:
            p.box('OPEN','leaf',h1[0],h1[1]-leaf/(2*k),h2[0]-h1[0],leaf/k)
        p.line('OPEN','axis',h1,h2)
        p.box('INDEX','hinge',h1[0]-.85,h1[1]-.85,1.7,1.7)
        p.dim(tag+'-span',h1,h2,y-23)
        text=f'图示扇厚 {leaf:g}' if leaf else '扇厚待核'
    else:
        p.line('OPEN',tag+'-axis',(start,y),(right,y))
        for v in [-1,1]:
            p.line('EDGE','plane',(start,y+v*2),(right,y+v*2))
        z=o.get('sill_mm')
        text=f'窗台高 {z:g}' if gr.number(z) and z>=0 else '窗台高待核'
        p.dim(tag+'-span',(start,y),(right,y),y-23)
    _txt(p,x+144,y-14,text,43)
    height=o.get('height_mm')
    _txt(p,x+144,y-24,f'洞高 {height:g}' if gr.number(height) and height>0 else '洞高待核',43)
    delta='    /    '.join(('起端' if not w['side'] else '末端')+f"投影差 {w['gap']:.1f}" for w in sorted(walls,key=lambda r:r['side']))
    _txt(p,x,y-34,delta+' mm     ·     复核墙端与开口边的实际关系',183,'TRIAL',2.55)


def _jambs(q,book):
    env=q['envelope']
    # On the cut plane the void follows the opening, not the hinge and latch.
    openings=[dict(op,type='opening',passable=True)
              if op['type'] in ('window','door') and op.get('start') and op.get('end') else op
              for op in env.get('openings',[]) if all(map(gr.point,gr.opening_span(op)))]
    segments=list(gr.solid_segments(dict(q,envelope=dict(env,openings=openings))))
    retained=[op for op in env.get('openings',[]) if op.get('action')!='demolish']
    sources={op['id']:'A-03'+(f'-{n+1}' if n else '') for n,chunk in _chunks(retained) for op in chunk}
    for kind,number,title in [('door','D-21','门扇与墙垛交接平剖'),('window','D-22','窗边墙体交接平剖')]:
        valid=[]
        for op in retained:
            if op['type']!=kind:
                continue
            a,b=gr.opening_span(op)
            if not gr.point(a) or not gr.point(b) or math.dist(a,b)<.5:
                continue
            if op['type']=='door':
                h,l=a,b
                if not gr.point(op.get('start')) or not gr.point(op.get('end')):
                    continue
                a,b=op['start'],op['end']
                if lv._dot(lv._sub(l,h),lv._sub(b,a))<0:
                    a,b=b,a
                if math.dist(a,b)<.5 or abs(math.dist(h,l)-abs(lv._dot(lv._sub(l,h),lv._normalize(lv._sub(b,a)))))>.1:
                    continue
                if max(math.dist(a,h),math.dist(b,l))>math.dist(a,b)*.2:
                    continue
            walls=_supports(a,b,segments)
            if not walls:
                continue
            valid.append((op,a,b,math.dist(a,b),walls,sources[op['id']]))
        valid.sort(key=lambda v:v[3])
        for first in range(0,len(valid),4):
            group=valid[first:first+4]
            need=max(max(span/79,max(abs(w['y'])+w['t']/2 for w in walls)/18)
                     for _,_,_,span,walls,_ in group)
            k=next((k for k in (5,10,12,15,20,25,30,40,50,75,100,125,150,200) if k>=need),None)
            if not k:
                continue
            code=number+(f'-{1+first//4}' if first else '')
            p=book.page(code,title,'局部水平剖切    /    索引大方点为图面起端，左右沿开口轴展开',k)
            p.refs=[]
            for i,row in enumerate(group):
                _jamb(p,q,row,18+196*(i%2),210-108*(i//2))
            p.line('EDGE','border',(18,59),(402,59))
            note=('上标注为模型开口段，下标注为铰点至锁边投影。方点表示铰点。' if kind=='door' else '蓝线按模型窗段投影，窗框截面仅作示意。')
            _txt(p,19,51,note+'斜线按邻近墙体厚度绘制，图面省略远端。无墙段依据的一侧留空。',382,'INK',2.8)
            _txt(p,19,41,'橙线表示墙端至开口端的轴向差，不能作安装缝。洞宽、框料、套线、饰面厚度与固定方式须另核。',383)


def _cuts(e,f):
    """Project only seams that actually reach this wall. Stop before any floor return."""
    length=math.dist(e['a'],e['b'])
    u=lv._normalize(lv._sub(e['b'],e['a']))
    def local(pt):
        v=lv._sub(pt,e['a'])
        return lv._dot(v,u),lv._cross(u,v)
    offsets=[local(pt)[1] for pt in f['polygon']]
    sign=-1  # index() always follows clockwise room faces.
    depths=[v*sign for v in offsets if v*sign>EPS]
    if not depths:
        return
    floor=[]
    for a,b in f['seams']:
        (x,y),(z,w)=local(a),local(b)
        floor.append(((x,y*sign),(z,w*sign)))
    def cuts(seams):
        return sorted(set(x for (x,y),(z,w) in seams if abs(x-z)<EPS and
                          EPS<x<length-EPS and abs(min(y,w))<EPS and max(y,w)>EPS))
    wall_x,floor_x=cuts(e['seams']),cuts(floor)
    if wall_x and floor_x:
        return length,wall_x,floor_x,floor,min(depths)


def _fold(book,r,e,f,slot,number,data):
    length,wx,fx,floor,depth=data
    k=next((k for k in (5,10,12,15,20,25,30,40,50,75) if length/k<198),None)
    if not k:
        return
    rid=r['id']
    p=book.page(number,r['name']+'  /  墙地砖转角放样',
                '墙面向上展开    /    地面向下展开    /    大方点为共同起算端',k)
    p.refs=[('F-01',rid),(slot['code'],rid)]
    x=140-length/(2*k)
    y=148
    w=length/k
    p.line('EDGE','divider',(266,37),(266,257))
    for label,sign,limit,seams,xs,style in [
            ('墙面',1,e['height_mm'],e['seams'],wx,'INK'),
            ('地面',-1,depth,floor,fx,'OPEN')]:
        h=min(limit/k,58)
        v=y+sign*h
        p.box('EDGE','extent',x,min(y,v),w,h)
        for (a,b),(c,d) in seams:
            if max(a,c)<=0 or min(a,c)>=length or max(b,d)<=0 or min(b,d)>=h*k:
                continue
            if abs(a-c)>EPS and abs(b-d)>EPS:
                continue
            def xy(a,b):
                return (x+max(0,min(w,a/k)),y+sign*max(0,min(h,b/k)))
            p.line(style,'seam',xy(a,b),xy(c,d))
        chain=[0,*xs,length]
        for i,(a,b) in enumerate(zip(chain,chain[1:])):
            if (b-a)/k>=10:
                p.dim(f'{sign}-cut-{i}',(x+a/k,v),(x+b/k,v),v+sign*12)
        _txt(p,x,246 if sign>0 else 49,label+'    /    '+('立面竖缝分段' if sign>0 else '地面分缝投影')+'    mm',203,style,3.3)
    p.dim('datum',(x,y+min(e['height_mm']/k,58)),(x+w,y+min(e['height_mm']/k,58)),233)
    p.line('INDEX','datum',(x-5,y),(x+w+5,y))
    p.box('INDEX','datum-start',x-1,y-1,2,2)
    _txt(p,x-17,y,'起点',10,'INDEX')
    _txt(p,x+w+7,y,'终点',10,'INDEX')
    _txt(p,275,249,rid+'    /    '+r['name']+'    /    '+slot['code']+'  '+slot['letter']+' 面',125,'INDEX',3.5)
    _key(p,f['polygon'],e['a'],e['b'],334,214,89,46)
    _txt(p,275,180,'F-01  对照    /    标色边为展开位置，索引无比例',126)
    p.line('EDGE','line',(275,173),(400,173))
    _txt(p,275,164,'转角错缝核对    /    mm',122,'INK',3.2)
    for j,label in enumerate(('地缝距起点','最近墙缝','绝对偏差')):
        _txt(p,275+42*j,154,label,35,'NOTE',2.5)
    for i,val in enumerate(fx[:6]):
        nearest=min(wx,key=lambda x:abs(val-x))
        for j,d in enumerate((val,nearest,abs(nearest-val))):
            _txt(p,275+42*j,144-9*i,f'{d:.1f}',35,'TRIAL' if j==2 and d>EPS else 'INK',2.85)
    if len(fx)>6:
        _txt(p,275,90,'仅列前六条，余缝参见分段标注及原图。',126)
    p.line('EDGE','line',(275,84),(400,84))
    def tile(d):
        return '×'.join(f'{t:g}' for t in d['tile_mm'])
    _txt(p,275,76,f'试排    /    墙砖 {tile(e)}    /    地砖 {tile(f)}    mm',127,'INK',2.9)
    _txt(p,275,66,'按同一边线检查墙地对缝，局部截断处不代表板边。',127)
    _txt(p,275,56,'模型分格未扣缝宽与饰面厚度，不能直接作为下料尺寸。',127)
    _txt(p,275,46,'基层、防水、粘结、阴角收口及完成面标高待核。',127,'TRIAL')


def draw(q,book):
    opts=book.data['options']
    if book.basic or not opts.get('elevations'):
        return
    _jambs(q,book)
    if not (opts.get('floor') and opts.get('walls')):
        return
    slots=index(q)
    floors={f['room_id']:f for f in book.data['floors']}
    count=0
    for r in q['rooms']:
        rid=r['id']
        f=floors.get(rid)
        if not f or not _WET.search((r.get('name') or '')+' '+r.get('kind','')):
            continue
        faces=[e for e in book.data['elevations'] if e['room_id']==rid and
               e.get('wall_ids') and not e['openings'] and len(e['wall_spans_mm'])==1]
        for e in sorted(faces,key=lambda t:-t['length_mm']):
            a,b=e['wall_spans_mm'][0]
            if a>EPS or b<e['length_mm']-EPS or not e.get('tile_mm') or not f.get('tile_mm'):
                continue
            if not e.get('seams') or not f.get('seams') or not e.get('height_mm'):
                continue
            slot=next((s for s in slots.get(rid,[]) if math.dist(e['a'],s['a'])<EPS and math.dist(e['b'],s['b'])<EPS),None)
            data=_cuts(e,f)
            if slot and data:
                count+=1
                _fold(book,r,e,f,slot,f'D-{30+count:02}',data)
                break
