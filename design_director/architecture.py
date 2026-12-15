"""Architectural methods for the existing design stages. No separate model or approvals."""
from hashlib import sha256
from pathlib import Path

BUNDLED = Path(__file__).resolve().parents[1] / 'interior-design-skills' / 'skills'
# SKILL.md from liu4668/architecture-ai-skill-library, e574de14c751017285e0185f8423040f880a38dc.
METHODS = {
    'floor': ('analyze-architectural-floor-plan', '平面图分析', '底图识别与空间规划',
              '2c1f1e3072c9beb0c091c370f64969ba2691c813363c4ede86d3cf407857244d'),
    'dimensions': ('estimate-architectural-dimensions', '尺度估算', '底图标定与复核',
                   '0b4519b5f49ced702f3892a17f8458c2d2b157916800b36601135cd2a5a6a4a2'),
    'check': ('check-architectural-design', '设计问题检查', '冲突检查与返修',
              'b57d1667a94102bf68458338e6222087b0dccb27de605e4ea81c40914b712ca2'),
    'critique': ('critique-architectural-scheme', '方案评图', '设计总监择优',
                 '97fc67e20cc9ce848b18a704a07486b3e131f1e8d1e53e320e99a6b9fe31a6df'),
    'render': ('analyze-architectural-rendering', '效果图分析', '视觉审图',
               '0d34c0625438e47a1158d8a35ca9b785442e7823ad332b468dbe8cce87796266'),
}


def method(key):
    """Load just the method, decision rules and limits from a known revision."""
    from project_engine import SKILLS
    name, _, _, expected = METHODS[key]
    for root in (SKILLS, BUNDLED):
        try:
            raw = (root / name / 'SKILL.md').read_bytes()
        except OSError:
            continue
        if sha256(raw).hexdigest() != expected:
            continue
        text = raw.decode('utf-8')
        return (text[text.index('## 4.'):text.index('## 6.')]
                + text[text.index('## 7.'):text.index('## 8.')]).strip()
    return ''


def guide(*keys, review=False):
    parts = {k: text for k in keys if (text := method(k))}
    if not parts:
        return ''
    prompt = '\n以下为本阶段适用的建筑分析方法，只检查当前输入能支持的内容。\n'
    for key, text in parts.items():
        name, title, _, _ = METHODS[key]
        prompt += f'\n【{title} · {name}】\n{text}\n'
    prompt += ('严格沿用本阶段指定的 JSON、数量、评分和状态字段。仅在已有证据或建议字段说明不确定性。'
               '不得改变任务范围、编造实测、代替审批或另附报告。')
    if 'render' in parts:
        prompt += '只有 frames 含 render 时才有独立效果图。草图偏差与效果图观察分开记录。'
    if review:
        prompt += ('\n可在每个 reviews 元素内补充 architecture 对象。只用这些键 ' + '、'.join(parts)
                   + '，每键给 0 至 2 条记录，格式为 [{"level":"确定或推测或无法判断","target":"本案实际对象编号或whole",'
                   '"evidence":"位置、依据与影响","action":"保留或调整建议及验证方法"}]。'
                   'check 有问题时加 priority 字段，取 P0 至 P3。critique 写具体保留项或修改代价。'
                   '这些观察不能替代 checks、tradeoffs 和 experience_red_flags。')
    return prompt + '\n'


def observations(raw, layout):
    """Allow only short, candidate-specific reviewer notes. They do not grant approval."""
    if not isinstance(raw, dict):
        return {}
    ids = {'whole', 'BOUNDARY'}
    for container, groups in ((layout, ('rooms', 'placements', 'zones', 'circulation')),
                              (layout.get('envelope', {}), ('walls', 'openings'))):
        for group in groups:
            ids.update(item['id'] for item in container.get(group, []) if item.get('id'))
    result = {}
    for key in ('check', 'critique'):
        rows = raw.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows[:2]:
            if not isinstance(row, dict) or row.get('level') not in ('确定', '推测', '无法判断'):
                continue
            if not isinstance(row.get('target'), str) or row['target'] not in ids:
                continue
            if not all(isinstance(row.get(k), str) and 0 < len(row[k].strip()) <= 200
                       for k in ('evidence', 'action')):
                continue
            note = {k: row[k].strip() for k in ('target', 'level', 'evidence', 'action')}
            if key == 'check' and row.get('priority') in ('P0', 'P1', 'P2', 'P3'):
                note['priority'] = row['priority']
            result.setdefault(key, []).append(note)
    return result


def report(session):
    """Build a read-only view for the current selection, also for saved projects."""
    import layout_validator as lv
    from .architecture_evidence import build, render_status
    layout = session.locked_layout
    decision = (session.director or {}).get('decision') or {}
    version = session.locked_layout_hash
    candidate = (layout or {}).get('meta', {}).get('candidate_id')
    if (not candidate or not version or decision.get('candidate_id') != candidate
            or decision.get('layout_hash') != version or lv.exact_layout_hash(layout) != version):
        return None
    evidence = build(session)
    notes = observations(decision.get('observations'), layout)
    package = session.sketch_package or {}
    visual = package.get('visual_review') or {}
    current = package.get('bound_layout_hash') == version
    render, reviewed = render_status(visual if current else {})
    summaries = {
        'floor': '按本版底图核对空间、墙体和开口。',
        'dimensions': '核对标注与参照，换算尺寸仅供方案推敲。',
        'check': '按本版校审结果列出风险和复核方法。',
        'critique': '结合任务书和候选比较，列出保留项与代价。',
        'render': '独立效果图已与平面、草图对照。' if reviewed else (
            '已有独立效果图，尚缺可核对的评审记录。' if render else '本版暂无可核对的独立效果图，意向草图单独审查。'),
    }
    skills = []
    for key, (name, title, stage, _) in METHODS.items():
        additional = notes.get(key, [])
        rows = evidence.get(key, [])
        if key == 'render' and not current:
            rows = []
        status = 'local' if any(r['level'] != '无法判断' for r in rows) else 'waiting'
        summary = summaries[key]
        if key == 'render':
            status = 'reviewed' if reviewed else 'waiting'
        if additional:
            status = 'reviewed'
            summary += '含总监评审意见。'
        if not method(key):
            status = 'unavailable'
            summary = '未找到已核对的技能文件，仅列现有项目记录。'
        findings = [dict(r, evidence='总监意见 · ' + r['evidence'],
                         target='全图' if r['target'] == 'whole' else r['target']) for r in additional]
        findings.extend(rows)
        if key == 'check' and additional:
            findings.sort(key=lambda item: item.get('priority', 'P4'))
        skills.append(dict(id=name, title=title, stage=stage, status=status,
                           summary=summary, findings=findings[:6]))
    return dict(candidate=candidate, layout_hash=version, skills=skills)
