"""Check basin footprints against fixed service cards in the local equipment axes."""
import math
import re
import layout_validator as lv
from geometry_reviewer import number


def projection(item,point):
    a,b,_,d=lv.build_placement_obb(item)
    def project(end):
        return sum((p-o)*(e-o) for p,o,e in zip(point,a,end))/math.dist(a,end)
    return project(b),project(d)


def relation(item,pt):
    u,v=projection(item,pt['xy_mm'])
    w,d=(item['size_mm'][k] for k in ('width','depth'))
    distance=math.hypot(max(-u,0,u-w),max(-v,0,v-d))
    state=('跨区待核' if item['room_id']!=pt['room_id'] else
           f'外偏 {distance:.1f}' if distance>.01 else '点位风险' if pt['status']=='risk' else '投影内')
    return u,v,state


def _links(book,item):
    key=item['id']
    result=[('P-01',key)]
    for src in book.pages:
        code=src.number
        if (code.startswith(('EL-D','W-11')) and ('P-01',key) in src.refs or
            re.fullmatch(r'D-\d+',code) and any(i['tag']==code+'/'+key+'-c0' for i in src.items) or
            code.startswith('EL-') and any(i['tag'].endswith('-tag') and i['text']==key for i in src.items)):
            result.append((code,key))
    return result


def draw(q,book):
    opt=book.data['options']
    if not (opt.get('elevations') and opt.get('plumbing')):
        return
    basins=[p for p in q['placements'] if p['category']=='basin']
    if not basins:
        return
    keys={p['id'] for p in basins}
    for err in lv.check_placement_overlaps_and_bounds(q)+lv.check_door_swing_collisions(q):
        if keys.intersection(err['objects']):
            raise ValueError('台盆定位冲突 '+ '、'.join(err['objects'])+'  '+err['code'])
    for serial,item in enumerate(basins,1):
        key=item['id']
        size=item['size_mm']
        w,d=size['width'],size['depth']
        a,b,_,c=lv.build_placement_obb(item)
        k=next(k for k in (5,8,10,12,15,20,25,30,50,75,100,150,200,500,1000,2000)
               if max(w/132,d/133)<=k)
        pts=[pt for pt in book.data['points'] if pt['kind'] in ('water','drain')
             and pt['source']=='card' and key in pt['links']]
        refs=_links(book,item)
        code=f'D-{40+serial:02}'
        book.diagnostics.append(dict(kind='台盆详图',objects=[key],
            reason=code+' 台盆外廓不含台面开孔、龙头与存水弯净空，待厂家安装图与现场复尺。'))
        for start in range(0,max(len(pts),1),4):
            group=pts[start:start+4]
            p=book.page(code+(f'-{start//4+1}' if start else ''),'台盆定位与接口复核',
                f"{item['room_id']}    /    {key}    /    设备自身坐标系    ·    仅核对占位与接口投影",k)
            p.refs=refs[:]
            p.line('EDGE','divider',(204,42),(204,251))
            def text(tag,x,y,s,width=182,h=2.8,style='INK'):
                p.text(style,tag,x,y,s,h,width,'left')
            text('head',21,249,'01    台盆平面外廓    /    '+key,h=3.55,style='INDEX')
            text('axes',21,238,'以设备局部原点为零，U 为宽度方向，V 为深度方向。',style='NOTE')
            x,y=111-w/(2*k),152-d/(2*k)
            r,t=x+w/k,y+d/k
            p.box('INK','profile/'+key,x,y,w/k,d/k)
            p.line('LIGHT','u-axis',(x-3,152),(r+3,152))
            p.line('LIGHT','v-axis',(111,y-3),(111,t+3))
            p.dim('width/'+key,(x,y),(r,y),y-11)
            p.dim('depth/'+key,(x,y),(x,t),x-12,'y')
            p.box('INDEX','origin',x-1.4,y-1.4,2.8,2.8)
            p.text('INDEX','u',r+5,y,'U',3,6)
            p.text('INDEX','v',x,t+5,'V',3,6)
            text('legend',21,55,'方框为坐标原点    /    十字为给水    /    叉号为排水',style='NOTE')
            text('scope',21,44,'中心线只标示占位中心。点位随原卡固定，图外偏移见右表。',style='TRIAL')
            text('head',216,249,'02    原始定位与设备条件',h=3.55,style='INDEX')
            text('origin-xy',216,235,f'原点     X {a[0]:.1f}      Y {a[1]:.1f}       旋转 {item.get("rotation_deg",0):g}°')
            z=size.get('height')
            text('envelope',216,222,f'外廓     W {w:g}      D {d:g}      H '+(f'{z:g}' if number(z) else '待核'))
            text('axis-vector',216,209,f'U 端    ({b[0]:.1f}, {b[1]:.1f})       V 端    ({c[0]:.1f}, {c[1]:.1f})',style='NOTE')
            p.line('EDGE','rule',(216,200),(401,200))
            text('head',216,189,'03    固定接口与局部投影',h=3.55,style='INDEX')
            cols=[216,255,281,309,338,366]
            widths=[37,24,26,27,26,35]
            for j,title in enumerate(['点号','类型','U','V','标高','投影检查']):
                text('head-col',cols[j],175,title,widths[j],2.7,'NOTE')
            if not pts:
                text('empty',216,153,'未提供关联给排水点位卡，预留位置与标高待核。',style='TRIAL')
                text('empty',216,138,'现场补测时记录接口中心 X、Y、基准面及高度。',style='NOTE')
            for i,pt in enumerate(group):
                u,v,state=relation(item,pt)
                h=pt.get('height_mm')
                drain=pt['kind']=='drain'
                pid=pt['id']
                p.refs.append(('W-01',pid))
                if state!='投影内':
                    book.diagnostics.append(dict(kind='台盆接口',objects=[key,pid],
                        reason=code+' 固定接口'+state+'，复核安装方式与接驳范围，保留原卡坐标。'))
                for j,value in enumerate((pid,'排水' if drain else '给水',f'{u:.1f}',f'{v:.1f}',
                                          f'{h:g}' if number(h) else '待核',state)):
                    text(f'point/{pid}/{j}',cols[j],161-i*13,value,widths[j],2.65,
                         'TRIAL' if j==5 and state!='投影内' else 'INK')
                if state!='跨区待核' and -4<u/k<w/k+4 and -4<v/k<d/k+4:
                    xx,yy=x+u/k,y+v/k
                    for du,dv in ([(2,2),(2,-2)] if drain else [(0,2.5),(2.5,0)]):
                        p.line('TRIAL' if state!='投影内' else 'INDEX','interface/'+pid,
                            (xx-du,yy-dv),(xx+du,yy+dv))
            p.line('EDGE','rule',(216,111),(401,111))
            text('head',216,99,'04    台面与柜内剖面条件',h=3.55,style='INDEX')
            text('condition',216,84,'台面长度、厚度与前后沿须按墙面完成尺寸重新核定。')
            text('condition',216,72,'待设备安装图核对盆体下挂、柜体分格及存水弯检修空间。')
            text('condition',216,60,'点落在外廓投影内只说明平面关系，安装高度与接口另核。',style='NOTE')
            text('condition',216,45,'未生成开孔加工尺寸。不得按占位线或设备中心开孔。',style='TRIAL')
