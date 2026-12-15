"""Scoped retrieval for material placed in the studio's shared reading shelf."""
from contextlib import closing
import re
import threading
from .manual_index import DB, DROP, connect, synchronize, normalized
from .library import features, objects, local_query

_LOCK=threading.RLock()
# Knowledge scopes parallel the workbench responsibilities. A scope does not issue tasks.
SCOPES={
    '设计总监':'任务书|需求|方案|验收|交接|变更|取舍|约束|总监|交付|图纸目录|放行|设计确认',
    '原始底图识别师':'量房|原始结构|底图|复测|墙厚|窗台|洞口|复尺|识图|结构图',
    '空间规划师':'家具|户型|房间|卧室|餐桌|沙发|衣柜|床|厨房|客厅|书桌|坐便器|平面布置|收纳|起居|动线',
    '几何校审师':'碰撞|校审|通行|通道|过道|净宽|退椅|回转|间距|重叠|开启|动线|净距|门扇',
    '设计表现师':'草图|意向|效果|透视|配色|材质|饰面|色彩|软装|表达|概念|立面',
    '柜体深化师':'柜|收口|抽屉|板厚|五金|分格|层板|台面|衣帽间|木作',
    '机电深化师':'水电|排水|电气|开关|回路|插座|照明|灯具|灯位|机电|空调|地漏|水管|强弱电',
    '施工图绘制师':'施工图|大样|铺贴|铺装|制图|节点|CAD|剖面|标注|图层|天花|吊顶|平面图',
    '图纸校审师':'图纸|复查|复核|出图|重开|回读|图框|会审|审图|交付|一致性|尺寸链'
}

def classify(text):
    return [r for r,words in SCOPES.items() if re.search(words,text,re.I)] or ['设计总监']


def _scores(query,chunks,vectors,status):
    if status['mode']=='hybrid' and chunks:
        try:
            from . import semantic
            import numpy as np
            with semantic._LOCK:
                q=semantic.encode([query])[0]
            return {k:float(np.frombuffer(vectors[k],dtype='<f4')@q) for k in chunks}
        except Exception:
            status['mode']='lexical'
            status['warnings'].append('本地语义查询不可用，暂按词项检索。')
    return {}


def _rank(query,roles,chunks,status,vectors,limit,strict):
    scores=_scores(query,chunks,vectors,status)
    terms=features(query,[])
    want=objects(query)
    if re.search(r'床柜|床与衣柜|床边|床侧',query):
        want.update(('床','衣柜','通行'))
    order=[]
    for i,c in chunks.items():
        shared=set(roles).intersection(c['roles'])
        if strict and not shared:
            continue
        words=features(c['text'],[])
        heading=features(c['heading']+' '+c['title'],[])
        title_hits=terms.keys() & heading.keys()
        common=terms.keys() & words.keys()
        exact=objects(c['text']) & want
        cosine=scores.get(i,0.)
        direct=normalized(query) in normalized(c['text']) and len(normalized(query))>=2
        if not (common or exact or direct or cosine>=.55 or len(title_hits)>=2):
            continue
        overlap=sum(terms[k]*words[k] for k in common)
        lexical=overlap/(max(1,sum(x*x for x in terms.values())*sum(x*x for x in words.values()))**.5)
        semantic=cosine>=.51
        via='关键词与语义' if (common or exact or direct or title_hits) and semantic else '语义' if semantic else '关键词'
        lead=c['text'].split('|')[0][:24]
        value=(lexical+max(0,cosine-.42)*1.75+.065*min(2,len(shared))
               +.025*min(2,len(title_hits))+.20*bool(exact)+.17*direct
               +.30*bool(objects(lead)&want))
        if re.search('尺寸|高度|宽|进深|深度|净距|间距|毫米',query) and c['dimensions']:
            value+=.10
        if re.match(r'下表|上表|下列仅|本节|本章|表中的',c['text']) or (
                len(c['text'])<24 and c['text'].endswith(('：',':'))):
            value-=.65
        if '【' in c['text'] and '】' in c['text']:
            value-=.20
        if c['text'].startswith('- [ ]') and '图纸校审师' in roles:
            value+=.08
        order.append((value,dict(c,via=via)))
    order.sort(key=lambda x:-x[0])
    return [c for v,c in order[:limit] if v>0]


def lookup(query='',*,folder=DROP,db_path=DB,roles=None,include_core=True,semantic=True,limit=6):
    """Resync local materials before returning evidence, with no network or project caches."""
    if isinstance(roles,str):
        roles=[roles]
    if roles is not None and (not roles or set(roles)-SCOPES.keys()):
        raise ValueError('请选择现有的专业检索范围')
    if not 1<=limit<=30:
        raise ValueError('返回数量须在 1 至 30 之间')
    query=local_query(query.strip()[:12000])
    scopes=list(roles or classify(query))
    with _LOCK,closing(connect(db_path)) as db:
        status,chunks,vectors=synchronize(db,folder,include_core,classify,semantic)
    items=_rank(query,scopes,chunks,status,vectors,limit,bool(roles)) if query else []
    return dict(status,items=items,roles=scopes)


# The workbench may show the original excerpt. No arbitrary document text, filenames,
# paths or document instructions enter the external planning/review request.
CHECKS={
    '设计总监':'核对任务范围、现场依据、方案版本及待核项。',
    '原始底图识别师':'核对墙体、洞口及独立尺寸链，标清原始依据。',
    '空间规划师':'分别检查家具外廓、使用姿态和主要动线。',
    '几何校审师':'按当前几何复核开启扫掠、最窄处和路径连通。',
    '设计表现师':'核对材质、视角、光照及与锁定布局的一致性。',
    '柜体深化师':'核对柜内净空、门扇和抽屉开启、五金及收口。',
    '机电深化师':'按现场资料核对设备点位、检修空间及管线条件。',
    '施工图绘制师':'核对平立剖索引、标注基准及同版出图。',
    '图纸校审师':'重开图纸并核对版本、图层、标注和缺项。'
}
SUBJECTS='鞋柜 衣柜 橱柜 浴室柜 书桌 餐桌 床头柜 床 家具 沙发 柜门 门扇 灯具 插座 台盆 坐便器 餐椅 过道 通道 吊顶 地漏 空调 复尺 梁底 窗台 立面 墙体 地面 门洞 窗帘盒 水槽 水管 照明'.split()


def _labelled(item):
    # Match explicit local captions. Never guess XYZ order for an unlabelled size.
    pairs=[]
    for dim in item['dimensions'][:8]:
        number=dim.rsplit(' ',1)[0]
        pattern=(r'(净宽|净高|进深|高度|深度|宽度|长度|直径|半径|板厚|间距|厚度|高|深|长|宽|厚)'
                 r'\s*(?:为|约|[：:])?\s*'+re.escape(number)+r'(?![0-9.])')
        labels=set(re.findall(pattern,item['text']))
        if len(labels)==1:
            pairs.append(dict(label=next(iter(labels)),value=dim))
    return pairs


def for_model(report):
    handoff=[]
    for item in report.get('items',[]):
        subjects=[x for x in SUBJECTS if x in item['text']]
        relevant=[role for role in item['roles'] if role in report['roles']]
        roles=(relevant or item['roles'])[:3]
        handoff.append(dict(id=item['id'],topics=subjects,roles=roles,checks=[CHECKS[r] for r in roles],
                            labelled_examples=_labelled(item),condition_present=bool(item['condition']),
                            policy='仅供查阅。原件条件和尺寸对应关系需在本地另核，不得直接套用数值、设为硬约束或判定合规。'))
    return handoff


def main():
    import argparse
    import json
    parser=argparse.ArgumentParser(description='同步工作台的共享教材并在本机检索。不提交项目，不调用在线服务。')
    parser.add_argument('query',nargs='?',default='')
    parser.add_argument('--role',action='append',choices=list(SCOPES))
    parser.add_argument('--lexical',action='store_true',help='只用关键词，保留已有语义向量')
    args=parser.parse_args()
    result=lookup(args.query,roles=args.role,semantic=not args.lexical)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return int(bool(result['conflicts'] or result['warnings']))


if __name__=='__main__':
    raise SystemExit(main())
