"""Versioned, read-only comparison of existing passages and the routes using them.

Only remodel.configure supplies independent project records. A simulated span,
a room relation, or a label from the planner never grants permission to build.
"""
from copy import deepcopy
import re

import plan_reader
import space_assignment
from design_director import fingerprint
from . import partition_study as study, remodel


_KEEP = re.compile('|'.join((remodel.NO_WALL, remodel.FREEZE,
    r'(保留|维持|保持|沿用|锁定)(现有|原有|当前|现状|原)?(建筑|户型)?(结构|墙|隔墙|通口|洞口|门窗)',
    r'(结构|墙体|墙位|墙|开口|洞口|门窗|通口)(保持|维持)?(原样|不动|不变|不改|保留|锁定)',
    remodel.NEG+remodel.GAP+r'(动原墙|改动原结构|改结构|动结构|调整结构|改动结构|拆改|改动隔墙|拓宽通口)',
    r'(仅|只)(做|要|需|看)?(检查|复核|软装|摆位|家具|分区)')))


def source_hash(brief):
    """Bind the evidence snapshot and scope, without exposing source documents."""
    info=brief.get('_remodel') or {}
    audit=brief.get('base_audit') or {}
    parsed=brief.get('parsed_layout') or {}
    data=dict(assignment=[brief.get('text'),brief.get('feedback_constraints')],
              base=[audit.get('ready'),audit.get('base_revision'),parsed.get('base_revision'),
                    (parsed.get('meta') or {}).get('source_sha256')],
              limits=[(brief.get('_dispatch') or {}).get('freeze'),
                      (brief.get('_optimization') or {}).get('frozen')],
              scope={k:info.get(k) for k in ('evidence','wall_study','frozen','max_tier','keep_rooms')})
    try:
        return fingerprint(data)
    except (ValueError,TypeError,RecursionError):
        return None


def _restricted(brief,q,info):
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[])])
    rules=q.get('constraints') or {}
    return (_KEEP.search(text) or remodel.cancelled(brief)
            or (brief.get('_dispatch') or {}).get('freeze')
            or (brief.get('_optimization') or {}).get('frozen')
            or info.get('wall_study') is False or info.get('frozen')
            or info.get('keep_rooms') or info.get('max_tier',2)<2
            or rules.get('allow_wall_changes') is False
            or any(rules.get(k) for k in ('no_demolition','retain_walls','retain_openings')))


def _verified(brief,q):
    """Reject stale evidence, even when the planner copied an old revision label."""
    rev=q.get('base_revision')
    audit=brief.get('base_audit') or {}
    parsed=brief.get('parsed_layout') or {}
    if not rev or audit.get('ready') is not True or audit.get('base_revision')!=rev:
        return False
    if parsed.get('base_revision',rev)!=rev:
        return False
    for layout in (parsed,q):
        checked=plan_reader.audit_base(layout)
        if not checked['ready'] or checked['base_revision']!=rev:
            return False
    return True


def _row(key,title,status,detail,**data):
    return dict(id=key,title=title,status=status,detail=detail,**data)


def _trial(q,t):
    """A wider local span only counts towards routes that actually pass through it."""
    wall=t['wall_id']
    oid=t.get('opening_id')
    name=wall+(' · '+oid if oid else '')
    if t['status']!='pass':
        return _row(wall,name,'risk',t['reason'].rstrip('。')+'，保留现状。')
    note=(f"图示跨度 {t['before_mm']:g} → {t['after_mm']:g} mm，"
          f"副本直行净宽 {t['after_route_mm']:g} mm。")
    measured=[]
    for r in q.get('circulation',[]):
        if oid not in (r.get('via_openings') or []):
            continue
        rid=r['id']
        x=t['before']['widths'].get(rid)
        y=t['after']['widths'].get(rid)
        if x is None or y is None or space_assignment.route_evidence(q,r):
            return _row(wall,name,'unknown',note+'原有路径 '+rid+' 缺少可核对的整段净宽或连接。')
        measured.append(dict(id=rid,before_mm=x,after_mm=y,gain_mm=round(y-x,2)))
    if measured:
        gained=sum(m['gain_mm']>0 for m in measured)
        note+=f'{len(measured)} 条经此处的路线中，{gained} 条最窄处改善。'
        note+='、'.join(f"{r['id']} {r['before_mm']:g} → {r['after_mm']:g} mm" for r in measured[:3])+'。'
    else:
        note+='没有可对照的经过该通口的完整动线，未把局部改善计作整条动线改善。'
    return _row(wall,name,'pass',note,routes=measured,before_mm=t['before_mm'],
                after_mm=t['after_mm'],crossing_mm=t['after_route_mm'])


def _review(brief,q):
    info=brief.get('_remodel') or {}
    if _restricted(brief,q,info):
        return dict(status='skipped',summary='按任务约束保留墙体和通口，未试改隔墙。',checks=[])
    records=info.get('evidence')
    if info.get('wall_study') is not True or not records:
        return dict(status='pending',summary='保持现状，未启动隔墙调整。',
                    checks=[_row('evidence','独立复核记录','unknown',
                    '需有明确推演委托及本版墙号、墙性与管线核查来源、现有通口编号和拟比较宽度。')])
    if source_hash(brief) is None or not isinstance(records,list):
        raise ValueError
    if any(not isinstance(r,dict) or re.search(r'待核|待验证|未核|未确认|猜测|推测|估读|假设|unverified|unknown|assumption',
                                               str(r.get('source_ref') or ''),re.I) for r in records):
        return dict(status='pending',summary='来源标记待核或记录格式异常，暂不推演。',
                    checks=[_row('source','来源核验','unknown','需与本版墙段对应的独立核查记录。')])
    if not _verified(brief,q):
        return dict(status='pending',summary='原始底图、当前方案或记录版本待复核，保留原墙。',
                    checks=[_row('revision','底图版本','unknown','请核对结构图、通口连接与记录的版次。')])
    if ((q.get('validation') or {}).get('hard_conflicts') or q.get('unresolved_routes')
            or q.get('unplaced_items')):
        return dict(status='pending',summary='原有布局未通过校审，暂不推演。',
                    checks=[_row('conflict','现有布局','risk','需先解决原案中的冲突或缺失项。')])
    report=study.study(deepcopy(q),evidence=records)
    checks=[_trial(q,t) for t in report['trials']]
    count=len(checks)
    represented={t['wall_id'] for t in report['trials']}
    if any(not isinstance(v,dict) or v.get('wall_id') not in represented for v in records):
        reasons=[s for s in report['reasons'] if not s.startswith('仅比较')]
        checks.append(_row('evidence','未进入推演的记录','unknown',
                           '。'.join(reasons[:3]) or '墙段受保护，或隔墙资料未通过核验。'))
    if not count:
        return dict(status='pending',summary='独立资料未通过核对，保留原墙和通口。',checks=checks)
    n=sum(r['status']=='pass' for r in checks)
    return dict(status='reviewed',summary=f'在独立副本比较 {count} 处既有通口，局部复核通过 {n} 处。'
                '仅供概念比较，原墙、正式动线与施工图不变。',checks=checks)


def review(brief,q):
    """Return only bounded findings. Never return a modified envelope or a drawing command."""
    try:
        return _review(brief,q)
    except study.ERRORS:
        return dict(status='pending',summary='缺少完整可核的隔墙资料，保留原结构。',
                    checks=[_row('evidence','资料完整性','unknown','请复核本版墙段、通口、分区和管线来源。')])
