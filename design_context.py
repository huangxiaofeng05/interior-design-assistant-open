"""Project-local research and owner-scoped, non-identifying lessons from approved work."""
from collections import Counter
from hashlib import sha256
import json
import re
from pathlib import Path

from studio_knowledge import knowledge_context
from design_director import preferences
from design_research.library import local_query

TOPICS = ('餐桌','餐位','餐椅','餐厅','卧室','卫生间','厨房','书房','玄关','沙发','办公','收纳','动线','采光',
          '客厅','睡眠','阳台','儿童','老人','适老','独立','开放','办公桌','书桌','衣柜','柜体','门窗','通行')
LESSONS = {
    'FURNITURE_WALL_COLLISION':'避开实体墙，家具调整后重算使用范围',
    'ROUTE_WALL_CROSSING':'确认可通行的门洞后重算路径',
    'UNPLACED_ITEM':'先确认房间、家具外廓和摆放方向',
    'UNRESOLVED_ROUTE':'先明确入口与目标位置',
    'PLACEMENT_OVERLAP':'整组调整家具并复查交叠',
    'DIRECTOR':'按委托逐项核对位置和数量证据',
}


def _topics(brief):
    query=' '.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    return {word for word in TOPICS if word in query}


def summarize_case(session):
    """No free text, identifiers, files or coordinates leave the original project."""
    if session.state.value!='DELIVERED' or not session.locked_layout:
        return None
    layout=session.locked_layout
    history=session.brief.get('_repairs',[])
    codes=Counter(code.split('_REQ')[0] for event in history for code in event['codes'])
    tags=preferences.clean(session.brief.get('_approved_choices'))
    from design_research import project_lessons
    return dict(practice_codes=project_lessons.summarize(session),
                no_learning=bool(session.brief.get('_no_learning')),
                topics=sorted(_topics(session.brief)), room_count=len(layout.get('rooms',[])),
                style_choices=tags if not session.brief.get('_no_learning') else {},
                furniture_count=len(layout.get('placements',[])), route_count=len(layout.get('circulation',[])),
                lessons=[k for k,_ in codes.most_common() if k in LESSONS],
                revisions=len(session.brief.get('feedback_constraints',[])))


def _related_cases(project,root,topics,styles=None):
    if not project.get('owner_id') or (not topics and styles is None):
        return []
    ranked=[]
    seen=set()
    for path in sorted(Path(root).glob('*/project.json')):
        if path.parent.name==project.get('id'):
            continue
        try:
            p=json.loads(path.read_text(encoding='utf-8'))
            if p.get('owner_id')!=project['owner_id'] or p.get('workflow_state')!='DELIVERED':
                continue
            case=p.get('workflow_case')
            if not isinstance(case,dict) or case.get('no_learning') or p.get('_no_learning'):
                continue
            identity=p.get('id') or path.parent.name
            if identity==project.get('id') or identity in seen:
                continue
            seen.add(identity)
            if styles is not None:
                styles.append(preferences.clean(case.get('style_choices')))
            matched=sorted(topics.intersection(case['topics']))
            if matched:
                ranked.append(dict(shared_topics=matched, lessons=[LESSONS[k] for k in case['lessons'] if k in LESSONS],
                                   **{k:int(case[k]) for k in ('room_count','furniture_count','route_count','revisions')}))
        except (ValueError,TypeError,KeyError,AttributeError,OSError):
            continue
    return sorted(ranked,key=lambda row:-len(row['shared_topics']))[:3]


def research(brief,project,root):
    """Look up relevant entries again after feedback, including the active task book."""
    query=' '.join([brief.get('text',''),*brief.get('feedback_constraints',[]),
                    *(r['text'] for r in brief.get('director_assignment',{}).get('requirements',[]))])
    context=knowledge_context('plan',{'brief':local_query(query)},[])
    rows=[r for r in context.splitlines() if r.startswith('|') and ('[P' in r or r[1:].lstrip()[:2].isdigit())]
    topics=_topics(brief)
    styles=[]
    from design_research import project_lessons
    skip=(brief.get('_no_learning') or project.get('_no_learning')
          or re.search(preferences.SKIP+'|'+preferences.NO_LEARN,query))
    cases=[] if skip else _related_cases(project,root,topics,styles)
    lessons=[] if skip else project_lessons.retrieve(project,root,query)
    history=preferences.hints(styles,brief)
    return dict(topics=sorted(topics),matches=rows[:16],match_count=len(rows),case_summaries=cases,
                project_lessons=lessons,style_hints=history,
                source_hash=sha256((context+json.dumps([history,lessons],sort_keys=True)).encode()).hexdigest(),
                scope='本地知识库与同账号已终审项目的匿名统计。尺寸仅供初排，项目原始资料优先。')
