"""Independently count drawn objects referenced in a director review."""
import math
import re

import layout_validator as lv

_ALIASES = {
    'dining_seat': ('chair', 'dining_chair', 'dining_seat', '餐椅', '餐位', '座椅'),
    'dining_table': ('table', 'dining_table', '餐桌'),
    'desk': ('desk', 'work_desk', '书桌', '办公桌'),
    'bed': ('bed', 'single_bed', 'double_bed', '床', '单人床', '双人床'),
    'sofa': ('sofa','沙发'),
    'wardrobe': ('wardrobe','衣柜'),
}
_N = r'(?<![\d.])([0-9]{1,3}|[一二两三四五六七八九十]{1,3})'
_WORDS = {'餐椅':'dining_seat','餐位':'dining_seat','用餐位':'dining_seat',
          '餐桌':'dining_table','书桌':'desk','办公桌':'desk','床':'bed',
          '单人床':'bed','双人床':'bed','衣柜':'wardrobe','沙发':'sofa'}


def _number(token):
    if token.isdecimal():
        return int(token)
    if '十' in token:
        left, right = token.split('十', 1)
        return (_number(left) if left else 1) * 10 + (_number(right) if right else 0)
    return '零一二三四五六七八九'.find(token.replace('两', '二'))


def count_spec(req):
    """Explicit lower bounds only. Do not turn a maximum or a preference into a minimum."""
    source = req.get('source') or req.get('text', '')
    found = []
    negative=False
    for clause in re.split(r'[，。；、\n]', source):
        if re.search(r'不超过|至多|最多|不要|不得超过|不能超过|不需要|取消|无需|少于', clause.replace('不少于','至少')):
            negative=True
            continue
        for m in re.finditer(_N + r'\s*[个把张套组台]?\s*('+'|'.join(_WORDS)+r')(?!头|垫|品|单|套|面|腿)',clause):
            found.append((_WORDS[m[2]],_number(m[1])))
        for m in re.finditer(_N+r'\s*(?:人(?:同时|一起)?(?:就餐|用餐|吃饭)|人餐位|席(?:餐位|用餐)?|座餐桌|人餐桌)',clause):
            found.append(('dining_seat',_number(m[1])))
    found=[(key,count) for key,count in found if count>0]
    if found:
        if len(found)>1:
            found.sort(key=lambda x:x[0]!=(req.get('category') or 'dining_seat'))
        return found[0]
    if negative:
        return None
    if req.get('category') and req.get('min_count'):
        return req['category'],req['min_count']
    return None


def add_quantity(item, raw):
    if item['proof'] != 'object':
        return
    for key in ('category','group_id','room_id'):
        if raw.get(key) is not None:
            if not isinstance(raw[key],str) or not raw[key].strip() or len(raw[key])>100:
                raise ValueError('数量要求的类别或分组编号无效')
            item[key]=raw[key].strip()
    if raw.get('min_count') is not None:
        count=raw['min_count']
        if type(count) is not int or not 1<=count<=500 or not item.get('category'):
            raise ValueError('数量要求需提供类别和正整数下限')
        item['min_count']=count
    spec=count_spec(item)
    if spec and 0<spec[1]<=500:
        item.update(category=spec[0],min_count=spec[1])
    elif item.pop('min_count',None) is not None:
        raise ValueError('数量上限或否定条件不可写成最小数量')


def _matches(item,kind):
    label=str(item.get('category','')).strip().casefold().replace(' ','_')
    return label in _ALIASES.get(kind,(kind.casefold(),))


def _at_table(seat,table):
    for key in ('group_id','room_id'):
        if (seat.get(key) or table.get(key)) and seat.get(key)!=table.get(key):
            return False
    poly=lv.build_placement_obb(table)
    corners=lv.build_placement_obb(seat)
    center=tuple(sum(p[i] for p in corners)/4 for i in (0,1))
    # Reject seats elsewhere in the room even when the group tag was copied.
    return min(lv._point_to_segment_dist(center,a,b) for a,b in lv._polygon_edges(poly)) <= max(
        seat['size_mm']['width'],seat['size_mm']['depth'])


def _pullout_error(layout,seats):
    """Test the full rectangular sweep for an explicitly requested chair movement."""
    from space_planner import use_conflicts
    for seat in seats:
        offset=seat.get('pullback_mm')
        if type(offset) not in (float,int) or not math.isfinite(offset) or not 0<offset<=10000:
            return seat['id']+' 缺少可核对的退椅距离'
    errors=use_conflicts(layout)
    if errors:
        return '退椅范围与周围空间冲突。'+errors[0]['hint']
    return ''


def quantity_error(req,layout,refs):
    spec=count_spec(req)
    if not spec:
        return ''
    category,count=spec
    objects={p['id']:p for p in layout.get('placements',[]) if p['id'] in refs
             and isinstance(p.get('origin_mm'),(list,tuple)) and len(p['origin_mm'])==2
             and all(type(v) in (int,float) and math.isfinite(v) for v in p['origin_mm'])}
    selected=[p for p in objects.values() if _matches(p,category) and
              all(not req.get(k) or req[k]==p.get(k) for k in ('group_id','room_id'))]
    if category=='dining_seat':
        tables=[p for p in objects.values() if _matches(p,'dining_table')]
        if not tables:
            return '餐位证据缺少对应的餐桌编号'
        groups=[([s for s in selected if _at_table(s,t)],t) for t in tables]
        selected,table=max(groups,key=lambda pair:len(pair[0]))
    if len(selected)<count:
        return f'需要至少 {count} 件，符合类别、分组与位置的独立编号只有 {len(selected)} 个'
    if category=='dining_seat' and re.search(r'同时|退椅|拉椅|拉开餐椅',req.get('source','')):
        return _pullout_error(layout,selected)
    return ''
