"""Run a local lookup or refresh the project-independent public index."""
import argparse
from html import escape
import json
from pathlib import Path
from . import lookup


def html_report(result):
    h = escape
    counts = result.get('counts', {})
    topics = ' / '.join(result['topics']) or '本地关键词'
    status = '　'.join(k+' · '+v for k,v in result['updates'].items())
    info = result.get('retrieval', {})
    if info.get('mode')=='hybrid':
        status += f"　{info['model']} · {info['dimension']} 维 · 已索引 {info['indexed']} 条 · 重排 {info['reranked']} 条"
    status += ' '+(info.get('reason') or info.get('rerank_warning',''))
    cards = []
    for i,c in enumerate(result['cards'], 1):
        excerpt = '<blockquote>…'+h(c['excerpt'])+'…</blockquote>' if c.get('excerpt') else ''
        related = f' <a href="{h(c["related"])}" rel="noreferrer">案例分析 ↗</a>' if c.get('related') else ''
        cards.append(f"""<article><div class="meta">{i:02}　{h(c['kind'])}　·　{h(' / '.join(c['matched']))}</div>
        <h2>{h(c['title'])}</h2><small>{h(c.get('via','关键词'))}</small><p>{h(c['note'])}</p>{excerpt}
        <small>{h(c['policy'])}</small>
        <footer><a href="{h(c['url'])}" rel="noreferrer">原始出处 ↗</a>{related}
        <span>{h(c['id'])} · {h(c['recorded'])} 入库</span></footer></article>""")
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <meta name="referrer" content="no-referrer">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>住宅设计 · 资料检索</title><style>
    *{box-sizing:border-box}body{margin:0 auto;padding:clamp(18px,5vw,72px);max-width:1180px;color:#223d36;
    background:#f6f5ef;font:16px/1.65 system-ui,"Microsoft Yahei",sans-serif}
    header{border-top:4px solid #214f45;padding:18px 0 22px}
    h1{font:600 clamp(24px,4vw,41px)/1.3 system-ui;margin:12px 0}
    .meta,small{font-size:13px;color:#86612c}header p{margin:4px 0;color:#57665f}
    main{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(375px,100%),1fr))}
    article{border:1px solid #dedfd4;background:#fff;padding:24px;display:flex;flex-direction:column;overflow-wrap:anywhere}
    h2{font-size:20px;line-height:1.4;margin:15px 0 0}blockquote{margin:0 0 20px;padding-left:15px;
    border-left:2px solid #ccad74;color:#5e6766;font:italic 17px/1.6 Georgia}
    small{margin-top:auto}footer{display:flex;align-items:center;flex-wrap:wrap;gap:10px;
    margin-top:14px;border-top:1px solid #eee;padding-top:12px;color:#61746a;font-size:12px}
    a{color:#176655;text-decoration:none;font-size:14px}span{margin-left:auto}
    </style>""" + f"""<header><div class="meta">住宅设计研究　/　{h(result['mode'])}</div>
    <h1>{h(topics)}</h1>
    <p>本地资料 {counts.get('local',0)} 条　·　订阅索引 {counts.get('rss',0)} 条　·　本次选出 {len(cards)} 条</p>
    <p>{h(status)} {h(result.get('warning',''))}</p>
    <p>供方案构思和初排使用。尺寸、规范及图面条件需另行核实。</p></header>
    <main>{''.join(cards) or '暂无匹配资料。'}</main></html>"""


def main():
    p = argparse.ArgumentParser(description='住宅设计资料检索')
    p.add_argument('query', help='本地检索文字。联网时只会请求内置主题。')
    p.add_argument('--db', type=Path)
    p.add_argument('--offline', action='store_true')
    p.add_argument('--semantic',action=argparse.BooleanOptionalAction,default=None,help='开启或关闭本地语义检索')
    p.add_argument('--rerank',action=argparse.BooleanOptionalAction,default=None,help='开启或关闭模型重排')
    p.add_argument('--refresh', action='store_true')
    p.add_argument('--html', type=Path)
    args = p.parse_args()
    result = lookup(args.query, db_path=args.db, online=False if args.offline else None, force=args.refresh,
                    semantic=args.semantic,rerank=args.rerank)
    if args.html:
        args.html.write_text(html_report(result), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int('warning' in result)


if __name__ == '__main__':
    raise SystemExit(main())
