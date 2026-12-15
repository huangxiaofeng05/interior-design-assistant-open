"""Compare fully checked alternatives within and across complete floor plans."""
from copy import deepcopy
from itertools import combinations
import re

import layout_validator as lv
from design_research import bundle_metrics
from . import home_review

# At most 3 desks, 1 shared table and 3 cabinets are generated per plan.
# 4 * 3 desk/cabinet pairs, 3 cabinet pairs and 4 * 3 triples.
MAX_COMBINATIONS=27


def _groups(options):
    """Cover different uses before spending the remaining geometry budget."""
    groups={}
    for size in (2,3):
        for group in combinations(options,size):
            cabinets=sum(o['kind']=='storage' for o in group)
            if cabinets>2 or size-cabinets>1:
                continue
            key=tuple(sorted(o['kind'] for o in group))
            groups.setdefault(key,[]).append(group)
    picks=[]
    while groups:
        for key in list(groups):
            picks.append(groups[key].pop(0))
            if not groups[key]:
                del groups[key]
    return picks[:MAX_COMBINATIONS],max(0,len(picks)-MAX_COMBINATIONS)


def _label(group):
    return ' ＋ '.join(o['title'] for o in group) or '原方案'


def compare(brief,q,plan,home,cache):
    from . import bundle_fit
    name=plan['id']
    options=plan['options']
    groups,omitted=_groups(options)
    entries=[]
    rejected=[]
    if home is None and groups:
        home=home_review._evidence(brief,q)
    checks=[(),*((o,) for o in options),*groups]
    for index,group in enumerate(checks):
        key=tuple(sorted(p['id'] for o in group for p in o['placements']))
        if len(group)<=1:
            trial=cache[key] if key else q
            checked=group
        else:
            trial,checked,reason=bundle_fit.verify(brief,q,list(group),home,known=cache.get(key))
            if trial is None:
                rejected.append(dict(title=_label(group),reason=reason))
                continue
            cache[key]=trial
        item=bundle_metrics.evaluate(brief,q,trial,checked)
        ident=f'{name}-{index:02d}'
        item.update(id=ident,title=_label(checked),items=[i for o in checked for i in o['items']],
                    option_ids=[o['id'] for o in checked],layout_hash=lv.exact_layout_hash(trial),
                    marks=[dict(operation_mm=o['operation_mm'],route=o.get('route')) for o in checked],
                    instruction='采用组合 '+ident if item['eligible'] and item['added'] else '')
        entries.append(item)
    return dict(id=name,entries=entries,checked=len(checks),omitted=omitted,rejected=rejected)


def _dominates(x,y):
    """No tradeoff is needed only if every weighted dimension is at least as good."""
    pairs=[(a['score'],b['score']) for a,b in zip(x['metrics'],y['metrics']) if a['weight']]
    if any((a is None)!=(b is None) for a,b in pairs):
        return False
    paired=[(a,b) for a,b in pairs if a is not None]
    return all(a>=b for a,b in paired) and any(a>b for a,b in paired)

def select(plans,chosen):
    eligible=[e for plan in plans for e in plan['entries'] if e['eligible']]
    if not eligible:
        return None
    for plan in plans:
        for e in plan['entries']:
            e['frontier']=e['eligible'] and not any(_dominates(x,e) for x in eligible)
    # Exact score ties prefer fewer additions and the already selected floor plan.
    winner=max(eligible,key=lambda x:(x['score'],x['frontier'],-x['added'],x['id'].startswith(chosen+'-')))
    base=next(e for e in eligible if e['id']==chosen+'-00')
    lost=sum(len(p['rejected']) for p in plans)
    cap=sum(p['omitted'] for p in plans)
    budget=sum(not e['eligible'] for p in plans for e in p['entries'])
    summary=(f"比较 {len(plans)} 套平面，{len(eligible)} 个选项可参与择优，"
             f"合并复核排除 {lost} 项，费用限制排除 {budget} 项。"
             f"推荐 {winner['id']}「{winner['title']}」，{winner['score']:g} 分，"
             f"当前草图 {chosen} 原方案 {base['score']:g} 分。")
    if cap:
        summary+=f"另有 {cap} 个组合超出本轮试算数量，未作判断。"
    return dict(selected=winner['id'],summary=summary,plans=plans)


def options_of(plan,entry):
    options={o['id']:o for o in plan['options']}
    return [dict(options[i],**m) for i,m in zip(entry['option_ids'],entry['marks'],strict=True)]


def previews(report,layouts):
    from .flex_review import _combined_preview
    data={p['id']:p for p in report['plans']}
    for row in report.get('portfolio',{}).get('plans',[]):
        plan=data[row['id']]
        for entry in row['entries']:
            opts=options_of(plan,entry)
            entry['preview']=(_combined_preview(layouts[row['id']],opts)
                              if opts else plan['base_preview'])


def automatic(brief):
    """Opt-in for promoting a new arrangement before the first sketch is drawn."""
    enabled=False
    for text in [brief.get('text',''),*brief.get('feedback_constraints',[])]:
        for clause in re.split('[，,。；;！!\\n]',text):
            if re.fullmatch(r'\s*(?:请)?自动(?:采用|应用|落位)(?:最佳|最优|推荐)组合\s*',clause):
                enabled=True
            if re.search(r'(?:不|别|取消|禁止|无需|不要|不再)(?:自动)?(?:采用|应用|落位)|仅(?:看|比|试)|只(?:看|比较|试放)|不改(?:原图|布局|家具)',clause):
                enabled=False
    return enabled and not brief.get('_designer_receipt')


def command(text):
    match=re.fullmatch(r'\s*采用组合\s*(C[0-9]+(?:-R[12])?-\d{2})[。！!]?\s*',text,re.I)
    return match[1].upper() if match else None


def apply(session,ident,adapters,*,auto=False):
    """Reconstruct from the signed server record, then recheck before committing."""
    from workflow_orchestrator import WorkflowState
    from house_bridge import review
    from . import decisions,flex_review,bundle_fit
    if auto:
        if session.state!=WorkflowState.SCORE_RANK or not automatic(session.brief):
            raise ValueError('当前任务未启用组合自动落位。')
        decisions._guard_base(session)
    else:
        if session.state!=WorkflowState.HUMAN_GATE_1:
            raise ValueError('只能从本版草图选择组合。')
        decisions.guard(session)
    report=flex_review.current(session)
    port=(report or {}).get('portfolio')
    if not port or auto and ident!=port['selected']:
        raise ValueError('组合记录已失效，请先查看当前草图。')
    pick=next(((p['id'],e) for p in port['plans'] for e in p['entries'] if e['id']==ident),None)
    if not pick:
        raise ValueError('当前草图没有此组合编号。')
    name,entry=pick
    peer=auto and name!=report['selected']
    if not entry['eligible'] or (not peer and not entry['instruction']):
        raise ValueError(entry['reason'] or '此选项无需增设家具或无法采用。')
    plan=next(p for p in report['plans'] if p['id']==name)
    base=session.locked_layout if name==report['selected'] else next((r['layout']
        for r in session.brief.get('_pool',[]) if r['layout']['meta']['candidate_id']==name),None)
    if (not base or lv.exact_layout_hash(base)!=plan['layout_hash'] or
            any(base.get(k)!=session.locked_layout.get(k) for k in ('base_revision','envelope','rooms','connections'))):
        raise ValueError('平面版本已改变，请重新计算组合。')
    options=options_of(plan,entry)
    if options:
        trial,checked,reason=bundle_fit.verify(session.brief,base,options)
    else:
        # A different existing layout can win even without additional furniture.
        # Keep its checked geometry and use the same professional review path.
        trial,checked,reason=deepcopy(base),[],''
    if trial is None:
        raise ValueError(reason)
    if lv.exact_layout_hash(trial)!=entry['layout_hash']:
        raise ValueError('组合复算后布局与预览不符，保留原草图。')
    current=bundle_metrics.evaluate(session.brief,base,trial,checked)
    if not current['eligible'] or any(current[k]!=entry[k] for k in ('score','added','cost','metrics')):
        raise ValueError('费用、指标或约束发生变化，请重新计算。')
    additions=[p for o in checked for p in o['placements']]
    ids=[p['id'] for p in additions]
    sizes='、'.join(f"{p['id']} {p['size_mm']['width']:g} × {p['size_mm']['depth']:g} mm" for p in additions)
    amount=current['cost']
    expense=('缺少单件价格，增购金额待核。' if amount is None else
             f"按委托单价试算增购费 {amount:g} 元，未含安装和工程费。")
    note=(f"已按平面 {name} 采用组合 {ident}「{entry['title']}」，新增 {len(ids)} 件家具。"
          + (sizes+'。'+expense if sizes else '') + "组合已重新评审，仍需审核本版草图。")
    receipt=dict(id=ident,title=entry['title'],auto=auto,source_hash=plan['layout_hash'],
                 cost=current['cost'],score=current['score'],message=note)
    revised=review._regenerate(session,trial,ids,adapters,bundle=receipt)
    session.__dict__.update(revised.__dict__)
