"""Resolve the commission from original client text. No authority to approve drawings."""
from copy import deepcopy
import re

# Only client text and later layout revisions can set scope. Model prose, research,
# filenames and task summaries must never become additional user requirements.
WHOLE=r'全案(?:设计)?|整屋设计|全屋(?:室内)?设计|整套(?:住宅|室内)?设计|全流程设计|整套方案和施工图'
DRAW_SET=(r'(?:全屋|全套|全房|整套|整屋|完整|所有|各专业|一套)(?:的)?(?:住宅)?(?:室内|精装)?施工图(?:纸)?(?!专业联动|联动|深化)'
          r'|施工图全套|(?:一套|整套|全套|全屋|完整)?(?:住宅)?(?:室内|精装)?(?:工程|施工)图册')
FLAT=r'(?:仅|只)(?:需|需要|想|想要|要|做|出|看|画|保留|提供|生成|给我|给|绘制){0,3}(?:一套)?(?:家具|户型|布置|二维|2D)?平面(?:图|布局|方案|布置)?|仅限平面'
NO_CAD=r'(?:不需要|无需|不要|不用|暂不|先不|不|取消|跳过)(?:再|做|画|出|生成|提供|绘制){0,3}(?:全套|全屋|任何)?施工图'
NEG=r'(?:取消|停止|拒绝|别|勿|不需要|不允许|不考虑|不希望|禁止|不再|不要|不用|不做|不出|无需|不想|暂不|先不|不含|不包括|跳过|不)(?:再|做|出|给|用|画|任何|调整|做了|进行|考虑|启动|自动|开启|生成|启用|提供|全部|安排|包含|增加|新增|试放|试排|的){0,4}$'
STORAGE=r'收纳(?:要|想|再|能|尽量|空间|地方|量|柜|希望|可以|需要|得|做|增加|大|更多|更|多|够|不够|足|充足|充裕|丰富)|(?:加大|做足|增加|加强|重视|多做|扩大|留出|考虑|解决|需要|想要|多点|更多|补充|优先).{0,6}收纳|东西多|没地方放|储物空间'
LIFE=r'在家办公|居家办公|在家开会|写作业|亲子阅读|三代同堂|三代同住|抢卫生间|争用卫生间|通道.{0,5}(?:宽|挤)|动线.{0,5}(?:顺|短|绕)|(?:不|别)(?:要)?挡窗|少走路|同时用餐|餐桌.{0,4}坐.{0,3}人'
HOME=r'[一二两三四五六七八1-8](?:室|居|房)[一二两三四五六七八1-8](?:厅|卫)'
BUDGET=r'预算(?:上限|控制在|不要超过|不超过|不高于|约为|约|为|是|最多|限制在|在|改成|改为|调整到|不超|含税|总计|\s|[:：]){0,6}(?:人民币|￥|¥)?\s*(?:[0-9]+(?:\.\d+)?|[零一二两三四五六七八九十百千万]+)\s*(?:万(?:元)?|元|块钱?|[wW])(?:左右|以内|以下|上下)?'
LABELS={'concepts':'空间概念与方案比较','remodel':'户型诊断与改造比较','optimization':'家具、收纳与动线优化',
        'joinery':'柜体与厨卫深化','coordination':'施工图专业联动'}
TRADES=dict(ceiling='顶面',lighting='照明',power='插座',plumbing='给排水',floor='地面',walls='墙面',elevations='立面')


def _lines(brief):
    return [brief.get('text',''),*brief.get('feedback_constraints',[])]


def _clauses(brief):
    for line in _lines(brief):
        for c in re.split('[，,。；;！？!?\\n]',line):
            if c.strip():
                yield c.strip()


def _negative(text,match):
    return bool(re.search(NEG,text[:match.start()].rstrip()) or
                re.fullmatch('(?:先|暂时|这次|本次)?(?:不做|不用|不要|不需要|取消|跳过)(?:了)?',text[match.end():]))


def trade_sources(brief):
    """Translate aliases only for the trade parser, with narrow instructions after broad ones."""
    from design_research.coordination import ALL,SCOPES
    plan_only=False
    exclusions=set()
    trade_names={'机电':'水电定位','水电':'水电定位','给排水':'给排水定位','插座':'插座定位','灯光':'灯光设计','灯位':'灯位图',
                 '地面':'地面铺装','顶面':'顶面布置','墙面':'墙面铺装','立面':'立面展开','吊顶':'吊顶布置'}
    for clause in _clauses(brief):
        broad=re.search(WHOLE+'|'+DRAW_SET,clause)
        if re.search(FLAT+'|'+NO_CAD,clause):
            plan_only=True
            yield '取消专业联动'
            continue
        if broad and not _negative(clause,broad) and not re.search(ALL,clause):
            plan_only=False
            yield '全屋施工图专业联动'
            for key in sorted(exclusions):
                yield '不做'+trade_names[key]
        elif broad and _negative(clause,broad):
            yield '取消专业联动'
        explicit=re.search(ALL,clause)
        if explicit and not _negative(clause,explicit):
            plan_only=False
        if plan_only and re.search(r'恢复|重新出|改做|改成|改为|增加|加上|补上|还要',clause) and (
                any(re.search(p,clause) for p in SCOPES.values()) or any(k in clause for k in trade_names)):
            plan_only=False
        if plan_only:
            continue
        clause=re.sub(r'水电(?:施工图|图纸|图|深化|设计|布置|点位)','水电定位',clause)
        clause=re.sub(r'给排水施工图','给排水图',clause)
        yield clause
        # A shared verb applies to each named trade in a list, e.g. 不做水电和吊顶.
        action=None
        previous=0
        for m in re.finditer('|'.join(trade_names),clause):
            name=m[0]
            prefix=clause[previous:m.start()]
            if _negative(clause,m):
                action=False
            elif re.search('恢复|重新|改做|加上|增加|重新出|改为|还要|补上',prefix):
                action=True
            elif not re.fullmatch(r'(?:定位|图|设计|布置|展开|施工图)?[和与及、\s]+',prefix):
                action=None
            previous=m.end()
            if action is False:
                exclusions.add(name)
                yield '不做'+trade_names[name]
                if name=='机电':
                    yield '不做灯光设计'
            elif action:
                exclusions.discard(name)
                yield trade_names[name]


def changes(text):
    from design_research import coordination,joinery,optimization,remodel
    return (coordination.changes(text) or bool(re.search('|'.join([
        WHOLE,DRAW_SET,FLAT,NO_CAD,STORAGE,LIFE,joinery.REQUEST,optimization.REQUEST,
        remodel.REQUEST,'水电(?:施工图|设计|图|深化)|取消优化|不做定制|取消定制|只做诊断|恢复优化|预算',
        '恢复(?:水电|给排水|灯光|插座|立面|地面|墙面|顶面|吊顶)'
    ]),text)))


def _row(key,mode,reason):
    return dict(key=key,name=LABELS[key],mode=mode,reason=reason)


def _quote(s):
    return '「'+s[:66]+('…' if len(s)>66 else '')+'」'


def resolve(brief):
    """Routing recommendation. A missing or rejected base stays in intake."""
    from design_research import concepts,remodel,optimization,joinery,coordination
    if not (brief.get('base_audit') or {}).get('ready'):
        return None
    clauses=list(_clauses(brief))
    whole=flat=budget=need=home=storage=draw_only=''
    limits=[]
    decision={}
    patterns=dict(concepts=concepts.TRIGGER,remodel=remodel.REQUEST,
                  optimization=optimization.REQUEST+'|(?:主动)?优化(?!户型)',
                  joinery=joinery.REQUEST+'|定制(?:家具|柜体|柜)?',
                  coordination=coordination.ALL)
    for c in clauses:
        if re.search(FLAT,c):
            flat=c
            limits.append(c)
        if re.search(NO_CAD,c):
            draw_only=c
            limits.append(c)
        if re.search(remodel.NO_WALL+'|'+remodel.FREEZE+'|'+remodel.KEEP_ROOMS+'|'+remodel.SINGLE,c):
            limits.append(c)
        m=re.search(WHOLE,c)
        if m:
            if _negative(c,m):
                whole=''
            else:
                whole=c
                flat=draw_only=''
        if re.search(DRAW_SET+'|'+coordination.ALL,c) and not re.search(NO_CAD,c):
            match=re.search(DRAW_SET+'|'+coordination.ALL,c)
            if not _negative(c,match):
                flat=draw_only=''
        if re.search('取消预算|预算不限|不限制预算|不设预算',c):
            budget=''
        elif (m:=re.search(BUDGET,c)):
            budget=m[0]
        if (m:=re.search(STORAGE,c)) and not _negative(c,m):
            storage=c
        if re.search(LIFE,c):
            need=c
        if re.search(HOME,c):
            home=c
        for key,pat in patterns.items():
            for m in re.finditer(pat,c):
                if key=='optimization' and m[0]=='优化' and not re.search(
                        '取消|不做|不要|不用|无需|停止|恢复|开启|再做|重启|启用',c[:m.start()]):
                    continue
                decision[key]=(not _negative(c,m),c)
    rows=[dict(key='planning',name='底图、空间规划与几何校审',mode='base',
               reason='依据本版底图和任务书校验空间、家具与通行。')]
    triggers={'concepts':flat or whole or need or home,'optimization':flat or whole or storage or need or home,
              'joinery':whole,'remodel':'','coordination':whole}
    options=coordination.request(brief)
    explicit={'concepts':concepts.request(brief),'remodel':remodel.request(brief),
              'optimization':optimization.request(brief),'joinery':joinery.request(brief)}
    # A controlled tier study keeps its baseline. Inferred furniture re-placement
    # would invalidate the before/after comparison. Explicit combinations still run.
    if explicit['remodel'] and not whole:
        triggers['concepts']=triggers['optimization']=''
    no_cabinet_draw=bool(flat or draw_only)
    for c in clauses:
        if re.search('(?:不出|不做|不画|不要|取消|无需)(?:任何)?(?:柜体|柜子|定制柜|柜)(?:图|立面|剖面|节点|施工图)',c):
            no_cabinet_draw=True
        elif re.search('恢复|增加|重新出|补上',c) and re.search('柜.{0,6}(?:图|立面|节点|剖面)',c):
            no_cabinet_draw=bool(flat or draw_only)
    blocked=[]
    for key in LABELS:
        on,source=decision.get(key,(None,''))
        trigger=triggers[key]
        if key=='coordination':
            if options:
                enabled='、'.join(title for k,title in TRADES.items() if options[k])
                rows.append(_row(key,'auto' if whole and on is None else 'explicit',
                                 '按本次委托安排'+enabled+'。资料不足的点位保留待核。'))
            elif flat or draw_only or on is False or whole or any(re.search(DRAW_SET,c) for c in clauses):
                rows.append(_row(key,'excluded',_quote(flat or draw_only or source or '未委托专业图')+'，不安排专业联动图。'))
            continue
        if (key=='joinery' and flat) or on is False:
            rows.append(_row(key,'excluded',_quote(flat if key=='joinery' and flat else source)+'，本版跳过。'))
        elif explicit[key] or on:
            rows.append(_row(key,'explicit',_quote(source)+'，按原话执行。' if source else '按明确的专项要求核对。'))
        elif trigger:
            reasons=dict(concepts='比较功能关系和空间构思。',optimization='复查日常通行、收纳和家具操作空间。',
                         joinery='核对已有柜体，试放建议不写入施工清单。')
            rows.append(_row(key,'auto',_quote(trigger)+'，'+reasons[key]))
    modes={r['key']:r['mode'] for r in rows}
    if modes.get('joinery')=='excluded' or no_cabinet_draw or (
            modes.get('joinery')=='auto' and not (explicit['joinery'] or {}).get('draw')):
        blocked.append(joinery.TOOL)
    if flat or draw_only:
        blocked+=['cad_draw_ceiling_light','cad_draw_floor_mep','cad_draw_wall_demolition']
    if any(re.search(remodel.NO_WALL,c) for c in clauses) or (
            whole and not any(re.search('拆改图|拆墙图|墙体拆除|拆除图|拆除墙',c) for c in clauses)):
        blocked.append('cad_draw_wall_demolition')
    if not options:
        blocked.append(coordination.TOOL)
    if modes.get('joinery')=='explicit' and explicit['joinery'] and explicit['joinery']['try_storage'] and 'optimization' not in modes:
        rows.append(_row('optimization','auto','定制前先在副本试放柜位，复查开合与通行。'))
    constraints=list(dict.fromkeys(c[:96] for c in limits if
                     (not re.search(FLAT+'|'+NO_CAD,c) or c in (flat,draw_only))))
    if options and (flat or draw_only):
        constraints=[c for c in constraints if c not in (flat[:96],draw_only[:96])]
        constraints.append('本版仅增加已恢复的专业，其他图种沿用原限制。')
    if budget:
        budget+='，作为设计目标，实际造价待核。'
    summary='平面及指定专业' if options and (flat or draw_only) else '平面方案' if flat else '全案设计' if whole else '按委托分工'
    return dict(summary=summary,
                budget=budget,constraints=constraints,tasks=rows,blocked=sorted(set(blocked)),
                trades=options,flat=bool(flat and not options),freeze=any(re.search(remodel.FREEZE+'|不动家具|不动布局|只做检查',c) for c in clauses))


def scopes(brief):
    from design_research import concepts,optimization,joinery,remodel,coordination
    plan=brief.get('_dispatch') or resolve(brief)
    if not plan:
        return (concepts.request(brief),remodel.request(brief),optimization.request(brief),
                joinery.request(brief),coordination.request(brief))
    modes={r['key']:r['mode'] for r in plan['tasks'] if r['mode']!='excluded'}
    study=scope=active=detail=None
    if 'concepts' in modes:
        study=concepts.request(brief,automatic=modes['concepts']=='auto')
        if study and plan['budget']:
            study['economical']=True
    if 'remodel' in modes:
        scope=remodel.request(brief)
    if 'optimization' in modes:
        active=optimization.request(brief)
        if not active:
            active=optimization.request(brief,automatic=True)
        if plan['freeze']:
            active['frozen']=True
    if 'joinery' in modes:
        detail=joinery.request(brief) or joinery.request(brief,automatic=True)
        if joinery.TOOL in plan['blocked']:
            detail['draw']=False
        if not active or active['frozen']:
            detail['try_storage']=False
    return study,scope,active,detail,deepcopy(plan['trades'])


def for_model(plan):
    return {k:deepcopy(plan[k]) for k in ('summary','budget','constraints','tasks')}


def attach(brief):
    plan=resolve(brief)
    if plan:
        brief['_dispatch']=plan
    else:
        brief.pop('_dispatch',None)
    return plan


def report(session):
    """Only persisted results count as evidence. Do not infer completion from a requested task."""
    routing=session.brief.get('_dispatch')
    if not routing:
        return None
    result=for_model(routing)
    director=session.director or {}
    selected=session.locked_layout or {}
    pool=session.brief.get('_pool') or []
    for row in result['tasks']:
        key=row['key']
        data=director.get(key) or {}
        if row['mode']=='excluded':
            row['status']='已排除'
        elif key=='planning' and selected:
            row.update(status='需修改' if session.brief.get('_escalated_conflict') else '已校审',
                       detail=f"校审 {len(pool)} 套，当前方案 {selected['meta']['candidate_id']}。")
        elif key=='concepts' and (session.brief.get('research') or {}).get('concepts') and selected:
            row.update(status='已构思',detail='已按本版布局整理空间关系。')
        elif key=='optimization' and data:
            target=next((r for r in data['rows'] if r['candidate']==data['selected']),None)
            if target:
                row.update(status='已核对',detail=f"试排 {target['attempts']} 次，采用 {target['accepted']} 轮改排。")
        elif key=='joinery' and data:
            placed=sum(c['source']=='placed' for c in data['cabinets'])
            trial=len(data['cabinets'])-placed
            row.update(status='已核对' if placed or trial else '缺少柜位',
                       detail=f'已放 {placed} 件，试放 {trial} 件。试放不计入施工。')
        elif key=='remodel' and data:
            row.update(status='已核对',detail=f"复核 {len(data['rows'])} 套改造方案。")
        elif key=='coordination' and data:
            stats=data['stats']
            checked=(session.last_dwg_report or {}).get('coordination',{})
            reopened=checked.get('sheets') and checked.get('mismatches')==0
            row.update(status='已回读图纸' if reopened else '已试排',
                       detail=f"卡片点位 {stats['cards']} 个，试排 {stats['trial']} 个，{stats['risks']} 项风险，{stats['unknown']} 项待核。")
        if not row.get('status'):
            if session.state.value in ('FAILED','HUMAN_GATE_1','HUMAN_GATE_2','DELIVERED'):
                row['status']='暂无复核结果'
            else:
                row['status']='已安排'
    return result
