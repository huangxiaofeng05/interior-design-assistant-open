"""Check simultaneous additions against a single, unchanged, reviewed plan."""
from copy import deepcopy
from types import SimpleNamespace

import layout_validator as lv
import space_assignment as sa
import space_planner as sp
import use_zone
from design_research import flex_fit, flex_program, storage_fit
from . import day_repair, flex_review, home_review, usability


def _chair(option,items):
    # sp.use_conflicts already checks the sweep on the validated layout.
    # Rebind the requested chair to this exact group instead of trusting a
    # cached rectangle or reusing a chair from another room.
    table,chair=(items[k] for k in option['items'])
    w,d=sorted(table['size_mm'][key] for key in ('width','depth'))
    if (option['placements'] or table['category'] not in sp._TABLE or w<450 or d<700
            or chair['category'] not in sp._CHAIR or not table.get('group_id')
            or table['group_id']!=chair.get('group_id')
            or table['room_id']!=chair['room_id'] or chair['room_id']!=option['room_id']
            or (chair.get('pullback_mm') or 0)<=0 or chair['front_axis'].lower()!='+y'
            or not sp._facing(chair,table)):
        raise ValueError('未找到同区可退椅的配套餐桌椅。')
    return sp._footprint(chair)


def _prepare(brief,q,options):
    pr=flex_program.profile(brief)
    if (not day_repair._ready(q) or q['validation']['status']!='PASS'
            or q['validation']['layout_hash']!=lv.compute_layout_hash(q)
            or q['meta'].get('layout_hash') and q['meta']['layout_hash']!=lv.exact_layout_hash(q)):
        raise ValueError('原方案校验不完整或位置已改变。')
    if q['meta'].get('design_status') in ('approved','user_approved','frozen'):
        raise ValueError('已确认的方案不再试放。')
    kinds=[o['kind'] for o in options]
    if (not 1<=len(kinds)<=3 or set(kinds)-{'work','shared','storage'}
            or kinds.count('work')+kinds.count('shared')>1 or kinds.count('storage')>2):
        raise ValueError('每组最多一个办公方式和两个浅柜。')
    rooms={r['id']:r for r in q['rooms']}
    items={p['id']:p for p in q['placements']}
    used={p['id'] for rows in (q['placements'],q.get('circulation',[]),q['rooms'],
          q['envelope'].get('openings',[]),q['envelope'].get('walls',[])) for p in rows}
    trial=deepcopy(q)
    for o in options:
        rid,kind=o['room_id'],o['kind']
        if rid not in rooms or not flex_program.permitted(pr,q,rid,kind):
            raise ValueError('本轮委托不允许在该区域试放。')
        if o['status']!='pass' or o['id']!=kind+'-'+o['items'][0]:
            raise ValueError('候选编号或独立复核记录不符。')
        if kind=='shared':
            o.update(operation_mm=_chair(o,items),route=None)
            continue
        p,=o['placements']
        if (p['id'] in used or o['items']!=[p['id']] or p['room_id']!=rid
                or p['category']!=flex_fit.CATEGORY[kind]
                or flex_fit._room_rank(rooms[rid],[a for a in items.values() if a['room_id']==rid]) is None):
            raise ValueError('组合内家具编号重复，或所属分区与用途不符。')
        used.add(p['id'])
        trial['placements'].append(deepcopy(p))
    usability.apply_requirements(trial,(brief.get('director_assignment') or {}).get('requirements',[]))
    return trial


def _reserve(brief,q,trial):
    added=trial['placements'][len(q['placements']):]
    ctx=use_zone.prepare(q)
    strips=[]
    for p in added:
        rule=usability.spec(p)
        dim=p['size_mm']
        kind='work' if p['category']=='desk' else 'storage'
        if (rule['sides']!=['+y'] or p['front_axis']!='+y' or rule['extension_mm']!=0
                or rule['approach_mm']<500 or (rule['span_mm'] or 0)<dim['width']
                or not any((w,d)==(dim['width'],dim['depth']) and rule['depth_mm']>=front
                           for w,d,front in flex_fit.SIZES[kind])):
            raise ValueError('新增家具尺寸、朝向或操作空间与试放规则不符。')
        shape=lv.build_placement_obb(dict(p,size_mm=dict(dim,depth=dim['depth']+rule['depth_mm'])))
        if any(sp._collides(shape,other) for other in strips):
            raise ValueError('新增家具或使用范围相互重叠，不能同时采用。')
        if not storage_fit._free(shape,p['room_id'],ctx):
            raise ValueError('家具及操作区越界或与门墙冲突。')
        strips.append(shape)
    for shape in flex_fit._reservations(brief,q,ctx):
        box=sp._bbox(shape)
        if any(sp._near(box,sp._bbox(strip)) and sp._collides(strip,shape) for strip in strips):
            raise ValueError('试放占用了原家具、退椅、门窗或通行预留空间。')
    ids={p['id'] for p in added}
    if any(ids.intersection(r['objects']) for r in sa.opening_risks(trial,trial['placements'])):
        raise ValueError('新增家具妨碍了原有开口。')


def _checked(brief,q,trial,home,known):
    from house_bridge import mep,review
    # Only reuse the exact same physical combination from this ranking pass.
    # Adding a time slot on a table does not change any furniture geometry.
    if known is not None:
        fields=('base_revision','envelope','rooms','connections','cards','design_basis',
                'circulation','constraints','placements','planning_requirements')
        if (known['meta']['candidate_id']!=q['meta']['candidate_id']
                or any(trial.get(k)!=known.get(k) for k in fields)
                or not day_repair._ready(known) or known['validation']['status']!='PASS'
                or known['validation']['layout_hash']!=lv.compute_layout_hash(known)):
            raise ValueError('已核对的组合与当前家具或底图不一致。')
        candidate=deepcopy(known)
    else:
        candidate=review.check(SimpleNamespace(brief=brief,locked_layout=trial),{})
        if not home or home.get('layout_hash')!=lv.exact_layout_hash(q):
            home=home_review._evidence(brief,q)
        # _loss replays all existing scenarios once. Every added use side is
        # rebound and tested separately below against this same final layout.
        why=flex_review._loss(brief,q,candidate,trial['placements'][-1],home)
        if why:
            raise ValueError(why)
    mep.check_move(q,candidate)
    return candidate


def verify(brief,q,options,home=None,*,known=None):
    """Return a detached combined layout, updated poses and a rejection reason.

    known is an internal, already reviewed layout for the same set of additions.
    """
    try:
        out=deepcopy(list(options))
        trial=_prepare(brief,q,out)
        if len(trial['placements'])==len(q['placements']):
            return trial,out,''
        _reserve(brief,q,trial)
        candidate=_checked(brief,q,trial,home,known)
        checks={c['id']:c for c in candidate['use_review']['checks']}
        items={p['id']:p for p in candidate['placements']}
        for option in out:
            if option['kind']=='shared':
                option['operation_mm']=_chair(option,items)
                continue
            ident=option['items'][0]
            check=checks.get(ident)
            if not check or check['status']!='pass' or not check.get('route') or not check.get('polygon'):
                raise ValueError(ident+' 的操作面或到位路径未通过组合复核。')
            option.update(operation_mm=deepcopy(check['polygon']),route=deepcopy(check['route']),
                          placements=[deepcopy(items[ident])])
        good=lambda v:{r['id'] for r in storage_fit.assess(v)['items'] if r['status']=='pass'}
        cabinets={o['items'][0] for o in out if o['kind']=='storage'}
        if not (good(q)|cabinets)<=good(candidate):
            raise ValueError('原柜或新增柜的柜前全宽与到位路径未通过组合复核。')
        return candidate,out,''
    except storage_fit._ERRORS as exc:
        reason=str(exc)[:160] if isinstance(exc,ValueError) else ''
        return None,[],reason if any('\u4e00'<=c<='\u9fff' for c in reason) else '组合、几何或操作资料不完整，保留原案。'
