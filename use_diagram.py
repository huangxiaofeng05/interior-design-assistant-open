"""Passive vector preview for the workbench. Coordinates come only from the checked layout."""
import base64
from html import escape
import math

import layout_validator as lv
import geometry_reviewer as gr
import space_planner as sp


def _points(poly):
    return ' '.join(f'{x:.2f},{-y:.2f}' for x,y in poly)


def _line(poly,c,width,dashed=False):
    extra='stroke-dasharray="68 40"' if dashed else ''
    return f'<polyline points="{_points(poly)}" stroke="{c}" stroke-width="{width}" fill="none" {extra}/>'


def _poly(points,fill,border='none',width=14):
    return f'<polygon points="{_points(points)}" fill="{fill}" stroke="{border}" stroke-width="{width}"/>'


def _text(p,content,size=170,color='#25463e'):
    return (f'<text x="{p[0]:.2f}" y="{-p[1]:.2f}" font-size="{size}" font-weight="600" '
            f'text-anchor="middle" dominant-baseline="central" fill="{color}">{escape(str(content)[:16])}</text>')


def _snapshot(layout,before):
    review=layout['use_review']
    items={p['id']:p for p in layout['placements']}
    if before and review.get('moves'):
        for m in reversed(review['moves']):
            items[m['id']]=dict(items[m['id']],origin_mm=m['before_mm'],rotation_deg=m['before_angle'])
            if m.get('before_size_mm'):
                items[m['id']]['size_mm']=m['before_size_mm']
            if 'before_room' in m:
                items[m['id']]['room_id']=m['before_room']
        checks=review['initial']
    else:
        checks=review['checks']
    return list(items.values()),checks


def view_box(layout):
    shell=layout['envelope']['boundary_polygon']
    x,y,r,t=sp._bbox(shell)
    gap=max(r-x,t-y)*.028
    w,h=r-x+2*gap,t-y+2*gap
    return [x-gap,-t-gap,w,h]


def svg(layout,before=False,*,scene=False):
    items,checks=_snapshot(layout,before)
    env=layout['envelope']
    shell=env['boundary_polygon']
    x,y,w,h=view_box(layout)
    title='双人路线底图' if scene else '家具使用范围和入口至使用侧路径'
    layers=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="{round(1180*h/w)}" '
            f'viewBox="{x} {y} {w} {h}" font-family="Microsoft YaHei, sans-serif" '
            f'role="img" aria-label="{title}" stroke-linejoin="round">',
            _poly(shell,'#edf0ec','#728b81',24)]
    for room in layout.get('rooms',[]):
        if room.get('polygon'):
            layers.append(_poly(room['polygon'],'#fcfaf4'))
    for wall,a,b in gr.solid_segments(layout):
        layers.append(_line([a,b],'#344b47',max(32,wall.get('thickness_mm') or 0)))
    for op in env.get('openings',[]):
        a,b=gr.opening_span(op)
        if op.get('type')=='window':
            layers.extend([_line([a,b],'#79abba',104),_line([a,b],'white',28)])
        elif gr.walkable(op):
            layers.append(_line([a,b],'#b98646',35,True))
            if op.get('type')=='door' and op.get('swing_dir') and op.get('swing_angle_deg'):
                layers.append(_line(lv.build_door_swing_polygon(op),'#b98646',20))
    labels=[]
    by_id={c['id']:c for c in checks}
    for item in items:
        ident=item['id']
        if item.get('pullback_mm'):
            layers.append(_poly(sp._footprint(item),'#fbe4c1','#cf9f68'))
        body=lv.build_placement_obb(item)
        role=by_id.get(ident,{}).get('label','')
        fill='#dbe5dc' if role.startswith('床') else '#b8d6d0' if role.startswith('沙发') else '#eae2d1'
        layers.append(_poly(body,fill,'#657a75',17))
        a,b,c,d=body
        if role.startswith(('沙发','书桌','柜')):
            layers.append(_line([a,b],'#688881',60))
        if role.startswith('床'):
            from house_bridge import furniture
            # Match the designer's local facing axis, including rotated beds.
            facing=furniture._axis(layout,item,furniture._key(item),furniture._center(item))
            def pt(u,v): return (a[0]+u*(b[0]-a[0])+v*(d[0]-a[0]),a[1]+u*(b[1]-a[1])+v*(d[1]-a[1]))
            head=(.74,.92) if facing.startswith('-') else (.08,.26)
            along_y=facing.endswith('y')
            width=math.dist(a,b) if along_y else math.dist(b,c)
            for low,high in ([(.08,.47),(.53,.92)] if width>=1350 else [(.19,.81)]):
                l,bot,right,top=(low,head[0],high,head[1]) if along_y else (head[0],low,head[1],high)
                layers.append(_poly([pt(l,bot),pt(right,bot),pt(right,top),pt(l,top)],'#f7f8f3','#8ba398',10))
        center=[(u+v)/2 for u,v in zip(a,c)]
        if item.get('category') not in sp._CHAIR:
            size=min(185,max(92,min(item['size_mm']['width'],item['size_mm']['depth'])*.29))
            labels.append(_text(center,ident,size))
    if scene:
        return ''.join(layers+labels)+'</svg>'
    for row in checks:
        color={'pass':'#138069','blocked':'#b5371e','unknown':'#af7231'}[row['status']]
        if row.get('polygon'):
            shade={'pass':'#53af933d','blocked':'#df593851','unknown':'#d59c3640'}[row['status']]
            layers.append(_poly(row['polygon'],shade,color,24))
        if row.get('extension_polygon'):
            layers.append(_poly(row['extension_polygon'],'#e5b5749c','#b68248'))
    for row in checks:
        path=row.get('route')
        if path:
            a,b=path['polyline'][0],path['end_mm']
            layers.append('<g class="approach" data-item="'+escape(row['id'],quote=True)+'">')
            layers.append(_line(path['polyline'],'#15759b',32))
            for p in (a,b):
                layers.append(f'<circle cx="{p[0]}" cy="{-p[1]}" r="68" fill="#15759b" stroke="white" stroke-width="21"/>')
            layers.append('</g>')
    return ''.join(layers+labels)+'</svg>'


def uri(layout, before=False, *, scene=False):
    return 'data:image/svg+xml;base64,'+base64.b64encode(svg(layout,before,scene=scene).encode()).decode('ascii')
