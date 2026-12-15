"""Local shared reading shelf. Only explicitly provisioned manuals enter this index."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
DROP = ROOT / '知识库投递'
DB = ROOT / 'research-data' / 'manuals.sqlite3'
CORE = ROOT / '室内设计助理知识库.md'
PARSER = 'source-v1'
EXTENSIONS = {'.pdf','.md','.docx','.txt'}
VERSION = re.compile(r'(?:[\s_.-]*[（(【[]?(?:v(?:er(?:sion)?)?\.?\s*|第|版本\s*)?(\d{1,4}(?:\.\d+){0,3})\s*(?:年版|版)?[)）】\]]?)$', re.I)
MAX_BYTES = 64 * 1024 * 1024


def key(text):
    return sha256(text.encode('utf-8')).hexdigest()


def normalized(text):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',text)).casefold()


def version_of(path):
    """Only a marked version or a separated edition year indicates supersession."""
    stem=unicodedata.normalize('NFKC',path.stem).strip()
    m=VERSION.search(stem)
    if m and m.start()>0 and (re.search(r'版本|第|版|[vV]',m[0]) or
                              re.fullmatch(r'[\s_-]+(?:19|20)\d\d',m[0])):
        return normalized(stem[:m.start()]),tuple(map(int,m[1].split('.')))
    return normalized(stem),()


def connect(path):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=6)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sources(sha TEXT PRIMARY KEY,parser TEXT,document TEXT);
    CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY, payload TEXT, stamp TEXT, embedding BLOB);
    """)
    return db


def _read(db,path,cache):
    from .source_reader import read_source
    if path.stat().st_size>MAX_BYTES:
        raise ValueError('文件过大')
    fingerprint=sha256(path.read_bytes()).hexdigest()
    if fingerprint not in cache:
        match=db.execute('SELECT document FROM sources WHERE sha=? AND parser=?',
                         (fingerprint,PARSER)).fetchone()
        if match:
            doc=json.loads(match[0])
        else:
            doc=read_source(path)
            if sha256(path.read_bytes()).hexdigest()!=fingerprint:
                raise ValueError('正在写入')
        cache[fingerprint]=doc
    return fingerprint,cache[fingerprint]


def _ranges():
    lines=CORE.read_text(encoding='utf-8-sig').splitlines()
    def at(section):
        return next((i for i,v in enumerate(lines,1) if v.startswith(section)),len(lines)+1)
    return [(at('### 三、开图前'),at('### 七、可直接复制')),
            (at('## 附录 A'),at('#### 给制图人员的使用示例'))]


def _paths(folder,core):
    if core and CORE.is_file():
        yield CORE
    if not folder.is_dir():
        return
    for path in sorted(folder.iterdir(),key=lambda p:p.name.casefold()):
        if path.name.startswith(('.','~$')) or path.name.casefold()=='readme.md':
            continue
        if path.suffix.lower() not in EXTENSIONS:
            continue
        if path.is_symlink() or not path.is_file() or path.resolve().parent!=folder.resolve():
            continue
        yield path


def collect(db,folder,core,roles_for):
    groups=defaultdict(list)
    cache={}
    warnings=[]
    status=dict(files=0,duplicate_files=0,duplicate_chunks=0,superseded=0,conflicts=0,warnings=warnings)
    for path in _paths(Path(folder),core):
        family,version=version_of(path)
        if path==CORE:
            family='__built_in__'
        try:
            digest,doc=_read(db,path,cache)
            groups[family].append((version,path,digest,doc))
            for warning in doc.get('warnings',[])[:4]:
                warnings.append(f'{path.name} · {warning}')
        except Exception as exc:
            # Do not fall back silently to a superseded document if a newer file breaks.
            message=str(exc) if isinstance(exc,ValueError) and ('OCR' in str(exc) or '加密' in str(exc)) else type(exc).__name__
            warnings.append(f'{path.name} 未能读取（{message}），该版本不可用。')
            groups[family].append((version,path,None,None))

    active={}
    ranges=_ranges() if core and CORE.exists() else []
    for family,versions in groups.items():
        explicit={v for v,_,_,_ in versions if v}
        if explicit and any(not row[0] for row in versions) and len({r[2] for r in versions})>1:
            warnings.append(f'{family} 同时有未标版本和带版本资料，无法确认现行版本，已暂停引用这一组。')
            status['conflicts']+=1
            continue
        newest=max(r[0] for r in versions)
        current=[r for r in versions if r[0]==newest]
        status['superseded']+=len(versions)-len(current)
        if len({r[2] for r in current})>1:
            status['conflicts']+=1
            warnings.append(f'{family} 同版本存在不同文件，已暂停引用这一组。')
            continue
        version,path,digest,doc=current[0]
        if not doc or not doc.get('chunks'):
            warnings.append(f'{path.name} 无可索引文字。旧版不会自动替代。')
            continue
        status['duplicate_files']+=len(current)-1
        if digest in active:
            status['duplicate_files']+=1
            continue
        active[digest]=(path,doc,version)
    status['files']=len(active)
    chunks={}
    for digest,(path,doc,version) in active.items():
        for c in doc['chunks']:
            if path==CORE and not any(a<=(c.get('line') or 0)<b for a,b in ranges):
                continue
            text=c['text'].strip()
            if len(text)<4:
                continue
            heading=c.get('heading') or ''
            cond=c.get('condition') or ''
            ident='D'+key(normalized(heading+'|'+text+'|'+cond))[:16]
            origin=dict(source=path.name,page=c.get('page'),line=c.get('line'),sha256=digest)
            if ident in chunks:
                status['duplicate_chunks']+=1
                chunks[ident]['also'].append(origin)
                continue
            chunks[ident]=dict(id=ident,**origin,also=[],title=doc['title'] or path.stem,kind=doc['kind'],
                               heading=heading,text=text,condition=cond,dimensions=c.get('dimensions',[]),
                               roles=roles_for(heading+' '+text),version='.'.join(map(str,version)),
                               policy='仅作初排和复核线索，尺寸、适用地区和版本按原件与现场另核。')
    _filter_conflicts(chunks,status)
    status['indexed']=len(chunks)
    return cache,chunks,status


def _filter_conflicts(chunks,status):
    # Only compare explicit quantities under the same object, operator and context.
    facts=defaultdict(lambda:defaultdict(set))
    for ident,c in chunks.items():
        if not c['dimensions']:
            continue
        for part in re.split('[。；;\n]',unicodedata.normalize('NFKC',c['text'])):
            m=re.fullmatch(r'\s*([\u4e00-\u9fffA-Za-z]{2,32}?)\s*([:为=]|不小于|不少于|不得小于|不大于|不得大于|建议|宜|应为)?\s*(\d{1,5}(?:\.\d+)?)\s*(mm|毫米|cm|厘米|m|米)\s*',part,re.I)
            if not m:
                continue
            subject,rel,value,unit=m.groups()
            if len(subject)<3:
                subject=c['heading']+subject
            factor={'mm':1,'毫米':1,'cm':10,'厘米':10,'m':1000,'米':1000}[unit.lower()]
            rel='' if rel in (None,':','=','为') else rel
            facts[normalized(subject+rel)][round(float(value)*factor,4)].add(ident)
    blocked=set()
    for label,variants in facts.items():
        if len(variants)<2:
            continue
        affected=set.union(*variants.values())
        sources=sorted({chunks[k]['source'] for k in affected})
        status['conflicts']+=1
        status['warnings'].append(f'{label} 出现不同数值，已暂停引用相关片段。请对照 '+ '、'.join(sources[:4]))
        blocked.update(affected)
    for k in blocked:
        del chunks[k]


def vector_text(row):
    return row['heading']+' '+row['text']+' '+row['condition']


def synchronize(db,folder,core,roles_for,dense):
    """Read a complete source snapshot, then replace searchable rows in one transaction."""
    from . import semantic
    cache,chunks,status=collect(db,folder,core,roles_for)
    prev={i:(s,e) for i,s,e in db.execute('SELECT id,stamp,embedding FROM chunks')}
    stamps={i:key(semantic.VERSION+vector_text(c)) for i,c in chunks.items()}
    vectors={}
    status.update(mode='lexical',updated=0)
    if dense and chunks:
        try:
            import numpy as np
            for i,(stamp,blob) in prev.items():
                if stamps.get(i)==stamp and blob and len(blob)==semantic.DIM*4:
                    vector=np.frombuffer(blob,dtype='<f4')
                    if abs(float(np.linalg.norm(vector))-1)<.001:
                        vectors[i]=blob
            missing=[k for k in chunks if k not in vectors]
            # Release the inference lock between short batches of pages.
            for start in range(0,len(missing),12):
                batch=missing[start:start+12]
                with semantic._LOCK:
                    encoded=semantic.encode([vector_text(chunks[k]) for k in batch])
                vectors.update({k:vec.tobytes() for k,vec in zip(batch,encoded)})
            status.update(mode='hybrid',updated=len(missing))
        except Exception as exc:
            status['warnings'].append(f'语义索引不可用，暂按词项检索（{type(exc).__name__}）。')
    with db:
        old={k for k, in db.execute('SELECT sha FROM sources')}
        db.executemany('DELETE FROM sources WHERE sha=?',[(i,) for i in old-cache.keys()])
        db.executemany('DELETE FROM chunks WHERE id=?',[(i,) for i in prev.keys()-chunks.keys()])
        db.executemany("""INSERT INTO sources VALUES(?,?,?) ON CONFLICT(sha)
                    DO UPDATE SET parser=excluded.parser,document=excluded.document
                    WHERE sources.parser!=excluded.parser""",
                    [(k,PARSER,json.dumps(doc,ensure_ascii=False)) for k,doc in cache.items()])
        for i,row in chunks.items():
            last,blob=prev.get(i,(None,None))
            data=vectors.get(i,blob if last==stamps[i] else None)
            db.execute("""INSERT INTO chunks VALUES(?,?,?,?) ON CONFLICT(id)
                       DO UPDATE SET payload=excluded.payload, stamp=excluded.stamp, embedding=excluded.embedding
                       WHERE chunks.stamp!=excluded.stamp OR chunks.payload!=excluded.payload
                       OR chunks.embedding IS NOT excluded.embedding""",
                       (i,json.dumps(row,ensure_ascii=False),stamps[i],data))
    return status,chunks,vectors
