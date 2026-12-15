"""Handoff between source reading, planning and local review. No model or GUI dependencies."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import uuid
import layout_validator as lv

LOCKED_FIELDS=('envelope','base_revision','rooms','connections','design_basis','planning_requirements')
FORMAT_ERRORS=(ValueError,KeyError,TypeError,IndexError,AttributeError,OverflowError)
BASE_TASK = """只识别主底图，不在本阶段设计。输出 {"parsed_layout":布局JSON}。
placements、circulation、cards 留空。保留 CAD 实体坐标。按完整图面描出有效凹多边形边界，列出每段实墙和所有可辨开口，
现状墙 action=retain，厚度和承重属性未知填 null。已知门向的 door 用 hinge_pt、latch_pt、swing_dir、swing_angle_deg。
门向不明的明确通行口用 type=opening 和 start/end，两点只表达洞口。窗用 window 与 start/end。注明所属 wall_id 或相邻墙段。
现况 rooms:[{id,name,polygon}] 用可用边界，connections:[{opening_id,from_room,to_room}]，室外用 outside。窗不连通房间。
只有证据确认单一开放空间才用 open_plan:true。不可把整套住宅合成一个房间。未知项逐项进入 pending_verify。
图片优先按标注尺寸换算，meta.scale_calibration 写 origin_px:[原点图像横坐标,原点图像纵坐标]、
estimated_mm_per_pixel:正数、basis_source 和 method。图像左上角是像素原点，毫米坐标向右向上。
image_evidence.strips 是程序扫描的粗线候选，逐一核对并补读细墙、门窗。勿将标注线当墙。
不得捏造比例、开门方向、实测值或房间用途。若存在 recheck，请针对缺项重读原图，返回修正后的完整布局。"""

PLAN_TASK = """依据 director_assignment 和 research，先构思空间关系，再生成 2 到 3 套实质不同的布局。
同一家具跨候选使用一致编号，成组家具保持组号。shared_scene 的同类家具按编号升序引用，必须保留对应关系。
双人动线、使用侧和开口核对由程序独立计算，不预填 scene_review、use_review 或 shared_scenarios。
返回 {"candidates":[布局JSON]}。每套含 concept（说明功能分区、空间策略、代价），以及 sketch_spec。
只有一套可行时如实只交一套。程序会合并不可修改的 envelope、rooms、connections 和标定数据，不要重复输出这些字段。
给出 zones 和真实的家具尺寸、旋转角、room_id、group_id、requirement_id。每件物品使用唯一且稳定的编号。
数量要求逐一列出对象。餐桌 category=dining_table，餐椅 dining_chair，每椅单列，统一 group_id。
已有实测尺寸优先，初排尺寸写明依据并列待核。禁止杜撰选型。能定位则写 origin_mm，需搜索时可填 null 并给
preferred_center_mm、所属房间与宽深。固定家具 fixed:true。必要时提供 pullback_mm 和依据。
主要路径写入 circulation，起止点 start_mm/end_mm 需有依据，可以给 polyline 或交由本地寻路。未落实需求保留编号及原因。
对非固定家具，优先交给本地程序搜索位置，使用 origin_mm:null 和初排外廓，不要把中心当作原点。
若希望程序自动寻找合适房间，单件或整组都设 auto_room:true，省略 room_id。可用非空 room_options 指定允许房间，按偏好排序。
需分置不同房间的单品可用相同的 separate_rooms 文字标记。allocation_strategy 可用 primary 或 alternative。
可由程序移动的单品或整组设 movable:true，指定位置不得移动的设 fixed:true。床按长边检查，书桌、沙发和柜体用局部 +y 正面。
明确的操作尺寸放在单件家具 use_space 对象，字段 sides 为局部方向数组（+x、-x、+y、-y），mode 为 any 或 all，
depth_mm 为操作净深，span_mm 为沿边范围，approach_mm 为到达该位置的路径检查宽度，extension_mm 为柜门或抽屉额外伸出。
仅明确必选用 level=required，专业试排用 advisory。保留任务书中给出的数值。未确定的柜门不可猜开启方式和伸出量。
有连通关系时，动线可直接给 from_room（外部写 outside）和 to_room，或用 to_item_room 指向目标物件的编号，
此时程序通过已识别的通行口寻找目标房间内的落点，不用猜端点坐标。净宽没有明确要求时写 target_clear_width_mm:null。
每套的候选编号由工作台分配。不得用文字替代几何位置或复用示例坐标。"""


def _finite(data):
    if isinstance(data,float) and not math.isfinite(data):
        return None
    if isinstance(data,dict):
        return {k:_finite(v) for k,v in data.items()}
    if isinstance(data,list):
        return [_finite(v) for v in data]
    return data


def _base_data(result):
    parsed=_finite(result['parsed_layout'])
    for key in ('placements','circulation','cards','zones'):
        parsed[key]=[]
    for key in ('envelope','meta','constraints'):
        if not isinstance(parsed.get(key),dict):
            parsed[key]={}
    # A reader can report dimensions, never demand or waive a household activity.
    parsed['constraints'].pop('shared_scenarios',None)
    for key in ('use_review','scene_review'):
        parsed.pop(key,None)
    if not isinstance(parsed.get('pending_verify'), list):
        parsed['pending_verify']=[]
    pending=[item for item in parsed['pending_verify'] if isinstance(item,dict)]
    parsed['pending_verify']=pending
    for op in parsed['envelope'].get('openings') or []:
        if op.get('type')=='door' and (not op.get('swing_dir') or not op.get('swing_angle_deg') or
                                       not op.get('hinge_pt') or not op.get('latch_pt')):
            op.update(type='opening', start=op.get('start') or op.get('hinge_pt'),
                      end=op.get('end') or op.get('latch_pt'))
            pending.append(dict(parameter=str(op.get('id'))+' 门扇',reason='只有洞口证据，开启方向及扫掠范围待核',
                                confirm_owner='原始底图识别师',confirm_before_gate='HUMAN_GATE_2'))
    return parsed


def read_base(adapter,brief,images,sources,cad_entities,primary):
    import plan_reader
    import plan_intake
    from design_director.architecture import guide
    evidence=plan_reader.inspect_image(primary) if primary else None
    data=dict(brief=brief.get('text'),feedback=brief.get('feedback_constraints',[]),sources=sources,
              cad_entities=cad_entities,image_evidence=evidence)
    task=BASE_TASK
    local,scan,preview,extra=None,None,None,{}
    if primary:
        scan=plan_intake.scan_image(primary,evidence)
        local=plan_intake.summary(scan)
        try:
            preview,initial=plan_intake.check_local(scan,evidence)
            local.update(ready=initial['ready'],check_issues=initial['issues'][:8])
        except FORMAT_ERRORS as exc:
            local.update(ready=False,check_issues=[str(exc)[:240]])
        data['local_scan']=plan_intake.model_input(scan,local['check_issues'])
        task=plan_intake.SOURCE_REVIEW+'\n仅在需要完整重读时使用以下格式。\n'+BASE_TASK
        extra['_scan']=scan
    task+=guide('floor','dimensions')
    attempts=[]
    for attempt in range(2):
        answer=adapter.model(task,data,images,True)
        base={}
        try:
            if scan and 'source_review' in answer:
                review=answer['source_review']
                amendment=plan_intake.amended(scan,review)
                base=plan_intake.convert(amendment)
                local.update(mode=review['decision'],reason=review['reason'][:300],
                             changes=len(review.get('changes',[])))
            else:
                base=_base_data(answer)
                if local:
                    local.update(mode='model',reason='',changes=0)
            report=plan_reader.audit_base(base,evidence)
            if report['ready'] and scan:
                report['issues'].extend(plan_intake.cross_check(base,scan))
                report['ready']=not report['issues']
            if report['ready']:
                lv.validate_contract(base)
                if any(w.get('action','retain')!='retain' for w in base['envelope'].get('walls',[])):
                    raise ValueError('识图阶段不得生成新建或拆除指令')
        except FORMAT_ERRORS as exc:
            report=dict(ready=False,issues=['底图字段无效，需重读。'+str(exc)[:200]],base_revision='')
        attempts.append(dict(ready=report['ready'],issues=report['issues'],
                             matched=len(report.get('matched_ids',[])),missing=report.get('unmatched_ids',[])))
        if report['ready']:
            break
        data['recheck']=attempts[-1]
    report['attempts']=attempts
    report['strip_count']=len((evidence or {}).get('strips',[]))
    if primary:
        report['local_scan']=local
        path=adapter.directory/('source-check-'+uuid.uuid4().hex+'.png')
        try:
            overlay_evidence=dict(evidence,unresolved_spaces=scan['unresolved_spaces'])
            plan_reader.overlay(primary,base if report['ready'] else (preview or base),overlay_evidence,path)
        except FORMAT_ERRORS:
            plan_reader.overlay(primary,{},evidence,path)
        if path.is_file():
            extra['_source_overlay']=str(path)
    if report['ready']:
        base['base_revision']=report['base_revision']
        base['pending_verify'].extend(report.get('pending_verify') or [])
        if scan and local['mode']=='model':
            base['pending_verify'].extend(plan_intake.pending('本地识图',issue) for issue in scan['issues'])
            base['pending_verify'].extend(plan_intake.pending('原图墙洞定位',issue)
                                          for issue in scan.get('registration',{}).get('issues',[]))
    return dict(parsed_layout=base if report['ready'] else {},base_audit=report,**extra)


def attach_base(candidate,base):
    from dwelling import project_meta
    for key in LOCKED_FIELDS:
        if key in base:
            candidate[key]=deepcopy(base[key])
        else:
            candidate.pop(key,None)
    meta=candidate.setdefault('meta',{})
    if meta.get('unit','mm')!='mm':
        raise ValueError('候选坐标必须以毫米表示')
    meta['unit']='mm'
    project_meta(base,meta)
    if 'scale_calibration' in base.get('meta',{}):
        meta['scale_calibration']=deepcopy(base['meta']['scale_calibration'])
    candidate.pop('candidate_id',None)
    candidate.pop('validation',None)
    candidate.pop('use_review',None)
    candidate.pop('scene_review',None)
    meta.pop('layout_hash',None)
    constraints=candidate.setdefault('constraints',{})
    for key,value in base.get('constraints',{}).items():
        if value is not None:
            constraints[key]=deepcopy(value)
    candidate['pending_verify']=[item for item in (candidate.get('pending_verify') or []) if isinstance(item,dict)]
    for pending in base.get('pending_verify',[]):
        if pending not in candidate['pending_verify']:
            candidate['pending_verify'].append(deepcopy(pending))


def alternative_key(layout):
    """Ignore renaming and visual styling when comparing submitted geometry."""
    items=[]
    for p in layout.get('placements',[]):
        pts=sorted((round(x/50),round(y/50)) for x,y in lv.build_placement_obb(p))
        items.append([str(p.get('category')),pts])
    if not items:
        return None
    return sha256(json.dumps(sorted(items)).encode()).hexdigest()


def candidates(brief,raw,*,accepted_inputs=None):
    from space_planner import plan_layout
    layouts,notes,seen=[],[],set()
    if not isinstance(raw,list) or not 1<=len(raw)<=3:
        raise ValueError('空间规划师应提供 1 至 3 套候选方案')
    base=brief['parsed_layout']
    reqs=brief.get('director_assignment',{}).get('requirements',[])
    research=brief.get('research',{})
    for index,item in enumerate(raw,1):
        try:
            candidate=_finite(item)
            # Delegation flags and mandatory two-person tasks come from local
            # placement, the task book or the trusted input, not a proposed layout.
            if isinstance(candidate.get('constraints'),dict):
                candidate['constraints'].pop('shared_scenarios',None)
            for group in ('placements','unplaced_items','furniture_program_candidates'):
                for p in candidate.get(group) or []:
                    p.pop('solver_room',None)
                    p.pop('solver_positioned',None)
            attach_base(candidate,base)
            candidate['planning_requirements']=deepcopy(reqs)
            candidate['design_basis']=dict(source=research.get('source_hash'),concept=candidate.get('concept'),
                                           strategies=brief.get('director_assignment',{}).get('strategies',[]))
            planned=plan_layout(candidate,reqs)
            if not any(planned.get(k) for k in ('placements','unplaced_items','zones','circulation','unresolved_routes','cards')):
                raise ValueError('仅返回了底图，未提供任何布局成果')
            lv.validate_contract(planned)
            signature=alternative_key(planned)
            if signature and signature in seen and not (planned.get('unplaced_items') or planned.get('unresolved_routes')):
                notes.append(f'第 {index} 套家具布置重复，未重复计入择优')
                continue
            if not (planned.get('unplaced_items') or planned.get('unresolved_routes')):
                seen.add(signature)
            layouts.append(planned)
            if accepted_inputs is not None:
                accepted_inputs.append(item)
        except FORMAT_ERRORS as exc:
            notes.append(f'第 {index} 套数据不完整，已隔离。{str(exc)[:180]}')
    brief['_planning_notes']=notes
    if not layouts:
        raise ValueError('。'.join(notes) or '没有可核查的布局')
    return layouts


def prepare_repair(previous,raw):
    from space_planner import plan_layout
    candidate=_finite(raw)
    attach_base(candidate,previous)
    candidate['constraints']=deepcopy(previous.get('constraints',{}))
    return plan_layout(candidate,previous.get('planning_requirements',[]))


def identifiers(layout):
    placed=[*layout.get('placements',[]),*layout.get('unplaced_items',[])]
    by_id={item['id']:item.get('category') for item in placed}
    if len(by_id)!=len(placed):
        raise ValueError('家具与待排清单有重复编号')
    return by_id


def check_repair(previous,candidate,may_add,*,pinned=(),fixed_rooms=()):
    old,new=identifiers(previous),identifiers(candidate)
    if not old.items()<=new.items() or (not may_add and old.keys()!=new.keys()):
        raise ValueError('自修不得删除家具或改变稳定编号与类别')
    def routes(layout):
        return {r['id'] for key in ('circulation','unresolved_routes') for r in layout.get(key,[])}
    if not routes(previous)<=routes(candidate):
        raise ValueError('自修不得删除既有通行任务')
    after_routes={r['id']:r for key in ('circulation','unresolved_routes') for r in candidate.get(key,[])}
    for route in [*previous.get('circulation',[]),*previous.get('unresolved_routes',[])]:
        new_route=after_routes[route['id']]
        for name in ('from_room','to_item_room','to_room'):
            if name=='to_room' and route.get('to_item_room'):
                continue
            if route.get(name) and route[name]!=new_route.get(name):
                raise ValueError('自修不得改变通行任务的起始房间和目的地')
        if route.get('fixed') and route!=new_route:
            raise ValueError('自修不得改变已锁定的动线')
        target=route.get('target_clear_width_mm')
        if type(target) in (int,float) and target>0 and (new_route.get('target_clear_width_mm') or 0)<target:
            raise ValueError('自修不得降低原通道净宽目标')
    before={p['id']:p for key in ('placements','unplaced_items') for p in previous.get(key,[])}
    if 'outside' in new:
        raise ValueError('outside 为外部入口专用编号')
    for item in [*candidate.get('placements',[]),*candidate.get('unplaced_items',[])]:
        p=before.get(item['id'])
        if p and p.get('resident')!=item.get('resident'):
            raise ValueError('自修不得擅自更换或删除家具使用者 '+p['id'])
        if p and p['id'] in fixed_rooms and p.get('room_id') and p.get('room_id')!=item.get('room_id'):
            raise ValueError('自修不得将已限定房间的家具换房 '+p['id'])
        if p and p.get('room_options') and item.get('room_id') and item['room_id'] not in p['room_options']:
            raise ValueError('自修不得超出指定的房间范围 '+p['id'])
        if p and (p.get('locked') or p['id'] in pinned) and any(item.get(k)!=p.get(k) for k in
                ('origin_mm','rotation_deg','room_id','size_mm','group_id','locked','front_axis','pullback_mm')):
            raise ValueError('自修不得改变锁定位置或同组物件 '+p['id'])
        if p and any(p.get(k) and item.get(k)!=p[k] for k in ('room_options','separate_rooms')):
            raise ValueError('自修不得改变任务限制的房间范围')
        if p and p.get('use_space') is not None and item.get('use_space')!=p['use_space']:
            raise ValueError('自修不得改写或删除家具使用侧、操作范围和到达要求')
        if p and p.get('fixed_rotation') and (not item.get('fixed_rotation') or
                item.get('rotation_deg',0)!=p.get('rotation_deg',0)):
            raise ValueError('自修不得改变锁定的家具角度')
        if p and p.get('movable') is False and (item.get('movable') is not False or
                p.get('origin_mm')!=item.get('origin_mm') or p.get('rotation_deg',0)!=item.get('rotation_deg',0)):
            raise ValueError('自修不得移动禁止调整的家具')
        if p and p.get('pullback_mm') and (item.get('pullback_mm') or 0)<p['pullback_mm']:
            raise ValueError('自修不得缩小或删除既有退椅范围')
    if any(p.get('fixed') and p not in candidate.get('placements',[]) for p in previous.get('placements',[])):
        raise ValueError('自修不得移动已锁定的家具')
    old_cards={(k,v.get('object_id')) for k,v in previous.get('cards',[])}
    if not old_cards<={(k,v.get('object_id')) for k,v in candidate.get('cards',[])}:
        raise ValueError('自修不得删除原有构造卡')
    candidate.pop('_director_assignment',None)
    candidate['meta']=deepcopy(previous['meta'])
    candidate['constraints']=deepcopy(previous.get('constraints',{}))
    attach_base(candidate,previous)
    from design_director.usability import apply_requirements,spec
    apply_requirements(candidate,candidate.get('planning_requirements',[]))
    lv.validate_contract(candidate)
    for item in candidate.get('placements',[]):
        if candidate.get('rooms') or item.get('use_space') is not None:
            spec(item)
