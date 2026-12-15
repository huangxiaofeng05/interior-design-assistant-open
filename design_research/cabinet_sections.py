"""Parametric cabinet interiors. Dimensions are millimetres, volume is geometric.

A placement's signed front_axis is the local facing normal. Its rotation in the
plan does not change the width of an elevation. x runs across the front, z starts
at the unit's base; the rear sheet belongs in the section, not the front view.
"""
import math

# Course assumptions for sketching, not fabrication limits or hardware allowances.
LIMITS = {'panel_mm': (16, 25), 'back_mm': (5, 18), 'plinth_mm': (60, 150), 'scribe_mm': (10, 50)}
OPENING = ('open', 'hinged', 'sliding', 'drawer', 'mixed')
SIDES = ('+x', '-x', '+y', '-y')
EPS = 1e-4
MAX_BAYS = 24
MAX_SECTIONS = 30
PITCH = {'叠放': 340, '书籍': 305, '鞋履': 185, '餐具': 280, '储物': 360, '被褥': 470}
ALIASES = {'长衣': '长挂', '长挂衣': '长挂', '短衣': '短挂', '短挂衣': '短挂',
           '叠衣': '叠放', '被子': '被褥', '书柜': '书籍', '图书': '书籍', '书收纳': '书籍',
           '书架': '书籍', '鞋柜': '鞋履', '鞋子': '鞋履', '层板': '储物'}


def _value(n, label, low=0.001, high=100000):
    if type(n) not in (int, float) or not low <= n <= high:
        raise ValueError(f'{label}应在 {low:g} 至 {high:g} mm 范围内')
    return n


def _name(v, label):
    if not isinstance(v, str) or not v.strip() or len(v) > 120 or not v.isprintable():
        raise ValueError(label+'缺失或无效')
    return v.strip()


def _same(a, b, label):
    if type(a) not in (int, float) or not math.isfinite(a) or abs(a-b) > EPS:
        raise ValueError(label+'与尺寸链不一致')


def _divide(length, n):
    """Carry the rounding remainder in the final span."""
    share = math.floor(length / n * 10) / 10
    return [share] * (n-1) + [round(length - share*(n-1), 6)]


def _roles(category, preferences, height, depth):
    if category in ('bookcase', 'bookshelf', '书柜', '书架'):
        defaults = ['书籍']
    elif category in ('shoe_cabinet', '鞋柜'):
        defaults = ['鞋履']
    elif category in ('sideboard', 'kitchen_cabinet', '餐边柜', '橱柜'):
        defaults = ['餐具']
    elif category in ('vanity_cabinet', '台盆柜', 'basin_cabinet'):
        defaults = ['检修预留']
    elif height >= 1500 and depth >= 490:
        defaults = ['长挂', '短挂', '叠放']
    else:
        defaults = ['储物']
    # An unrelated request to hang clothes must not turn a kitchen unit into a wardrobe.
    if defaults[0] not in ('长挂', '储物'):
        return defaults
    explicit = [k for k in preferences if k in (*PITCH, '长挂', '短挂')
                and not (k in ('长挂','短挂') and (depth < 490 or height < (1500 if k=='长挂' else 930)))]
    return explicit or defaults


def _automatic(role, h, panel):
    """Return bottom-to-top clear heights and uses. No implied door or rod schedule."""
    if role == '长挂' and h >= 1950 + panel:
        return [('长挂', h - 450 - panel), ('被褥', 450)]
    if role == '短挂' and h >= 2*930 + panel:
        return [('短挂', v) for v in _divide(h-panel, 2)]
    if role not in PITCH:
        return [(role, h)]
    count = max(1, min(MAX_SECTIONS, round((h+panel)/(PITCH[role]+panel))))
    return [(role, v) for v in _divide(h-panel*(count-1), count)]


def _heights(bay, role, bottom, h, panel):
    sections = bay.get('sections')
    levels = bay.get('shelf_heights_mm')
    if sections is not None and levels is not None:
        raise ValueError('净格表和层板标高表只能采用一套')
    if levels is not None:
        if not isinstance(levels, list) or len(levels) >= MAX_SECTIONS:
            raise ValueError('层板标高表无效')
        out = []
        z = bottom
        for v in levels:
            out.append((role, _value(v, '层板底面标高')-z))
            z = v + panel
        return out + [(role, bottom + h - z)]
    if sections is None:
        return _automatic(role, h, panel)
    if not isinstance(sections, list) or not 1 <= len(sections) <= MAX_SECTIONS:
        raise ValueError('净格表无效')
    result = []
    z = bottom
    for spec in sections:
        if not isinstance(spec, dict):
            raise ValueError('净格缺少高度和分区资料')
        if 'z_mm' in spec:
            _same(spec['z_mm'], z, '净格底面标高')
        value = _value(spec.get('height_mm'), '分格净高')
        result.append((_name(spec.get('role', role), '净格用途'), value))
        z += value + panel
    _same(z-panel, bottom+h, '分格净高与层板合计')
    return result


def _parameters(r, item, j, use):
    dims = item['size_mm']
    face = item.get('front_axis')
    sides = use.get('sides')
    if sides is not None and (not isinstance(sides, list) or not sides or
                              any(not isinstance(s, str) or s.lower() not in SIDES for s in sides)):
        raise ValueError('操作面方向未能核对')
    if face is None:
        face = sides[0] if sides and len(sides)==1 else '+y'
        r['assumptions'].append('正面方向暂按局部 '+face+' 标示')
        r['pending'].append('确认柜体的实际操作面')
    face = _name(face, '操作面').lower()
    if face not in SIDES or (sides and face not in [s.lower() for s in sides]):
        raise ValueError('柜体操作面应为带正负号的局部方向并与使用侧一致')
    w = _value(dims.get('width'), '平面宽度')
    d = _value(dims.get('depth'), '平面进深')
    if face.endswith('x'):
        w, d = d, w
    r.update(front_axis=face, width_mm=w, depth_mm=d)
    height = dims.get('height')
    if height is None:
        height = 850 if r['category'] in ('kitchen_cabinet', 'vanity_cabinet', '橱柜', '台盆柜') else 2400
        if r['category'] in ('sideboard', '餐边柜'):
            height = 900
        r['assumptions'].append(f'柜高暂按 {height} mm')
        r['pending'].append('复尺柜高、吊顶及顶封板余量')
    r['height_mm'] = _value(height, '柜高')
    for key, label, default in [('panel_mm','板厚',18), ('back_mm','背板',9),
                                ('plinth_mm','底座',80 if r['trial'] else 100), ('scribe_mm','单侧收口',20)]:
        val = j.get(key)
        if val is None and key == 'panel_mm':
            val = j.get('board_mm')
        if val is None:
            val = default
            r['assumptions'].append(f'{label}暂按 {val} mm')
        r[key] = _value(val, label, *LIMITS[key])
    r['board_mm'] = r['panel_mm']
    if j.get('board_mm') is not None:
        _same(j['board_mm'],r['board_mm'],'板厚记录')
    opening = j.get('opening_type')
    if opening is None:
        opening = item.get('opening_type')
    if item.get('opening_type') is not None and item['opening_type'] != opening:
        raise ValueError('柜体开启形式与构造参数冲突')
    if opening is not None and opening not in OPENING:
        raise ValueError('柜门开启类型无效')
    extension = use.get('extension_mm')
    if extension is None:
        extension = j.get('opening_extension_mm')
    if extension is not None:
        extension = _value(extension, '柜门或抽屉伸出量', 0)
        if j.get('opening_extension_mm') is not None:
            _same(j['opening_extension_mm'],extension,'柜门外伸记录')
    if opening is None:
        r['pending'].append('确认柜门形式与五金')
        if r['trial'] and extension == 0:
            opening = 'open'
            r['assumptions'].append('试放按开放格，未设置外伸门板')
    if opening == 'open':
        if extension:
            raise ValueError('开放格与记录的外伸量不一致')
        extension = 0
    if extension is None:
        r['pending'].append('柜门或抽屉外伸量待核，不能据此判定柜前可用')
    allowance = j.get('front_allowance_mm')
    if allowance is None:
        allowance = 0
        if opening != 'open':
            r['assumptions'].append('未扣门板和轨道占深，容积仅作上限参考')
            r['pending'].append('补充门板和轨道在外包深度中的占用量')
    allowance = _value(allowance, '柜内前沿预留', 0)
    r.update(opening_type=opening, opening_extension_mm=extension, front_allowance_mm=allowance,
             net_depth_mm=_value(d-r['back_mm']-allowance,'内部净深'))


def _interior(r, specs):
    w, d, h = r['width_mm'], r['net_depth_mm'], r['height_mm']
    t, p, s = r['board_mm'], r['plinth_mm'], r['scribe_mm']
    clear_h = _value(h-p-2*t, '内部净高')
    if specs is None:
        count = math.ceil((w - 2*s - t)/(720+t))
        if not 1 <= count <= MAX_BAYS:
            raise ValueError('自动分格超出本轮试排范围')
        specs = _divide(w-2*s-(count+1)*t, count)
        r['assumptions'].append('按净宽约 720 mm 以内试分列')
    if not isinstance(specs, list) or not 1 <= len(specs) <= MAX_BAYS:
        raise ValueError('分列清单无效')
    roles = _roles(r['category'], r['preferences'], clear_h, d)
    automatic = False

    def panel(kind, x, z, width, height, depth=d):
        pk = f"{r['id']}-P{len(r['panels'])+1:02d}"
        r['panels'].append(dict(id=pk, kind=kind, x_mm=x, z_mm=z,
                                width_mm=width, height_mm=height, depth_mm=depth))

    panel('scribe', 0, 0, s, h, t)
    panel('scribe', w-s, 0, s, h, t)
    panel('plinth', s, 0, w-2*s, p, t)
    panel('side', s, p, t, h-p)
    panel('side', w-s-t, p, t, h-p)
    panel('bottom', s+t, p, w-2*(s+t), t)
    panel('top', s+t, h-t, w-2*(s+t), t)
    r['back_panel'] = dict(id=r['id']+'-BACK', kind='back', x_mm=s, z_mm=p,
                           width_mm=w-2*s, height_mm=h-p, depth_mm=r['back_mm'])
    x = s+t
    for i, spec in enumerate(specs):
        if type(spec) in (int,float):
            spec = dict(width_mm=spec)
        if not isinstance(spec,dict):
            raise ValueError('分列需要净宽或参数表')
        width = _value(spec.get('width_mm',spec.get('clear_width_mm')), '分列净宽')
        if 'clear_width_mm' in spec:
            _same(spec['clear_width_mm'], width, '分列净宽')
        if 'x_mm' in spec:
            _same(spec['x_mm'], x, '净格左边定位')
        role = _name(spec.get('role', roles[i%len(roles)]),'分列用途')
        bay = dict(id=f"{r['id']}-B{i+1:02d}", x_mm=x,width_mm=width,role=role,sections=[])
        automatic |= spec.get('sections') is None and spec.get('shelf_heights_mm') is None
        z = p+t
        for use, hh in _heights(spec,role,p+t,clear_h,t):
            if bay['sections']:
                panel('shelf', x,z,width,t)
                z += t
            bay['sections'].append(dict(role=use, z_mm=z, height_mm=_value(hh,'净格高度')))
            z += hh
        r['bays'].append(bay)
        x += width
        if i < len(specs)-1:
            panel('divider',x,p+t,t,clear_h)
            x += t
    _same(x+s+t,w,'分列净宽、竖板及两侧收口合计')
    if automatic:
        r['assumptions'].append('层板与挂放分区按使用偏好试排')
    actual = {c['role'] for b in r['bays'] for c in b['sections']}
    for role in r['preferences']:
        if role not in actual:
            r['pending'].append(f'{role}偏好在本柜尚未落实')
    r['section_count'] = sum(len(b['sections']) for b in r['bays'])
    r['gross_litres'] = round(w*h*r['depth_mm']/1e6, 3)
    r['net_litres'] = round(sum(b['width_mm']*c['height_mm']*d
                                for b in r['bays'] for c in b['sections'])/1e6, 3)


def _nodes(r):
    p,t,s = r['plinth_mm'],r['panel_mm'],r['scribe_mm']
    rows = [
        ('侧板与收口', f'左右各留 {s:g} mm 收口，侧板厚 {t:g} mm，横向净格由收口及竖板内侧量取。'),
        ('底座与顶底板', f'底座高 {p:g} mm，顶底板各厚 {t:g} mm，底板上沿距柜底 {p+t:g} mm。'),
        ('背板与前沿', f"前沿预留 {r['front_allowance_mm']:g} mm，净深 {r['net_depth_mm']:g} mm，背板厚 {r['back_mm']:g} mm。")
    ]
    return [dict(id=f"{r['id']}-N{i:02d}",title=title,detail=detail)
            for i,(title,detail) in enumerate(rows,1)]


def build(item, *, trial=False, preferences=()):
    """Return a self-contained sketch or a blocked record, never a manufacturing list."""
    r = dict(id='',room_id=None,category='',trial=bool(trial),status='blocked',assumptions=[],pending=[],
             notes=['净容积按分格内空估算，未扣五金、管线和内部配件。仅供方案校审，不作生产拆单。'],
             errors=[],preferences=[],front_axis=None,width_mm=None,depth_mm=None,height_mm=None,
             net_depth_mm=None,front_allowance_mm=None,opening_extension_mm=None,opening_type=None,
             board_mm=None,panel_mm=None,plinth_mm=None,scribe_mm=None,back_mm=None,back_panel=None,
             bays=[],panels=[],nodes=[],section_count=0,net_litres=None,gross_litres=None)
    try:
        r['id'] = _name(item.get('id'),'柜号')
        r['category'] = _name(item.get('category','storage_cabinet'),'柜体类别')
        if item.get('room_id') is not None:
            r['room_id'] = _name(item['room_id'],'分区编号')
        else:
            r['pending'].append('确认所在分区')
        if isinstance(preferences,str):
            preferences = [preferences]
        r['preferences'] = list(dict.fromkeys(ALIASES.get(k,k) for k in preferences
                                              if isinstance(k,str) and k.strip() and len(k)<=30))
        j = item.get('joinery') if item.get('joinery') is not None else {}
        use = item.get('use_space') if item.get('use_space') is not None else {}
        if not isinstance(j,dict) or not isinstance(use,dict):
            raise ValueError('柜体构造与使用信息须为参数表')
        _parameters(r,item,j,use)
        _interior(r,j.get('bays'))
        if j.get('drawers') or j.get('service_zone') or r['category'] in ('vanity_cabinet','台盆柜','kitchen_cabinet','橱柜'):
            r['pending'].append('核对抽屉、管阀及检修占位，分格净容积仅作上限参考')
        if r['trial']:
            r['pending'].append('仅在试放副本中，未纳入正式方案')
        r['nodes'] = _nodes(r)
        r['status'] = 'concept' if r['trial'] or r['assumptions'] or r['pending'] else 'specified'
        r['errors'] = verify(r)
    except ValueError as e:
        r['errors'].append(str(e))
    except (AttributeError,KeyError,TypeError,OverflowError):
        r['errors'].append('缺少可核实的平面外廓或分格参数')
    if r['errors']:
        r.update(status='blocked',bays=[],panels=[],nodes=[],back_panel=None,
                 section_count=0,net_litres=None,gross_litres=None)
    return r


def verify(record):
    """Validate a serialized result using both dimension chains and board occupancy."""
    try:
        if record.get('status')=='blocked':
            return list(record.get('errors') or ['柜体未形成可核对分格'])
        _verify(record)
    except ValueError as e:
        return [str(e)]
    except (AttributeError,KeyError,TypeError,OverflowError,IndexError):
        return ['柜体记录缺少板件、净格或尺寸资料']
    return []


def _verify(r):
    if r['status'] not in ('concept','specified') or r['front_axis'] not in SIDES:
        raise ValueError('柜体状态或正面方向无效')
    if r['status']=='specified' and (r['trial'] or r['pending'] or r['assumptions']):
        raise ValueError('不可将试算或待核条件作为明确分格')
    opening = r['opening_type']
    extension = r['opening_extension_mm']
    if opening is not None and opening not in OPENING:
        raise ValueError('开启形式记录无效')
    if extension is not None:
        _value(extension, '外伸量', 0)
    if opening=='open' and extension!=0:
        raise ValueError('开放格外伸量与开启形式不符')
    if opening in ('hinged','drawer') and extension==0:
        raise ValueError('平开门或抽屉与零外伸记录矛盾')
    if r['status']=='specified' and (not opening or extension is None):
        raise ValueError('明确分格缺少开启或外伸依据')
    w,h,d = (_value(r[k],k) for k in ('width_mm','height_mm','depth_mm'))
    t,b,p,s = (_value(r[k],k,*LIMITS[k]) for k in ('panel_mm','back_mm','plinth_mm','scribe_mm'))
    _same(r['board_mm'],t,'板厚')
    net = _value(r['net_depth_mm'],'净深')
    _same(_value(r['front_allowance_mm'],'前沿预留',0)+net+b,d,'进深')
    if net < t:
        raise ValueError('净深不足以放置底座与收口板')
    ids = set()
    def identify(row):
        ident = _name(row['id'],'构件编号')
        if ident in ids:
            raise ValueError('柜体构件编号重复')
        ids.add(ident)

    # Each slot has a unique kind and left / bottom location, independent of list order.
    panels = {}
    area = 0
    for a in [*r['panels'],r['back_panel']]:
        identify(a)
        x,z = (_value(a[k],k,0) for k in ('x_mm','z_mm'))
        width,height,depth = (_value(a[k],k) for k in ('width_mm','height_mm','depth_mm'))
        if x+width>w+EPS or z+height>h+EPS or depth>d+EPS:
            raise ValueError('板件越过柜体外廓')
        key = (a['kind'],x,z)
        if key in panels:
            raise ValueError('板件在同一位置重复')
        panels[key] = (width,height,depth)
        if a is not r['back_panel']:
            area += width*height
    if r['back_panel']['kind']!='back':
        raise ValueError('背板须在剖面单独标示')

    def require(kind,x,z,width,height,depth=net):
        dims = panels.pop((kind,x,z),None)
        if dims is None or not all(abs(a-b)<=EPS for a,b in zip(dims,(width,height,depth))):
            raise ValueError('板件缺失或位置、尺寸与分格不符')
    require('back',s,p,w-2*s,h-p,b)
    require('plinth',s,0,w-2*s,p,t)
    for x in (0,w-s):
        require('scribe',x,0,s,h,t)
    for x in (s,w-s-t):
        require('side',x,p,t,h-p)
    require('bottom',s+t,p,w-2*(s+t),t)
    require('top',s+t,h-t,w-2*(s+t),t)
    x = s+t
    n = 0
    if not 1<=len(r['bays'])<=MAX_BAYS:
        raise ValueError('柜体分列数量无效')
    for i,bay in enumerate(r['bays']):
        identify(bay)
        if i:
            require('divider',x,p+t,t,h-p-2*t)
            x += t
        _same(bay['x_mm'],x,'横向定位')
        width = _value(bay['width_mm'],'分列净宽')
        if not 1<=len(bay['sections'])<=MAX_SECTIONS:
            raise ValueError('分格数量无效')
        z = p+t
        for k,cell in enumerate(bay['sections']):
            if k:
                require('shelf',x,z,width,t)
                z += t
            _same(cell['z_mm'],z,'竖向定位')
            _name(cell['role'],'净格用途')
            z += _value(cell['height_mm'],'净格高度')
            n += 1
        _same(z+t,h,'竖向净高与层板')
        x += width
    _same(x+t+s,w,'横向净宽与竖板')
    if panels or n!=r['section_count']:
        raise ValueError('存在多余或重复板件，或净格数量不一致')
    _same(r['gross_litres'],round(w*h*d/1e6,3),'外廓体积')
    # Independent of summing the clear volumes in _interior().
    if abs(_value(r['net_litres'],'净容积',0,1e10)-(w*h-area)*net/1e6)>.00051:
        raise ValueError('净容积与扣板后的有效空间不符')
    if r['nodes'] != _nodes(r):
        raise ValueError('节点引用与板件参数不一致')
