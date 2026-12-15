"""Read-only logical preflight of a drawing register, never a DWG or PDF sign-off."""
from collections import Counter, defaultdict
import re

# Bind by drawing purpose. A project's sheet number need not equal a knowledge card id.
PURPOSES = (
    ('台盆柜横向剖面与接口|台盆柜剖面条件与接口', 'D-08 D-06 S-03 D-39'),
    ('门槛两侧完成面与铺装剖面', 'D-33 D-11 F-03 D-38'),
    ('墙地交接分层剖面', 'D-31 D-05 G-16'),
    ('目录|封面|住宅室内工程图册', 'G-01 G-02 G-03'),
    ('设计说明|制图依据', 'G-02 G-03 G-04'), ('专项复核清单', 'G-02 G-07 S-06'),
    ('专业详图关联索引', 'G-05 D-01 G-07'),
    ('拆改平面', 'A-02 A-03 A-04 G-10'),
    ('门窗与洞口表', 'S-01 A-04'), ('门窗与洞口定位', 'A-04 S-01 EL-07'),
    ('门扇与墙垛交接平剖|窗边墙体交接平剖', 'D-03 A-04 D-09 G-13'),
    ('墙地砖转角放样', 'EL-05 F-04 F-01 D-04'),
    ('台盆定位与接口复核', 'D-08 W-01 W-02 W-03 EL-04'),
    ('原始结构|原始测量', 'A-01 G-04 G-17 P-05'), ('家具布置', 'P-01 P-02 P-05'),
    ('平面尺寸定位', 'P-02 G-04 G-13 G-14'), ('立面索引', 'EL-01 G-05 EL-06'),
    ('地面铺装', 'F-01 F-03 F-04 G-15'), ('天花布置', 'C-01 C-02 C-03 C-04'),
    ('床柜净距|床尾净距', 'D-10 D-09 G-13 P-01'),
    ('灯具与控制关系|灯位与控制表', 'E-02 E-01 S-04'),
    ('电源与弱电服务关系|电气点位与设备表', 'E-03 E-04 S-06'),
    ('开关与插座墙面定位|开关插座平面', 'E-02 E-03 E-04 EL-06'),
    ('设备给排水接口|用水设备与接口表', 'W-01 W-02 W-03 S-03'),
    ('地面排版统计', 'F-01 F-04 S-02'), ('顶面分区表', 'C-01 C-02 C-03'),
    ('照明与开关', 'E-01 E-02 S-04'), ('插座与弱电', 'E-03 E-04'),
    ('给排水与设备', 'W-01 W-02 W-03 W-04'),
    ('家具与设备明细', 'S-06 S-05 P-01'), ('地面饰面排版统计', 'S-02 F-01'),
    ('专业点位对照表', 'S-06 E-03 W-01'),
    ('厨房.*面放大定位图', 'EL-03 EL-05 EL-06 P-03'),
    ('(公卫|主卫|卫生间|卫浴).*面放大定位图', 'EL-04 EL-05 EL-06 P-04'),
    ('面放大定位图', 'EL-05 EL-06 EL-07 S-06'),
    ('厨房立面', 'EL-03 EL-05'),
    ('(公卫|主卫|卫生间|卫浴).*立面', 'EL-04 EL-05'),
    ('立面展开', 'EL-02 EL-05 EL-06 EL-07'), ('厨房设备放大', 'P-03 EL-03 S-06'),
    ('(公卫|主卫|卫生间).*设备放大', 'P-04 W-01 D-08'),
    ('设备放大', 'S-06 W-01 P-02'), ('柜体剖立面', 'D-06 D-07 S-05'),
)


def cards_for_title(title):
    return next((keys.split() for pattern, keys in PURPOSES if re.search(pattern,title)), [])


def review_pages(pages):
    """Bridge from the CAD engine's in-memory Book.pages to a per-sheet review list."""
    from .atlas import read_book
    cards = {c['id']:c for c in read_book()[0]}
    result = []
    for p in pages:
        ids = cards_for_title(p.title)
        result.append(dict(sheet=p.number, title=p.title, cards=ids,
                           checks=[dict(id=k, checks=cards[k]['checks'], stop=cards[k]['stop']) for k in ids],
                           pending='' if ids else '此图种未配置专用校核卡。'))
    return result


def affected(sheets, changed):
    """Trace shared object ids, dependencies and forward references, even in cycles."""
    users = defaultdict(set)
    dirty = set()
    for row in sheets:
        key = row['id']
        if set(row.get('objects', [])) & set(changed):
            dirty.add(key)
        for dep in row.get('depends', []):
            users[dep].add(key)
        for ref in row.get('refs', []):
            users[ref['sheet']].add(key)
    queue = list(dirty)
    while queue:
        for follow in users[queue.pop()] - dirty:
            dirty.add(follow)
            queue.append(follow)
    return sorted(dirty)


def _usable(row):
    return str(row.get('status') or '').strip().casefold() in {
        'ready', 'current', 'issued', 'approved', '有效', '已发布', '已签发', '待终审', '已复核'}


def _location(row, field):
    def name(val):
        return val.strip().casefold().replace('\\','/') if isinstance(val,str) else ''
    position = row.get(field)
    if field == 'page':
        position = position if type(position) is int and position > 0 else None
    else:
        position = name(position)
    return name(row.get('file')), position


def audit(manifest):
    sheets = manifest['sheets']
    issues = []

    def flag(code, sheet, note, card='G-01'):
        issues.append(dict(code=code, sheet=sheet, note=note, card=card))

    by_id = {s['id']:s for s in sheets}
    expected = manifest.get('required', [])
    if not expected:
        flag('scope', '', '缺少委托应交图号，无法核覆盖。')
    for key in sorted(set(expected) - by_id.keys()):
        flag('missing_sheet', key, '应交图未登记。')
    for key,n in Counter(s['id'] for s in sheets).items():
        if not key or n > 1:
            flag('duplicate', key, '图号为空或重复。')

    for s in sheets:
        key = s['id']
        for k in ('title','revision','format','scale'):
            if not str(s.get(k) or '').strip():
                flag('metadata', key, '缺图签字段 '+k, 'G-03')
        if not _usable(s):
            flag('status', key, '图纸状态缺失、未知或未通过复核。', 'G-07')
        for note in s.get('pending', []):
            flag('basis', key, note, 'G-04')
        for dep in s.get('depends', []):
            if dep not in by_id:
                flag('dependency', key, '缺上游图 '+dep, 'G-07')
        for view_id, n in Counter(s.get('views', [])).items():
            if n > 1 or not view_id:
                flag('duplicate_view', key, '视图号为空或重复 '+str(view_id), 'G-05')
        for r in s.get('refs', []):
            target = by_id.get(r['sheet'])
            if (not target or not r.get('view') or r['view'] not in target.get('views', [])
                    or not _usable(target)):
                flag('reference', key, f"找不到可用的 {r['sheet']} / {r.get('view','')}。", 'G-05')
            elif r.get('revision') and target.get('revision') != r['revision']:
                flag('old_reference', key, '引用旧版 '+r['sheet'], 'G-07')
        for code in s.get('materials', []):
            if code not in manifest.get('materials', []):
                flag('material', key, '材料表未登记 '+code, 'S-02')

    for media, field in [('pdf','page'), ('dwg','layout')]:
        outputs = manifest.get(media, [])
        counts = Counter(o['id'] for o in outputs)
        locations = Counter(_location(o,field) for o in outputs)
        for key in sorted(by_id.keys() | counts.keys()):
            if key not in by_id or counts[key] != 1:
                flag('coverage', key, f'{media} 成果与目录无法一一对应。', 'G-08')
        for row in outputs:
            key = row['id']
            place = _location(row,field)
            if not all(place) or locations[place] != 1:
                flag('location', key, f'{media} 文件及{field}缺失或重用。', 'G-08')
            if key in by_id:
                for attr in ('revision','title','format','scale'):
                    if by_id[key].get(attr) != row.get(attr):
                        flag('mismatch', key, f'{media} 回读的 {attr} 与目录不符。', 'G-08')
    dirty = affected(sheets, manifest.get('changed', []))
    for key in dirty:
        flag('changed', key, '变更对象影响此页，需更新并复验。', 'G-07')
    return dict(count=len(sheets), consistent=not issues, issues=issues, affected=dirty,
                scope='仅检查提供的目录和回读记录之间的关系，未打开源图、校核实际几何或授权签发。')



def review_pdf(path, pages, version):
    """Check the project A3 template against Book, without modifying the PDF or frozen layout."""
    import pymupdf
    mapped = review_pages(pages)
    errors, seen = [], []
    targets, drawings = {}, {}
    # EL-00 and its continuation sheets index room elevations, not EL-D detail pages.
    # Keep the room assignment so that two rows with swapped destinations cannot pass.
    def label(s):
        return ' '.join(s.split())

    with pymupdf.open(path) as doc:
        if len(doc) != len(pages):
            errors.append('实际页数与目录不符。')
        for i, page in enumerate(doc):
            lines = [s.strip() for s in page.get_text().splitlines() if s.strip()]
            if len(lines) < 6:
                errors.append(f'第 {i+1} 页缺少可读取的图签。')
                continue
            key = lines[0]
            seen.append(key)
            if i >= len(pages) or pages[i].number != key or label(pages[i].title) != label(lines[1]):
                errors.append(f'第 {i+1} 页图号、图名或顺序与模型不符。')
            else:
                expected = 'NTS' if pages[i].scale == 1 else '1:'+str(pages[i].scale)
                if re.sub(r'\s', '', lines[3]) != expected + '/A3':
                    errors.append(key + ' 图签比例或图幅不符。')
            if not lines[5].endswith(version[7:19]) or '版本' not in lines[5]:
                errors.append(key + ' 版本不符。')
            if re.fullmatch(r'EL-00(?:-\d+)?', key):
                try:
                    start = lines.index('分区与展开页', 6) + 1
                    end = lines.index('字母对应展开面。', start)
                except ValueError:
                    errors.append(key + ' 缺少分区与展开页索引表。')
                    continue
                table = lines[start+3:end]
                if lines[start:start+3] != ['编号','分区','图号'] or not table or len(table)%3:
                    errors.append(key + ' 立面索引表缺列或缺行。')
                    continue
                for j in range(0, len(table), 3):
                    rid, room, codes = table[j:j+3]
                    for token in codes.split('/'):
                        code = token.strip()
                        if not re.fullmatch(r'EL-\d{2,}[A-Z]*', code) or code in targets:
                            errors.append(f'{key} 分区 {rid} 索引图号无效或重复 {code}。')
                            continue
                        targets[code] = (label(rid), label(room))
            elif lines[1].endswith('立面展开图'):
                rid, _, back = lines[2].partition('/')
                if not re.search(r'详\s*EL-00(?:-\d+)?\s*立面索引',back):
                    errors.append(key + ' 展开页缺少立面索引回指。')
                drawings[key] = (label(rid), label(lines[1].removesuffix('立面展开图')))
        if len(seen) != len(set(seen)):
            errors.append('有重复图号。')
        elevations = {r['sheet'] for r in mapped if r['title'].endswith('立面展开图')}
        for key in sorted((targets.keys() ^ elevations) | (targets.keys() ^ drawings.keys())):
            errors.append(key + ' 立面与索引未双向对应。')
        for key in sorted(targets.keys() & drawings.keys()):
            if targets[key] != drawings[key]:
                errors.append(key + ' 展开页分区编号或名称与立面索引不符。')
    return dict(pages=len(seen), matched=sum(bool(r['cards']) for r in mapped),
                targets=sorted(targets), errors=errors, rows=mapped,
                scope='本工作台 A3 样稿。核对页序、图签和立面页索引，图面内容、视向、实际比例及 DWG 另验。')



def bundle_names(root):
    names = ('sheet-register.json','interior-atlas.pdf','drawing.dwg','reopened.dxf')
    if not (root/names[0]).exists() and (root/'校核清单.json').is_file():
        names = ('校核清单.json','三室室内工程图册-校审稿.pdf','三室室内工程图册-校审稿.dwg','重开核对.dxf')
    return names


def review_bundle(folder):
    """Read a workbench export in place. All filenames are local constants."""
    from hashlib import sha256
    from pathlib import Path
    from types import SimpleNamespace
    import json
    root = Path(folder)
    names = bundle_names(root)
    reg = json.loads((root/names[0]).read_text(encoding='utf-8-sig'))
    pages = [SimpleNamespace(number=s['id'], title=s['title'], scale=s['scale']) for s in reg['sheets']]
    version = reg['layout_hash']
    if not pages or not re.fullmatch('sha256:[a-f0-9]{64}', version):
        raise ValueError('缺图页或有效的项目版本。')
    report = review_pdf(root/names[1], pages, version)
    from .atlas_dimensions import check_dimensions
    report['dimension_review'] = check_dimensions(reg)
    report['errors'].extend(report['dimension_review']['errors'])
    report['warnings'] = report['dimension_review']['warnings']
    for k,name in zip(('atlas_pdf','atlas_dwg','atlas_dxf'), names[1:]):
        path = root / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != reg['files'].get(k):
            report['errors'].append(name + ' 缺件或与目录摘要不同。')
    rows = reg.get('readback', [])
    dims = sum(s['dimensions'] for s in reg['sheets'])
    measurements = reg.get('measurements', [])
    ids = {m.get('id') for m in measurements}
    if dims != reg.get('dimensions') or dims != len(measurements) or len(ids)!=dims or None in ids:
        report['errors'].append('标注总数或回读标识异常。')
    if sum(s['entities'] for s in reg['sheets']) != reg.get('entities'):
        report['errors'].append('图元合计与目录不符。')
    if len(rows) != len(pages):
        report['errors'].append('缺少逐页回读记录。')
    for sheet, row in zip(reg['sheets'], rows):
        # atlas_pdf.dimension_items emits a line, two ticks, text and up to two extension lines.
        delta = row.get('entities', -1) - sheet['entities']
        count = sheet['dimensions']
        if not (4*count <= delta <= 6*count) or sum(row.get('by_kind', {}).values()) != row.get('entities'):
            report['errors'].append(sheet['id']+' 标注展开数量或分类合计异常。')
        if (sheet['id'] != row.get('sheet') or sheet['scale']!=row.get('scale')
                or sheet['title'].split()!=str(row.get('title','')).split()
                or not row.get('text_readback') or row.get('out_of_frame') or row.get('text_overlap')):
            report['errors'].append(sheet['id']+' 回读记录异常。')
    report.update(status=reg['status'], version=version, diagnostics=len(reg.get('diagnostics', [])))
    return report
