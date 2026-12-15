"""Compare a verified furnished layout with alternative, jointly verified uses.

Scores earn credit only from reported evidence. Missing metrics keep their
weights so a poorly documented layout cannot win by dropping a weak axis.
"""
from decimal import Decimal
import re

from . import case_studies, flex_program, plan_metrics


TITLES = dict(daylight='临窗采光', circulation='通行动线', storage='可用收纳',
              privacy='使用私密性', space='连续空地', cost='增购影响', household='家庭偏好')
_ITEM = r'(?P<item>临时办公桌|临时书桌|临时桌|书桌|办公桌|浅柜)'
_UNIT = r'(?:件|张|个|组|套)'
_PRICE = re.compile(_ITEM+r'(?P<prefix>单价(?:每'+_UNIT+r')?|每'+_UNIT+r')?(?:为|按|是|改为|[:：])?'
                    r'(?P<price>\d{1,8}(?:\.\d{1,2})?)元(?P<suffix>(?:[/／]|每)'+_UNIT+r')?'
                    r'(?![/／每至到起约左右~～\-])')
_BUDGET = r'(?:(?:增购|添置|新购|新增|购置)(?:家具)?(?:预算|费用上限|上限))'
_CAP = re.compile(_BUDGET+r'(?:上限)?(?:为|是|控制在|不超[过出]?|至多|最多|改为|限|[:：≤])?'
                  r'(\d{1,8}(?:\.\d{1,2})?)(万?)元(?![/／每至到起约左右~～\-])')


def _terms(brief):
    """Read only explicit per-piece rates and a dedicated purchase budget.

    An overall project budget or a price per metre cannot be used here.
    Latest feedback overrides earlier prices, conflicting rates stay unknown.
    """
    feedback = brief.get('feedback_constraints') or []
    sources = [brief.get('text',''), *([feedback] if isinstance(feedback,str) else feedback)]
    rates, wants = {}, []
    limited, cap = False, None
    for source in sources:
        quotes = {'work':set(), 'storage':set()}
        caps = set()
        for clause in re.split(r'[,，。；;！!\n]', re.sub(r'\s+', '', source)):
            if re.search(r'例如|假设|比如|举例|示例|并非|不是|不按', clause):
                continue
            if re.search(r'(?:取消|不设)'+_BUDGET, clause):
                limited, cap = False, None
                caps.clear()
                continue
            revoke = re.search(r'(?:取消|撤销|清除)'+_ITEM+r'(?:单价|报价)',clause)
            if revoke:
                key = 'storage' if revoke['item']=='浅柜' else 'work'
                quotes[key].clear()
                rates.pop(key,None)
                continue
            if re.search(_BUDGET, clause):
                limited = True
                limits = list(_CAP.finditer(clause))
                if not limits:
                    caps.add(None)
                for m in limits:
                    caps.add(Decimal(m[1]) * (10000 if m[2] else 1))
            for match in _PRICE.finditer(clause):
                if match['prefix'] or match['suffix']:
                    key = 'storage' if match['item']=='浅柜' else 'work'
                    quotes[key].add(Decimal(match['price']))
            # Price statements are not requests for new desks or cabinets.
            wants.append(_PRICE.sub('',clause))
        if caps:
            cap = next(iter(caps)) if len(caps)==1 else None
        for key, values in quotes.items():
            if values:
                rates[key] = next(iter(values)) if len(values)==1 else None
    return rates, limited, cap, '。'.join(wants)


def _cost(options,rates,limited,cap):
    items = [o['kind'] for o in options for _ in o['placements']]
    amount = (sum((rates[k] for k in items), Decimal('0'))
              if all(rates.get(k) is not None for k in items) else None)
    reason = ''
    if limited and items:
        if cap is None:
            reason = '增购预算未明确，暂不能确认是否符合上限。'
        elif amount is None:
            reason = '缺少明确的单件价格，无法确认增购预算。'
        elif amount > cap:
            reason = f'试算增购费 {float(amount):g} 元，超过上限 {float(cap):g} 元。'
    detail = f'增购 {len(items)} 件。'
    if amount is None:
        detail += '缺少明确单价，金额待核。'
    elif items:
        detail += f'按委托单价共 {float(amount):g} 元，未计安装和工程费。'
    if cap is not None:
        detail += f'增购上限 {float(cap):g} 元。'
    if limited and items and (cap is None or amount is None):
        score = None
    elif cap:
        score = 100*max(0,1-float(amount/cap))
        detail += '按预算余额比例计分。'
    else:
        # The search can add one desk and at most two cabinets.
        score = 100*max(0,1-len(items)/3)
        detail += '按本轮最多增购三件比较改动量。'
    return len(items), float(amount) if amount is not None else None, reason, (score,detail)


def _privacy(trial,options):
    # A room with no other recorded activities is less exposed. This is a
    # functional proxy only. It cannot establish isolation or sound levels.
    groups = flex_program.functions(trial)
    rooms = [rid for rid,g in groups.items() for _ in g.get('desk',())]
    rooms.extend(o['room_id'] for o in options if o['kind']=='shared')
    if not rooms:
        return None, '未识别办公位，无法比较共用干扰。'
    scores, details = [], []
    for rid in rooms:
        roles = groups.get(rid,{})
        conflicts = [title for k,title in [('bed','休息'),('sofa','会客'),('table','用餐')] if k in roles]
        if len(roles.get('desk',()))>1:
            conflicts.append('其他办公')
        scores.append(100/(1+len(conflicts)))
        details.append(rid+(' 与'+'、'.join(conflicts)+'共用' if conflicts else ' 未见其他活动'))
    return sum(scores)/len(scores), '，'.join(details)+'。按同室功能复用比较，隔音待核。'


def _household(text,options):
    profile = flex_program.profile(dict(text=text.replace('临时桌','临时书桌')))
    wanted = set(profile['order'])
    kinds = {o['kind'] for o in options}
    checks = []
    if 'work' in wanted:
        if re.search(r'书桌|临时桌|独立办公|办公桌|工作桌|独立书房',text):
            checks.append(('单独桌面','work' in kinds))
        else:
            checks.append(('办公用途',bool(kinds & {'work','shared'})))
    if 'shared' in wanted:
        checks.append(('分时使用','shared' in kinds))
    if 'storage' in wanted:
        checks.append(('补充收纳','storage' in kinds))
    if not checks:
        return None,'未明确新增用途，比较现有功能与改动量。'
    detail = '本轮新增用途中，'+'、'.join(label+('已覆盖' if ok else '未覆盖') for label,ok in checks)
    return 100*sum(ok for _,ok in checks)/len(checks), detail+'。'


def _weights(text,preferences):
    plan = plan_metrics.weights(text)
    weights = {k:1 for k in TITLES}
    for key in plan:
        if key in weights and plan[key]>min(plan.values()):
            weights[key]=2
    positive = '。'.join(t for t in text.split('。') if not re.search(
        r'不考虑|不需要|不优先|不要求|不重视|无需|取消|放弃|忽略|不必|不要',t))
    if re.search(r'私密|隐私|安静|视频会议|在家开会|独立办公', positive):
        weights['privacy']=2
    if re.search(r'省钱|控制成本|低成本|省预算|少买|预算优先|费用优先|少添', positive):
        weights['cost']=2
    # Up to two complementary roles. Covering both should normally outweigh
    # the incentive to buy nothing when both are explicitly requested.
    weights['household']=4 if preferences is not None else 0
    total = sum(weights.values())
    return {key:value/total for key,value in weights.items()}


def evaluate(brief,base,trial,options):
    """Return evidence for the trial only. The caller verifies all hard checks."""
    rates,limited,cap,text = _terms(brief)
    added,cost,reason,impact = _cost(options,rates,limited,cap)
    # Use only the four required measurements. The caller already verified
    # comfort and scene interactions on the combined layout.
    values = {}
    for key,fn in [('daylight',plan_metrics._daylight),('space',plan_metrics._space),
                   ('storage',lambda q:plan_metrics._storage(q,brief)),
                   ('circulation',lambda q:plan_metrics._circulation(q,q.get('validation') or {}))]:
        try:
            row = fn(trial)
            values[key] = row['score'],row['evidence']
            if key=='daylight' and row['score'] is not None and re.search('办公|工位|书桌|临时桌',text):
                points = [o['items'][0] for o in options if o['kind'] in ('work','shared')]
                if points:
                    link = next((r for r in row['metrics']['links'] if r['item']==points[0]),None)
                    place = (f"距 {link['window']} 约 {link['distance_mm']/1000:.2f} m"
                             if link else '直达外窗待核')
                    values[key] = ((row['score']+(link['score'] if link else 0))/2,
                                   row['evidence']+'办公点'+place+'，与全屋各占一半。')
        except case_studies.ERRORS:
            values[key] = None,TITLES[key]+'待核。'
    values.update(cost=impact,household=_household(text,options))
    try:
        values['privacy'] = _privacy(trial,options)
    except case_studies.ERRORS:
        values['privacy'] = None,'家具功能与分区资料不全，私密性待核。'
    weights = _weights(text,values['household'][0])
    metrics = []
    for key,title in TITLES.items():
        score,detail=values[key]
        metrics.append(dict(key=key,title=title,score=None if score is None else round(score,2),
                            weight=weights[key],detail=detail))
    score = round(sum((m['score'] or 0)*m['weight'] for m in metrics),2)
    missing = [m['title'] for m in metrics if m['score'] is None and m['weight']]
    summary = f'多目标得分 {score:g}，新增 {added} 件家具。'
    if missing:
        summary += '、'.join(missing)+'资料不足，保留权重但不加分。'
    return dict(score=score,metrics=metrics,cost=cost,added=added,summary=summary+reason,
                eligible=not reason,reason=reason)
