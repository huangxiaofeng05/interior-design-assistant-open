"""Single source of truth for pre-review improvements and the optional sketch action."""
from hashlib import sha256
import json
from types import SimpleNamespace

from . import avoidance, mep

LABELS = {'dining_table':'餐桌', 'dining_chair':'餐椅', 'chair':'椅子', 'bench':'长凳',
          'coffee_table':'茶几', 'bed':'床', 'desk':'书桌', 'sofa':'沙发', 'bookcase':'书柜',
          'wardrobe':'衣柜', 'desk_chair':'书椅', 'nightstand':'床头柜', 'cabinet':'柜子'}


def _trial(s):
    # Capture precisely the reviewed candidate, never accept coordinates from the browser.
    accepted=None
    def capture(candidate):
        nonlocal accepted
        accepted=candidate
        return True
    report=avoidance.propose(s,accept=capture)
    return report, accepted if report['edits'] else None


def proposal(s,stamp):
    result,candidate=_trial(s)
    original=s.locked_layout
    edits=result.pop('edits')
    items={item['id']:item for item in original['placements']}
    moves=[]
    for ident,pose in sorted(edits.items()):
        item=items[ident]
        x,y=item['origin_mm']
        u,v=pose['origin_mm']
        label=LABELS.get(item['category'],item['category'])
        moves.append(dict(id=ident,label=label,dx_mm=round(u-x,2),dy_mm=round(v-y,2)))
    layout=candidate or original
    detail=mep.summary(layout,mep.analyze(layout))
    result.update(version=stamp,available=bool(candidate),moves=moves,mep=detail)
    identity=json.dumps([stamp,edits,result],sort_keys=True,allow_nan=False,ensure_ascii=False)
    result['token']=sha256(identity.encode()).hexdigest() if candidate else ''
    return result,candidate


def before_review(brief,q,log):
    """Improve an eligible draft before scoring. Never touch a human-approved plan."""
    if (q.get('validation',{}).get('hard_conflicts') or not q.get('circulation')
            or not q.get('rooms') or not q.get('placements') or not q.get('connections')
            or q.get('unresolved_routes') or q.get('unplaced_items')):
        return q
    if not q.get('envelope',{}).get('boundary_polygon'):
        return q
    session=SimpleNamespace(brief=brief,locked_layout=q,locked_layout_hash=None)
    result,candidate=_trial(session)
    if candidate is None:
        return q
    note='已在候选方案中调整 '+'、'.join(result['edits'])+'。'
    if result['route']:
        note+=f" {result['route']} 采样净宽从 {result['before_mm']:g} 增至 {result['after_mm']:g} mm。"
    candidate.setdefault('allocation_notes',[]).append(note)
    log(q['meta']['candidate_id']+' 自动避让。'+note)
    return candidate
