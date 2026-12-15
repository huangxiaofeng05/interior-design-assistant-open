"""Drawing knowledge for the local research route. No project data in this index."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlparse

from . import semantic as vectors

DATA = Path(__file__).with_name('atlas_data')
DB = vectors.DATA / 'atlas.sqlite3'
GROUPS = dict(G='图册总控', A='现状与改造', P='平面与定位', F='地面与铺装', C='天花与综合',
              E='电气与控制', W='给排水', M='暖通与专项', EL='立面与索引', D='剖面与节点', S='材料与设备表')
SCOPE = '室内工程绘图方法。按委托及现场条件选图，须核采用版本、地域、专业及厂家适用范围。卡号与实际图号分开管理。'


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(text):
    return sha256(text.encode('utf8')).hexdigest()


def read_book(folder=DATA):
    sources, cards = {}, {}
    for path in sorted(Path(folder).glob('*.json')):
        bundle = json.loads(path.read_text(encoding='utf-8-sig'))
        for s in bundle['sources']:
            url = urlparse(s['url'])
            if (s['id'] in sources or not all(s[k].strip() for k in ('id', 'title', 'scope'))
                    or url.scheme not in ('https', 'http') or not url.hostname):
                raise ValueError(f"来源异常 {path.name} {s['id']}")
            sources[s['id']] = s
        for c in bundle['cards']:
            key = c['id']
            g = key.split('-')[0]
            if (g not in GROUPS or key in cards or not re.fullmatch('[A-Z]+-[0-9]{2}', key)
                    or any(not c[k].strip() for k in ('title', 'when', 'stop'))
                    or any(not isinstance(c[k], list) or not c[k] or not all(x.strip() for x in c[k])
                           for k in ('keywords', 'inputs', 'steps', 'checks', 'links'))
                    or len(c['steps']) < 3 or len(c['checks']) < 2 or not c['refs']
                    or set(c['links']) - (set(GROUPS) - {g})
                    or any(r['id'] not in sources or not r['locator'].strip() for r in c['refs'])):
                raise ValueError(f'绘图卡异常 {path.name} {key}')
            cards[key] = dict(c, group=g)
    if {c['group'] for c in cards.values()} != set(GROUPS):
        raise ValueError('图组不完整')
    return sorted(cards.values(), key=lambda x: (list(GROUPS).index(x['group']), x['id'])), sources


def passage(c):
    return ' '.join([c['title'], *c['keywords'], c['when'], *c['steps'], *c['checks'], c['stop']])


def blobs(texts):
    if not texts:
        return []
    with vectors._LOCK:
        return [v.tobytes() for v in vectors.encode(texts)]


def sync(cards, sources, db_path=DB):
    """Explicit, incremental build. Swap sources and validated vectors in one transaction."""
    Path(db_path).parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(db_path, timeout=15)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS drawings (id TEXT PRIMARY KEY,payload TEXT,stamp TEXT,embedding BLOB)')
        db.execute('CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY,payload TEXT)')
        cached = dict(db.execute('SELECT stamp,embedding FROM drawings'))
        texts = [passage(c) for c in cards]
        stamps = [digest(vectors.VERSION + t) for t in texts]
        missing = {s:t for s,t in zip(stamps,texts) if len(cached.get(s) or b'') != vectors.DIM * 4}
        cached.update(zip(missing, blobs(list(missing.values())), strict=True))
        with db:
            db.execute('DELETE FROM drawings')
            db.execute('DELETE FROM sources')
            db.executemany('INSERT INTO drawings VALUES(?,?,?,?)',
                           [(c['id'], dump(c), s, cached[s]) for c,s in zip(cards, stamps)])
            db.executemany('INSERT INTO sources VALUES(?,?)', [(k, dump(s)) for k,s in sources.items()])
    return dict(total=len(cards), sources=len(sources), rebuilt=len(missing), model=vectors.MODEL, dimension=vectors.DIM)


def scores(query, cards, path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
        data = dict(db.execute('SELECT stamp,embedding FROM drawings'))
    keys = [digest(vectors.VERSION + passage(c)) for c in cards]
    if not all(k in data for k in keys):
        raise ValueError('请重建图册向量')
    with vectors._LOCK:
        q = vectors.encode([query])[0]
    import numpy as np
    matrix = np.stack([np.frombuffer(data[k], dtype='<f4') for k in keys])
    sim = matrix @ q
    if not np.isfinite(sim).all():
        raise ValueError('向量无效')
    return sim.tolist()



_INTENT = re.compile(
    r'图册|施工图|工程图|全套图|绘图|深化|出图|图纸|CAD|DWG|PDF|视口|图例|图签|图幅|图层|图框|会图|'
    r'修订|改版|放线|复尺|拆改|立面|剖面|剖切|节点|索引|排砖|铺装|吊顶|天花|灯位|灯控|开关|'
    r'点位|回路|配电|给排水|给水|排水|暖通|风口|检修口|详图|五金|开孔|尺寸链|柜体|收口|'
    r'施工工艺|施工做法|阴角|阳角|门槛|压条|过门石|收边|封边|检修盖|活动缝|伸缩缝|变形缝|'
    r'干挂|护角|护边|阴影缝|龙骨|角码|倒角|套割|分坡|浮铺|槽口|玻璃隔断|防水层|饰面层|'
    r'材料表|清单|设备表|门窗表|门表|灯具表|定位图|地面图|排版图|布置图|消防|烟感|喷淋|'
    r'冷凝水|地漏|喷头|强电|弱电|插座|燃气表|烟道|冷热水|电源|开孔|铰链|排污口|挡水|'
    r'出线口|图面|起图|立剖|打印|做法表|订货表|对缝|[A-Z]+-\d\d|'
    r'标注|标尺寸|测点|图线|实线|虚线|画线|引线|引出线|线宽|字高|填充图案|填充原点|图案填充|'
    r'总图|底图|剖开|投影|俯视|仰视|视向|通缝|剖后|外参|图块|图案比例|'
    r'图纸空间|模型空间|轴线|比例尺|缩印|插入单位|放大图|描图|描墙|标尺|比例失真|'
    r'\b(?:DIMSCALE|DIMASSOC|PSLTSCALE|MSLTSCALE|LTSCALE|HPASSOC|HATCH|XREF|INSUNITS|DIMBASELINE|DIMCONTINUE)\b', re.I)
_OBJECT = re.compile(
    r'镜柜|柜门|五金|门扇|隔墙|墙皮|门洞|墙面|平面|门窗|地板|瓷砖|砖|过道|吊完顶|风管|'
    r'开关|照明|灯|网口|端口|插头|烟感|马桶|管道|标高|地材|图上|方案图|驱动器|合页|层高|净高|'
    r'户型截图|小窗|高窗|留洞|壁龛|淋浴门|水箱|轨迹|上下洞口|尺寸|比例|门宽|接图|凹槽|剖线|窗台')
_QUESTION = re.compile(
    r'怎么|如何|在哪|哪里|多少|哪边|多高|还剩|怎样|哪些|是否|能不能|可不可以|会不会|要不要|'
    r'画|标注|标出|图上|复核|核对|展开|冲突|避让|交代|跟着换|检验|俯看|对不上|[?？]')
_OMIT = re.compile('不要|不需|不用|不画|不做|不含|不出|取消|跳过|排除|无需|不考虑|不涉及|不包括')
_SPLIT = re.compile(r'[，,。；;！!？?\n]|但|只要|仅做|只做|改为|\s+(?=[画做请需核查绘标])')


def positive(query):
    text = re.sub(r'(需不需要|要不要|做不做|用不用|画不画|出不出)', '是否需要', query[:12000])
    return ' '.join(part for part in _SPLIT.split(text) if not _OMIT.search(part)).strip()


_TERMS = (
    (r'现场补测|上门测量|补量|进场量|去现场量|重新量房', '原始测量 复尺'),
    (r'从哪.{0,6}切|剖.{0,6}箭头|箭头.{0,6}指', '剖切位置 剖切符号'),
    (r'站在.{0,16}看|看向|朝哪.{0,5}看|往哪.{0,4}看', '观看方向 立面视向'),
    (r'反射天花|镜像天花|天花反射', '反射顶棚 天花反射平面图'),
    (r'通铺|通缝|砖.{0,10}通到|砖.{0,16}接缝', '跨房间通缝 地砖通铺'),
    (r'墙.{0,6}凹.{0,5}格|嵌墙收纳|内嵌置物', '壁龛 净深'),
    (r'比例.{0,16}(消失|没了|不见)|换.{0,8}比例.{0,12}看不', '注释性文字 注释比例'),
    (r'一千倍|千倍|1000倍', '外参缩放 插入单位'),
)


def lookup(query, *, semantic=True, db_path=DB, limit=5, explicit=True):
    q = positive(query).casefold()
    if not q or (not explicit and not (_INTENT.search(q) or (_OBJECT.search(q) and _QUESTION.search(q)))):
        return {}
    if not 1 <= limit <= 12:
        raise ValueError('检索数量应在 1 至 12 之间')
    cards, sources = read_book()
    # Project sheet identifiers and knowledge identifiers live in different namespaces.
    from .atlas_audit import cards_for_title
    identifiers = re.findall(r'(?<![a-z])(?:el|[gapfcewmdsj])-\d{2}(?:[a-z]|-\d+)?(?!\d)',q)
    by_title = cards_for_title(q) if identifiers else []
    sheet = bool(identifiers and not re.search(r'知识卡|绘图卡|卡号',q)
                 and (by_title or re.search(r'图号|样稿|本册|图纸编号|项目图|校审稿',q)))
    if sheet:
        for token in identifiers:
            q = q.replace(token,' ')
        if not by_title:
            return dict(mode='lexical',items=[],total=len(cards),scope=SCOPE,
                        warning='项目图号不能直接对应知识卡。请按本册目录的图名检索。')
    q = ' '.join([q, *(label for pattern,label in _TERMS if re.search(pattern,q))])
    mode, warning, sims = 'lexical', '', [0.] * len(cards)
    if semantic:
        try:
            sims = scores(q, cards, db_path)
            mode = 'hybrid'
        except Exception as exc:
            warning = '绘图向量暂不可用，使用关键词。' + type(exc).__name__
    pairs = {q[i:i+2] for i in range(len(q)-1)}
    ranked = []
    for c, sim in zip(cards, sims):
        title = c['title'].casefold()
        labels = [t.casefold() for t in c['keywords']] + [title]
        matches = [t for t in labels if len(t) >= 2 and t in q]
        code = c['id'].casefold() in identifiers and not sheet
        head = ' '.join(labels)
        overlap = sum(p in head for p in pairs if p.strip() == p and len(p) == 2)
        exact = max([len(t) for t in matches] or [0])
        bonus = 0.12 if exact == 2 else min(5, exact) * 0.34
        lex = 12 * code + bonus + min(5, overlap) * 0.18 + min(3, len(matches)) * 0.13
        score = lex + 9 * sim
        if sheet and c['id'] in by_title:
            score += 12 if c['id'] == by_title[0] else 2
        if lex or sim >= 0.48 or (sheet and c['id'] in by_title):
            ranked.append((score, c, sim, matches))
    ranked.sort(key=lambda row: -row[0])



    # Give different trades a turn when the request covers a whole book.
    if re.search('全套|整套|完整|整册', q) and re.search('施工图|图册|工程图',q):
        priority = ['G-01','A-01','P-02','C-01','EL-01','D-01','S-01']
        chosen = [row for row in ranked if row[1]['id'] == 'G-01']
        chosen += [row for row in ranked if row not in chosen and
                   (row[3] or row[1]['id'].casefold() in q or
                    any(q[i:i+3] in row[1]['title'] for i in range(len(q)-2)))][:2]
        chosen += [row for code in priority for row in ranked if row[1]['id']==code and row not in chosen]
        ranked = chosen + [row for row in ranked if row not in chosen]
    items = [dict(card, similarity=round(sim, 4) if mode == 'hybrid' else None, matched=matched,
                  refs=[dict(sources[r['id']], locator=r['locator']) for r in card['refs']])
             for _,card,sim,matched in ranked[:limit]]
    return dict(mode=mode, warning=warning, total=len(cards), scope=SCOPE, items=items,
                groups=[dict(code=g, name=name, count=sum(c['group']==g for c in cards))
                        for g,name in GROUPS.items()])


def for_model(report):
    # Re-resolve against the curated local collection. No paths, hyperlinks or external captions.
    cards, _ = read_book()
    trusted = {c['id']:c for c in cards}
    picks = [trusted[c['id']] for c in report.get('items',[]) if c.get('id') in trusted]
    return dict(scope=SCOPE, groups=GROUPS, items=[
        {k:c[k] for k in ('id','title','when','inputs','steps','checks','links','stop')} for c in picks[:4]])



def main():
    import argparse
    parser = argparse.ArgumentParser(description='本地工程图册绘图检索与目录预检')
    parser.add_argument('query', nargs='?')
    parser.add_argument('--build', action='store_true', help='从已核对的资料卡增量建库')
    parser.add_argument('--lexical', action='store_true')
    parser.add_argument('--limit', type=int, default=5)
    parser.add_argument('--audit', type=Path, help='检查图册清单 JSON')
    parser.add_argument('--review', type=Path, help='只读复核工作台 atlas 导出目录并按页配卡')
    parser.add_argument('--sheet', help='按项目图名选取校核卡，不使用项目图号')
    args = parser.parse_args()
    if args.build:
        print(dump(sync(*read_book())))
    if args.review:
        from .atlas_audit import review_bundle
        report = review_bundle(args.review)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if report['errors'] or report['matched']!=report['pages']:
            raise SystemExit(1)
    if args.audit:
        from .atlas_audit import audit
        report = audit(json.loads(args.audit.read_text(encoding='utf-8-sig')))
        print(json.dumps(report,ensure_ascii=False,indent=2))
        if not report['consistent']:
            raise SystemExit(1)
    if args.sheet:
        from .atlas_audit import cards_for_title
        cards, _ = read_book()
        table = {c['id']:c for c in cards}
        picks = [table[k] for k in cards_for_title(args.sheet)]
        print(json.dumps(picks, ensure_ascii=False, indent=2))
        if not picks:
            raise SystemExit(1)
    if args.query:
        result = lookup(args.query, semantic=not args.lexical, limit=args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif not (args.build or args.audit or args.sheet or args.review):
        parser.print_help()


if __name__ == '__main__':
    main()
