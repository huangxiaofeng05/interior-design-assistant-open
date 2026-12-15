"""Project-local adaptations of public residential precedents. No layout mutation."""
import re
from collections import defaultdict
import layout_validator as lv
import geometry_reviewer as geo
import space_planner as sp
from design_director.quantities import _matches
from .wet_study import STATIONS
from .room_counts import counts

CODES={'ZONE-01','SHARED-01','STORAGE-02','BATH-01','MEAL-02','LAUNDRY-01'}
BATH=STATIONS['bathroom']
WASHER=('washer','washing_machine','washer_dryer','洗衣机','洗烘一体机')

def triggers(text):
    wanted=counts(text)
    multi=wanted.get('beds',0)>=2
    shared=multi and wanted.get('baths')==1
    out={}
    if shared or re.search('动静分区|卧室穿行|独立卧室|公私分区|卧室独立',text):
        out['ZONE-01']=('分室与动静分区','可比较','按实际床位、起居家具和房间连接复核，不照搬原项目扩建部分。')
    if shared or (wanted.get('baths')==1 and '公卫' in text):
        out['SHARED-01']=('共用一卫','可比较','按本案卧室与卫浴分区比较普通通路，门向和净宽另外复核。')
    if (wanted.get('beds')==3 and wanted.get('baths')==1) or re.search('卧室收纳|床柜|床侧|床边|床头柜|衣柜净距',text):
        out['STORAGE-02']=('卧室与收纳','可比较','比较各卧室已落位的床与衣柜。原项目仅支持功能组合，柜体数量和尺寸由本案决定。')
    if wanted.get('baths') or re.search('卫浴|卫生间|公卫|如厕|洗衣入卫|干湿分离',text):
        out['BATH-01']=('卫浴布置','可比较','比较洁具与洗衣机的分区关系。未核管位时不得搬移或增设排污点。')
    if re.search('卡座|餐凳|餐厅长凳|长凳用餐|餐区紧凑|餐椅.{0,6}(挡|堵|冲突)|小餐厅',text):
        avoid=re.search('(?:不要|不用|不设|取消|禁止|不做).{0,3}(?:卡座|长凳)',text)
        out['MEAL-02']=('紧凑餐区','禁止照搬' if avoid else '可比较',
            '本案限制固定坐席，保留活动椅。' if avoid else '先核实桌椅成组、退椅和通路，再比较固定坐席。')
    if re.search('家政|洗衣机|洗烘|洗衣区|洗衣房',text):
        out['LAUNDRY-01']=('家政洗衣','可比较','厨房、洗衣区的连接方式随户型变化，不预设需要移门。')
    return out


def _topology(layout):
    rooms={r['id'] for r in layout.get('rooms',[]) if r.get('id') and r['id']!='outside'
           and sp._polygon(r.get('polygon') or r.get('boundary_polygon'))}
    portals={o['id'] for o in layout.get('envelope',{}).get('openings',[]) if geo.walkable(o)}
    graph=defaultdict(set)
    for c in layout.get('connections',[]):
        u,v=c['from_room'],c['to_room']
        if u in rooms and v in rooms and c.get('opening_id') in portals:
            graph[u].add(v)
            graph[v].add(u)
    return graph


def _reachable(graph,source,target,blocked):
    todo=[source]
    seen=set(blocked)
    while todo:
        current=todo.pop()
        if current not in seen:
            if current==target:
                return True
            seen.add(current)
            todo.extend(graph.get(current,()))
    return False


def _gap(a,b):
    u,v=lv.build_placement_obb(a),lv.build_placement_obb(b)
    if lv.sat_convex_overlap(u,v)[0]:
        return -1
    return min(lv._point_to_segment_dist(pt,x,y)
               for first,other in ((u,v),(v,u)) for pt in first for x,y in lv._polygon_edges(other))


def _storage(items,beds):
    values=[]
    for bed in beds:
        units=[p for p in items if p['room_id']==bed['room_id'] and
               (_matches(p,'wardrobe') or p['category'] in ('closet','衣橱'))]
        if units:
            distance,unit=min((_gap(bed,u),u['id']) for u in units)
            label='外廓重叠' if distance<0 else f'约 {distance:.0f} mm'
            values.append((distance,f"{bed['room_id']} {bed['id']}/{unit} {label}"))
    if not values:
        return '待核实','未找到同区已落位的床和衣柜，试放柜体不计。'
    summary='，'.join(t for _,t in sorted(values)[:4])
    status='有冲突' if min(values)[0]<0 else '待核实' if min(values)[0]==0 or len(values)<len(beds) else '可参考'
    return status, '床柜最近外廓距离，'+summary+'。需另核正面、开门及使用净空。'


def _shared(graph,bedrooms,toilets,expected):
    if len(toilets)>1:
        return '有冲突','坐便器分处 '+ '、'.join(sorted(toilets))+'，与共用一卫目标不符。'
    if not toilets or not bedrooms:
        return '待核实','缺少床位或坐便器的落位分区，无法核对共用一卫。'
    target=next(iter(toilets))
    if target in bedrooms:
        return '有冲突',f'坐便器与床位同在 {target}，无法确认公卫独立。'
    direct=[]
    crossed=[]
    missing=[]
    for room in sorted(bedrooms):
        if _reachable(graph,room,target,bedrooms-{room}):
            direct.append(room)
        elif _reachable(graph,room,target,set()):
            crossed.append(room)
        else:
            missing.append(room)
    details=[f'坐便器在 {target}']
    if direct:
        details.append('、'.join(direct)+' 可不经其他卧区到达')
    if crossed:
        details.append('、'.join(crossed)+' 在现有连接中需穿过其他卧区')
    if missing:
        details.append('、'.join(missing)+' 缺连续洞口连接')
    if expected and len(bedrooms)!=expected:
        details.append(f'仅按现有床位分区核对，目标 {expected} 卧未确认')
    status='有冲突' if crossed else '待核实' if missing or (expected and len(bedrooms)!=expected) else '可参考'
    return status,'，'.join(details)+'。按方案洞口推演，实际门向与通行净宽待核。'


def _dining(layout,items,restricted):
    tables={(p['room_id'],p['group_id']) for p in items if p['category'] in sp._TABLE and p.get('group_id')}
    grouped=[p for p in items if (p['room_id'],p.get('group_id')) in tables]
    seats=[p for p in grouped if p['category'] in sp._CHAIR]
    benches=[p for p in grouped if p['category'] in ('bench','banquette','dining_bench','长凳','餐凳','卡座')]
    if not seats and not benches:
        return '待核实','缺少同一餐区且与餐桌成组的坐席。'
    desc=f'{len(benches)} 件长凳或卡座，{len(seats)} 把活动椅。'
    if restricted and benches:
        return '有冲突',desc+'与任务中的坐席限制有出入，核对坐席类型。'
    ids={p['id'] for p in seats+benches}
    issues=[e for e in sp.use_conflicts(layout) if e['code'].startswith(('PULLBACK','SEAT','INVALID_PULLBACK'))
            and ids.intersection(e.get('objects',[]))]
    if issues:
        return '有冲突',desc+f"退椅或坐席冲突 {len(issues)} 项。"+'。'.join(e['hint'] for e in issues[:2])+'。'
    if any(not sp._number(p.get('pullback_mm')) or p['pullback_mm']<=0 for p in seats):
        return '待核实',desc+'活动椅后拉尺寸不全。'
    return '可参考',desc+'另核就座人数、起身和通路净宽。'


def check(method,layout):
    code=method['id']
    expected=(method.get('wanted') or {}).get('beds')
    polys={r['id']:r.get('polygon') or r.get('boundary_polygon') for r in layout.get('rooms',[])}
    items=[p for p in layout.get('placements',[]) if p.get('id') and p.get('category')
           and sp._polygon(polys.get(p.get('room_id')))
           and sp._inside(lv.build_placement_obb(p),polys[p['room_id']])]
    def zones(types):
        return {p['room_id'] for p in items if p['category'] in types}
    beds=[p for p in items if _matches(p,'bed')]
    bedrooms={p['room_id'] for p in beds}
    if code=='STORAGE-02':
        return _storage(items,beds)
    if code=='MEAL-02':
        return _dining(layout,items,method['status']=='禁止照搬')
    if code=='BATH-01':
        rooms={key:zones(types) for key,types in BATH.items()}
        summary='，'.join(key+' '+('、'.join(sorted(value)) or '未落位') for key,value in rooms.items())
        shared=set.intersection(*rooms.values())
        summary+='，洗衣机 '+('、'.join(sorted(zones(WASHER))) or '未落位')
        return ('可参考' if shared else '待核实'),summary+'。同区不代表已做干湿分离，排污点和防水范围待核。'
    graph=_topology(layout)
    if code=='SHARED-01':
        return _shared(graph,bedrooms,zones(BATH['如厕']),expected)
    if code=='ZONE-01':
        living=zones(('sofa','沙发','couch'))
        if not bedrooms or not living:
            return '待核实','床或起居沙发落位不足，无法核对分区。'
        detail=f"{len(beds)} 张床分布在 {len(bedrooms)} 区（{'、'.join(sorted(bedrooms))}），沙发在 {'、'.join(sorted(living))}。"
        if living & bedrooms:
            return '有冲突',detail+'起居与睡眠同区。'
        if expected and expected!=len(bedrooms):
            return '待核实',detail+f'未能按分区确认 {expected} 卧。'
        if not all(any(_reachable(graph,r,t,bedrooms-{r}) for t in living) for r in bedrooms):
            return '待核实',detail+'未确认各卧区能独立通往起居区。'
        return '可参考',detail+'按方案连接可分开通行，另核围合、视线和隔声。'
    if code=='LAUNDRY-01':
        washers=zones(WASHER)
        kitchen=zones(STATIONS['kitchen']['洗涤']+STATIONS['kitchen']['烹饪'])
        if not washers or not kitchen:
            return '待核实','缺洗衣机或厨房水槽、灶具落位。'
        summary='洗衣机在 '+'、'.join(sorted(washers))+'，厨房设备在 '+'、'.join(sorted(kitchen))+'。'
        if washers & kitchen:
            relation='同一分区'
        elif any(graph[r]&kitchen for r in washers):
            relation='分区间有直接洞口'
        else:
            return '待核实',summary+'未见直接相连的洞口，另核家政路线与给排水。'
        return '可参考',summary+relation+'，另核家政路线与给排水。'
    raise ValueError(code)
