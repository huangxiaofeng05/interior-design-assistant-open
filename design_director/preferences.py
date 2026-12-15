"""Owner-local style hints from explicit, human-reviewed choices. No model training."""
from collections import Counter
import re

# Only these codes and signs may cross the project boundary.
TAGS={
    'warm_wood':('暖原木','暖原木|暖木色|暖色原木'),
    'light_oak':('浅橡木','浅橡木|白橡木'),
    'smoked_wood':('烟熏木','烟熏木'),
    'matte':('哑光表面','哑光|亚光|低光泽'),
    'gloss':('亮光表面','亮面|高光面|高光饰面'),
    'terracotta':('赤陶色','赤陶色?|陶土色'),
    'green':('苔绿色','苔绿|苔藓绿'),
    'blue_grey':('蓝灰色','深?蓝灰'),
    'warm_white':('暖白色','暖白'),
    'cool_grey':('冷灰色','冷灰'),
}
GROUPS=[{'warm_wood','light_oak','smoked_wood'},{'matte','gloss'},
        {'terracotta','green','blue_grey'},{'warm_white','cool_grey'}]
NO_LEARN=r'不(?:要)?(?:记住|记忆|学习|记录|保存)(?:这些|本次|我的|任何)?(?:偏好|风格|配色)?|仅限本案|仅本项目|只用于本次'
SKIP=r'(?:不要|不用|忽略|不参考|不沿用|禁用|不使用|别用).{0,5}(?:历史|个人偏好|以前的偏好|过往|以往|记忆)'
LIKE=r'偏好|更?喜欢|请记住|以后用|希望用|改用|改为|换成|换为|换|保留|想用|倾向|选用|采纳'
AVOID=r'不(?:太)?喜欢|不要|不用|不想用|不再用|不接受|不保留|禁止|禁用|避免|去掉|取消|排除|别用|不使用'
STYLE=r'原木|木纹|木色|木饰面|色调|配色|风格|自选材质|纯色|色彩|暖色|冷色|极简|奶油|侘寂|法式|中古|中式|北欧|黑白|[红蓝绿黄粉灰白黑紫橙]色'


def parse(text):
    """Do not infer approval from a clicked button, neutral mention, quote or a question."""
    result={}
    for line in re.split(r'[，,。；;！!\n]',text):
        if re.search('客户|屋主|业主|甲方|举例|例如|参考图|是否|如果|或者|还是|二选一|不确定|不一定|不排除|不是|能否|[？?吗“”「」"]',line):
            continue
        for code,(_,pattern) in TAGS.items():
            for match in re.finditer(pattern,line):
                prefix=line[:match.start()]
                signals=list(re.finditer('(?:'+AVOID+')|(?:'+LIKE+')',prefix))
                if not signals:
                    continue
                cue=signals[-1]
                if len(prefix)-cue.end()>8 or re.search(r'不.{0,2}$',prefix[:cue.start()]):
                    continue
                result[code]=-1 if re.fullmatch(AVOID,cue[0]) else 1
    return result


def choices(session,text,approved):
    brief=session.brief
    if re.search(NO_LEARN,text+'。'+brief.get('text','')):
        brief['_no_learning']=True
        brief.pop('_style_choices',None)
        brief.pop('_approved_choices',None)
    if brief.get('_no_learning') or not session.locked_layout or (session.sketch_package or {}).get('diagnostic'):
        return
    values=brief.setdefault('_style_choices',{})
    latest=parse(text)
    for group in GROUPS:
        if any(latest.get(k)==1 for k in group):
            for k in group:
                if values.get(k)==1:
                    values.pop(k)
    values.update(latest)
    brief.pop('_approved_choices',None)
    if approved and values:
        brief['_approved_choices']=dict(values)


def clean(values):
    if not isinstance(values,dict):
        return {}
    return {k:n for k,n in values.items() if k in TAGS and type(n)==int and n in (1,-1)}


def hints(records,brief):
    text='。'.join([brief.get('text',''),*brief.get('feedback_constraints',[]),brief.get('_style_feedback','')])
    if (re.search(SKIP+'|'+NO_LEARN+'|'+STYLE,text) or any(re.search(p,text) for _,p in TAGS.values())
            or brief.get('_style_feedback') or brief.get('_no_learning')):
        return []
    votes=Counter((code,sign) for values in records for code,sign in clean(values).items())
    result=[]
    for code,(label,_) in TAGS.items():
        for sign in (1,-1):
            count=votes[code,sign]
            if count<2 or votes[code,-sign]:
                continue
            if sign==1 and any(any(k!=code and votes[k,1] for k in group) for group in GROUPS if code in group):
                continue
            result.append(dict(code=code,preference=('倾向' if sign==1 else '避免')+label,projects=count))
    return result
