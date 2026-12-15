"""Owner-scoped, read-only precedents derived from the final approved drawing.

Only static labels and the number of distinct supporting layouts may leave this
module.  No project identifiers, measurements, user text or vector-store writes.
"""
from collections import Counter
import json
from pathlib import Path
import re

import layout_validator as lv
import space_planner as sp
from design_director import preferences
from design_director.quantities import _matches
from . import residential_cases as residential

# id -> subject, query terms, practice, evidence on the plan, limits of transfer.
# All returned strings come from these constants, never from project metadata.
PRACTICES = {
    'SHARED-01': (
        '公卫通路', r'起夜|公卫|如厕|厕所|卫生间|夜间通行|夜里.{0,6}方便',
        '逐间比较去共用卫生间的路线，优先研究不穿越其他卧区的连通方式。',
        '终审图中多个卧区均可沿方案洞口到达同一如厕分区，无需穿过另一卧区。',
        '按本案实际门位复核门扇、夜间照明和通路净宽，不能据此确定排污点。'),
    'ZONE-01': (
        '动静分区', r'动静|公私|卧室|睡眠|休息|睡觉|安静|会客|睡懒觉|互不打扰',
        '检查起居与睡眠能否分区，各卧区可否独立通往起居区。',
        '终审图中床与沙发分区布置，各卧区通往起居区时不用穿过其他卧区。',
        '重新检查本案围合、视线与隔声，分区连通不代表已解决噪声。'),
    'STORAGE-02': (
        '卧室收纳', r'卧室收纳|柜体|床柜|衣柜|衣橱|衣物|收纳|储物|换季|被褥',
        '在各卧区同步试排床和衣柜，比较床宽与柜前使用空间的取舍。',
        '终审图中床和同区衣柜均有落位，外廓之间有间距。',
        '重新量取各柜正面的开启范围、抽屉与取物空间，外廓间距不能代替净空。'),
    'BATH-01': (
        '卫浴分区', r'卫生间|洗漱|卫浴|洗澡|淋浴|浴缸|干湿分离|洗手间',
        '先试排盥洗、如厕与洗浴设施，再比较湿区各操作面。',
        '终审图中同一分区存在盥洗、如厕与淋浴或浴缸的落位。',
        '核对本案排水、检修范围和干湿分隔，不能套用旧管线位置。'),
    'MEAL-02': (
        '餐区通行', r'餐厅|餐桌|餐位|餐区|餐椅|退椅|饭桌|吃饭',
        '把餐桌和同组坐席一起试排，结合活动椅的后拉范围再比较通行。',
        '终审图中同区的餐桌与活动餐椅成组落位，并标有退椅范围。',
        '重新核对本案人数、退椅、起身和身后通路，固定座位数量须另核。'),
    'LAUNDRY-01': (
        '家政与厨房', r'家政|洗衣|洗烘|洗晒|晾晒|洗衣机',
        '比较洗衣与厨房设备之间的连接，检查分隔和搬运路线。',
        '终审图中洗衣机与厨房设备同区，或两区之间存在直接洞口。',
        '复核给排水、操作、检修与晾晒路径，不能据此增开洞口。'),
}

ERRORS = (KeyError, TypeError, ValueError, AttributeError, ArithmeticError,
          OSError, IndexError, RecursionError)


def _skip(text):
    return bool(re.search(preferences.SKIP + '|' + preferences.NO_LEARN, text))


def _approved(session):
    from design_director import decisions
    if session.state.value!='DELIVERED' or session.error or not session.locked_layout:
        return False
    brief = session.brief
    if brief.get('_no_learning') or brief.get('_escalated_conflict'):
        return False
    if _skip('。'.join([brief.get('text',''), *brief.get('feedback_constraints',[]),
                        brief.get('_style_feedback',''), *brief.get('cad_feedback',[])])):
        return False
    layout = session.locked_layout
    meta = layout['meta']
    digest = session.locked_layout_hash
    if (meta.get('design_status')!='user_approved' or not digest
            or digest!=lv.exact_layout_hash(layout)
            or session.sketch_package['bound_layout_hash']!=digest
            or session.sketch_package.get('diagnostic')
            or layout.get('validation',{}).get('hard_conflicts')
            or layout.get('unplaced_items') or layout.get('unresolved_routes')):
        return False
    report = session.last_dwg_report
    if (report.get('release_to_human_gate_2') is not True or report.get('error_count')!=0
            or not session.last_verified_dwg or report['file_path']!=session.last_verified_dwg):
        return False
    decision = session.director['decision']
    history = session.director['history']
    if (session.director['source_hash']!=decisions.fingerprint(decisions.inputs(brief))
            or decision['task_hash']!=decisions.fingerprint(decisions.assignment(session.director))
            or decision['sketch_spec_hash']!=decisions.fingerprint(layout.get('sketch_spec'))):
        return False
    # The approval transition changes the decision from ready_for_review to delivered.
    # Check both recorded events without invoking the pre-approval guard or editing state.
    if (len(history)<2 or history[-2].get('action')!='ready_for_review'
            or history[-1].get('action')!='delivered' or decision.get('action')!='delivered'):
        return False
    for record in (decision,history[-2],history[-1]):
        if record['layout_hash']!=digest or record['candidate_id']!=meta['candidate_id']:
            return False
    return all(event['revision']==session.revision for event in history[-2:])


def _dining_group(layout):
    """Check placement evidence, without rerunning the whole collision solver per archive."""
    rooms={r['id']:r.get('polygon') or r.get('boundary_polygon') for r in layout['rooms']}
    tables,chairs=set(),set()
    for item in layout.get('placements',[]):
        group=(item.get('room_id'),item.get('group_id'))
        room=rooms.get(group[0])
        if not group[1] or not sp._polygon(room) or not sp._inside(lv.build_placement_obb(item),room):
            continue
        if item['category'] in sp._TABLE:
            tables.add(group)
        if item['category'] in sp._CHAIR and sp._number(item.get('pullback_mm')) and item['pullback_mm']>0:
            chairs.add(group)
    return bool(tables & chairs)


def summarize(session):
    """Return allowlisted codes only. Optional learning must never block delivery."""
    try:
        if not _approved(session):
            return []
        layout = session.locked_layout
        bedrooms = {p['room_id'] for p in layout.get('placements',[]) if _matches(p,'bed')}
        found = []
        for code in PRACTICES:
            if code=='MEAL-02':
                if _dining_group(layout):
                    found.append(code)
                continue
            if code=='SHARED-01' and len(bedrooms)<2:
                continue
            method = dict(id=code, status='可比较', wanted={'beds':len(bedrooms)})
            # The original detailed measurement may contain IDs. Only use the verdict.
            if residential.check(method,layout)[0]=='可参考':
                found.append(code)
        return found
    except ERRORS:
        return []


def _redirected(path):
    return path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction())


def _archives(project,root):
    from workflow_orchestrator import ProjectSession
    owner = project['owner_id']
    for path in Path(root).glob('*/project.json'):
        try:
            folder = path.parent
            if (folder.name==project['id'] or _redirected(folder)
                    or _redirected(path) or not path.is_file()):
                continue
            p = json.loads(path.read_text(encoding='utf-8'))
            if (p.get('owner_id')!=owner or p.get('id')!=folder.name
                    or p.get('workflow_state')!='DELIVERED'
                    or not isinstance(p.get('workflow_case'),dict)
                    or p['workflow_case'].get('no_learning') or p.get('_no_learning')
                    or (p.get('task') or {}).get('status') in ('running','failed')):
                continue
            current = folder/'workflow.json'
            if _redirected(current) or not current.is_file():
                continue
            session = ProjectSession.load(current)
            if session.project_id!=p['id']:
                continue
            codes = summarize(session)
            stored = p['workflow_case'].get('practice_codes',codes)
            if codes and isinstance(stored,list):
                yield session.locked_layout_hash, set(c for c in codes if c in stored)
        except ERRORS:
            continue


def retrieve(project,root,query,limit=3):
    """Match needs to verified past decisions; count duplicate archives only once."""
    if (not project.get('id') or not isinstance(project.get('owner_id'),str)
            or not project['owner_id'].strip() or project.get('_no_learning')
            or not isinstance(query,str) or _skip(query) or limit<1):
        return []
    hits = {code:len(set(re.findall(row[1],query))) for code,row in PRACTICES.items()}
    counts = residential.counts(query)
    if counts.get('beds',0)>=2:
        hits['ZONE-01']+=1
        if counts.get('baths')==1:
            hits['SHARED-01']+=1
    if counts.get('baths',1)!=1:
        hits['SHARED-01']=0
    if not any(hits.values()):
        return []
    evidence = Counter()
    seen = set()
    for fingerprint,codes in _archives(project,root):
        if fingerprint not in seen:
            evidence.update(codes)
            seen.add(fingerprint)
    ranked = sorted((c for c in PRACTICES if hits[c] and evidence[c]),
                    key=lambda c:(-hits[c],-evidence[c]))
    result = []
    for code in ranked[:limit]:
        topic,_,practice,proof,check = PRACTICES[code]
        result.append(dict(id='EXP-'+code,topic=topic,practice=practice,evidence=proof,
                           check=check,projects=evidence[code]))
    return result
