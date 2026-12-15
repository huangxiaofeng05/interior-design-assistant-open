"""Local sparse vector index. Only public records and the shared handbook live here."""
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from .feeds import topics, valid_url, strategies
from .room_counts import counts

DAY = 86400
VERSION = 'tfidf-cn-4'
POLICY = {
    '课程尺寸': '初排样例，施工前复核',
    '产品规格': '仅适用所列产品及地区',
    '规范目录': '仅供查找原文，条款及适用性待核',
    '设计案例': '参考设计手法，须按本户型复查',
    '案例线索': '订阅摘录，未核验完整图纸',
    '设计灵感': '媒体参考，不支持施工结论',
}
MEDIA = {'设计灵感', '案例线索'}
OBJECTS = {
    '衣柜': '衣柜|衣橱|衣帽间|wardrobe|closet', '鞋柜': '鞋柜|玄关柜',
    '书桌': '办公桌|书桌|写字台|desk', '床': r'张床|单人床|双人床|床、|^床$',
    '通行': '通道|过道|动线|净宽|通行|走道', '餐桌': '餐桌|用餐桌',
    '餐椅': '餐椅|餐位|退椅', '马桶': '马桶|坐便器', '台盆': '台盆|洗手台|洗面台',
}


def objects(text):
    return {key for key,pattern in OBJECTS.items() if re.search(pattern, text, re.I)}


def local_query(query):
    """Supplement only plain room-count requests, never detailed or negative briefs."""
    text = unicodedata.normalize('NFKC', query)
    # Ignore common request phrasing. Unknown qualifiers keep the original search intact.
    bare = re.sub(r'测试|根据|按照|以|为主|这张|这个|底图|原图|户型图?|帮我|给我|为我|请|'
                  r'设计|规划|布局|方案|平面图?|住宅|做成?|改为|改成|需要|想要|我要|一套', '', text)
    if not re.fullmatch(r'[一二两三四五六七八1-8单双个间卧室房居客厅卫生\s,:。.!、]+', bare):
        return query
    rooms = counts(text)
    if not rooms:
        return query
    terms = [term for key, term in (('beds', '床'), ('baths', '坐便器')) if key in rooms]
    return query + ' ' + '、'.join([*terms, '通行'])


def digest(value):
    return sha256(value.encode('utf-8')).hexdigest()


def features(text, tags):
    words = Counter()
    for word in re.findall(r'[\u4e00-\u9fff]+|[a-z]{2,}|\d{3,}', text.casefold()):
        if '\u4e00' <= word[0] <= '\u9fff':
            words.update(word[i:i+2] for i in range(len(word)-1))
        else:
            words[word] += 1
    return {**{w: 1 + math.log(n) for w,n in words.items()},
            **{'#'+obj: 3.5 for obj in objects(text)},
            **{'@'+t: 3.5 for t in tags}}


def encode(card):
    title = card['title']
    return features(title + ' ' + title + ' ' + card['note'][:110] + ' ' + card.get('excerpt',''), card['tags'])


def seed_cards():
    from studio_knowledge import KNOWLEDGE_FILE, _section
    doc = KNOWLEDGE_FILE.read_text(encoding='utf-8-sig')
    for line in _section(doc, '## 附录 A').splitlines():
        if not line.startswith('|') or '[P' not in line:
            continue
        cells = [x.strip() for x in line.strip('|').split('|')]
        if len(cells) != 3:
            continue
        label, dims, note = cells
        link = re.search(r'\((https://www\.bilibili\.com/[^)]+)\)', label)
        if not link:
            continue
        title = label.split('[P')[0].strip()
        yield dict(kind='课程尺寸', title=title, tags=topics(title), url=link[1],
                   note='课件标注（mm，待核项除外） ' + dims + '。' + note)
    originals = json.loads(Path(__file__).with_name('references.json').read_text(encoding='utf-8'))
    yield from originals
    from .case_studies import catalog
    known = {c['url'] for c in originals}
    for entry in catalog():
        if entry['url'] not in known:
            yield dict(kind='设计案例', title=entry['title']+' · '+entry['project'], tags=entry['tags'],
                       url=entry['url'], note=entry['method']+entry['result'])


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=2)
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS cards(
                id TEXT PRIMARY KEY, origin TEXT, payload TEXT, vector TEXT, seen INTEGER
            );
            CREATE TABLE IF NOT EXISTS refresh(
                topic TEXT PRIMARY KEY, checked INTEGER, success INTEGER, state TEXT
            );
        """)
        return db
    except Exception:
        db.close()
        raise


def save(db, origin, cards, now):
    count = 0
    for card in cards:
        if not valid_url(card['url']) or card['kind'] not in POLICY:
            continue
        # Multiple syllabus measurements can share one timecode. Online identity is the canonical URL.
        identity = card['url'] + ('|' + card['title'] if origin == 'local' else '')
        key = 'K' + digest(identity)[:12]
        if origin == 'rss':
            previous = db.execute('SELECT payload,seen FROM cards WHERE id=?', (key,)).fetchone()
            if previous and previous[1] == now:
                # A story may appear in two concurrent feeds. Choose deterministically.
                old = json.loads(previous[0])
                card = max([card, old], key=lambda c: (bool(strategies(c['excerpt'])),
                                                      len(c['tags']), c['excerpt']))
        card = dict(card, id=key, policy=POLICY[card['kind']])
        payload = json.dumps(card, ensure_ascii=False, sort_keys=True)
        vector = json.dumps(encode(card), ensure_ascii=False)
        count += db.execute("""
            INSERT INTO cards VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,vector=excluded.vector,seen=excluded.seen
            WHERE cards.origin=excluded.origin AND
              (cards.payload!=excluded.payload OR cards.vector!=excluded.vector OR
               (cards.origin='rss' AND cards.seen!=excluded.seen))
        """, (key, origin, payload, vector, now)).rowcount
    return count


def sync_local(db, now):
    items = list(seed_cards())
    stamp = digest(VERSION + json.dumps(items, ensure_ascii=False, sort_keys=True))
    with db:
        current = db.execute("SELECT state FROM refresh WHERE topic='local'").fetchone()
        if current != (stamp,):
            db.execute("DELETE FROM cards WHERE origin='local'")
            save(db, 'local', items, now)
            # Re-index retained public snippets after vocabulary or scoring changes.
            cached = db.execute("SELECT payload, seen FROM cards WHERE origin='rss'").fetchall()
            for payload, seen in cached:
                card = json.loads(payload)
                card['note'] = strategies(card['excerpt']) or card['note']
                save(db, 'rss', [card], seen)
            db.execute("INSERT OR REPLACE INTO refresh VALUES('local',?,?,?)", (now, now, stamp))
        db.execute("DELETE FROM cards WHERE origin='rss' AND seen < ?", (now-180*DAY,))


def rank(db, query, limit=6):
    """Cosine similarity with corpus IDF. Prioritize complementary evidence across topics."""
    requested = topics(query)
    rooms = counts(query)
    case_tag = None
    if 'beds' in rooms and 'baths' in rooms:
        nums = '零一二三四五六七八'
        case_tag = f"{nums[rooms['beds']]}室{nums[rooms['baths']]}卫"
    raw_query = query
    query = local_query(query)
    wanted = objects(query)
    wants_code = bool(re.search('标准|条文|规范|55038|法规', query))
    q = features(query, requested)
    if not q:
        return []
    if case_tag:
        q['@'+case_tag] = 3.5
    rows = []
    df = Counter()
    for payload, vector, seen in db.execute('SELECT payload,vector,seen FROM cards ORDER BY id'):
        v = json.loads(vector)
        df.update(v.keys())
        rows.append((json.loads(payload), v, seen))
    idf2 = {k:(1 + math.log((len(rows)+1)/(n+1)))**2 for k,n in df.items()}

    def norm(v):
        return math.sqrt(sum(w*w*idf2.get(k,0) for k,w in v.items())) or 1

    length = norm(q)
    matches = []
    for card, v, seen in rows:
        tags = set(card['tags']).intersection(requested)
        if card['kind']=='设计案例' and case_tag in card['tags']:
            tags.add(case_tag)
        common = v.keys() & q.keys()
        if not common:
            continue
        if card['kind'] == '规范目录' and not wants_code:
            continue
        if card['kind'] != '规范目录' and wants_code and not (set(requested) - {'住宅'} or wanted):
            continue
        direct = any(k in card['title'].casefold() and not k.isnumeric() for k in common)
        target = objects(card['title']) & wanted
        if not tags and not direct and not target:
            continue
        if card['kind'] in MEDIA and (not tags or (tags == {'住宅'} and len(requested)>1)):
            continue
        cosine = sum(q[k]*v[k]*idf2[k] for k in common)/(length*norm(v))
        if cosine < 0.055 and not tags and not target:
            continue
        matches.append(dict(card, similarity=round(cosine, 4), matched=sorted(tags | target),
                            recorded=time.strftime('%Y-%m-%d', time.gmtime(seen))))
    result = []
    sources, covered, measured = Counter(), set(), set()
    while matches and len(result) < limit:
        def value(c):
            method = bool(strategies(c.get('excerpt','')))
            named = objects(c['title']) & wanted
            return (c['similarity'] + .20*len(set(c['matched']) - covered - {'住宅'})
                    + (.12 if c['kind'] not in MEDIA else .16 if method else -.08)
                    + ((.65 if raw_query!=query else .35) if c['kind']=='课程尺寸' and named - measured else 0)
                    + (.22 if case_tag in c['matched'] else 0)
                    + .18*bool(named) + .32*(c['kind']=='规范目录')
                    - .18*sources[c['kind']])
        best = max(matches, key=value)
        matches.remove(best)
        cap = 3 if best['kind']=='课程尺寸' else 2
        if sources[best['kind']] >= cap or any(x['url']==best['url'] and x['title']==best['title'] for x in result):
            continue
        if best.get('excerpt') and any(x.get('excerpt') == best['excerpt'] for x in result):
            continue
        sources[best['kind']] += 1
        if best['kind']=='课程尺寸':
            measured.update(objects(best['title']))
        covered.update(best['matched'])
        result.append(best)
    return result
