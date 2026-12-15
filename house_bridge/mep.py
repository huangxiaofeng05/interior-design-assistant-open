"""Project evidence-backed cards and explicitly provisional symbols into the sketch."""
from collections import Counter
import math

import geometry_reviewer as gr
from design_research import services

ELECTRIC = {'ceiling_light': 'light', 'wall_light': 'wallLamp', 'power_socket': 'socket',
            'switch': 'switch1'}
REVIEW = {'point_blocked', 'point_access', 'wet_offset', 'point_overlap', 'opening_clash',
          'light_clash', 'point_room', 'point_target', 'point_support', 'switch_target'}


def analyze(q):
    scope = (q.get('design_basis') or {}).get('coordination')
    return services.design(q, scope)


def check_move(old, new):
    """Do not let trial furniture obstruct a specified service or its approach."""
    if not any(services._cards(old)):
        return
    def findings(q):
        # Check all supplied cards, including trades outside the current drawing order.
        data = services.design(q)
        cards = {p['id'] for p in data['points'] if p['source'] == 'card'}
        return {(i['code'], tuple(i['objects'])): i['detail'] for i in data['issues']
                if i['code'] in REVIEW and cards.intersection(i['objects'])}
    before = findings(old)
    for key, detail in findings(new).items():
        if key not in before:
            raise ValueError('新摆位影响机电点位 ' + '、'.join(key[1]) + '。' + detail + '保留原草图。')


def summary(q, data):
    rows = data['points']
    known = [p for p in rows if p['source']=='card']
    trial = Counter(p['label'] for p in rows if p['source']=='trial')
    notes = []
    if known:
        notes.append('点位卡提供的坐标仅作设计输入，标高与现场条件仍须核实。')
    if trial:
        notes.append('试排' + '、'.join(f'{n} 个{k}' for k,n in trial.items()) + '。图中默认安装高度和自动走线仅供预览。')
    wet, pending = [], Counter()
    for issue in data['issues']:
        code = issue['code']
        if code in ('water_missing','drain_missing'):
            wet.extend(issue['objects'])
        if code in ('switch_pending','socket_pending','light_pending','light_control'):
            pending['灯控' if 'switch' in code or code=='light_control' else '插座' if code=='socket_pending' else '灯位'] += 1
        if issue['status']=='risk':
            notes.append('、'.join(issue['objects']) + ' ' + issue['detail'])
    if wet:
        notes.append('、'.join(dict.fromkeys(wet)) + ' 缺少给水或排水点位卡，需核实接口位置。')
    if pending:
        notes.append('仍待核对' + '、'.join(f'{n} 处{k}' for k,n in pending.items()) + '。')
    return dict(confirmed=len(known),suggestions=sum(trial.values()),notes=notes)


def _symbol(p,card):
    key = p['point_subtype']
    if not isinstance(key,str):
        return None
    if key=='weak_current_socket':
        value=card.get('weak_current_type')
        return {'network':'net','net':'net','tv':'tv'}.get(value) if isinstance(value,str) else None
    if p['kind']=='water':
        value=card.get('water_type')
        return value if value in ('hot','cold') else None
    if p['kind']=='drain' and card.get('drain_type')=='wall':
        return 'waste'
    return ELECTRIC.get(key)


def project(q, data, y0):
    """No automatic mains, waste outlets or switch links without a matching record."""
    rooms = {r['id']: r for r in q.get('rooms',[])}
    cards = {c['object_id']: c for c in services._cards(q) if isinstance(c.get('object_id'),str)}
    solids = list(gr.solid_segments(q))
    rows, comments = [], []
    lights = {}
    for i,p in enumerate(data['points']):
        x,y = p['xy_mm']
        at = [x,y0-y]
        card = cards.get(p['id'],{})
        prefix = '试排' if p['source']=='trial' else '卡片'
        label = prefix + ' ' + p['id'] + ' ' + p['label']
        kind = _symbol(p,card)
        if not kind or p['status']=='risk' or p['room_id'] not in rooms:
            comments.append(dict(at=at,text=label+'。类型、位置或设备关系待核，保留标记。'))
            continue
        row = dict(id='agentpt'+str(i),kind=kind,at=at,rot=0)
        if p['height_mm'] is not None and p['height_mm'] >= 0:
            row['h']=p['height_mm']
        if kind!='light':
            poly = rooms[p['room_id']]['polygon']
            support = next(services._supports([x,y],poly,solids,p.get('wall_id')),None)
            if not support:
                comments.append(dict(at=at,text=label+'。未匹配承载墙面，仅保留标记。'))
                continue
            a,b = support[1]
            row['rot'] = round(math.degrees(math.atan2(x-a,y-b))%360, 4)
        if p['kind']=='light':
            lights[p['id']] = row['id']
        rows.append((p,row))
    symbols = []
    for p,row in rows:
        if p['kind']=='switch':
            if not p['links'] or not all(key in lights for key in p['links']):
                comments.append(dict(at=row['at'],text=p['id']+' 受控灯位不全，暂不联动。'))
                continue
            row['links'] = [lights[key] for key in p['links']]
        symbols.append(row)
    return symbols,comments


def _place_labels(q,spec,symbols,y0):
    """Offset only the name anchor when a centred label would hide a symbol."""
    import layout_validator as lv
    by_name={room.get('name') or room['id']:room['polygon'] for room in q.get('rooms',[])}
    def free(x,y):
        return all(abs(x-p['at'][0])>600 or abs(y-p['at'][1])>370 for p in symbols)
    for label in spec.get('rooms',[]):
        x,y=label['at']
        poly=by_name.get(label['name'])
        if not poly or free(x,y) or not lv.point_in_polygon([x,y0-y],poly):
            continue
        for dx,dy in ((0,-500),(0,500),(-760,0),(760,0)):
            if free(x+dx,y+dy) and all(lv.point_in_polygon([x+dx+u,y0-y-v],poly)
                    for u in (-500,0,500) for v in (0,dy/2,dy-250,dy,dy+250)):
                label['at']=[x+dx,y+dy]
                break


def attach(q, spec, y0):
    report = analyze(q)
    symbols,comments = project(q,report,y0)
    if symbols:
        spec['elec'] = symbols
        _place_labels(q,spec,symbols,y0)
    if report['points']:
        notes = summary(q,report)['notes']
        comments.append(dict(at=spec['walls'][0]['b'],text='机电草图。'+''.join(notes[:2])+' 不作施工依据。'))
    spec.setdefault('comments',[]).extend(comments)
