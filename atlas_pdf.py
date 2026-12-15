"""Plot checked sheet geometry, with native dimension endpoints and measured values."""
from copy import copy
from io import BytesIO
import math
from pathlib import Path

from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

import coordination_pdf as printer


def dimension_items(page,dim):
    """Project measurement back to paper, using the direction of the two extension lines."""
    i=int(dim['axis']=='y')
    a,b=dim['points']
    base=dim['base'][1-i]
    k=page.scale
    def pt(u,v):
        return [v,u] if i else [u,v]
    items=[]
    def add(name,points,text=''):
        items.append(dict(tag=dim['tag']+'$'+name,layer='X-CO-NOTE' if text else 'X-CO-EDGE',
                          points=points,kind='TEXT' if text else 'LINE',text=text,height=2.05*k if text else 0))
    add('line',[pt(a[i]-k,base),pt(b[i]+k,base)])
    for n,p in enumerate([a,b]):
        v=p[1-i]
        sign=1 if base>=v else -1
        if abs(v-base)>1.1*k:
            add('ext'+str(n),[pt(p[i],v+.8*k*sign),pt(p[i],base+1.1*k*sign)])
        add('tick'+str(n),[pt(p[i]-.9*k,base-.9*k),pt(p[i]+.9*k,base+.9*k)])
    mid=(a[i]+b[i])/2
    label=dim.get('display',str(math.floor(dim['value']+.5)))
    add('value',[pt(mid,base+(-4.5 if i else 2.0)*k)],label)
    return items


def verify_links(raw,sheets):
    """Resolve the actual destinations and hit areas in the serialized PDF."""
    from pypdf import PdfReader
    pdf=PdfReader(BytesIO(raw))
    if len(pdf.pages)!=len(sheets):
        raise ValueError('PDF 图册页数异常')
    ids={p.indirect_reference.idnum:s.number for p,s in zip(pdf.pages,sheets)}
    for p,s in zip(pdf.pages,sheets):
        links=p.get('/Annots',[])
        if len(links)!=len(s.links):
            raise ValueError(s.number+' PDF 跳转数量不符')
        for item,(target,rect) in zip(links,s.links):
            data=item.get_object()
            dest=data.get('/Dest')
            bounds=data.get('/Rect',[])
            if (not dest or data.get('/Subtype')!='/Link' or '/A' in data
                    or ids.get(getattr(dest[0],'idnum',None))!=target or len(bounds)!=4
                    or any(abs(float(a)/mm-b)>.01 for a,b in zip(bounds,rect))):
                raise ValueError(s.number+' PDF 导航与图纸索引不符 '+target)


def render(book,rows=None,dimensions=None):
    """None inputs are for development previews only. Delivery supplies verified readback."""
    buffer=BytesIO()
    pages=[]
    with printer._PDF_LOCK:
        printer._fonts()
        pdf=Canvas(buffer,pagesize=(420*mm,297*mm),pageCompression=1,invariant=True)
        pdf.setTitle('住宅室内工程图册  /  校审稿')
        pdf.setAuthor('室内设计助理')
        records=[]
        for sheet in book.pages:
            page=copy(sheet)
            for target,rect in sheet.links:
                pdf.linkRect('',target,tuple(u*mm for u in rect),relative=0,thickness=0)
            page.items=[rows[e['tag']] if rows is not None else e for e in sheet.items]
            for d in sheet.dims:
                page.items.extend(dimension_items(sheet,dimensions[d['tag']] if dimensions is not None else d))
            pages.append(page)
            records.append(printer._write_page(pdf,page,{e['tag']:e for e in page.items}))
        pdf.save()
    raw=buffer.getvalue()
    printer._verify(raw,pages,records)
    verify_links(raw,pages)
    return raw,records


def preview(book,path):
    raw,audit=render(book)
    Path(path).write_bytes(raw)
    return audit
