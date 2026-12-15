"""Local BGE-M3 vectors. Only published reference cards are cached, never queries."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sys
import threading
import time

DATA = Path(__file__).resolve().parents[1] / 'research-data'
MODEL_DIR = DATA / 'semantic-models' / 'bge-m3'
RUNTIME = DATA / 'semantic-runtime'
MODEL = 'BGE-M3 · ONNX INT8'
REPO = 'Xenova/bge-m3'
REV = '4de13258303883538bd53b696b452bf8099f0858'
FILES = {
    'tokenizer.json': '6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790',
    'onnx/model_quantized.onnx': '0826f8c1ab9edf1801db86c61919d4d108e8bfc0b809ec823ad366882ff0b77d'
}
DIM = 1024
VERSION = 'bge-m3-cls-320-v1-' + REV
_LOCK = threading.RLock()


def verify(path, expected):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError('模型校验失败')


@lru_cache(maxsize=1)
def _engine(folder, file_state):
    for name, expected in FILES.items():
        verify(folder / Path(name).name, expected)
    if RUNTIME.is_dir() and str(RUNTIME) not in sys.path:
        sys.path.insert(0, str(RUNTIME))
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(str(folder / 'tokenizer.json'))
    tok.enable_truncation(max_length=320)
    tok.enable_padding(pad_id=tok.token_to_id('<pad>'), pad_token='<pad>')
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    opts.add_session_config_entry('session.intra_op.allow_spinning','0')
    session = ort.InferenceSession(str(folder / 'model_quantized.onnx'),
                                   sess_options=opts, providers=['CPUExecutionProvider'])
    return tok, session


def encode(texts):
    import numpy as np
    state = tuple((MODEL_DIR / Path(k).name).stat().st_mtime_ns for k in FILES)
    tok, session = _engine(MODEL_DIR, state)
    parts = []
    for start in range(0, len(texts), 6):
        batch = tok.encode_batch(texts[start:start+6])
        tensors = dict(input_ids=np.asarray([x.ids for x in batch],dtype=np.int64),
                       attention_mask=np.asarray([x.attention_mask for x in batch],dtype=np.int64))
        cls = session.run(['last_hidden_state'], tensors)[0][:, 0, :]
        norms = np.linalg.norm(cls, axis=1, keepdims=True)
        if cls.shape != (len(batch), DIM) or not np.all(np.isfinite(norms) & (norms > 0)):
            raise ValueError('向量输出无效')
        parts.append(cls / norms)
    return np.concatenate(parts).astype('<f4')


# Design intents for indexing only, not claims about the source or user requirements.
INTENTS = {
    'WORK-01':'坐在家里办公时希望能抬头望向窗外，白天写字不依赖灯光。',
    'LIGHT-01':'房间阴暗，客厅缺自然光，想利用窗边给大家活动的地方借光。',
    'STORE-01':'家中东西多，狭窄的卧室放不下衣物，需要增加储藏位置。',
    'MEAL-01':'家人吃饭、做饭时仍能从桌旁经过，拉开椅子不要堵路。',
    'FLEX-01':'客人偶尔留宿，平时空出来的房间白天另作他用。',
    'QUIET-01':'远程上班开视频会议需要安静，避免客厅电视和家人交谈打扰。',
    'ZONE-01':'有人在客厅招待朋友时，卧室的家人仍能安静休息，保护私密性。',
    'SHARED-01':'家人夜间起夜去厕所，从卧室沿公共过道如厕，避免穿越他人睡房、惊醒熟睡的人。',
    'STORAGE-02':'睡觉的床离衣橱太近，衣柜门打不开，床边过不去。',
    'BATH-01':'小卫生间要容纳洗澡、洗漱、马桶和洗衣机，操作空间是否够用。',
    'MEAL-02':'吃饭时椅子往后拉挡住走廊，餐厅太挤，靠墙一排长凳节省位置。',
    'LAUNDRY-01':'做饭与洗晒衣服分开，厨房和家政空间之间用推拉门灵活隔开。'
}


def _description(card, cases):
    entry = cases.get(card['url']) if card['kind']=='设计案例' else None
    if entry:
        return ' '.join((INTENTS.get(entry['id'],''), entry['title'], entry['problem'],
                         entry['apply'], entry['method'], entry['check']))
    if card['kind']=='课程尺寸':
        return card['title']+' 的常用尺寸、宽度、高度、深度和安装间距。'+card['note']
    return ' '.join([card['title'], ' '.join(card['tags']), card['note'], card.get('excerpt','')[:300]])


def _index(db):
    import numpy as np
    from .case_studies import catalog
    cases = {e['url']:e for e in catalog()}
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS semantic_cards(
            id TEXT PRIMARY KEY, version TEXT NOT NULL, fingerprint TEXT NOT NULL, embedding BLOB NOT NULL)""")
    docs, updates, vectors, keys = [], [], {}, []
    sql = """SELECT c.id,c.payload,c.seen,s.fingerprint,s.embedding
             FROM cards c LEFT JOIN semantic_cards s ON s.id=c.id AND s.version=? ORDER BY c.id"""
    for key,payload,seen,old,blob in db.execute(sql,(VERSION,)):
        card = json.loads(payload)
        desc = _description(card,cases)
        stamp = hashlib.sha256(desc.encode('utf8')).hexdigest()
        keys.append(key)
        docs.append((card,desc,seen))
        if old == stamp and isinstance(blob,bytes) and len(blob)==DIM*4:
            vector = np.frombuffer(blob,dtype='<f4')
            if abs(float(np.linalg.norm(vector))-1)<.001:
                vectors[key] = vector
                continue
        updates.append((key,stamp,desc,payload))
    if updates:
        # Do inference without holding a SQLite transaction. Do not overwrite a newer card.
        fresh = encode([u[2] for u in updates])
        with db:
            for (key,stamp,_,payload),vector in zip(updates,fresh):
                vectors[key] = vector
                db.execute("""INSERT OR REPLACE INTO semantic_cards(id,version,fingerprint,embedding)
                            SELECT id,?,?,? FROM cards WHERE id=? AND payload=?""",
                           (VERSION,stamp,vector.tobytes(),key,payload))
    with db:
        db.execute("DELETE FROM semantic_cards WHERE NOT EXISTS(SELECT 1 FROM cards c WHERE c.id=semantic_cards.id)")
    return docs, np.stack([vectors[k] for k in keys]) if keys else np.empty((0,DIM)), len(updates)


def search(db,query):
    with _LOCK:
        docs, matrix, changed = _index(db)
        if not docs or not query.strip():
            return [], changed
        q = encode([query.strip()])[0]
        scores = matrix @ q
    hits = [(float(score),*doc) for score,doc in zip(scores,docs)]
    return sorted(hits,key=lambda x:-x[0]),changed


def _exclusions(text):
    """Use explicit exclusions for retrieval only. Leave the original brief intact."""
    import re
    terms = []
    aliases = {'圆桌':'圆餐桌', '长方桌':'矩形餐桌', '化妆桌':'梳妆台', '长椅':'卡座',
               '抽水马桶':'坐便器', '马桶':'坐便器', '榻榻米床':'榻榻米', '衣橱':'衣柜'}
    for clause in re.split(r'[,，、;；。！？\n]|改成|改为|换成|只想|只看|只要|只问|但要|而要',text):
        hit = re.search(r'(?:不用|不放|不要|不做|不想|不装|避免使用|取消|去掉|排除|不需要|不考虑|不设|不选)',clause)
        if not hit:
            continue
        part = clause[hit.end():]
        if re.match(r'再?(?:移动|挪|拆|更换|挡|堵|遮|影响|改变|调整|碰|缩小|加大)',part):
            continue
        for word in ('卡座','浴缸','圆餐桌','矩形餐桌','梳妆台','榻榻米','衣柜','书桌','鞋柜','沙发','钢琴',*aliases):
            if word in part:
                terms.append(aliases.get(word, word))
        if '阳台' in part and '洗' in part:
            terms.append('阳台洗衣')
    return terms


def hybrid(db, query, lexical, limit=6, rerank=True):
    import re
    from .library import MEDIA, local_query, objects
    rows, changed = search(db,query)
    info = dict(mode='hybrid',model=MODEL,dimension=DIM,indexed=len(rows),updated=changed,
                semantic_hits=0,reranked=0,reason='')
    if not rows:
        return [],info
    # Hard catalog requests stay on the verified lexical route. Media retain source filters.
    code = bool(re.search(r'标准|条文|规范|55038|法规',query))
    plain = query != local_query(query)
    excluded = _exclusions(query)
    def allowed(c):
        return not any(term in c['title'] for term in excluded)
    base = [c for c in lexical if allowed(c)]
    lex = {c['id']:i for i,c in enumerate(base)}
    scores = {c['id']:s for s,c,_,_ in rows}
    pool = {c['id']:dict(c) for c in base}
    docs = {c['id']:desc for _,c,desc,_ in rows}
    # Semantic-only candidates must clear both a floor and the local background.
    background = rows[min(15,len(rows)-1)][0]
    floor = max(.51, background+.05) if len(rows)>15 else .51
    if not code and not plain:
        for s,c,desc,seen in rows[:7]:
            if s<floor or s<rows[0][0]-.095:
                break
            if not allowed(c) or c['kind'] in MEDIA or c['kind']=='规范目录':
                continue
            pool.setdefault(c['id'],dict(c, similarity=0., matched=[],
                                         recorded=time.strftime('%Y-%m-%d',time.gmtime(seen))))
    pool = {k:v for k,v in pool.items() if k in scores}
    strong = {k for k in pool if scores[k]>=floor}
    cross = {}
    if rerank and strong and len(pool)>1 and not code and not plain:
        try:
            from .cross_rank import score
            ids=list(pool)
            with _LOCK:
                result = score(query,[docs[k] for k in ids])
            if len(result)==len(ids) and all(0<=s<=1 for s in result):
                cross = dict(zip(ids,result))
                info['reranked'] = len(cross)
        except Exception:
            info['rerank_warning']='重排不可用，使用本地混合排序。'
    precise = bool(re.search('尺寸|宽|直径|深度|多高|高度|间距|座高|多大|长宽|毫米|[0-9]mm',query))
    names = objects(query)
    def value(k):
        c = pool[k]
        if plain or code:
            return -lex[k]
        dense = min(1.,max(0.,(scores[k]-.45)*4.5))
        exact = k in lex and (bool(names & objects(c['title'])) or c['title'] in query)
        return (dense + (.26/(1+.4*lex[k]) if k in lex else 0)
                + (.40 if precise and c['kind']=='课程尺寸' else 0)
                + (.23 if exact else 0) + .48*cross.get(k,0))
    out = []
    for k in sorted(pool,key=value,reverse=True):
        c = pool[k]
        c['via'] = ('关键词与语义' if k in lex else '语义') if k in strong else '关键词'
        if k in strong:
            c['semantic_score']=round(min(1.,scores[k]),4)
        out.append(c)
        if len(out)==limit:
            break
    info['semantic_hits'] = sum('语义' in c['via'] for c in out)
    return out,info
