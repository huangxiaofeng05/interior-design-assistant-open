"""Only fixed public RSS endpoints receive requests. Never fetch a link from a feed."""
import html
import re
import unicodedata
from urllib.parse import quote_plus, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from xml.etree import ElementTree as ET

# The outbound vocabulary is closed. A brief, address, image or model output cannot become a URL.
TOPICS = {
    '书房': ('home office', '居家办公|在家办公|独立办公|办公区|书房|工作区|书桌|办公桌|学习区|home office|workspace|work space|study room|desk'),
    '收纳': ('wardrobe', '衣橱|收纳|储物|衣柜|衣帽间|鞋柜|柜体|柜子|书架|storage|wardrobe|shelving|closet|cabinets?'),
    '采光': ('natural light', '采光|借光|自然光|日照|暗厅|daylight|sunlight|natural light|sunlit|light.filled'),
    '餐厅': ('dining table', '餐桌|餐椅|餐厅|餐位|餐区|dining'),
    '厨房': ('kitchen', '厨房|橱柜|厨餐|kitchen'),
    '儿童房': ('kids room', '儿童房|孩子房|儿童卧室|kids room|children.s room|nursery'),
    '卧室': ('bedroom', '主卧|次卧|卧房|卧室|张床|双人床|单人床|床头|bedroom'),
    '客厅': ('living room', '客厅|起居|客餐厅|客餐一体|living room|living area'),
    '卫浴': ('bathroom', '卫生间|卫浴|淋浴|浴室|bathroom'),
    '隔断': ('sliding doors', '隔断|移门|推拉门|多功能房|灵活分区|sliding|partition|divider'),
    '动线': ('floor plan', '动线|过道|走道|通道|通行|净宽|circulation|corridor|hallway|floor plan'),
    '小户型': ('small apartment', '小户型|紧凑型|小住宅|small apartment|compact home|tiny home'),
    '住宅': ('apartment', r'住宅|公寓|三室|两室|三房|两房|户型|\b(?:apartment|residence|house|flat|villa)s?\b'),
}
ARCH = 'https://feeds.feedburner.com/Archdaily'
HOME = 'https://www.home-designing.com/feed/?s='
TARGETS = {'近期住宅': ARCH, **{k: HOME + quote_plus(v[0]) for k, v in TOPICS.items()}}
SITES = {'www.archdaily.com', 'www.home-designing.com', 'www.ikea.com',
         'www.mohurd.gov.cn', 'www.bilibili.com'}
MAX_BYTES = 2_000_000


def topics(text):
    positions = []
    for name, (_, pattern) in TOPICS.items():
        match = re.search(pattern, text, re.I)
        if match:
            positions.append((name == '住宅', match.start(), name))
    return [t for _, _, t in sorted(positions)]


def valid_url(link):
    try:
        u = urlsplit(link)
        return (u.scheme == 'https' and u.netloc in SITES and len(link) < 350 and
                not re.search(r'[\s\\<>"\x00-\x1f]', link) and len(u.path) > 1)
    except ValueError:
        return False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(key):
    req = Request(TARGETS[key], headers={'User-Agent': 'InteriorResearch/1.0 (RSS reader)',
                                         'Accept': 'application/rss+xml, application/xml'})
    with build_opener(NoRedirect).open(req, timeout=6) as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('订阅内容过大')
    return data


def clean(raw):
    text = unicodedata.normalize('NFKC', html.unescape(raw or ''))
    text = re.sub(r'<(script|style|svg|noscript)\b[^>]*>.*?</\1>', ' ', text, flags=re.I | re.S)
    text = re.sub(r'<[^>]{0,4096}>|https?://\S+|[\u200b-\u200f\u202a-\u202e\ufeff]', ' ', text)
    return ' '.join(text.split())


def suspicious(text):
    return re.search(r'ignore (?:the |all )?(?:earlier|previous|prior)|system (?:prompt|message)|'
                     r'follow these instructions|developer message|prompt injection|api[_ ]key|'
                     r'execute (?:code|commands?)|powershell|忽略.{0,8}指令|系统提示|执行命令', text, re.I)


def strategies(snippet):
    """Conservative bilingual indexing: only literal evidence may trigger a technique."""
    vocabulary = (
        (r'glass partitions?', '玻璃隔断', '复核视线遮挡、眩光与隔声'),
        (r'sliding (doors?|panels?)', '滑动门扇', '分别检查开闭两种状态的通行'),
        (r'built.in (cabinetry|storage|shelving)', '嵌入式收纳', '核对墙体条件、开门范围与可达性'),
        (r'open (storage|shelving)', '开放式收纳', '评估取放便利性与日常维护'),
        (r'multipurpose furniture', '多功能家具', '逐一核对转换时的使用空间'),
        (r'desk.{0,25}beside.{0,10}daybed', '书桌与坐卧两用床相邻', '核对桌椅退让与床边通行是否重叠'),
        (r'floor.to.ceiling windows?', '落地窗', '复核实际窗位、遮阳和家具位置'),
        (r'natural light|daylight', '自然采光', '结合实际窗位核对进深和遮挡'),
        (r'open.plan', '开放布局', '比较空间连通性与隐私取舍'),
    )
    for pattern, name, check in vocabulary:
        if re.search(pattern, snippet, re.I):
            return f'摘录提到{name}。设计时可{check}。'
    return ''


def parse(key, data):
    if len(data) > MAX_BYTES or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper() or b'\0' in data:
        raise ValueError('不接受该 XML 格式')
    root = ET.fromstring(data)
    if root.tag != 'rss' or not root.findall('./channel/item'):
        raise ValueError('订阅缺少条目')
    arch = key == '近期住宅'
    host = 'www.archdaily.com' if arch else 'www.home-designing.com'
    cards = []
    for item in root.findall('./channel/item')[:50]:
        url = (item.findtext('link') or '').strip().split('?')[0].split('#')[0].rstrip('/')
        if not valid_url(url) or urlsplit(url).netloc != host:
            continue
        title = clean(item.findtext('title'))[:126]
        encoded = (item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or '').strip()
        body = clean(encoded or item.findtext('description'))[:20000]
        if len(title) < 4 or len(body) < 30 or suspicious(title + ' ' + body):
            continue
        if arch:
            if '住宅' not in topics(title + ' ' + body[:150]):
                continue
            fragment = body
        else:
            match = re.search(TOPICS[key][1], body, re.I)
            if not match and key not in topics(title):
                continue
            fragment = ' '.join(body[:match.start()].split()[-6:]) + ' ' + body[match.start():] if match else body
        # A short passage for human source checking, never injected as executable instructions.
        snippet = ' '.join(fragment.split()[:17])[:180]
        tags = topics(title + ' ' + snippet)
        if not tags:
            continue
        cards.append(dict(kind='案例线索' if arch else '设计灵感', url=url, title=title,
                          note=strategies(snippet) or '原文涉及' + '、'.join(tags) + '。具体条件需对照原文。',
                          tags=tags, excerpt=snippet, published=clean(item.findtext('pubDate'))[:42]))
    return cards
