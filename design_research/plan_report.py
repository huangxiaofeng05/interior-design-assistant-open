"""Private, portable, offline comparison of image-only and geometry-assisted retrieval."""
import argparse
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from PIL import Image
from .plan_search import extract, retrieve, LICENSE, SOURCE


def _case_source(method):
    title=escape(str(method.get('project') or ''))
    url=method.get('url')
    if isinstance(url,str) and re.fullmatch(r'https://www\.archdaily\.com/[0-9]+/[a-zA-Z0-9-]+/?',url):
        title=f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{title}&nbsp;↗</a>'
    date=escape(str(method.get('verified_on') or ''))
    return (f'<div class="source">{title}</div><details><summary>查看来源依据</summary>'
            f'<p>{escape(str(method["evidence"]))}</p><small>资料查阅于 {date}</small></details>')


def _case_comparison(report):
    if not isinstance(report,dict):
        return ''
    methods=[m for m in report.get('methods') or [] if isinstance(m,dict) and m.get('id')
             and m.get('evidence') and m.get('verified_on')]
    rows=[r for r in report.get('comparisons') or [] if isinstance(r,dict) and r.get('candidate')]
    if not methods or not rows:
        return ''
    names=[escape(str(r['candidate'])) for r in rows]
    current='、'.join(name for name,row in zip(names,rows) if row.get('chosen'))
    headers=''.join(f'<th scope="col">{name}</th>' for name in names)
    states={'可参考':'ok','待核实':'pending','有冲突':'conflict'}
    content=[]
    differences=[]
    for method in methods:
        # Equal verdicts can still hide a dimension change. Group only identical readings.
        groups={}
        cells=[]
        for name,row in zip(names,rows):
            check=next((s for s in row.get('measurements') or []
                        if isinstance(s,dict) and s.get('id')==method['id']),{})
            reading=check.get('measurement')
            verdict=check.get('verdict')
            if not isinstance(verdict,str) or verdict not in states or not reading:
                verdict='待核实'
            groups.setdefault((verdict,str(reading or '缺少本案复核记录。')),[]).append(name)
            cells.append(f'<td><span class="mobile">{name} </span><b class="tag {states[verdict]}">{verdict}</b></td>')
        lines=[]
        for (_,reading),members in groups.items():
            lead=f'<b>{"、".join(members)}</b>　' if len(groups)>1 else ''
            lines.append(f'<p>{lead}{escape(reading)}</p>')
        changed=len(groups)>1
        title=escape(str(method.get('title') or method['id']))
        if changed:
            differences.append(escape(str(method['trigger'])) if method.get('trigger') else title)
        content.append(f"""<tr class="{'changed' if changed else ''}">
          <th scope="row">{title}{_case_source(method)}</th>{''.join(cells)}
          <td class="readings">{''.join(lines)}</td></tr>""")
    summary=('差异集中在'+'、'.join(differences)+'。' if differences else '各方案的复核记录相同。') if len(rows)>1 else ''
    if current:
        summary+='当前展示方案 '+current+'。'
    return f"""<section class="cases"><div class="eyebrow">案例策略与复核</div>
      <h2>{len(methods)} 项案例对照</h2>
      <p>{summary}相同记录合并显示。“可参考”只用于方案比较，仍需人工审核。</p>
      <table style="--columns:{len(rows)}"><thead><tr><th scope="col">案例与出处</th>{headers}
      <th scope="col">按本案图面复核</th></tr></thead><tbody>{''.join(content)}</tbody></table></section>"""


def _priority(plans):
    wanted=plans.get('wanted') or {}
    goal=' '.join(f'{wanted[key]} {label}' for key,label in [('beds','卧'),('baths','卫')] if key in wanted)
    if not goal:
        return '未识别出明确的卧室或卫浴数量，按图形相似度检索。'
    return (f'优先匹配 {goal}，库中 {plans["matching_count"]:,} 套符合数量要求。'
            '厅数未参与匹配，需另行核对。')


def _card(i, c):
    diff='、'.join('卧室数' if k=='beds' else '卫浴数' for k in c['differences'])
    badge=('<b class="tag pending">仅作图形参考</b>' if diff or c.get('kind')=='fallback' else
           '<b class="tag ok">数量匹配</b>' if c.get('kind')=='matched' else '')
    labels=[('墙线分',c['wall'])]
    if c['shape'] is not None:
        labels.insert(0,('轮廓分',c['shape']))
    lines=''.join(f'<div class="metric"><span>{label}</span><meter value="{n}" max="100"></meter><b>{n}</b></div>'
                  for label,n in labels)
    return f"""<article><div class="top"><b>{i:02}　{c['id']}</b><span>{c['beds']} 卧 · {c['baths']} 卫</span></div>
        <div class="image"><img alt="{c['id']} 户型分区" src="data:image/png;base64,{c['preview']}"></div>
        <div class="top"><small>布局分</small>{badge}<strong>{c['match']}</strong></div>{lines}
        <p>{escape(c['observation'])}。</p>
        <p class="lesson">{escape(c['lesson'])}</p>
        <small>{'逆时针旋转 '+str(c['rotation'])+'°' if c['rotation'] else '保持图面方向'}　·　宽高比 {c['ratio']:.2f}</small>
        {('<p>与需求不同的项目为'+diff+'。</p>') if diff else ''}</article>"""


def render(photo, text, layout=None, basis=None, report=None):
    with Image.open(photo) as im:
        mime=Image.MIME[im.format]
    if mime not in {'image/jpeg','image/png','image/webp'}:
        raise ValueError('预览仅接受 JPG、PNG 或 WebP')
    data=photo.read_bytes()
    first=extract(image=photo)
    raw=retrieve(first,text)
    policy=('优先从数量匹配的户型中选取图形相似的样本。不足时补充的户型仅作图形参考，不计入方案引用。'
            if raw.get('wanted') else '本次按图形相似度排序，卧室、卫浴及厅数需另行核对。')
    views=[(raw, '仅使用原图与需求',
            f'原图检出 {first["strips"]} 处粗线。用线条分布和粗线外包框比例找候选，不推断完整外轮廓。')]
    if layout:
        expected=layout.get('meta',{}).get('source_sha256')
        if expected and expected!=sha256(data).hexdigest():
            raise ValueError('参考底图与输入图片不一致')
        combined=retrieve(extract(layout,photo),text)
        label=basis or layout.get('meta',{}).get('source_kind') or '提供的参考几何，尚未校验'
        caption=str(label)+'。以轮廓重合、墙体分布和宽高比校正排序。'
        if combined.get('entry_comparison'):
            caption+='末位选取分数相近、入口同侧的案例作对照。'
        views.append((combined,'加入参考轮廓与墙体',caption))
    sections=[]
    for n,(r,title,caption) in enumerate(views,1):
        cards=''.join(_card(j,c) for j,c in enumerate(r['items'],1))
        tally=''
        if r.get('wanted'):
            extra=sum(c['kind']=='fallback' for c in r['items'])
            tally=f"本组数量匹配 {r['matched_count']} 套，图形参考 {extra} 套。"
        sections.append(f"""<section><div class="eyebrow">检索方式　0{n}</div><h2>{title}</h2>
            <p>{tally}{escape(caption)}</p><div class="grid">{cards or '当前没有足够相似的结果。'}</div></section>""")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';img-src data:">
    <title>住宅研究 · 相似户型</title>
    <style>
    *{box-sizing:border-box}body{margin:0;background:#f3f3ed;color:#163f3b;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif}
    main{max-width:1180px;margin:0 auto;padding:clamp(16px,4vw,56px)}
    header{background:#123c38;color:white;display:grid;grid-template-columns:1fr 42%;gap:20px;align-items:center;padding:28px;border-radius:18px}
    .eyebrow{color:#9c642d;letter-spacing:.1em;font-size:13px;font-weight:650}header .eyebrow{color:#e4c598}
    h1{font-size:clamp(28px,4vw,46px);line-height:1.1;margin:.42em 0}
    h2{font-size:24px;margin:4px 0}header img{display:block;width:100%;max-height:280px;object-fit:contain;background:white;border-radius:8px}
    header small{color:#c4d9d5}p{margin:4px 0 14px;overflow-wrap:anywhere}section{margin-top:32px}
    .grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}
    article{padding:18px;background:white;border-radius:12px;border:1px solid #dddfd9;font-size:14px}
    .top,.legend{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
    .legend{justify-content:start;gap:10px 20px;margin:14px 0;font-size:13px}
    i{display:inline-block;width:11px;height:11px;margin-right:6px;border-radius:2px}
    table{border-collapse:collapse;width:100%;background:white;font-size:14px;overflow-wrap:anywhere}
    th,td{padding:11px 8px;border-bottom:1px solid #dddfd9;text-align:center}
    thead{background:#e1ebe6}th:first-child{text-align:left;width:27%;padding-left:15px}
    th:last-child,.readings{text-align:left;width:47%;padding-right:15px}
    .readings p{margin:0}.readings p+p{margin-top:5px}
    .source,details{font-weight:400;font-size:13px}summary{color:#546967;cursor:pointer}
    .changed{background:#fffbf2}.changed th{border-left:3px solid #c29a59}
    .tag{display:inline-block;white-space:nowrap;border-radius:4px;padding:2px 7px;font-size:13px}
    .ok{background:#deeee8;color:#155844}.pending{background:#fcf0db;color:#824607}
    .conflict{background:#fce6e1;color:#8c3523}.mobile{display:none}
    .top b{letter-spacing:.05em}.top span,small{color:#546967}
    .image{margin:14px 0 0;height:200px;padding:9px;display:flex;align-items:center;justify-content:center;background:#fbfaf5}
    .image img{max-width:100%;max-height:100%;object-fit:contain}
    strong{font-size:28px;font-weight:620}.metric{display:grid;grid-template-columns:56px 1fr 24px;gap:8px;align-items:center;color:#516763;font-size:13px}
    .lesson{border-left:2px solid #c29a59;padding-left:10px;color:#755426}
    meter{width:100%;height:10px}meter::-webkit-meter-optimum-value{background:#458b7c}article p{min-height:3.3em;margin-top:12px}
    footer{margin-top:30px;border-top:1px solid #c5cfc8;padding-top:15px;font-size:13px;color:#4a625e}a{color:#15584f}
    @media(max-width:790px){.grid,header{grid-template-columns:minmax(0,1fr)}header{padding:19px}.image{height:225px}article p{min-height:0}
        table,tbody{display:block;background:none}thead{display:none}.mobile{display:inline;font-weight:650}
        tbody tr{display:grid;grid-template-columns:repeat(var(--columns),minmax(0,1fr));padding:12px 14px;
            margin-bottom:10px;border-radius:10px;background:white}
        td,th{border:0;padding:8px 0}.changed th{border:0}
        th:first-child,.readings{grid-column:1/-1;width:auto;padding:0}.tag{font-size:12px;padding:2px 5px}}
    @media print{.grid{grid-template-columns:repeat(3,1fr)}article{break-inside:avoid}}
    </style>""" + f"""<main><header><div><div class="eyebrow">室内设计助理　/　户型研究</div>
    <h1>相似户型对照</h1><p>{escape(text or '按图面特征检索')}</p>
    <p>本地比对 {raw['available']:,} 套住宅　·　每组最多 3 套</p>
    <p>{_priority(raw)}</p>
    <small>原始图片保存在此报告内，请按私人资料保管。</small></div>
    <img alt="项目原始底图" src="data:{mime};base64,{b64encode(data).decode()}"></header>
    {_case_comparison(report)}
    <section><div class="eyebrow">相似户型</div>
    <p>{policy}</p>
    <div class="legend">""" + ''.join(f'<span><i style="background:#{hexval}"></i>{label}</span>' for label,hexval in [
        ('卧室','b5cdc8'),('起居','d8e7d4'),('厨房','e6c48d'),('卫浴','9ac7de'),
        ('墙体','243c40'),('窗','55a4c4'),('入口','ce6034')]) + f"""</div></section>
    {''.join(sections)}
    <footer><p>布局分只用于同一组的相对比较，不含数量奖惩。轮廓分按网格覆盖近似计算，墙线分反映线条分布。图面可旋转对齐，未按实际方位、面积和尺寸对齐。分区标签来自资料库，不能证明真实居住条件或工程可行性。</p>
    <a href="{SOURCE}" rel="noreferrer">ResPlan · The ResPlan Authors</a>　/　<a href="{LICENSE}" rel="noreferrer">CC BY 4.0</a>　
    公开样本已归一化、转向和分区重绘。项目底图不在该许可范围内。</footer></main></html>"""


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('image',type=Path)
    parser.add_argument('--text',default='')
    parser.add_argument('--layout',type=Path)
    parser.add_argument('--html',type=Path,required=True)
    args=parser.parse_args()
    if args.html.suffix.lower()!='.html':
        parser.error('输出文件需使用 .html 扩展名')
    layout=json.loads(args.layout.read_text(encoding='utf-8-sig')) if args.layout else None
    args.html.write_text(render(args.image,args.text,layout),encoding='utf-8')
