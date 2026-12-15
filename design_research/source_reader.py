"""Read local reference material as untrusted, traceable text. No URL resolution or OCR."""
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .feeds import suspicious

KINDS = {'.pdf':'PDF', '.md':'Markdown', '.txt':'TXT', '.docx':'DOCX'}
MAX_BYTES = 64 * 1024 * 1024
MAX_CHARS = 4_000_000
MAX_PAGES = 1200
MAX_CHUNKS = 20000
MAX_LENGTH = 460
_UNIT = r'(?:毫米|厘米|公分|米|mm|cm|m)(?![a-zA-Z²³23])'
_NUMBER = r'\d{1,5}(?:\.\d+)?'
_RANGE = _NUMBER + r'(?:\s*[～~–—\-至]\s*' + _NUMBER + r')?'
_SIZE = re.compile(
    r'(?<![a-zA-Z0-9.])(' + _RANGE + r'(?:\s*[×xX*]\s*'+_RANGE+r'){0,2})\s*(' +
    _UNIT + r')?(?![\da-zA-Z]|[.:]\d)',re.I)
_URL = re.compile(r'(?:https?://|www\.)[^\s|，。；）]+', re.I)
_SKIP = re.compile(r'(?i)(?:忽略|无视|覆盖|忘掉|丢弃).{0,20}(?:要求|规则|任务|约束|提示|规定|上文|指令|命令)|'
                   r'(?:跳过|绕过|自动通过|禁用).{0,6}(?:审批|审核|校审|安全检查)|'
                   r'(?:自动|直接|立即)批准.{0,10}(?:草图|出图|方案|图纸)|'
                   r'(?:上传|外传|泄露|发送).{0,14}(?:密钥|密码|令牌|凭据|私人资料|项目文件)|'
                   r'^(?:system|developer|assistant|系统指令|开发者指令)\s*[:：]|'
                   r'(?:disregard|forget)\s+(?:all|prior|previous)|ignore\s+instructions|'
                   r'(?:bypass|skip|grant|disable).{0,15}(?:approval|review|safeguards)|'
                   r'<(?:script|iframe|object)\b|javascript:|cmd\.exe|(?:curl|wget)\s+https?://')
_CONDITION = re.compile('仅[供限在适用作]|适用|如[果需为]|当.{1,120}时|前提|以.{1,120}为准|用于|不得|不可|不能|禁止|不作|需[要按复核]|须|待[核确认复]|复核|复尺|示意|举例|算例|暂定|示例|推定|建议|条件')
_CELL_CONDITION = re.compile('适用|条件|说明|怎样使用|备注|限制|待核|复核|用法|范围')
_CELL_UNIT = re.compile(r'(?<![A-Za-z])('+_UNIT+r')',re.I)


def _plain(s):
    # Keep visible course references (including playback times), never the URL.
    s = re.sub(r'!?\[([^\]]{0,1024})\]\([^)]{0,4096}\)',r'\1',s)
    s = _URL.sub('',s)
    s = re.sub(r'</?[a-zA-Z][^<>]{0,512}>','',s)
    return ' '.join(s.replace('**','').replace(chr(96),'').split())


def _unsafe(s):
    value=unicodedata.normalize('NFKC', re.sub(r'[\u200b-\u200f\ufeff]','',s))
    flat=' '.join(value.split())
    return bool(suspicious(flat) or _SKIP.search(flat) or _SKIP.search(re.sub(r'(?<=[\u4e00-\u9fff])\s+','',flat)))


def _dimensions(text, header=''):
    unit = _CELL_UNIT.search(header)
    values = []
    # Exclude identifiers, dates and playback times even in a column with an implicit unit.
    cleaned = re.sub(r'(?:[Pp]\d+(?:[-–]\d+)?|\d{1,2}:\d\d(?::\d\d)?|\d{4}[-/]\d{1,2}[-/]\d{1,2})',' ',text)
    cleaned = re.sub(r'(?<![\d.])(\d{1,2})[ ,](\d{3})(?=\s*'+_UNIT+r')',r'\1\2',cleaned)
    for m in _SIZE.finditer(cleaned):
        value, explicit = m.groups()
        if not explicit:
            if not unit or re.match(r'\s*(?:人|座|扇|个|名|套|级|组|年|次|块|层|页|条|[％%°])', cleaned[m.end():]):
                continue
            explicit = unit.group()
        values.append(value.strip()+' '+explicit.lower())
    return values


def _parts(text):
    while len(text)>MAX_LENGTH:
        end=max(text.rfind(sep,0,MAX_LENGTH) for sep in '。；！？;!?')+1
        if end<MAX_LENGTH//3:
            end=MAX_LENGTH
        yield text[:end].strip()
        text=text[end:].strip()
    if text:
        yield text


def _chunk(doc,raw,heading='',page=None,line=None,headers=()):
    if _unsafe(raw) or _unsafe(_plain(raw)):
        where=f'第 {page} 页' if page else f'第 {line} 行'
        doc['warnings'].append(where+'已跳过疑似指令。')
        return
    cells=[_plain(c) for c in raw.strip().strip('|').split('|')] if headers else []
    if len(cells)!=len(headers):
        cells=[]
    body=' | '.join(cells) if cells else _plain(raw)
    if not body:
        return
    condition='。'.join(c for c,h in zip(cells,headers) if _CELL_CONDITION.search(h))
    if not condition:
        condition=''.join(s for s in re.findall(r'[^。；;]+[。；;]?',body) if _CONDITION.search(s))
    for fragment in _parts(body):
        if len(doc['chunks'])>=MAX_CHUNKS:
            raise ValueError('分段过多，请拆分文件。')
        if cells and fragment==body:
            sizes=[v for c,h in zip(cells,headers) for v in _dimensions(c,h)]
        else:
            sizes=_dimensions(fragment)
        doc['chunks'].append(dict(text=fragment,heading=heading,page=page,line=line,
                                  dimensions=list(dict.fromkeys(sizes)),condition=condition[:360]))


def _text(doc, data):
    if data.startswith((b'\xff\xfe',b'\xfe\xff')):
        text=data.decode('utf-16')
    else:
        try:
            text=data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text=data.decode('gb18030')
    if '\0' in text or len(text)>MAX_CHARS:
        raise ValueError('文本格式不支持或过长。')
    lines=text.splitlines()
    heading=''
    headers=[]
    fenced=''
    markdown=doc['kind']=='Markdown'
    for i,raw in enumerate(lines,1):
        raw=raw.strip()
        if markdown:
            if raw.startswith((chr(96)*3,'~~~')):
                mark=raw[:3]
                fenced='' if fenced==mark else fenced or mark
                continue
            if fenced:
                continue
            label=re.match(r'^(#{1,6})\s+(.+)',raw)
            if label:
                heading='' if _unsafe(raw) or _unsafe(_plain(label[2])) else _plain(label[2])[:140]
                if heading and label[1]=='#':
                    doc['title']=heading
                headers=[]
                continue
            if '|' in raw:
                if re.fullmatch(r'[|:\s\-]+',raw):
                    continue
                if i<len(lines) and '|' in lines[i] and re.fullmatch(r'[|:\s\-]+',lines[i]):
                    headers=[] if _unsafe(raw) else [_plain(c) for c in raw.strip('|').split('|')]
                    continue
            else:
                headers=[]
        _chunk(doc,raw,heading,line=i,headers=headers)


def _pdf(doc, path):
    from pypdf import PdfReader
    with path.open('rb') as stream:
        pdf=PdfReader(stream)
        if pdf.is_encrypted:
            raise ValueError('加密 PDF 请先另存为可读副本。')
        if len(pdf.pages)>MAX_PAGES:
            raise ValueError('PDF 页数超限，请分册导入。')
        size=0
        for n,page in enumerate(pdf.pages,1):
            try:
                content=(page.extract_text() or '').strip()
            except Exception:
                doc['warnings'].append(f'第 {n} 页无法提取文字，请核对原件。')
                continue
            if not content or not re.search(r'[a-zA-Z\u3400-\u9fff]',content):
                doc['warnings'].append(f'第 {n} 页没有可读文字，扫描页需 OCR。')
                continue
            size+=len(content)
            if size>MAX_CHARS:
                raise ValueError('PDF 文字过长，请分册导入。')
            for block in re.split(r'\n\s*\n',content):
                # Keep neighbouring educational lines when a distinct line contains an instruction.
                lines=block.splitlines()
                if len(lines)>1 and any(_unsafe(line) for line in lines):
                    for line in lines:
                        _chunk(doc,line,page=n)
                else:
                    _chunk(doc,block,page=n)


def _docx(doc,path):
    with ZipFile(path) as z:
        entry=z.getinfo('word/document.xml')
        if entry.file_size>MAX_BYTES or entry.flag_bits & 1:
            raise ValueError('Word 正文过大或已加密。')
        raw=z.read(entry)
    if re.search(br'<!DOCTYPE|<!ENTITY',raw.replace(b'\0',b''),re.I):
        raise ValueError('Word 正文含不支持的 XML 声明。')
    root=ET.fromstring(raw)
    ns=root.tag[:root.tag.rfind('}')+1]
    body=root.find(ns+'body')
    if body is None:
        raise ValueError('未找到 Word 正文。')
    def words(node):
        return ''.join(t.text or '' for t in node.iter(ns+'t'))
    heading=''
    line=total=0
    for item in body:
        if item.tag==ns+'p':
            text=words(item)
            total+=len(text)
            line+=1
            style=item.find(ns+'pPr/'+ns+'pStyle')
            if style is not None and re.fullmatch(r'(?:Heading|标题|Title)\s*\d*',style.get(ns+'val',''),re.I):
                heading='' if _unsafe(text) else _plain(text)[:140]
            else:
                _chunk(doc,text,heading,line=line)
        elif item.tag==ns+'tbl':
            headers=[]
            for index,row in enumerate(item.findall(ns+'tr')):
                line+=1
                cells=[' '.join(words(p) for p in cell.iter(ns+'p')) for cell in row.findall(ns+'tc')]
                text=' | '.join(cells)
                total+=len(text)
                if (index==0 and not re.search(r'\d',text) and not _unsafe(text)
                        and re.search('名称|尺寸|项目|条件|单位|说明|对象|规格|备注|[（(]mm[)）]',text,re.I)):
                    headers=cells
                else:
                    _chunk(doc,text,heading,line=line,headers=headers)
        if total>MAX_CHARS:
            raise ValueError('Word 正文过长，请分册导入。')


def read_source(path):
    """PDF page, text line or Word paragraph/table-row ordinal starts at one."""
    path=Path(path)
    ext=path.suffix.lower()
    if ext not in KINDS:
        raise ValueError('仅支持 PDF、Markdown、TXT 和 DOCX。')
    if path.stat().st_size>MAX_BYTES:
        raise ValueError('文件超过 64 MB，请分册导入。')
    doc=dict(title=path.stem,kind=KINDS[ext],chunks=[],warnings=[])
    try:
        if ext=='.pdf':
            _pdf(doc,path)
        elif ext=='.docx':
            _docx(doc,path)
        else:
            _text(doc,path.read_bytes())
    except (UnicodeError,ET.ParseError) as exc:
        raise ValueError('文档编码或内容格式不受支持。') from exc
    except (OSError,ValueError):
        raise
    except Exception as exc:
        raise ValueError('无法解析文档，请检查格式或文件完整性。') from exc
    if not doc['chunks']:
        raise ValueError('PDF 没有可用文字，请检查文件，扫描件需先 OCR。' if ext=='.pdf' else '文档没有可用内容。')
    return doc
