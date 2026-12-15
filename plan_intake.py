"""Raster hypotheses, conversion to measured units and bounded semantic amendments.

No fixture or project-specific geometry is consulted. A proposal is not approval.
"""
from copy import deepcopy
import hashlib
import json
import math

import plan_reader
import layout_validator as lv
import opening_registration

FIELDS = ('walls','windows','rooms','openings','connections')
SOURCE_REVIEW = """
local_scan 是对本次主图像素的自动描读，仅供核对。所有 _px 坐标以原图左上为零，向右、向下为正。
registration 是原始线段与尺寸标注的投影核对，差异须保留待核，不得据此自行补墙、扩宽开口或判定门向。
优先逐处核对自动候选与原图是否一致。保留合理的净空分区。通行可能性只记作假设，不要推断房间原用途。
你可以只返回 {"source_review":{"scan_id":"复制local_scan.scan_id","decision":"use","reason":"逐项比对依据",
"pending":["具体待核条件"]}}。use 表示认可候选用于方案试排，需有完整比例及图面证据，不代表现场确认。
若有漏项、窗洞误判或分区不当，decision 用 amend，另附 changes 数组。每项形如
{"group":"walls|windows|openings|rooms|connections","id":"原编号或新编号","op":"upsert|remove",
"data":{"start_px":[x,y],"end_px":[x,y]},"reason":"图面依据"}。upsert 仅覆盖列出的字段。
墙厚用 width_px，房间用 polygon_px，连接用 from_room、to_room，连接的 id 就是 opening_id。
有依据时可在 source_review 提供修正的 boundary_px，或补充 calibration（origin_px、estimated_mm_per_pixel、
basis_source、method）。不得改写已核过的比例。门向未知保留 opening。核查所有连接与开口的两端。
如果没有可用候选或必须录入有证据的已知门扇，按完整 parsed_layout 毫米格式输出。
没有足够证据时 decision 用 insufficient 并写明 reason。不得伪造读数。只返回上述两种格式之一。
"""


def _key(row,group):
    return row.get('opening_id' if group=='connections' else 'id')


def _fingerprint(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()[:20]


def _collect(fn,*args):
    # Detection is optional for non-architectural images, not a source of invented units.
    try:
        result=fn(*args)
        json.dumps(result,allow_nan=False)
        return result
    except (ValueError,ArithmeticError,IndexError,KeyError,TypeError,OSError,RuntimeError) as exc:
        return dict(issues=[f'本地解析部分数据不可用，需按原图重读（{type(exc).__name__}）'])


def scan_image(path,evidence=None):
    import plan_dimensions
    import plan_dimension_chains
    import plan_linework
    import plan_spaces
    evidence=evidence or plan_reader.inspect_image(path)
    if plan_reader._checksum(path)!=evidence.get('sha256'):
        raise ValueError('原图与扫描证据不一致')
    dims=_collect(plan_dimensions.read_dimensions,path)
    chains=_collect(plan_dimension_chains.read_chains,path,dims.get('reads',[]))
    linework=_collect(plan_linework.extract_linework,path,evidence)
    spaces=_collect(plan_spaces.detect_spaces,path,linework) if linework.get('boundary_px') else {}
    combined=dict(source_sha256=evidence['sha256'],size_px=evidence['size_px'],
                  calibration=dims.get('calibration'),reads=dims.get('reads',[]),
                  boundary_px=linework.get('boundary_px',[]),walls=linework.get('walls',[]),
                  windows=linework.get('windows',[]),rooms=spaces.get('rooms',[]),
                  openings=spaces.get('openings',[]),connections=spaces.get('connections',[]),
                  unresolved_spaces=spaces.get('unresolved_spaces',[]),
                  issues=list(dict.fromkeys(str(v)[:300] for result in (dims,chains,linework,spaces)
                                            for v in result.get('issues',[])))[:30])
    # The chain diagnostics are derived from the same immutable source. They
    # never override the calibration or change an existing geometry identity.
    combined['scan_id']=_fingerprint(combined)
    combined['chains']=chains.get('chains',[])
    combined['registration']=_collect(opening_registration.register,combined)
    return combined


def summary(scan):
    chains=[dict({k:c.get(k) for k in ('side','total_mm','sum_mm','difference_mm','status','recognized_count')},
                 segments=[dict(value_mm=row.get('value_mm')) for row in c['segments']])
            for c in scan.get('chains',[])]
    return dict(scan_id=scan['scan_id'],mode='local',readings=[
        dict(side=r.get('side'),value_mm=r.get('value_mm')) for r in scan.get('reads',[])[:12]],
        chains=chains,registration=opening_registration.compact(scan.get('registration',{})),
        scale=(scan.get('calibration') or {}).get('estimated_mm_per_pixel'),
        counts={k:len(scan[k]) for k in (*FIELDS,'unresolved_spaces') if k in scan},issues=scan.get('issues',[]))


def model_input(scan,issues):
    """Keep pixel geometry and uncertainty, omit font recognizer diagnostics and repeated status."""
    answer=dict(summary(scan),size_px=scan['size_px'],boundary_px=scan['boundary_px'],
                calibration=scan.get('calibration'),geometry_check=issues)
    answer['registration'].pop('openings',None)
    for key in (*FIELDS,'unresolved_spaces'):
        answer[key]=[{k:v for k,v in row.items() if k not in ('status','bands','support_ids')}
                     for row in scan[key]]
    return answer


def pending(label,reason):
    return dict(parameter=label,reason=reason,confirm_owner='原始底图识别师',confirm_before_gate='HUMAN_GATE_2')


def _valid_num(value):
    return type(value) in (int,float) and math.isfinite(value)


def convert(scan):
    """Translate a pixel hypothesis once. Leave all room uses and door swings unknown."""
    cal=deepcopy(scan.get('calibration') or {})
    scale=cal.get('estimated_mm_per_pixel')
    if not _valid_num(scale) or not 0<scale<=10000 or plan_reader._projection(cal) is None:
        raise ValueError('缺少可靠图面比例，请补充一条总尺寸及其量取端点')
    if not cal.get('method') or not cal.get('basis_source'):
        raise ValueError('缺少标注位置或比例换算依据')
    cal['design_assumption']=True
    ox,oy=cal['origin_px']
    w,h=scan['size_px']
    def mm(pt):
        if not isinstance(pt,(tuple,list)) or len(pt)!=2 or not all(_valid_num(v) for v in pt):
            raise ValueError('图上坐标须为两个有限数字')
        if not (-1<=pt[0]<=w+1 and -1<=pt[1]<=h+1):
            raise ValueError('图上坐标超出当前底图')
        return [round((pt[0]-ox)*scale,2),round((oy-pt[1])*scale,2)]
    env=dict(boundary_polygon=[mm(pt) for pt in scan['boundary_px']],walls=[],openings=[])
    for group in ('walls','windows','openings'):
        for item in scan[group]:
            row=dict(id=item['id'],start=mm(item['start_px']),end=mm(item['end_px']),
                     action='retain',status='design_assumption')
            if group=='walls':
                width=item.get('width_px')
                thickness=round(width*scale,2) if _valid_num(width) and width>0 else None
                row.update(thickness_mm=thickness,is_load_bearing=None)
                env['walls'].append(row)
            else:
                row['type']='window' if group=='windows' else 'opening'
                env['openings'].append(row)
    rooms=[dict(id=r['id'],name=r.get('name') or '待定空间 '+str(r['id']),kind=r.get('kind','space'),
                polygon=[mm(p) for p in r['polygon_px']],status='design_assumption') for r in scan['rooms']]
    links=[dict(opening_id=r['opening_id'],from_room=r['from_room'],to_room=r['to_room'],
                status='design_assumption') for r in scan['connections']]
    notes=[pending('图面推定','墙体厚度、窗型、通行口、房间边界和入口均为图像估读，未核实门向及现场净尺寸。')]
    if scan.get('unresolved_spaces'):
        notes.append(pending('未连通区域','、'.join(row['id'] for row in scan['unresolved_spaces'])+' 缺乏通行依据，未纳入自动排布。'))
    notes.extend(pending('识图线索',text) for text in scan.get('issues',[]))
    notes.extend(pending('原图墙洞定位',text) for text in scan.get('registration',{}).get('issues',[]))
    return dict(meta=dict(unit='mm',source_sha256=scan['source_sha256'],scale_calibration=cal,
                          source_kind='图像线段及可用区域自动初排',scan_id=scan['scan_id']),
                envelope=env,rooms=rooms,connections=links,constraints={},pending_verify=notes,
                placements=[],circulation=[],zones=[],cards=[])


def amended(scan,review):
    """Apply identity-bound overrides only to approved geometry fields, never to policy."""
    if review.get('scan_id')!=scan['scan_id']:
        raise ValueError('复核结果与当前识图版本不一致')
    if set(review)-{'scan_id','decision','reason','pending','changes','calibration','boundary_px'}:
        raise ValueError('仅允许提交底图修正及待核信息')
    reason=review.get('reason')
    if not isinstance(reason,str) or not reason.strip():
        raise ValueError('缺少对照原图的复核依据')
    if review.get('decision') not in ('use','amend'):
        raise ValueError(reason[:350])
    changes=review.get('changes',[])
    if not isinstance(changes,list) or len(changes)>100:
        raise ValueError('底图修正清单过大或格式错误')
    if review['decision']=='use' and (changes or 'calibration' in review or 'boundary_px' in review):
        raise ValueError('有修正项时应使用 amend 并注明证据')
    data=deepcopy(scan)
    if 'boundary_px' in review:
        data['boundary_px']=review['boundary_px']
    if 'calibration' in review:
        if scan.get('calibration') and review['calibration']!=scan['calibration']:
            raise ValueError('已定标的识图结果不能在局部修正时改写比例')
        allowed={'origin_px','estimated_mm_per_pixel','basis_source','method'}
        if not scan.get('calibration') and (not isinstance(review['calibration'],dict) or
                                            set(review['calibration'])!=allowed):
            raise ValueError('补充图面比例须明确原点、比例和依据')
        data['calibration']=review['calibration']
    seen=set()
    for op in changes:
        group,oid=op['group'],op['id']
        if group not in FIELDS or not isinstance(oid,str) or not oid or (group,oid) in seen:
            raise ValueError('修正对象的类型或编号不合法')
        seen.add((group,oid))
        if not isinstance(op.get('reason'),str) or not op['reason'].strip():
            raise ValueError(oid+' 缺少修正依据')
        old=next((row for row in data[group] if _key(row,group)==oid),None)
        if op['op']=='remove' and old is not None:
            data[group].remove(old)
        elif op['op']=='upsert':
            fields={'rooms':{'name','polygon_px'},'connections':{'from_room','to_room'},
                    'walls':{'start_px','end_px','width_px'}}.get(group,{'start_px','end_px'})
            if not op.get('data') or not isinstance(op['data'],dict) or set(op['data'])-fields:
                raise ValueError(oid+' 修改了不允许的字段')
            if old is None:
                old={'opening_id' if group=='connections' else 'id':oid}
                data[group].append(old)
            old.update(deepcopy(op['data']))
        else:
            raise ValueError(oid+' 无法执行指定修正')
    extra=review.get('pending',[])
    if not isinstance(extra,list) or any(not isinstance(text,str) for text in extra):
        raise ValueError('待核项须为文本清单')
    data['issues']+= [text[:300] for text in extra[:20] if text.strip()]
    return data


def cross_check(base,scan):
    """Flag inconsistent calibration and unsupported passage through a likely window."""
    issues=[]
    cal=base.get('meta',{}).get('scale_calibration') or {}
    local=scan.get('calibration') or {}
    scale=local.get('estimated_mm_per_pixel')
    actual=cal.get('estimated_mm_per_pixel') or cal.get('mm_per_pixel')
    if _valid_num(scale) and _valid_num(actual) and scale>0 and abs(actual/scale-1)>.02:
        issues.append('底图比例与本地尺寸复核相差超过 2%，请检查单位、比例和标注端点')
    project=plan_reader._projection(cal)
    if not project:
        return issues
    from geometry_reviewer import opening_span,walkable
    for op in base['envelope'].get('openings',[]):
        if not walkable(op):
            continue
        a,b=map(project,opening_span(op))
        for win in scan.get('windows',[]):
            if win.get('confidence') not in ('high','strong'):
                continue
            if plan_reader._coverage(dict(start_px=a,end_px=b,width_px=win.get('width_px') or 2),
                                     [(win['start_px'],win['end_px'])])>.75:
                issues.append(f"{op['id']} 与原图疑似窗 {win['id']} 重合，须核实通行属性")
                break
    return issues


def check_local(scan,evidence):
    """The same checks as the main pipeline, for stand-alone diagnostics and tests."""
    if scan['source_sha256']!=evidence['sha256']:
        raise ValueError('识图记录和当前图片不一致')
    layout=convert(scan)
    report=plan_reader.audit_base(layout,evidence)
    if report['ready']:
        lv.validate_contract(layout)
        report['issues'].extend(cross_check(layout,scan))
        report['ready']=not report['issues']
    if report['ready']:
        layout['base_revision']=report['base_revision']
        layout['pending_verify'].extend(report['pending_verify'])
    return layout,report
