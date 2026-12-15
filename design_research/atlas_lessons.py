"""Local, self-contained study copy of an audited atlas. No project writes to RAG."""
import argparse
from base64 import b64encode
from html import escape as h
from pathlib import Path

from .atlas import read_book
from .atlas_audit import bundle_names, review_bundle
from .atlas_guide import citation, listed


def _facts(sheet, result):
    out = []
    for row in result['chains']:
        if row['sheet'] == sheet and row.get('closed'):
            out.append(f"{row['id'].split('/')[-1]}　{row['segments']} 段合计 {row['sum_mm']:g} mm，与该链总尺寸相符。")
    for row in result['sections']:
        if row['sheet'] == sheet and row.get('closed'):
            out.append("柜深、净距、床占宽　" + ' + '.join(
                f'{row[key]:.1f}' for key in ('cab_depth_mm','clearance_mm','bed_span_mm')) +
                f" ≈ {row['combined_mm']:.1f} mm。请另核开启和使用工况。")
    return listed(out) if out else ''


def _card(c, sources, first):
    refs = ''.join(citation(ref, sources) for ref in c['refs'])
    return f"""<details {'open' if first else ''}><summary><b>{h(c['id'])}</b>　{h(c['title'])}</summary>
    <p>{h(c['when'])}</p><h3>绘图前确认</h3>{listed(c['inputs'])}
    <h3>按图推演</h3>{listed(c['steps'],'ol')}
    <h3>回到图上核对</h3>{listed(c['checks'])}
    <p class="stop">{h(c['stop'])}</p><details><summary>依据及适用范围</summary>{refs}</details></details>"""


def build(folder, output):
    import pymupdf
    folder, output = Path(folder), Path(output)
    if output.suffix.lower() != '.html':
        raise ValueError('研读副本请使用 HTML 格式。')
    report = review_bundle(folder)
    if report['errors']:
        raise ValueError('请先处理回读异常。' + ' '.join(report['errors'][:3]))
    cards, sources = read_book()
    index = {c['id']:c for c in cards}
    nav, pages = [], []
    with pymupdf.open(folder/bundle_names(folder)[1]) as pdf:
        for i,(p,row) in enumerate(zip(pdf,report['rows'],strict=True),1):
            code = row['sheet']
            label = h(f"{i:02}　{code}　{row['title']}")
            nav.append(f'<option value="{i}">{label}</option>')
            img = b64encode(p.get_pixmap(matrix=pymupdf.Matrix(1.7,1.7)).tobytes('png')).decode()
            matched = ''.join(_card(index[k], sources, j==0) for j,k in enumerate(row['cards']))
            remarks = [v for v in report['warnings'] if v.startswith(code+'/')]
            alert = f'<div class="stop">{listed(remarks)}</div>' if remarks else ''
            facts = _facts(code,report['dimension_review'])

            pages.append(f"""<section id="sheet{i}" hidden>
              <div class="paper"><button class="zoom" aria-label="放大或还原图页">
              <img loading="lazy" alt="{label}" src="data:image/png;base64,{img}"></button>
              <p>点击图纸放大或还原　·　方向键翻页　·　校审稿仅供研读</p></div>
              <article><h2>{label}</h2>{alert}{facts}<h3>对应的绘图方法</h3>
              {matched or h(row['pending'])}</article></section>""")
    text = TEMPLATE.replace('@COUNT',str(report['diagnostics'])).replace('@NAV',''.join(nav)).replace('@PAGES',''.join(pages))
    output.write_text(text,encoding='utf8')
    return len(pages)


TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>室内图册 · 逐页研读</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f6f3;color:#17343a;font:15px/1.75 system-ui,sans-serif}
header{padding:18px 3%;background:#133c3e;color:white;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
header strong{font-size:21px}header span{font-size:13px;color:#cde4de}
nav{display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-left:auto}
button,select{border:0;border-radius:5px;background:white;color:#064b48;padding:10px;font:inherit;cursor:pointer;max-width:100%}
button:disabled{opacity:.55}button:hover{background:#c6e6d9}

section:not([hidden]){display:grid;grid-template-columns:minmax(0,1.7fr) minmax(330px,1fr);gap:2vw;padding:2vw 3vw}
.paper{position:sticky;top:12px;align-self:start;overflow:auto;max-height:94vh;text-align:center;color:#546967}
.zoom{width:100%;display:block;padding:0;cursor:zoom-in}.zoom img{display:block;width:100%}.large{width:1950px;max-width:none;cursor:zoom-out}
article{padding:1.4rem;background:white;min-width:0;overflow-wrap:anywhere}
h2{margin:0 0 14px;font-size:21px}h3{font-size:15px;margin:15px 0 6px;color:#435d60}
ul,ol{padding-left:1.35rem;margin:6px 0}li{margin-bottom:7px}summary{cursor:pointer;padding:12px 0}
summary,b,a{color:#06635b}summary{font-weight:600}details{border-top:1px solid #cad8d4}
.stop{background:#fff3db;border-left:3px solid #b37929;padding:10px 15px;color:#754721}
.ref{font-size:14px}p{margin:6px 0 14px}.paper p{font-size:13px}
@media(max-width:850px){section:not([hidden]){display:block;padding:10px}.paper{position:static;max-height:62vh}
nav{margin:0;width:100%}select{width:100%;order:-1}article{padding:15px}header{gap:6px}header span{width:100%}}
</style><header><strong>室内图册　/　逐页研读</strong><span>原册待核 @COUNT 条　·　知识卡号与图号独立</span>
<nav><button id="prev">上一页</button><select aria-label="跳到图页">@NAV</select><button id="next">下一页</button></nav></header>
<main>@PAGES</main>
<script>
const sel=document.querySelector("select"), prev=document.querySelector("#prev"), next=document.querySelector("#next");
const pages=Array.from(document.querySelectorAll("section"));
function show(){
  const i=pages.findIndex((p,j)=>('#p'+(j+1))===location.hash);
  const n=Math.max(0,i);
  pages.forEach((p,j)=>p.hidden=j!==n);
  sel.selectedIndex=n;prev.disabled=!n;next.disabled=n===pages.length-1;
  window.scrollTo(0,0)
}
const go=i=>{if(pages[i]) location.hash='p'+(i+1)};
prev.onclick=()=>go(sel.selectedIndex-1);
next.onclick=()=>go(sel.selectedIndex+1);
sel.onchange=()=>go(sel.selectedIndex);
window.onhashchange=show;

window.onkeydown=e=>{
  if(e.target===sel || e.altKey || e.ctrlKey || e.metaKey)return;
  if(e.key==='ArrowRight')next.click();
  if(e.key==='ArrowLeft')prev.click()
};
document.querySelectorAll('.zoom').forEach(el=>el.onclick=()=>el.classList.toggle('large'));
show()
</script></html>"""


if __name__=='__main__':
    parser = argparse.ArgumentParser(description='从工作台校审包生成离线研读副本，含项目图纸')
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build(args.folder, args.output), '页', args.output)
