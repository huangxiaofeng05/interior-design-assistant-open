"""One audited millimetre model. Geometry stays in parsed_layout, never in a second edit buffer."""
from copy import deepcopy
from hashlib import sha256
import json
import math
import re

import geometry_reviewer as geometry

_FIELDS=('source_sha256','scale_calibration','clear_height_mm','height_source','dwelling_version')
_NAMES={'wall':'墙段','opening':'通行口','door':'门','window':'窗','room':'分区'}
_VALUE=r'(?P<value>待核|未知|未测|[-+]?\d+(?:\.\d+)?)\s*(?P<unit>毫米|mm|厘米|cm|米|m)?'
_PREFIX=r'\s*(?:改为|改成|调整为|调整到|更正为|实测|复尺|为|按|取|是|约|约为|[:：=])?\s*'
_CLEAR=re.compile(r'(?<!柜)(?<!门)(?<!窗)(?<!梁下)净高'+_PREFIX+_VALUE,re.I)
_PART=re.compile(r'(?P<id>[A-Za-z][A-Za-z0-9_-]*\d)\s*(?:的)?\s*(?P<field>窗台高(?:度)?|窗高(?:度)?|洞口高(?:度)?|门洞高(?:度)?|洞高|门高|墙厚(?:度)?)'+_PREFIX+_VALUE,re.I)


def _digest(data):
    return 'sha256:'+sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False,
                                       separators=(',',':')).encode()).hexdigest()


def _mm(m):
    if m['value'] in ('待核','未知','未测'):
        return None
    n=float(m['value'])*{'m':1000,'米':1000,'厘米':10,'cm':10}.get((m['unit'] or '').lower(),1)
    if not math.isfinite(n):
        raise ValueError('尺寸数值无效，请用毫米。')
    return round(n,2)


def _matches(text):
    # A local clearance (e.g. under a beam) must not become a whole-house elevation.
    for clause in re.split('[，,。；;！？\\n]',text):
        for m in _CLEAR.finditer(clause):
            if re.search(r'(?:厨房|卫生间|客厅|卧室|走廊|玄关|阳台|餐厅|吊顶|层板|室内柜|梁|柜内|[A-Za-z]\d+)(?:的|内|下)?\s*$',clause[:m.start()]):
                continue
            if not re.search(r'不要|不得|不小于|不低于|不超过|取消|假设|比如|例如',clause[:m.start()]):
                yield '','clear_height_mm',m
        for m in _PART.finditer(clause):
            if re.search(r'不要|不得|不改|例如|比如|假设',clause[:m.start()]):
                continue
            name=m['field']
            key='thickness_mm' if name.startswith('墙厚') else 'sill_mm' if name.startswith('窗台') else 'height_mm'
            yield m['id'],key,m


def mentions(text):
    return any(_matches(text))


def _apply(base,lines,prior):
    from dwelling_vertical import heights,clear_height
    env=base['envelope']
    meta=base['meta']
    items={p['id']:p for group in ('walls','openings') for p in env.get(group,[])}
    walls={p['id'] for p in env.get('walls',[])}
    inputs=deepcopy(prior)
    updates={}
    for line in lines:
        seen={}
        for ident,field,m in _matches(line):
            oid=ident if ident in items else ident.upper()
            key=(oid,field)
            value=_mm(m)
            if key in seen and seen[key]!=value:
                raise ValueError(f'{oid or "净高"} 同一项有两个不同数值，请保留一个。')
            seen[key]=value
            updates[key]=(value,m[0][:90])
    touched=set()
    for (oid,field),(value,note) in updates.items():
        if oid:
            if oid not in items:
                raise ValueError(f'底图没有编号 {oid}，请核对构件编号。')
            obj=items[oid]
            if (field=='thickness_mm')!=(oid in walls):
                raise ValueError(f'{oid} 的构件类型与修改项不匹配。')
            if field=='sill_mm' and obj.get('type')!='window':
                raise ValueError(f'{oid} 不是已识别的窗，不能设置窗台高。')
            if oid not in walls:
                if ('窗' in note and obj.get('type')!='window') or ('门' in note and obj.get('type')=='window'):
                    raise ValueError(f'{oid} 的门窗类型与修改项不匹配。')
                if oid not in touched:
                    old=heights(obj)
                    for k in ('height_mm','sill_mm'):
                        if old[k] is not None:
                            obj[k]=old[k]
                    obj.pop('head_mm',None)
                    touched.add(oid)
        else:
            obj=meta
            meta['height_source']='user' if value is not None else 'unknown'
        if value is None:
            obj.pop(field,None)
        else:
            if value<0 or (value==0 and field!='sill_mm') or value>10000:
                raise ValueError(f'{oid or "室内"} 尺寸超出当前模型范围，请核对单位。')
            obj[field]=value
        inputs.setdefault(oid or '_home',{})[field]=dict(mm=value,source=note)
    height=clear_height(meta)
    for op in env.get('openings',[]):
        values=heights(op,height)
        if op['id'] in touched:
            op.update({k:v for k,v in values.items() if v is not None})
    return inputs,[note for value,note in updates.values()]


def _identity(base):
    return dict(revision=base['base_revision'],envelope=base['envelope'],rooms=base.get('rooms'),
                connections=base.get('connections'),meta={k:base['meta'].get(k) for k in _FIELDS if k!='dwelling_version'})


def _version(base,record):
    return _digest([_identity(base),{k:v for k,v in record.items() if k!='version'}])


def project_meta(base,target):
    # Never inherit an independent scale, image or clear height from a proposed layout.
    if 'dwelling_version' in base['meta']:
        for k in _FIELDS:
            if k in base['meta']:
                target[k]=deepcopy(base['meta'][k])
            else:
                target.pop(k,None)
    else:
        target.pop('dwelling_version',None)


def revision(brief,feedback=None,*,source=None):
    """Prepare on a copy. Only the caller may replace the current project snapshot."""
    from dwelling_evidence import analyze
    import plan_reader
    audit=brief.get('base_audit') or {}
    if not audit.get('ready') or not brief.get('parsed_layout'):
        return {}
    if feedback is not None and not mentions(feedback):
        return {}
    prior=brief.get('_dwelling') or {}
    if prior:
        guard(brief)
    base=deepcopy(brief['parsed_layout'])
    scan=brief.get('_scan')
    meta=base['meta']
    if scan:
        if meta.get('source_sha256') and meta['source_sha256']!=scan['source_sha256']:
            raise ValueError('扫描记录与底图来源不一致，请重新读取原图。')
        meta['source_sha256']=scan['source_sha256']
    meta.pop('dwelling_version',None)
    if not prior:
        meta.pop('height_source',None)
        if meta.get('clear_height_mm') is not None:
            meta['height_source']='image'
    lines=[] if prior else [brief.get('text',''),*brief.get('feedback_constraints',[])]
    if feedback is not None:
        lines.append(feedback)
    inputs,changes=_apply(base,lines,prior.get('inputs',{}))
    if changes:
        verified=plan_reader.audit_base(base)
        if not verified['ready']:
            raise ValueError('尺寸修订后未通过底图检查。'+'、'.join(verified['issues'][:3]))
        base['base_revision']=verified['base_revision']
    evidence=analyze(base,scan)
    record=dict(schema=1,inputs=inputs,changes=changes,previous=prior.get('version'),
                file=source or prior.get('file'),evidence=evidence,
                scan_hash=_digest(scan) if scan else None)
    record['version']=meta['dwelling_version']=_version(base,record)
    return dict(parsed_layout=base,_dwelling=record,
                base_audit=dict(audit,base_revision=base['base_revision'],dwelling_version=record['version']))


def guard(brief,layout=None):
    base=brief.get('parsed_layout') or {}
    record=brief.get('_dwelling') or {}
    audit=brief.get('base_audit') or {}
    version=record.get('version')
    if not any((version,audit.get('dwelling_version'),base.get('meta',{}).get('dwelling_version'),
                (layout or {}).get('meta',{}).get('dwelling_version'))):
        return
    scan=brief.get('_scan')
    if (not version or not audit.get('ready') or not base or version!=audit.get('dwelling_version')
            or base['meta'].get('dwelling_version')!=version or version!=_version(base,record)
            or audit.get('base_revision')!=base['base_revision']
            or record.get('scan_hash')!=(_digest(scan) if scan else None)):
        raise ValueError('统一户型模型、识图证据或版本已改变，请重新核对底图。')
    if layout is not None and (layout.get('meta',{}).get('dwelling_version')!=version or
                               _identity(layout)!=_identity(base)):
        raise ValueError('方案未使用当前户型的底图、标定或构件尺寸，请重新生成草图。')


def _format(n):
    return f'{n:g} mm' if type(n) in (float,int) else '待核'


def report(brief):
    from dwelling_vertical import heights
    record=brief.get('_dwelling')
    if not record:
        return None
    base=brief['parsed_layout']
    meta=base['meta']
    env=base['envelope']
    evidence=record['evidence']
    elements=[]
    rooms={r['id']:r.get('name') or r['id'] for r in base.get('rooms',[])}
    rooms['outside']='户外'
    links={}
    for link in base.get('connections',[]):
        pair=[rooms.get(link[k],link[k]) for k in ('from_room','to_room')]
        links.setdefault(link['opening_id'],[]).append('连通 '+' ↔ '.join(pair))
        for key in ('from_room','to_room'):
            links.setdefault(link[key],[]).append('经 '+link['opening_id']+' 连接 '+' ↔ '.join(pair))
    for group,rows in [('wall',env.get('walls',[])),('opening',env.get('openings',[])),('room',base.get('rooms',[]))]:
        for obj in rows:
            oid=obj['id']
            kind=obj['type'] if group=='opening' else group
            supplied=list(record['inputs'].get(oid,{}).values())
            details=[]
            if kind=='room':
                from layout_validator import polygon_area
                points=obj['polygon']
                details.append(f'可用边界约 {abs(polygon_area(points))/1e6:.2f} ㎡')
            elif kind=='wall':
                points=[obj['start'],obj['end']]
                details.extend(['墙厚 '+_format(obj.get('thickness_mm')),'承重属性待专业复核'])
            else:
                points=list(geometry.opening_span(obj))
                v=heights(obj)
                details.extend([('窗台高 ' if kind=='window' else '底高 ')+_format(v['sill_mm']),
                                '洞口高 '+_format(v['height_mm']),'顶高 '+_format(v['head_mm'])])
                e=evidence['openings'].get(oid,{})
                for k,title in [('dimension_mm','标注分段'),('wall_gap_mm','相邻墙端估距')]:
                    if e.get(k) is not None:
                        details.append(title+' '+_format(e[k]))
                if e.get('reason'):
                    details.append(e['reason'])
            if len(points)==2:
                details.insert(0,('墙线长 ' if kind=='wall' else '模型跨度 ')+_format(round(math.dist(*points),1)))
            details.extend(links.get(oid,[]))
            details.extend('补充资料 · '+v['source'] for v in supplied)
            elements.append(dict(id=oid,kind=kind,points=points,details=details,
                                 name=rooms[oid] if kind=='room' else _NAMES[kind],
                                 source='底图及补充资料' if supplied else '底图识别，待核'))
    cal=meta.get('scale_calibration') or {}
    return dict(version=record['version'],source=cal.get('basis_source') or '底图毫米模型',
                summary=evidence['summary'],dimensions=evidence['dimensions'],issues=evidence['issues'],
                counts=dict(walls=len(env.get('walls',[])),openings=len(env.get('openings',[])),
                            rooms=len(base.get('rooms',[])),connections=len(base.get('connections',[]))),
                height_mm=meta.get('clear_height_mm'),
                height_source={'image':'图面估读','user':'用户提供，待复尺'}.get(meta.get('height_source'),'净高待核'),
                boundary=env['boundary_polygon'],elements=elements,changes=record['changes'])


def file_record(project,root):
    """Bind the asset itself and the image actually analysed (including PDF previews)."""
    from project_engine import _safe_path
    from plan_reader import _checksum
    for f in project.get('files',[]):
        if f.get('id')==project.get('base_id') and f.get('role')=='base':
            paths={k:_safe_path(f.get(k),root) for k in ('local_path','preview_path')}
            return dict(id=f['id'],**{k:_checksum(path) for k,path in paths.items() if path and path.is_file()})


def verify_files(brief,project,root):
    original=(brief.get('_dwelling') or {}).get('file')
    if original and file_record(project,root)!=original:
        raise ValueError('项目底图或预览文件已更换，请在草图修改意见中选择重读底图。')


def prepare(brief,feedback):
    """Validate before retiring any existing sketch or opening a new revision."""
    changes=revision(brief,feedback)
    if changes:
        from design_research import coordination
        coordination.request(dict(brief,**changes,
            feedback_constraints=[*brief.get('feedback_constraints',[]),feedback]))
    return changes
