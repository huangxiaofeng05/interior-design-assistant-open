"""Generate the portable Chinese drawing reference from the same cards as the RAG index."""
from html import escape
from pathlib import Path

from .atlas import GROUPS, SCOPE, read_book

OUTPUT = Path(__file__).resolve().parents[1] / '室内工程图册绘制手册.html'
EDITION = '2026-12-13'


def listed(items, tag='ul'):
    rows = ''.join(f'<li>{escape(item)}</li>' for item in items)
    return f'<{tag}>{rows}</{tag}>'


def citation(ref, sources):
    source = sources[ref['id']]
    return f"""<div class="ref">
      <a href="{escape(source['url'])}" target="_blank" rel="noopener noreferrer">
        <b>{escape(ref['id'])}</b> {escape(source['title'])} ↗</a>
      <p>{escape(ref['locator'])}</p><p class="muted">{escape(source['scope'])}</p>
    </div>"""


def render_card(c, sources):
    key = c['id']
    links = ''.join(f'<a href="#{g}">{g}　{GROUPS[g]} →</a>' for g in c['links'])
    refs = ''.join(citation(ref, sources) for ref in c['refs'])
    return f"""<details id="{key}" data-keywords="{escape(' '.join(c['keywords']))}">
      <summary><b>{key}</b><span>{escape(c['title'])}</span><i aria-hidden="true"></i>
        <small>{escape(c['when'])}</small></summary>
      <div class="content">
        <h3>准备资料</h3>{listed(c['inputs'])}
        <h3>绘制步骤</h3>{listed(c['steps'], 'ol')}
        <h3>逐项复核</h3>{listed(c['checks'])}
        <div class="hold"><strong>缺项处理</strong>　{escape(c['stop'])}</div>
        <h3>出处与适用范围</h3>{refs}
        <div class="jump"><strong>关联图组</strong>{links}</div>
      </div>
    </details>"""


def render(cards, sources):
    nav, options, sections = [], [], []
    for g, name in GROUPS.items():
        group = [card for card in cards if card['group'] == g]
        nav.append(f'<a href="#{g}"><b>{g}</b>{name}<small>{len(group)}</small></a>')
        options.append(f'<option value="{g}">{g}　{name}（{len(group)}）</option>')
        entries = ''.join(render_card(c, sources) for c in group)
        sections.append(f'<section id="{g}"><h2><b>{g}</b>{name}</h2>{entries}</section>')
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>室内工程图册绘制手册</title>
<style>{CSS}</style>
</head>
<body>
<a href="#search" class="skip">跳到检索</a>
<header><div class="wrap cover">
  <div>
    <div class="meta"><time>{EDITION}</time>　{len(GROUPS)} 个图组 · {len(cards)} 张绘图卡 · {len(sources)} 条来源记录</div>
    <h1>室内工程图册绘制手册</h1>
    <p>先复尺，草图经人工审核后冻结方案。按委托范围分专业编册，核查图纸索引，重新打开成图复验。最终出图经人工审核后交付。</p>
  </div>{DRAWING}
</div></header>
<div class="wrap layout">
  <aside>
    <nav aria-label="图组目录"><a href="#all"><b>∗</b>全部图组<small>{len(cards)}</small></a>{''.join(nav)}</nav>
    <p class="muted">{escape(SCOPE)}</p>
  </aside>
  <main id="all">
    <div class="tools">
      <label class="finder"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
        <input id="search" type="search" aria-label="搜索全册" placeholder="搜索全册，输入编号或关键词，如 D-08、台盆 开孔" autocomplete="off" spellcheck="false">
      </label>
      <select aria-label="选择图组"><option value="all">全部图组（{len(cards)}）</option>{''.join(options)}</select>
      <div class="toolbar"><span id="status" role="status" aria-live="polite">全册 · {len(cards)} 张</span>
        <button id="toggle">全部展开</button><button id="print">打印结果</button>
      </div>
    </div>
    <p class="scope muted">{escape(SCOPE)}</p>
    <div id="empty" hidden><p>没有匹配的绘图卡。试试更短的关键词，或用空格分开多个词。</p><button id="clear">清空搜索</button></div>
    {''.join(sections)}
    <footer><span>绘图卡编号与项目图号分开使用</span><a href="#search">回到检索 ↑</a></footer>
  </main>
</div>
<script>{SCRIPT}</script>
</body></html>"""


# Unscaled decorative elevation, deliberately separate from all project geometry.
DRAWING = """<svg class="drawing" viewBox="0 0 330 152" fill="none" stroke="currentColor" aria-hidden="true">
<defs><pattern id="cut" width="4" height="4" patternUnits="userSpaceOnUse">
<path d="M0 4 4 0" opacity=".55"/></pattern></defs>
<g opacity=".45"><path d="M4 23H320M4 131H320M29 4V149M301 4V149M22 12H309M145 7V29M233 7V29M12 14V140"/>
<path d="M25 16l8 -8M141 16l8 -8M229 16l8 -8M297 16l8 -8M8 27l8 -8M8 135l8 -8" stroke-width="2"/></g>
<path d="M29 23H301V131H29ZM36 30V124H294V30Z" fill="url(#cut)" fill-rule="evenodd" stroke-width="1.7"/>
<path d="M42 124V35H145V124M43 86H145M51 86V124M91 86V124M131 86V124M43 120H145M43 63H145M43 65H145M69 35V63M94 35V63M119 35V63M43 84H145M54 84V80Q54 77 57 77H69Q72 77 72 80V84M233 124V35H288V124M260 35V124M233 62H288M233 120H288M253 80V91M267 80V91"/>
<path d="M159 93H219V97H159ZM168 97V124M173 97V124M205 97V124M210 97V124M182 124V81Q182 78 185 78H194Q197 78 197 81V124M182 103H197M189 30V54M177 66a12 12 0 0 1 24 0Z"/>
<path stroke-width="2" d="M17 131H316"/><path d="M0 106H327M188 19V150" stroke-dasharray="8 4 2 4" stroke="#b35632" opacity=".74"/>
</svg>"""

CSS = """
:root{--ink:#183636;--dim:#516765;--rule:#d0d9d4;--teal:#005e55;--clay:#8f4321;--paper:#fafaf6;--sticky:137px}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;font:16px/1.8 "Microsoft YaHei","PingFang SC",sans-serif;background:var(--paper);color:var(--ink)}
h1,h2,h3,p,ul,ol{margin:0}
h1,h2{font-family:"Songti SC","STSong","SimSun",serif}
b,time{font:600 14px/1.4 Consolas,monospace;letter-spacing:.025em;color:var(--teal)}
a{color:var(--teal);text-decoration-thickness:1px;text-underline-offset:4px}
a:hover{color:var(--clay)}
:focus-visible{outline:3px solid #b75a24;outline-offset:2px}
.skip{position:absolute;top:-10em;left:1em;z-index:4;background:white;padding:.5em}
.skip:focus{top:1em}
.wrap{max-width:1200px;width:91%;margin:auto}
header{background:#ecf1e9;border-top:5px solid var(--teal);border-bottom:1px solid var(--rule)}
.cover{display:flex;align-items:center;justify-content:space-between;gap:4%;padding:35px 0}
.meta{font-size:13px;letter-spacing:.04em;color:var(--teal)}
h1{font-size:clamp(32px,3.45vw,48px);line-height:1.35;margin:8px 0 12px}
.cover p{max-width:43em;font-size:15px}
.drawing{width:30%;flex-shrink:0;color:#35685e}
.layout{display:grid;grid-template-columns:224px minmax(0,1fr);gap:5%;align-items:start}
aside{position:sticky;top:0;padding:24px 12px 24px 0;max-height:100vh;overflow:auto}
nav a{display:flex;align-items:center;height:44px;font-size:15px;padding:0 12px;text-decoration:none;color:var(--ink);border-radius:5px}
nav b{width:36px}
nav small{margin-left:auto;color:var(--dim);font-family:Consolas,monospace}
nav a:hover,button:hover,.jump a:hover,summary:hover{background:#eaf0ec}
nav a[aria-current]{background:var(--teal);color:white}
nav a[aria-current] *{color:inherit}
.muted{color:var(--dim)}
aside p,.scope{font-size:13px;margin-top:18px;padding:14px 4px;border-top:1px solid var(--rule)}
.tools{position:sticky;z-index:2;top:0;background:var(--paper);padding:24px 0 5px;border-bottom:1px solid var(--rule)}
.finder{display:flex;align-items:center;border:1px solid #91a7a1;border-radius:6px;padding:0 16px;gap:12px;background:white}
.finder:focus-within{outline:2px solid var(--teal)}
.finder svg{width:20px;stroke:var(--teal);stroke-width:2;fill:none;flex:none}
input,select,button{font:inherit;color:inherit;min-width:0}
input{width:100%;height:48px;padding:0;border:0;outline:none!important}
input::placeholder{color:#647571}
.toolbar{display:flex;align-items:center;font-size:14px;gap:7px;color:var(--dim);padding-top:4px}
#status{margin-right:auto}
button,select{cursor:pointer;min-height:44px;background:none;border:0;color:var(--teal);border-radius:5px}
button{padding:0 10px}
button:disabled{opacity:.45;cursor:default}
select,.scope{display:none}
#empty{text-align:center;padding:3em 0}
section,details,summary,#search{scroll-margin-top:var(--sticky)}
section{padding:28px 0 14px}
h2{font-size:24px;line-height:1.35;padding-bottom:15px;border-bottom:2px solid var(--teal);display:flex;align-items:center}
h2 b,summary b{width:70px}
h2 b{font-size:19px}
details{border-bottom:1px solid var(--rule)}
summary{display:grid;grid-template-columns:70px 1fr 24px;align-items:baseline;padding:19px 3px 20px 0;list-style:none;cursor:pointer}
summary::-webkit-details-marker{display:none}
summary span{font-weight:bold;font-size:18px;line-height:1.55}
summary small{grid-column:2;font-size:14px;color:var(--dim);margin-top:6px}
summary i{color:var(--teal);width:13px;height:13px;position:relative;justify-self:center}
summary i::before,summary i::after{content:"";position:absolute;top:6px;left:0;background:currentColor;width:100%;height:2px}
summary i::after{transform:rotate(90deg)}
details[open] summary{color:var(--teal)}
details[open] i::after{display:none}
.content{margin:0 28px 25px 70px;overflow-wrap:anywhere}
h3{color:var(--teal);margin:18px 0 5px;font-size:15px}
.content h3:first-child{margin-top:0}
ol,ul{padding-left:1.45em}
li{padding-left:.25em}
li+li{margin-top:5px}
li::marker{color:var(--teal);font-weight:600}
.hold{padding:12px 15px;margin:20px 0;border-left:3px solid #ba6035;background:#fbefe6;color:#783919;font-size:15px}
.ref{font-size:14px;padding:10px 0;border-top:1px solid var(--rule)}
.ref p{margin-top:5px}
.ref a{font-weight:600}
.jump{display:flex;gap:4px 14px;flex-wrap:wrap;align-items:center;font-size:14px;margin-top:14px}
.jump a,footer a{display:inline-flex;align-items:center;min-height:44px}
footer{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:14px 0 36px;font-size:13px;color:var(--dim)}
@media(max-width:940px){
 .layout{grid-template-columns:190px minmax(0,1fr);gap:4%}
 aside{padding-right:6px}
 nav a{padding:0 8px}
 nav b{width:30px}
 .content{margin-right:4px}
}
@media(max-width:760px){
 :root{--sticky:152px}
 .wrap{width:92%}
 .layout{display:block}
 .cover{padding:22px 0 18px}
 .cover p{font-size:14px}
 .meta,.meta time{font-size:12px;letter-spacing:0}
 h1{font-size:clamp(25px,7vw,32px)}
 aside,.drawing{display:none}
 .tools{padding:10px 0 0;display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:6px}
 .finder{grid-column:1/-1;padding:0 9px;gap:6px}
 input{height:44px}
 .toolbar{padding:0;gap:0;font-size:13px}
 #status{font-size:12px}
 button{padding:0 6px}
 select{display:block;font-size:14px;width:100%;max-width:210px}
 .scope{display:block;margin:0;padding:10px 0 0;border:0}
 section{padding:22px 0 10px}
 h2{font-size:22px;padding-bottom:10px}
 h2 b,summary b{width:auto;font-size:14px}
 h2 b{margin-right:14px}
 summary{grid-template-columns:54px 1fr 18px;padding:16px 0}
 summary span{font-size:16px}
 summary small{grid-column:1/-1;font-size:14px}
 .content{margin:0 0 20px;font-size:15px}
 .ref{padding:14px 0}
 .jump strong{width:100%}
 footer{font-size:12px}
}
@media(max-width:500px){
 .tools{grid-template-columns:1fr}
 .toolbar{justify-content:flex-end}
 select{max-width:none;background:#eaf0ec;padding-left:6px}
 .tools{row-gap:2px}
}
@media(max-width:360px){.meta time{display:block}}
@page{size:A4;margin:14mm}
@media print{
 :root{--ink:#111;--dim:#333;--teal:#111}
 body{background:white;font-size:10pt;line-height:1.55}
 .wrap{width:100%;max-width:none}
 .layout,.scope{display:block}
 .cover{padding:0 0 12px}
 header{border:0;background:none}
 h1{font-size:21pt}
 .cover p,.scope,.meta,.ref,summary small,.hold,.jump{font-size:9pt}
 .scope{margin:0;padding:6px 0}
 .drawing,aside,.tools,footer,summary i,.skip{display:none}
 section{padding:8px 0}
 h2,h3,summary{break-after:avoid}
 h2{font-size:15pt;padding-bottom:4px}
 h3{margin:7px 0 0}
 summary{padding:10px 0 6px}
 summary span{font-size:12pt}
 .content{margin:0 0 10px}
 .hold,.ref,li,.jump,details{break-inside:avoid}
 .hold,.ref{padding:5px;margin:6px 0}
 .jump{margin:0;gap:2px 10px}
 .jump a{min-height:0}
 a{color:inherit;text-decoration:none}
}
"""

SCRIPT = """
const $ = s => document.querySelector(s);
const groups = [...document.querySelectorAll('section')];
const cards = [...document.querySelectorAll('details')];
const search = $('#search'), toggle = $('#toggle'), printButton = $('#print');
const norm = s => s.normalize('NFKC').toLowerCase().replace(/[-－—]/gu, '');
const texts = cards.map(card => norm([
  card.id, card.dataset.keywords, card.querySelector('summary').textContent,
  ...[...card.querySelectorAll('li,.hold,.ref')].map(el => el.textContent)
].join(' ')));
let shown = [];
function label() {
  toggle.textContent = shown.length && shown.every(c => c.open) ? '全部收起' : '全部展开';
}
function filter(group) {
  const terms = norm(search.value).trim().split(/\\s+/u);
  cards.forEach((c,i) => {
    c.hidden = (group !== 'all' && group !== c.parentNode.id) ||
               !terms.every(t => texts[i].includes(t));
  });
  groups.forEach(g => g.hidden = !g.querySelector('details:not([hidden])'));
  shown = cards.filter(c => !c.hidden);
  $('select').value = group;
  document.querySelectorAll('nav a').forEach(a => {
    if (a.hash === '#' + group) a.setAttribute('aria-current','true');
    else a.removeAttribute('aria-current');
  });
  $('#empty').hidden = !!shown.length;
  toggle.disabled = printButton.disabled = !shown.length;
  $('#status').textContent = (search.value ? '匹配' : group === 'all' ? '全册' : group + ' 组') + ' · ' + shown.length + ' 张';
  label();
}
function route() {
  const id = location.hash.slice(1);
  if (id === 'search') {$('main').scrollIntoView(); search.focus(); return}
  const direct = cards.find(c => c.id === id);
  const group = groups.find(g => g.id === id) || direct?.parentNode;
  search.value = '';
  filter(group?.id || 'all');
  if (direct) direct.open = true;
  if (id) (direct || $('main')).scrollIntoView({block:'start'});
}
window.addEventListener('hashchange', route);
document.querySelectorAll('a[href^="#"]').forEach(a => {
  a.addEventListener('click', e => {
    if (a.hash === location.hash) {e.preventDefault(); route()}
  });
});
$('select').onchange = e => {location.hash = e.target.value};
if (matchMedia('(max-width:760px)').matches) search.placeholder = '搜索全册，如 D-08、台盆 开孔';
search.oninput = () => {
  if (location.hash) history.replaceState(null, '', '#');
  filter('all');
  if (window.scrollY > $('header').offsetHeight) $('main').scrollIntoView();
};
$('#clear').onclick = () => {search.value = ''; search.oninput(); search.focus()};
cards.forEach(c => c.addEventListener('toggle', label));
toggle.onclick = () => {
  const expand = !shown.every(c => c.open);
  shown.forEach(c => c.open = expand);
  label();
};
let closed;
window.addEventListener('beforeprint', () => {
  if (!closed) closed = shown.filter(c => !c.open);
  closed.forEach(c => c.open = true);
});
window.addEventListener('afterprint', () => {
  (closed || []).forEach(c => c.open = false);
  closed = null;
});
printButton.onclick = () => window.print();
route();
"""


if __name__ == '__main__':
    OUTPUT.write_text(render(*read_book()), encoding='utf-8')
    print(OUTPUT)
