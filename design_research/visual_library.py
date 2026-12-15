"""Local visual design precedents, independent of geometric validation and project storage."""
import base64
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import threading

from . import visual_clip as clip_model
from .manual_index import DROP, ROOT
from .library import features
from .room_counts import counts

FOLDER=DROP/'图片案例'
DB=ROOT/'research-data'/'visual-library.sqlite3'
POLICY='只供研究空间关系与视觉做法。不能据图确定尺寸、承重、管位、材料性能或直接采用节点。'
_LOCK=threading.RLock()
CHECKS={
    '平面图':('对比公共空间、卧区与厨卫的相邻关系。','回到本案核对门窗、房间数量、结构和实际通行路径。'),
    '效果图':('比较画面中的明暗层次、主色与家具围合。','按本案实测窗位、视点及尺度复核，不从透视估算净距。'),
    '施工节点':('观察构造分层与收口的表达顺序。','复核节点索引、基层、材料、荷载条件及专业确认记录。'),
    '柜体设计':('比较柜体的分格比例、收纳分区和门板关系。','按实测尺寸、板厚、五金和开门范围另行验算。'),
    '材料搭配':('对照底色、纹理方向与点缀色比例。','按现场光照、实物小样、铺设方向和产品参数复核。'),
    '其他':('对照图面可见的设计关系。','核对资料来源、适用场景及其与任务的关系。')
}


def _connect(path):
    path=Path(path)
    path.parent.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(path,timeout=8)
    db.execute("""CREATE TABLE IF NOT EXISTS images (
        id TEXT PRIMARY KEY, pixels TEXT NOT NULL, metadata TEXT NOT NULL,
        version TEXT, embedding BLOB)""")
    return db


def _public_plans():
    """A fixed, query-independent sample from the local ResPlan index."""
    from PIL import Image
    from .plan_search import INDEX, _preview, _observations, _lesson
    with closing(sqlite3.connect(INDEX.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        rows=db.execute("""SELECT id,beds,baths,ratio,preview FROM plans
           WHERE id IN (SELECT id FROM (SELECT id,row_number() OVER (
           PARTITION BY beds,baths ORDER BY id) AS pos FROM plans
           WHERE beds BETWEEN 1 AND 4 AND baths BETWEEN 1 AND 2)
           WHERE pos<=3) OR (beds=3 AND baths=1) ORDER BY id""").fetchall()
    for key,beds,baths,ratio,blob in rows:
        png,plane=_preview(blob,ratio,0)
        with Image.open(BytesIO(base64.b64decode(png))) as raw:
            rgb=raw.convert('RGB')
        buf=BytesIO()
        rgb.save(buf,format='JPEG',quality=89)
        yield dict(image=rgb,pixels_hash=sha256(rgb.tobytes()).hexdigest(),
                   preview=base64.b64encode(buf.getvalue()).decode('ascii'),
                   title=f'RP-{key} · {beds} 卧 {baths} 卫',source='ResPlan 作者团队 · CC BY 4.0 · 分区重绘',
                   public_id=f'RP-{key}',beds=beds,baths=baths,category='平面图',
                   tags=[f'{beds}卧',f'{baths}卫'],lesson=_observations(plane),check=_lesson(plane,None))


def _valid(blob):
    if not isinstance(blob,bytes) or len(blob)!=clip_model.DIM*4:
        return False
    import numpy as np
    return abs(float(np.linalg.norm(np.frombuffer(blob,dtype='<f4')))-1)<.001


def _sync(db,folder,include_public,clip):
    from . import visual_source as source
    saved={};vectors={};catalog={};pending=[];old=set()
    status=dict(files=0,public=0,duplicates=0,warnings=[],indexed=0,updated=0,mode='lexical',model='')
    for id_,pix,data,ver,blob in db.execute('SELECT id,pixels,metadata,version,embedding FROM images'):
        old.add(id_)
        if ver==clip_model.VERSION and _valid(blob):
            vectors[id_]=blob
        try:
            row=json.loads(data)
            if row.get('fingerprint') and id_ in vectors:
                saved[(row['fingerprint'],row['label_key'])]=row
        except (TypeError,KeyError,ValueError,AttributeError):
            pass
    def flush():
        if not pending:
            return
        try:
            values=clip_model.embed(images=[image for _,image in pending])[1]
            for (id_,_),v in zip(pending,values):
                vectors[id_]=v.tobytes()
            status['updated']+=len(pending)
        except Exception as exc:
            status['warnings'].append('图文编码不可用，改用本地标签。'+type(exc).__name__)
            status['failed']=True
        finally:
            pending.clear()

    def add(row):
        img=row.pop('image',None)
        row.pop('sha256',None)
        ident='V'+row['pixels_hash'][:20]
        if ident in catalog:
            status['duplicates']+=1
            return
        row['id']=ident
        catalog[ident]=row
        if clip and not status.get('failed') and ident not in vectors:
            pending.append((ident,img))
            if len(pending)>=6:
                flush()

    for path in source.iter_paths(folder):
        status['files']+=1
        try:
            fingerprint=source.fingerprint(path)
            label_key=sha256(str(path.relative_to(folder)).encode('utf8')).hexdigest()
            item=saved.get((fingerprint,label_key))
            if not item:
                item=source.read(path)
                item.update(fingerprint=fingerprint,label_key=label_key)
            add(item)
        except (ValueError,OSError) as exc:
            status['warnings'].append(f'共享图片第 {status["files"]} 项或同名说明无法读取（{type(exc).__name__}）。')
    if include_public:
        try:
            for row in _public_plans():
                add(row)
                status['public']+=1
        except (OSError,sqlite3.Error,ValueError,ImportError):
            status['warnings'].append('公开户型简图不可用，仍可查共享图片。')
    if not status.pop('failed',False):
        flush()
    with db:
        db.executemany('DELETE FROM images WHERE id=?',[(k,) for k in old-catalog.keys()])
        for k,row in catalog.items():
            db.execute("""INSERT INTO images VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                metadata=excluded.metadata,version=excluded.version,embedding=excluded.embedding
                WHERE images.metadata!=excluded.metadata OR images.version!=excluded.version
                OR images.embedding IS NOT excluded.embedding""",
                (k,row['pixels_hash'],json.dumps(row,ensure_ascii=False,sort_keys=True),
                 clip_model.VERSION,vectors.get(k)))
    status['indexed']=len(catalog)
    if clip and catalog and all(k in vectors for k in catalog):
        status.update(mode='clip',model=clip_model.MODEL)
    status.pop('failed',None)
    return catalog,vectors,status


def _compare(query, image, rows, vectors, status):
    """Query pixels stay in memory. Never persist the embedding or text of a query."""
    from . import visual_source
    picture=None
    if image is not None:
        try:
            picture=visual_source.read_query(Path(image))
        except (OSError,ValueError,TypeError):
            status['warnings'].append('本次参考图无法解码，保留文字查询。')
    if picture:
        rows={k:v for k,v in rows.items() if v['pixels_hash']!=picture['pixels_hash']}
    if not rows or not (picture or query):
        return {},{},rows
    if status['mode']!='clip':
        return {},{},rows
    try:
        import numpy as np
        vt,vi=clip_model.embed(texts=[query] if query else [],images=[picture['image']] if picture else [])
        mat=np.stack([np.frombuffer(vectors[k],dtype='<f4') for k in rows])
        def sim(v):
            return dict(zip(rows,map(float,np.clip(mat@v[0],-1.,1.)))) if len(v) else {}
        return sim(vt),sim(vi),rows
    except Exception as exc:
        status.update(mode='lexical',model='')
        status['warnings'].append('本地图文模型不可用，仅用案例标题与标签。'+type(exc).__name__)
        return {},{},rows


def _result(row,via,score):
    item={k:row[k] for k in ('id','title','category','source','tags','preview','lesson','check')}
    lesson,check=CHECKS.get(item['category'],CHECKS['其他'])
    if not item['lesson']:
        item['lesson']=lesson
    if not item['check']:
        item['check']=check
    if row.get('public_id'):
        item.update(public_id=row['public_id'])
    item.update(policy=POLICY,via=via,score=round(score,4))
    return item


def _eligible(rows,query,category,plans):
    requested=counts(query)
    allowed=None
    if plans is not None:
        allowed={p['id'] for p in plans.get('items',[]) if
                 not p.get('differences') and p.get('kind')!='fallback'}
    for k,r in rows.items():
        if category and category!=r['category']:
            continue
        if r.get('public_id') and allowed is not None and r['public_id'] not in allowed:
            continue
        if r['category']=='平面图':
            found=({a:r[a] for a in ('beds','baths')} if r.get('public_id') else
                   counts(' '.join([r['title'],*r['tags']])))
            if any(a in found and n!=found[a] for a,n in requested.items()):
                continue
        yield k,r


def lookup(query='',*,image=None,folder=FOLDER,db_path=DB,limit=3,category=None,
           clip=True,include_public=None,plans=None,scopes=None):
    if not 1<=limit<=30 or (category and category not in CHECKS):
        raise ValueError('请检查分类和返回数量')
    folder=Path(folder)
    if include_public is None:
        include_public=folder.resolve()==FOLDER.resolve()
    query=query.strip()[:4096]
    with _LOCK,closing(_connect(db_path)) as db:
        rows,vectors,status=_sync(db,folder,include_public,clip)
    rows=dict(_eligible(rows,query,category,plans))
    if scopes:
        rows={k:r for k,r in rows.items() if r['category'] in scopes}
        for scope in scopes:
            if not any(c['category']==scope for c in rows.values()):
                status['warnings'].append(f'本轮没有可用的{scope}参考，未用其他类别补位。')
    text,picture,rows=_compare(query,image,rows,vectors,status)
    words=features(query,[])
    ranking=[]
    for k,row in rows.items():
        desc=' '.join([row['title'],*row['tags'],row['category']])
        terms=features(desc,[])
        matches=set(terms)&words.keys()
        lex=min(1.,len(matches)/max(1,len(words)))
        if not matches and not (picture or text):
            continue
        if picture and text:
            s=.58*picture[k]+.42*text[k]
            via='图文匹配'
        elif picture:
            s=picture[k]
            via='以图找图'
        elif text:
            s=text[k]
            via='文字找图'
        else:
            s=lex
            via='标签匹配'
        ranking.append((s+(.035*lex if via!='标签匹配' else 0),_result(row,via,s)))
    ranking.sort(key=lambda r:-r[0])
    if scopes and len(scopes)>1:
        first=[next((r for r in ranking if r[1]['category']==g),None) for g in scopes]
        ranking=[r for r in first if r]+[r for r in ranking if r not in first]
    status['items']=[row for _,row in ranking[:limit]]
    return status


# Map explicit visual requests to a scope. A plan scan is not a room photo.
TOPICS={
    '施工节点':r'施工节点|构造详图|收口节点|节点大样|节点图',
    '柜体设计':r'柜体|吊柜|橱柜|衣柜|鞋柜|柜门|定制柜|柜内|厨房收纳',
    '材料搭配':r'材质|色板|色彩|面料|软装|材料搭配|配色|色调|饰面',
    '效果图':r'效果图|实景|意向图|室内风格|起居氛围|卧室风格|客厅风格|参考照片|渲染'
}


def project_lookup(query,image,plans,**opts):
    groups=[]
    for cat,pattern in TOPICS.items():
        if any(not re.search('不要|不用|不看|取消|不做|无需',part[:m.start()])
               for part in re.split('[，,。；;]',query) if (m:=re.search(pattern,part))):
            groups.append(cat)
    if not groups:
        groups=['平面图']
    if opts.get('category'):
        groups=[opts.pop('category')]
    result=lookup(query,image=image if groups==['平面图'] else None,
                  category=groups[0] if len(groups)==1 else None,plans=plans,scopes=groups,**opts)
    return result


LABELS=set('客厅 卧室 儿童房 厨房 餐厅 采光 窗边 浅色 纱帘 地柜 吊柜 台面 橱柜 木色 深木色 灯光 玻璃门 灰色 黄色 米色 圆镜 软装 餐桌 庭院 绿植 结构 玄关 轻奢 衣柜 沙发 木材 大理石 瓷砖 收口 柜体 金属'.split())


def for_model(report):
    """Only curated topics and review templates, never pixels, paths or free captions."""
    rows=[]
    for item in report.get('items',[]):
        cat=item.get('category')
        if cat not in CHECKS or not re.fullmatch(r'V[a-f0-9]{20}',item.get('id','')):
            continue
        lesson,check=CHECKS[cat]
        row=dict(id=item['id'],category=cat,topics=[x for x in item['tags'] if x in LABELS],
                 lesson=lesson,check=check,policy=POLICY)
        if re.fullmatch(r'RP-\d{1,7}',item.get('public_id','')):
            row['plan_id']=item['public_id']
        rows.append(row)
    return rows


def report_html(groups):
    """Portable local inspection. Deliberately do not embed the private query image."""
    from html import escape as h
    blocks=[]
    for title,report in groups:
        cards=[]
        for c in report['items']:
            preview=c['preview']
            if not re.fullmatch(r'/9j/[A-Za-z0-9+/=]+',preview):
                continue
            cards.append(f"""<article>
              <img alt="{h(c['category'])}" src="data:image/jpeg;base64,{preview}">
              <div><small>{h(c['category'])}　/　{h(c['via'])}</small><h3>{h(c['title'])}</h3>
              <p>{h(c['lesson'])}</p><p class="check">{h(c['check'])}</p>
              <small>{h(c['source'])}</small></div></article>""")
        notices=' '.join(report.get('warnings',[]))
        blocks.append(f"""<section><h2>{h(title)}</h2>
           <p>{h(report.get('model') or '本地标签检索')}　·　索引 {int(report['indexed'])} 张　·　返回 {len(cards)} 张</p>
           {('<p class="check">'+h(notices)+'</p>') if notices else ''}
           <div class="grid">{''.join(cards) or '未找到匹配案例。'}</div></section>""")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';img-src data:">
    <title>室内设计助理 · 图片参考</title><style>
    *{box-sizing:border-box}body{background:#f4f4ee;color:#153d39;font:16px/1.65 system-ui,"Microsoft Yahei",sans-serif;margin:0}
    main{max-width:1210px;margin:auto;padding:clamp(16px,4vw,52px)}
    header{padding:clamp(20px,4vw,40px);background:#103d39;color:#fff;border-radius:16px}
    h1{font-size:clamp(26px,4vw,42px);margin:3px 0 10px}h2{margin:32px 0 6px;font-size:22px}
    header small{color:#edca9b}small{color:#52716d;font-size:13px}h3{font-size:18px;margin:6px 0}
    .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(316px,100%),1fr));gap:18px}
    p{margin:4px 0 12px}article{border:1px solid #d8e1db;background:white;border-radius:13px;overflow:hidden}
    article div{padding:16px}img{display:block;width:100%;height:220px;object-fit:contain;background:#eeeae0}
    .check{padding-left:10px;border-left:3px solid #c29957;color:#774f14}
    footer{margin-top:30px;padding-top:18px;border-top:1px solid #adbfb9}a{color:#15564d}
    h2,p,article{overflow-wrap:anywhere}@media print{article{break-inside:avoid}}
    </style><main><header><small>室内设计助理　/　视觉资料</small><h1>设计图片参考</h1>
    <p>""" +h(POLICY)+ """</p></header>""" + ''.join(blocks) + """
    <footer>公开分区参考来自 <a href="https://github.com/m-agour/ResPlan">ResPlan 作者团队</a>，
    依照 <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> 归一化并重绘。
    公开实拍的作者与出处见图库来源清单。报告内含缩略图，请按原资料的共享范围保管。</footer></main></html>"""


def main():
    import argparse
    parser=argparse.ArgumentParser(description='本地设计图片检索')
    parser.add_argument('query',nargs='?',default='')
    parser.add_argument('--image',type=Path)
    parser.add_argument('--category',choices=tuple(CHECKS))
    parser.add_argument('--html',type=Path)
    parser.add_argument('--limit',type=int,default=3)
    args=parser.parse_args()
    report=lookup(args.query,image=args.image,category=args.category,limit=args.limit)
    if args.html:
        if args.html.suffix.lower()!='.html':
            parser.error('输出文件请使用 .html 扩展名')
        args.html.write_text(report_html([(args.query or '参考图检索',report)]),encoding='utf8')
    for item in report['items']:
        item.pop('preview',None)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
