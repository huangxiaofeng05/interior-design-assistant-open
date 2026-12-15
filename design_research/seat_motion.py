"""Local planar desk occupancy and simultaneous traffic. Never edits the static review."""
from bisect import bisect_right
import math

import geometry_reviewer as geo
import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from . import household, study_pair
from .case_studies import ERRORS

# A comparison profile only. These are neither measured dimensions nor requirements.
SAMPLE=dict(pullback_mm=450,seated_width_mm=650,seated_depth_mm=700)
PHASES=('拉椅','入座','就座','起身退椅','收椅')


def _profile(q,study,items,measurements):
    desk,seat=study['items']
    if (measurements or study.get('status')!='unknown' or not study.get('axis')
            or any(items[seat].get(k) is not None for k in SAMPLE)
            or study.get('missing')!=['书椅朝向','退椅距离','就座总宽','就座总进深']):
        return study,False
    from house_bridge import furniture
    chair=items[seat]
    axis=furniture._axis(q,chair,'officeChair',furniture._center(chair))
    data=dict(SAMPLE,desk_id=desk,chair_id=seat,chair_front_axis=axis)
    proposal=study_pair.review(dict(study_pairs=[data]),q)
    return next(c for c in proposal['checks'] if c['items']==study['items']),True


def _motion(q,study,items):
    desk,seat=study['items']
    chair=items[seat]
    origin,u,n,_=study_pair._frame(items[desk],study['desk_front_axis'])
    body=lv.build_placement_obb(chair)
    coords=[(lv._dot(v,u),lv._dot(v,n)) for v in (lv._sub(p,origin) for p in body)]
    left,gap,right,back=sp._bbox(coords)
    centre=(left+right)/2
    w=study['seated_width_mm']/2
    depth=study['seated_depth_mm']
    distance=study['target_mm']
    def rect(a,b,c,d):
        return [[origin[k]+u[k]*x+n[k]*y for k in (0,1)] for x,y in ((a,c),(b,c),(b,d),(a,d))]
    def pose(ratio):
        offset=distance*ratio
        return (rect(left,right,gap+offset,back+offset),rect(centre-w,centre+w,0,max(depth,back+offset)))
    # Use the union throughout each linear movement, including the space in front of a pulled chair.
    full=pose(1)[1]
    seated=pose(0)[1]
    blockers,_=study_pair._region(q,chair,use_zone.prepare(q))
    hits=list(dict.fromkeys(study.get('blockers',[])+blockers(full)))
    def limit():
        # Seated envelope may already overlap an aisle even at zero displacement.
        if blockers(seated):
            return None
        lo,hi=0.,study['actual_mm']+.1
        while hi-lo>.001:
            mid=(lo+hi)/2
            if blockers(pose(mid/distance)[1]):
                hi=mid
            else:
                lo=mid
        return round(lo,1)
    return pose,full,seated,hits,limit


def _track(points,speed):
    times=[0.]
    for a,b in zip(points,points[1:]):
        times.append(times[-1]+math.dist(a,b)/speed)
    def position(t):
        if t<=0:
            return points[0]
        if t>=times[-1]:
            return points[-1]
        i=bisect_right(times,t)-1
        fraction=(t-times[i])/(times[i+1]-times[i])
        return [a+(b-a)*fraction for a,b in zip(points[i],points[i+1])]
    return times,position


def _clearance(a,b,poly):
    """Minimum centre-to-envelope separation on a complete segment, in mm."""
    if lv.point_in_polygon(a,poly) or lv.point_in_polygon(b,poly):
        return 0.
    best=math.inf
    for c,d in lv._polygon_edges(poly):
        if geo._line_intersection(a,b,c,d) is not None:
            return 0.
        best=min(best,lv._point_to_segment_dist(a,c,d),lv._point_to_segment_dist(b,c,d),
                 lv._point_to_segment_dist(c,a,b),lv._point_to_segment_dist(d,a,b))
    return best


def _encounter(path,speed,radius,full,seated,wait,stowed):
    times,pos=_track(path,speed)
    # One second per action around a seated period. Pause at the goal after arrival.
    end=max(6.,times[-1])
    phases=[0.,1.,2.,end-2,end-1,end]
    stamps=sorted(set(phases+[t+wait for t in times]))
    gaps=[]
    for a,b in zip(stamps,stamps[1:]):
        i=min(4,bisect_right(phases,a)-1)
        poly=stowed if a>=end else seated if i==2 else full
        gaps.append((_clearance(pos(a-wait),pos(b-wait),poly)-radius,i))
    gap,index=min(gaps)
    return gap,PHASES[index],phases,pos,stamps


def _walk(q,scene,items,checks,desk):
    a,b=scene['requests']
    if not (a['start']==a['end']==desk and b['start']=='outside' and b['end'] in items
            and scene['objects']==[desk,b['end']]):
        raise ValueError
    c=checks[b['end']]
    route=dict(c['route'],id=scene['id'],from_room='outside',to_item_room=c['id'])
    size,speed=b['diameter_mm'],b['speed_mm_s']
    if (not geo.number(size) or size<=0 or not geo.number(speed) or speed<=0
            or c['status']!='pass' or route['target_clear_width_mm']<size
            or route['end_mm']!=route['polyline'][-1] or len(route['polyline'])>256
            or sa.route_evidence(q,route)
            or not household._current_approach(q,items[c['id']],c,route)):
        raise ValueError
    path=route['polyline']
    # Recheck the complete disc on the saved route, not just its centreline.
    for _,shape,box in sp._obstacles(q,q['placements'],traffic=True):
        for p,r in zip(path,path[1:]):
            if sp._near(sp._bbox([p,r]),box,size/2) and any(
                not sp._edge_clear(p,r,x,y,size/2) for x,y in lv._polygon_edges(shape)):
                raise ValueError
    return path,speed,size/2

def _svg(points):
    return [[round(x,2),round(-y,2)] for x,y in points]


def _frames(result,pose,wait):
    _,_,phases,pos,stamps=result
    frames=[]
    extra=[(a+b)/2 for a,b in zip(phases,phases[1:])]
    extra.extend(phases[3]+fraction for fraction in (.65,.75,.85))
    for t in sorted(set(stamps+extra)):
        i=min(4,bisect_right(phases,t)-1)
        part=min(1,(t-phases[i])/(phases[i+1]-phases[i]))
        offset=(part,1-part,0,part,1-part)[i]
        chair,person=pose(offset)
        stored=t==0 or t>=phases[-1]
        label='收好座椅' if stored else PHASES[i]
        envelope=chair if t>=phases[-1] else pose(0 if i==2 else 1)[1]
        frames.append(dict(t_s=round(t,3),label=label,chair=_svg(chair),sweep=_svg(envelope),
                      occupant=[] if stored else _svg(person),person=_svg([pos(t-wait)])[0]))
    return frames


def _pair(q,study,items,checks,measures,visual):
    desk,seat=study['items']
    study,assumed=_profile(q,study,items,measures)
    row=dict(id=study['id'],title=desk+' 与 '+seat+' · 拉椅、就座和起身',items=[desk,seat],
             status='unknown',assumed=assumed,detail=study['detail'],actual_mm=study.get('actual_mm'))
    if study.get('missing') or not study.get('target_mm') or not study.get('states',{}).get('seated'):
        if study['status']=='risk':
            row['status']='conflict'
        return [row],[]
    pose,full,seated,hits,limit=_motion(q,study,items)
    blocked=hits or study['status']=='risk'
    row.update(status='conflict' if blocked else 'clear',blockers=hits,target_mm=study['target_mm'],
               seated_blockers=study['states']['seated']['blockers'])
    size=f"{study['seated_width_mm']:g} × {study['seated_depth_mm']:g}"
    prefix=('假设' if assumed else '按给定尺寸')+f"退椅 {study['target_mm']:g} mm，就座 {size} mm。"
    row['detail']=prefix+f"椅身可直退约 {study['actual_mm']:g} mm。"
    cap=row['occupied_limit_mm']=limit()
    if cap is None:
        row['detail']+='仅就座已占用周边空间。'
    else:
        row['detail']+=f"计入人椅总宽后直退上限约 {cap:g} mm。"
        margin=row['margin_mm']=round(cap-study['target_mm'],1)
        if not blocked and 0<=margin<10:
            row['detail']+=f'图面余量仅约 {margin:g} mm，请复尺。'
    row['detail']+=('起身占位涉及 '+'、'.join(hits)+'。' if hits else study['detail'] if blocked else '连续扫掠未受阻。')
    rows=[row]
    clips=[]
    for scene in (q.get('scene_review') or {}).get('checks',[]):
        if (not scene['id'].startswith(('auto:work-','auto:stay-'))
                or scene.get('objects',[None])[:1]!=[desk]):
            continue
        test=dict(id=scene['id'],items=[*scene['objects'],seat],title=scene['label'],assumed=assumed,
                  status='unknown',detail='原路线或使用侧缺少可核对的证据。')
        rows.append(test)
        try:
            path,speed,radius=_walk(q,scene,items,checks,desk)
        except ERRORS:
            continue
        stowed=pose(0)[0]
        result=_encounter(path,speed,radius,full,seated,0,stowed)
        gap,phase=result[:2]
        chosen=result
        delay=0
        if gap< -geo.EPS:
            # A waiting person remains at the entrance, the destination stays occupied on arrival.
            for k in range(1,1+int(min(scene.get('max_delay_s',0),7)*4)):
                candidate=_encounter(path,speed,radius,full,seated,k/4,stowed)
                if candidate[0]>=-geo.EPS:
                    delay=k/4
                    chosen=candidate
                    break
        status='clear' if gap>=-geo.EPS else 'conditional' if delay else 'conflict'
        detail=(f'按直径 {radius*2:g} mm、速度 {speed:g} mm/s 同时开始，'
                +phase+'阶段'+(f'最小余量 {max(0,gap):.1f} mm。' if status=='clear' else '与动作范围重叠。'))
        if delay:
            detail+=f'来人晚 {delay:g} 秒出发可避开本次动作。'
        if blocked:
            detail+='桌椅自身的使用限制仍需处理。'
        test.update(status=status,detail=detail,gap_mm=round(gap,2),delay_s=delay,phase=phase,
                    planned_gap_mm=round(chosen[0],2))
        if visual:
            clips.append(dict(test,kind='seat',seat=seat,path=_svg(path),radius_mm=radius,
                              frames=_frames(result,pose,0)))
            if delay:
                clips.append(dict(clips[-1],id=test['id']+'-delay',title=test['title']+' · 错峰',
                                  frames=_frames(chosen,pose,delay)))
    return rows,clips


def review(q,measurements,*,visual=False):
    """The desk occupant is already at the desk. No claim of an inbound seat route."""
    rows,clips=[],[]
    items={v['id']:v for v in q['placements']}
    checks={c['id']:c for c in q['use_review']['checks'] if c.get('status')=='pass'}
    study=study_pair.review(dict(study_pairs=measurements),q)
    for c in study['checks']:
        try:
            found,shown=_pair(q,c,items,checks,measurements,visual)
            rows.extend(found)
            clips.extend(shown)
        except ERRORS:
            rows.append(dict(id=c['id'],items=c['items'],title=c['title'],status='unknown',
                             detail=c['detail'] if c['status']=='unknown' else '配对或坐姿资料待核，未作动态判断。',assumed=False))
    return rows,clips
