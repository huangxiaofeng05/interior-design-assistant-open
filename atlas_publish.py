"""Freeze a drawing register before review and publish from native AutoCAD readback."""
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from design_director import dispatch, fingerprint
import layout_validator as lv

FILES={'atlas_pdf':'interior-atlas.pdf','atlas_dwg':'drawing.dwg','atlas_dxf':'reopened.dxf',
       'atlas_index':'sheet-register.json'}


def requested(brief):
    if not (brief.get('base_audit') or {}).get('ready'):
        return False
    wanted=False
    for clause in dispatch._clauses(brief):
        if re.search(dispatch.FLAT+'|'+dispatch.NO_CAD,clause):
            wanted=False
        elif match:=re.search(dispatch.DRAW_SET+'|全案(?:设计)?(?:和|及|与)?施工图',clause):
            wanted=not dispatch._negative(clause,match)
        elif re.search('(?:仅|只)(?:要|做|出|画|生成|绘制|需要){0,2}(?:地面|吊顶|电气|水电|给排水|柜体|天花|灯位|开关|插座|立面)',clause):
            wanted=False
    return wanted


def register(book):
    from atlas_check import audit
    pages=[dict(id=p.number,title=p.title,scale=p.scale,dimensions=len(p.dims),entities=len(p.items),
                refs=[list(r) for r in p.refs],signature=fingerprint([p.items,p.dims,p.links,p.refs])) for p in book.pages]
    ids={p['id'] for p in pages}
    required={'A-01','P-01','P-02','G-00','G-01','G-02','S-02'}
    opts=book.data['options']
    for option,code in [('floor','F-01'),('ceiling','C-01'),('lighting','E-01'),
                        ('power','E-02'),('plumbing','W-01'),('elevations','EL-00')]:
        if opts.get(option):
            required.add(code)
    openings=book.q['envelope'].get('openings',[])
    if openings:
        required.add('S-01')
    if any(o.get('action')!='demolish' for o in openings):
        required.add('A-03')
    if any(w.get('action') in ('new','demolish') for w in [*book.q['envelope'].get('walls',[]),*openings]):
        required.add('A-02')
    if opts.get('elevations'):
        import atlas_details
        idx=atlas_details.index(book.q)
        required.update(face['code'] for faces in idx.values() for face in faces)
    if required-ids or len(ids)!=len(pages):
        raise ValueError('图册存在重号或缺图 '+str(sorted(required-ids)))
    if tuple(p.number for p in book.pages)!=book.sheet_ids:
        raise ValueError('图册缺图或页序已改变')
    return dict(layout_hash=book.version,candidate=book.data['candidate'],sheets=pages,basic=book.basic,
                crosscheck=audit(book),
                diagnostics=book.diagnostics,dimensions=sum(p['dimensions'] for p in pages),
                entities=sum(p['entities'] for p in pages),status='review_only',format='A3')


def record(s):
    s.director.pop('drawing_atlas',None)
    if requested(s.brief) and not s.brief.get('_escalated_conflict'):
        import atlas
        basic=not (s.locked_layout.get('design_basis') or {}).get('coordination')
        s.director['drawing_atlas']=register(atlas.build(s.locked_layout,basic=basic))


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def publish(q,folder,expected=None,*,revision=1):
    """Produce an isolated review copy. Never simulate a user approval or alter source files."""
    import atlas,atlas_cad,atlas_pdf,workflow_cad,atlas_check
    book=atlas.build(q,basic=bool(expected and expected.get('basic')))
    from atlas_craft import repair_draft
    repaired=repair_draft(book)
    index=register(book)
    if expected is not None and fingerprint(expected)!=fingerprint(index):
        raise ValueError('图册目录或图元依据已更新，请重新评审草图')
    if q['meta'].get('layout_hash') not in (None,book.version):
        raise ValueError('布局版本失效，不能出册')
    folder=Path(folder).resolve()
    folder.mkdir(parents=True,exist_ok=False)
    files={k:folder/v for k,v in FILES.items()}
    workflow_cad.roundtrip(atlas_cad.drawing(book),folder)
    cad_hash={k:digest(files[k]) for k in ('atlas_dxf','atlas_dwg')}
    rows,dims=atlas_cad.verify(book,files['atlas_dxf'])
    check=atlas_check.audit(book,rows,dims)
    if check!=index['crosscheck']:
        raise ValueError('CAD 回读后的对象或明细关联发生变化')
    raw,records=atlas_pdf.render(book,rows,dims)
    if any(cad_hash[k]!=digest(files[k]) for k in cad_hash):
        raise ValueError('CAD 文件已改变，已停止出册')
    data=dict(index,revision=revision,readback=records,craft_repairs=repaired,files=dict(cad_hash,atlas_pdf=sha256(raw).hexdigest()),
              measurements=[dict(id=r['tag'],mm=r['value'],display=r['display']) for r in dims.values()])
    from design_research.atlas_dimensions import check_dimensions
    data['dimension_review']=check_dimensions(data)
    if data['dimension_review']['errors']:
        raise ValueError('尺寸回读异常 '+ '、'.join(data['dimension_review']['errors'][:5]))
    files['atlas_index'].write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf8')
    files['atlas_pdf'].write_bytes(raw)
    return dict(hash=fingerprint(index),layout_hash=book.version,verified=True,
                crosscheck={k:v for k,v in check.items() if k!='objects'},
                status='review_only',pages=len(records),dimensions=len(dims),entities=len(rows),
                files={k:digest(p) for k,p in files.items()},folder=folder.name)


def paths(s):
    key=s.last_dwg_report['drawing_atlas']['folder']
    if not re.fullmatch('atlas-[a-f0-9]{32}',key):
        raise ValueError('图册目录无效')
    folder=Path(s.last_verified_dwg).parent/key
    return {k:folder/v for k,v in FILES.items()}


def export(s,measured,report):
    index=s.director['drawing_atlas']
    if measured.dwg_layout_hash!=index['layout_hash'] or measured.insunits!=4:
        raise ValueError('工作图与工程图册版本或单位不一致')
    folder=Path(measured.file_path).resolve().parent/('atlas-'+uuid4().hex)
    report['drawing_atlas']=publish(s.locked_layout,folder,index,revision=s.revision)
    report['drawing_scope'].append('室内工程图册 · 校审稿')
    for item in index['diagnostics']:
        report['pending_verify'].append(dict(parameter=item['kind'],reason=item['reason'],confirm_owner='工程图册'))


def guard(s,final):
    plan=s.director or {}
    intent=plan.get('drawing_atlas')
    stamp=(plan.get('decision') or {}).get('atlas_hash')
    if not stamp and not intent:
        return
    if (not intent or fingerprint(intent)!=stamp or intent.get('layout_hash')!=s.locked_layout_hash
            or intent['candidate']!=s.locked_layout['meta']['candidate_id'] or not requested(s.brief)):
        raise ValueError('图册范围或版本与当前草图不符')
    if final:
        result=(s.last_dwg_report or {}).get('drawing_atlas') or {}
        if (not result.get('verified') or result.get('hash')!=stamp
                or result.get('pages')!=len(intent['sheets']) or result.get('layout_hash')!=s.locked_layout_hash
                or result.get('dimensions')!=intent['dimensions'] or result.get('entities')!=intent['entities']
                or set(result.get('files',{}))!=set(FILES) or not s.last_verified_dwg):
            raise ValueError('本版图册缺少完整的 DWG 和 PDF 回读记录')
        if 'crosscheck' in intent and result.get('crosscheck')!={k:v for k,v in intent['crosscheck'].items() if k!='objects'}:
            raise ValueError('图册交叉核对记录不一致')
        for k,path in paths(s).items():
            if not path.is_file() or digest(path)!=result['files'][k]:
                raise ValueError('图册文件缺失或已变化，请重新出图')
