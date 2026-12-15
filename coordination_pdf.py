"""Render A3 review sheets only after CAD readback matches every entity and viewport."""
from collections import Counter
from io import BytesIO
import os
from pathlib import Path
import threading

from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont, TTFError
from reportlab.pdfgen.canvas import Canvas

import coordination_cad as cad

# ReportLab's registry and a TrueType font's subset state are process-wide.
_PDF_LOCK = threading.Lock()
_REGULAR = 'CoordinationRegular'
_BOLD = 'CoordinationBold'


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _fonts():
    registered = pdfmetrics.getRegisteredFontNames()
    if _REGULAR in registered and _BOLD in registered:
        return
    windows = Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts'
    families = [
        (windows/'msyh.ttc', windows/'msyhbd.ttc'),
        (windows/'msyh.ttf', windows/'msyhbd.ttf'),
        (windows/'simsun.ttc', windows/'simhei.ttf'),
        (Path('/usr/share/fonts/truetype/wqy/wqy-microhei.ttc'), None),
        (Path('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'), None),
        (Path('/Library/Fonts/Arial Unicode.ttf'), None),
    ]
    for regular, bold in families:
        if not regular.is_file():
            continue
        try:
            normal = TTFont(_REGULAR, str(regular), subfontIndex=0)
            strong = TTFont(_BOLD, str(bold if bold and bold.is_file() else regular), subfontIndex=0)
        except (OSError, TTFError):
            continue
        pdfmetrics.registerFont(normal)
        pdfmetrics.registerFont(strong)
        return
    raise ValueError('校审册缺少可嵌入的中文 TrueType 字体，请安装微软雅黑或文泉驿微米黑。')


def _paper(sheet, item):
    return [((x-sheet.x)/sheet.scale, (y-sheet.y)/sheet.scale) for x, y in item['points']]


def _write_page(pdf, sheet, measured):
    """Sheet determines ordering and transforms only. All entity data come from DXF."""
    entities = [measured[e['tag']] for e in sheet.items]
    pdf.scale(mm, mm)
    pdf.setLineJoin(1)
    labels, boxes = [], []
    title = measured[sheet.number+'/title']['text']
    pdf.bookmarkPage(sheet.number)
    pdf.addOutlineEntry(f'{sheet.number}   {title}', sheet.number)
    for entity in entities:
        pts = _paper(sheet, entity)
        tag = entity['tag']
        _check(all(0 <= x <= 420 and 0 <= y <= 297 for x, y in pts), tag+' 图元超出纸面')
        weight, _, color = cad.LAYERS[entity['layer']]
        if entity['kind'] == 'TEXT':
            (x, y), = pts
            name = _REGULAR if entity['layer'] == 'X-CO-NOTE' else _BOLD
            h = entity['height']/sheet.scale*1.30
            text = entity['text']
            glyphs = pdfmetrics.getFont(name).face.charToGlyph
            missing = sorted({c for c in text if not glyphs.get(ord(c))})
            _check(not missing, f"{tag} 中文字体缺字 {''.join(missing[:8])}，请检查字体或图签内容")
            w = pdfmetrics.stringWidth(text, name, h)
            _check(x-w/2 >= 9 and x+w/2 <= 411 and y-h/2 >= 9 and y+h/2 <= 288, tag+' 文字超框')
            for other, u, v, ow, oh in boxes:
                _check(abs(x-u) >= (w+ow)/2 or abs(y-v) >= (h+oh)/2, f'{other} 与 {tag} 文字重叠')
            boxes.append((tag, x, y, w, h))
            labels.append((text, name, color, x, y, w, h))
            continue
        _check(entity['kind'] in ('LINE','LWPOLYLINE'), tag+' 未支持的图元类型')
        pdf.setStrokeColor(HexColor(color))
        pdf.setLineWidth(weight/100)
        path = pdf.beginPath()
        path.moveTo(*pts[0])
        for p in pts[1:]:
            path.lineTo(*p)
        if entity['kind'] == 'LWPOLYLINE':
            path.close()
        pdf.drawPath(path, stroke=1, fill=0)

    # White knockout behind annotation only, to keep trial points and tile lines readable.
    for text, name, color, x, y, w, h in labels:
        pdf.setFillColorRGB(1, 1, 1)
        pdf.rect(x-w/2-.35, y-h/2-.12, w+.70, h+.24, fill=1, stroke=0)
        pdf.setFillColor(HexColor(color))
        pdf.setFont(name, h)
        pdf.drawCentredString(x, y-h*.35, text)
    pdf.showPage()
    return dict(sheet=sheet.number, title=title, scale=sheet.scale, entities=len(entities),
                by_kind=dict(Counter(e['kind'] for e in entities)), text_overlap=0, out_of_frame=0,
                min_font_pt=round(min(t[-1] for t in labels)*mm, 2))


def _verify(book, pages, audit):
    reader = PdfReader(BytesIO(book))
    _check(len(reader.pages) == len(pages) > 0, 'PDF 页数不符')
    for sheet, page, record in zip(pages, reader.pages, audit):
        size = [round(float(axis)/mm, 3) for axis in (page.mediabox.width, page.mediabox.height)]
        _check(size == [420, 297], sheet.number+' 非 A3 横向图幅')
        txt = page.extract_text()
        _check('禁止用于施工或下单' in txt and sheet.number in txt, sheet.number+' 警示文字或图号缺失')
        # Compare the full ordered stream, ignoring PDF spacing and line breaks.
        intended = ''.join(e['text'] for e in sheet.items if e['kind'] == 'TEXT')
        _check(''.join(intended.split()) == ''.join(txt.split()), sheet.number+' 文字回读与图元不符')
        counts = Counter(op for _, op in page.get_contents().operations)
        _check(counts[b'Do'] == 0 and counts[b'INLINE IMAGE'] == 0, sheet.number+' 检出位图')
        _check(counts[b'S'] == len(sheet.items)-record['by_kind']['TEXT'], sheet.number+' 矢量线条数量不符')
        record.update(a3_mm=size, vector_strokes=counts[b'S'], text_readback=True, images=0)


def render(pages, features, *, title='室内设计 / 施工图专业联动校审册'):
    """Return verified PDF bytes and per-sheet audit records, without file I/O."""
    pages = list(pages)
    _check(pages, '没有可用的专业联动图纸')
    mismatch = cad.check_pages(pages, features)
    _check(not mismatch, '校审册与 CAD 回读不一致，' + '，'.join(mismatch[:8]))
    entities = {e['tag']:e for e in features[cad.KEY]}
    with _PDF_LOCK:
        _fonts()
        buffer = BytesIO()
        pdf = Canvas(buffer, pagesize=(420*mm, 297*mm), pageCompression=1, invariant=True)
        pdf.setTitle(title)
        pdf.setAuthor('室内设计助理')
        pdf.setSubject('试排待核，禁止用于施工或下单')
        audit = [_write_page(pdf, page, entities) for page in pages]
        pdf.save()
        book = buffer.getvalue()
    _verify(book, pages, audit)
    return book, audit
