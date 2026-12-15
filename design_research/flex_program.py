"""Read the household request and compare actual uses, without assigning resident identities."""
from collections import defaultdict
import re
import space_planner as sp
from design_director import usability
from . import home_moves, remodel, plan_variants

FOCUS={'work':r'居家办公|办公位|工作位|工作区|书桌|学习角|学习位|在家办公|临时办公|居家工作|办公|工位|工作桌',
       'storage':r'收纳|浅柜|储物|储藏',
       'daylight':r'采光|临窗|自然光|靠窗',
       'shared':r'一室多用|分时|兼用|共用|错时|共享|不添家具|不加家具|不增加家具',
       'quiet':r'安静|隐私|独立办公|视频会议|在家开会',
       'child':r'儿童|孩子|小孩|亲子|陪读',
       'elder':r'长辈|老人|老年|适老|父母|三代'}
LABEL={'work':'居家办公','storage':'增加收纳','daylight':'临窗条件','shared':'分时共用',
       'quiet':'安静与隐私','child':'学习与陪伴','elder':'长辈通行'}
NEG=r'(?:不要|不必|不考虑|不需要|不做|禁止|无须|无需|取消|不允许|不用|不能|不得|别|不设|不加|不放|不借用|不借|不添|不安排|不占用|不新增)'
ROOM=r'(?:主卧|次卧|客卧|卧室|卧房|客厅|餐厅|餐区|餐桌|儿童房|单人卧室|书房|R\d+)'
BORROW=r'空间借用|借用空间|借用方案|借用分区|功能复用|功能分区|复合空间|弹性空间|空间复用|多功能区|分区重组|空间重构'
NO_NEW=r'不(?:要|允许|能|用|得|可|再)?(?:增添|增加|添置|加|新增|添|购置)(?:任何|新)?家具|仅用现有家具|只用现有家具'


def profile(brief):
    parts=[brief.get('text',''),*brief.get('feedback_constraints',[])]
    ordered=[]
    banned=set()
    only=None
    for source in parts:
        for clause in re.split('[，,。；;！!\n]|改为|改成',source):
            if re.search(ROOM,clause) and re.search(NEG,clause):
                # Room-specific refusals must not prevent a search in other rooms.
                continue
            if re.search(r'(?:仅|只)(?:要|看|考虑|比较|试放|做|需|保留|安排|需要)',clause):
                kinds={k for k in ('work','storage','shared') if re.search(FOCUS[k],clause)}
                if kinds:
                    only=kinds
            for key,pattern in FOCUS.items():
                if re.search(NEG+r'.{0,5}(?:'+pattern+')',clause):
                    banned.add(key)
                    if key in ordered:
                        ordered.remove(key)
                elif re.search(pattern,clause):
                    banned.discard(key)
                    if key not in ordered:
                        ordered.append(key)
    text='。'.join(parts)
    frozen=bool(brief.get('_designer_receipt') or (brief.get('_dispatch') or {}).get('freeze')
                or (brief.get('_optimization') or {}).get('frozen') or (brief.get('_remodel') or {}).get('frozen')
                or home_moves._FROZEN.search(text) or re.search(remodel.FREEZE,text))
    disabled=bool(re.search(NEG+r'.{0,4}(?:'+BORROW+')|不借用空间|不借空间|不做借用',text))
    if 'work' in banned or re.search(r'独立(?:封闭)?(?:书房|办公)|(?:办公|工作|学习).{0,5}(?:同时|不能影响).{0,4}(?:用餐|吃饭)|'+
                                    NEG+r'.{0,5}(?:餐桌|餐区|餐厅|共用|兼用|分时)',text):
        banned.add('shared')
    if only:
        banned.update({'work','storage','shared'}-only)
    if re.search(NO_NEW,text):
        banned.add('storage')
        banned.add('work')
    return dict(order=ordered,labels=[LABEL[k] for k in ordered if k not in banned],
                blocked=sorted(banned),frozen=frozen,disabled=disabled,text=text)


def functions(q):
    groups=defaultdict(lambda:defaultdict(list))
    for p in q['placements']:
        role=usability._kind(p)
        if p['category'] in sp._TABLE:
            role='table'
        if role:
            groups[p.get('room_id')][role].append(p)
    return groups


def zones(q,pr):
    """Use placed objects even when labels are provisional."""
    groups=functions(q)
    names={'bed':'睡眠','sofa':'会客','desk':'办公学习','table':'用餐','wardrobe':'收纳'}
    rows=[]
    for r in q['rooms']:
        rid=r['id']
        g=groups.get(rid)
        if not g or not any(k in g for k in ('table','sofa','bed','desk')):
            continue
        roles=[names[k] for k in names if k in g]
        ids=[p['id'] for k in names for p in g.get(k,())]
        extra=''
        if 'bed' in g:
            if 'desk' in g:
                extra='睡眠与学习共处一室，夜间工作要考虑对休息的影响。'
            else:
                extra='若借用卧室，需保留床侧通道和休息时间。'
            if 'elder' in pr['order']:
                extra+='长辈床位已标注。' if any(p.get('resident')=='elder' for p in g['bed']) else '未确认长辈使用此床。'
        elif 'table' in g and 'sofa' in g:
            extra='餐桌与沙发同区，需错开会客、就餐和通话。'
        elif 'desk' in g and 'sofa' in g:
            extra='工作与会客同区，无法据此确认隔音。'
        row=dict(title=(r.get('name') or rid)+' · '+' / '.join(roles),
                 detail='依据本版家具位置判断。'+extra,items=ids,room_id=rid)
        rows.append(row)
    return rows


def permitted(pr,q,rid,kind):
    if pr['disabled'] or pr['frozen'] or kind in pr['blocked']:
        return False
    text=pr['text']
    r=next(r for r in q['rooms'] if r['id']==rid)
    name=r.get('name') or rid
    roles=functions(q)[rid]
    terms=[rid,name]
    if 'bed' in roles:
        terms+=['卧室','卧房','睡眠区']
    if 'sofa' in roles:
        terms+=['客厅','会客区']
    if 'table' in roles:
        terms+=['餐厅','餐区','餐桌']
    pattern='(?:'+'|'.join(re.escape(t) for t in terms)+')'
    if plan_variants._locked(pattern,text):
        return False
    for clause in re.split('[，,。；;！!\n]',text):
        if not re.search(pattern,clause) or not re.search(NEG,clause):
            continue
        work=bool(re.search(FOCUS['work'],clause))
        store=bool(re.search(FOCUS['storage']+'|柜',clause))
        if not (work or store) or (work and kind in ('work','shared')) or (store and kind=='storage'):
            return False
    if kind=='work':
        if 'quiet' in pr['order'] and 'sofa' in roles:
            return False
        if 'elder' in pr['order'] and any(p.get('resident')=='elder' for p in roles.get('bed',[])):
            return False
        if re.search('独立(?:封闭)?(?:书房|办公)|封闭书房',text) and any(k in roles for k in ('sofa','table','bed')):
            return False
    for match in re.finditer(r'(?:只|仅)(?:许|允许|考虑|可|能)?(?:借用|在|用)(主卧|次卧|卧室|单人卧室|客厅|餐厅|餐区|R\d+)',text):
        if match[1] not in terms:
            return False
    return True


def shared(q,pr):
    """Reserve the existing tabletop between meals, with a paired chair and actual pullback."""
    for p in q['placements']:
        if (p['category'] not in sp._TABLE or not p.get('group_id')
                or not permitted(pr,q,p['room_id'],'shared')):
            continue
        w,d=sorted([p['size_mm']['width'],p['size_mm']['depth']],reverse=True)
        if w<700 or d<450:
            continue
        seats=[a for a in q['placements'] if a['category'] in sp._CHAIR and a.get('room_id')==p['room_id']
               and a.get('group_id')==p['group_id'] and (a.get('pullback_mm') or 0)>0
               and str(a.get('front_axis')).lower()=='+y' and sp._facing(a,p)]
        if not seats or sp.use_conflicts(q):
            continue
        chair=seats[0]
        yield dict(kind='shared',room_id=p['room_id'],title='餐桌分时办公',
                   detail=f"复用 {p['id']} 和 {chair['id']}，非用餐时借用桌面，饭前收起电脑。",
                   items=[p['id'],chair['id']],status='pass',placements=[],
                   operation_mm=sp._footprint(chair),route=None,metrics=[
                       dict(title='现有桌面',detail=f'{w:g} × {d:g} mm，需核对可用台面和桌下净空。'),
                       dict(title='试算退椅量',detail=f"{chair['pullback_mm']:g} mm，按本版餐椅记录。")],
                   tradeoff='不新增家具，不占用额外地面。同一桌面无法同时完整用于办公和就餐，插座与视频通话私密性待核。')
