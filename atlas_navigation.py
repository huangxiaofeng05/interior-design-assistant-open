"""Cross-reference source drawings and details without crowding the plotted geometry."""
import math
import re


def _resolve_pages(book,details):
    """An object belongs to the plan page that carries its numbered row."""
    mapping={}
    for page in book.pages:
        match=re.fullmatch(r'(P-01|A-03)(?:-\d+)?',page.number)
        if match:
            for item in page.items:
                if re.fullmatch(r'cell\d+/0',item['tag'].split('/',1)[1]):
                    mapping[match[1],item['text']]=page.number
    for p in details:
        p.refs=[(mapping.get((source,key),source),key) for source,key in p.refs]


def link(book,order):
    details=sorted((p for p in book.pages if p.refs),key=lambda p:order.index(p.number.split('-')[0]))
    if not details:
        return
    _resolve_pages(book,details)
    by_id={p.number:p for p in book.pages}
    pages=math.ceil(len(details)/16)
    stride=math.ceil(len(details)/pages)
    back={}
    for i in range(pages):
        index=book.page('G-04'+(f'-{i+1}' if i else ''),'专业详图关联索引',
                        f'点选详图和来源图号可跳转    /    第 {i+1} 张，共 {pages} 张',1)
        for x,v in [(20,'详图'),(55,'名称'),(159,'来源图号'),(298,'关联对象摘要')]:
            index.text('INDEX','caption',x,248,v,3,96,'left')
        index.line('INK','rule',(19,242),(400,242))
        for n,d in enumerate(details[i*stride:i*stride+stride]):
            y=236-11.1*n
            index.text('INDEX','detail',20,y,d.number,3,33,'left')
            index.text('INK','name',55,y,d.title,2.9,101,'left')
            index.links.append((d.number,(19,y-5,156,y+5)))
            back[d.number]=index.number
            sources=list(dict.fromkeys(code for code,key in d.refs))
            for code in sources:
                back.setdefault(code,index.number)
            for j,code in enumerate(sources[:5]):
                x=159+27*j
                value=code if j<4 or len(sources)==5 else f'+{len(sources)-4} 张'
                index.text('INDEX','source',x,y,value,2.55,25,'left')
                if value==code:
                    index.links.append((code,(x-1,y-5,x+25,y+5)))
            ids=list(dict.fromkeys(key for _,key in d.refs))
            value='   '.join(ids[:5])+(f'    等 {len(ids)} 项' if len(ids)>5 else '')
            index.text('NOTE','objects',298,y,value,2.7,101,'left')
            index.line('LIGHT','rule',(19,y-5.5),(400,y-5.5))
        index.text('NOTE','guide',20,46,'同一编号可在工作台检索全部关联图纸。试排点位、洞口和饰面做法的复核事项见 G-03。',2.9,335,'left')
        for j,(code,label) in enumerate([(i,'上一张'),(i+2,'下一张')]):
            if 0<code<=pages:
                target='G-04'+(f'-{code}' if code>1 else '')
                x=351+26*j
                index.text('INDEX','turn',x,46,label,2.8,22,'left')
                index.links.append((target,(x-1,40,x+22,52)))
    for code,target in back.items():
        if code in by_id:
            p=by_id[code]
            p.text('INDEX','crossref',249,22,'关联索引   '+target,2.6,58)
            p.links.append((target,(219,14,279,30)))
