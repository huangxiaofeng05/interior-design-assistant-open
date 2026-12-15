"""Read outer dimension strings from upright, orthogonal CAD scans.

The only templates are normal digits rendered from installed fonts. Pixel
coordinates refer to the EXIF-oriented source, including surrounding whitespace.
Agreement of dimensions is evidence for preliminary planning, not a survey.
"""
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps


@lru_cache(maxsize=12)
def _digits(font):
    try:
        face=ImageFont.truetype(font,112)
    except OSError:
        return None
    glyphs=[]
    for ch in '0123456789':
        canvas=Image.new('L',(192,224),0)
        ImageDraw.Draw(canvas).text((96,112),ch,255,font=face,anchor='mm')
        glyphs.append(np.asarray(canvas))
    ink=np.stack(glyphs)
    bb=np.argwhere(ink.max(axis=0)>0)
    if not len(bb):
        return None
    y1,x1=bb.min(axis=0)
    y2,x2=bb.max(axis=0)+1
    half=max(round(face.getlength('0')/2),96-x1,x2-96)
    return ink[:,y1:y2,96-half:96+half].astype('f')


def _normalize(a):
    return a/np.maximum(1e-8,np.linalg.norm(a,axis=-1,keepdims=True))


def _kernel(span,size):
    """Fraction of each template pixel lying inside a target pixel boundary."""
    edges=span[...,None]-np.arange(size)
    return np.diff(np.clip(edges,0,1),axis=-2).astype('f')


def _match(mat):
    """Estimate glyph count, pitch and subpixel alignment, then score each digit.

    Repeated glyphs use the same font and pitch. The score is normalized
    correlation, not a posterior probability of the whole dimension string.
    """
    h,w=mat.shape
    ink=np.maximum(mat.astype('f')-10,0)
    x1,x2=np.where(ink.max(axis=0)>ink.max()*.3)[0][[0,-1]]
    center=(x1+x2+1)*.5
    span=x2+1-x1
    choices=[]
    for n in range(3,7):
        widths=np.linspace((span-.1*h)/n,(span+.51*h)/n,10)
        widths=widths[(widths/h>.53)&(widths/h<.95)]
        if not len(widths):
            continue
        wc,sc=(a.reshape(-1,1) for a in np.meshgrid(widths,np.linspace(-.2*h,.2*h,13)))
        centers=(center+sc+(np.arange(n)-(n-1)/2)*wc).ravel()
        window=max(int(h*1.05),5)
        ix=np.floor(centers[:,None]-window*.5+.5).astype(np.int32)+np.arange(window+1)
        if ix.min()<0 or ix.max()>w:
            continue
        pixels=(ix-centers[:,None])/wc.repeat(n,axis=0)+.5
        target=_normalize(np.moveaxis(ink[:,ix[:,:-1]],1,0).reshape(len(centers),-1))
        for name in ['simfang.ttf','simsun.ttc','arial.ttf','DejaVuSans.ttf']:
            source=_digits(name)
            if source is None:
                continue
            gh,gw=source.shape[-2:]
            weights=_kernel(pixels*gw,gw)
            for dy in (-.04,0,.04):
                vertical=_kernel((np.arange(h+1)/h+dy)*gh,gh)
                sampled=(vertical@source).reshape(10*h,gw).T
                crop=(weights@sampled).reshape(-1,window,10,h).transpose(0,2,3,1)
                scores=(_normalize(crop.reshape(len(centers),10,-1))*target[:,None,:]).sum(-1)
                scores=scores.reshape(len(sc),n,10)
                best=scores.max(axis=-1)
                fit=best.mean(axis=1)
                i=fit.argmax()
                token=''.join(map(str,scores[i].argmax(axis=1)))
                margins=np.diff(np.sort(scores[i])[:,-2:],axis=1)
                choices.append((float(fit[i]),token,name,float(best[i].min()),float(margins.min())))
    return sorted(choices,key=lambda row:row[0],reverse=True)


def _rails(ink):
    """Find long, straight, aligned dimension rulings, suppressing wall fills."""
    h,w=ink.shape
    mask=ink>=35
    rows=np.where(mask.sum(axis=1)>w*.25)[0]
    bands=[]
    for i in rows:
        cols=np.where(mask[i])[0]
        gaps=np.where(np.diff(cols)>max(2,w*.002))[0]
        runs=np.column_stack((cols[np.r_[0,gaps+1]],cols[np.r_[gaps,len(cols)-1]]))
        left,right=max(runs,key=lambda r:r[1]-r[0])
        if right-left<w*.25:
            continue
        if bands and bands[-1][1]==i and abs(bands[-1][2]-left)+abs(bands[-1][3]-right)<w*.02:
            bands[-1][1]=i+1
        else:
            bands.append([i,i+1,left,right])
    lines=[]
    for y,stop,left,right in bands:
        if stop-y>max(4,(right-left)/100):
            continue
        weights=ink[y:stop,left:right].mean(axis=1)
        if weights.sum()<65:
            continue
        mid=np.average(np.arange(y,stop),weights=weights)
        lines.append((mid,left,right))
    # Avoid a quadratic scan of every row pair in dense hatch patterns.
    if len(lines)>96:
        lines=sorted(sorted(lines,key=lambda r:r[1]-r[2])[:96])
    return lines


def _endpoints(ink,outer,inner):
    y0,x0,x1=outer
    y1=inner[0]
    top,bottom=sorted((y0,y1))
    depth=bottom-top
    mid=ink[round(top+depth*.18):round(bottom-depth*.18)]
    ends=[]
    radius=round(max(4,min(depth*.36,(x1-x0)*.015)))
    for x in (x0,x1):
        a=max(0,x-radius)
        score=np.percentile(mid[:,a:x+radius+1],25,axis=0)
        i=score.argmax()
        if score[i]<50:
            return None
        lo=hi=i
        while lo>0 and score[lo-1]>=.35*score[i]:
            lo-=1
        while hi+1<len(score) and score[hi+1]>=.35*score[i]:
            hi+=1
        ends.append(a+lo if x==x0 else a+hi+1)
    return ends


def _locate_label(ink,outer,inner):
    y,x0,x1=outer
    center=int(round((x0+x1)/2))
    d=abs(y-inner[0])
    y2=int(round(y))+1
    y1=max(0,round(y-d*.73))
    half=max(12,round(d*1.25))
    left=max(0,center-half)
    strip=ink[y1:y2,left:center+half].astype('f')
    # Remove rulings and anti-aliased bleed even when digits abut the baseline.
    strip=np.maximum(0,strip-np.median(strip,axis=1,keepdims=True))
    strip=strip.clip(0,255).astype(np.uint8)
    limit=max(45,strip.max()*.3)
    rows=np.where(strip.max(axis=1)>limit)[0]
    if len(rows)<5 or y2-y1-rows[-1]>d*.4:
        return None
    selected=rows[np.where(np.diff(rows)>1)[0][-1]+1:] if np.max(np.diff(rows))>1 else rows
    if len(selected)<5:
        return None
    part=strip[selected[0]:selected[-1]+1]
    hits=np.where(part.max(axis=0)>limit)[0]
    h=len(part)
    x=hits[0]
    w=hits[-1]-x+1
    if not 1.35<=w/h<=5.5 or abs((x+w*.5)-strip.shape[1]*.5)>h*.8:
        return None
    area=[int(left+x),int(y1+selected[0]),int(left+x+w),int(y1+selected[-1]+1)]
    part=np.pad(part[:,x:x+w],((0,0),(h*2,h*2)))
    # Match at a common small cap height. Supersampled source images otherwise
    # fit interpolated edges instead of the underlying glyphs.
    if h>7:
        part=np.array(Image.fromarray(part).resize((round(part.shape[1]*7/h),7),Image.Resampling.LANCZOS))
    return part,area


def _candidates(ink):
    lines=_rails(ink)
    for i,first in enumerate(lines):
        for second in lines[i+1:]:
            y,left,right=first
            depth=second[0]-y
            tolerance=max(3,(right-left)*.015)
            if not 7<depth<.16*(right-left):
                continue
            if abs(left-second[1])>tolerance or abs(right-second[2])>tolerance:
                continue
            if second[0]<ink.shape[0]/2:
                outer,inner,side=first,second,0
            elif first[0]>ink.shape[0]/2:
                outer,inner,side=second,first,1
            else:
                continue
            ends=_endpoints(ink,outer,inner)
            label=_locate_label(ink,outer,inner)
            if ends and label is not None:
                yield side,ends,round(outer[0],2),*label


_SIDES=('top','bottom','left','right')
_NAMES={'top':'上方','bottom':'下方','left':'左侧','right':'右侧'}


def _read_axis(ink,rotated):
    found={}
    for side,ends,y,patch,area in _candidates(ink):
        name=_SIDES[side+2*int(rotated)]
        span=int(ends[1]-ends[0])
        if name not in found or found[name][0]<span:
            found[name]=(span,ends,y,patch,area)
    for name,(span,ends,y,patch,area) in found.items():
        scores=_match(patch)
        if not scores:
            continue
        score,text,font,weakest,margin=scores[0]
        votes=sum(1 for entry in scores[:3] if entry[1]==text)
        # Short labels are easily confused (e.g. a compressed 5 and 8).
        accepted=(score>=(.81 if patch.shape[0]<7 else .775) and weakest>=.68 and margin>=.02 and votes>=2
                  and not text.startswith('0') and 100<=int(text)<=100000)
        a,b=map(int,ends)
        y=float(y)
        if rotated:
            h=ink.shape[1]
            p,q=[y,h-b],[y,h-a]
            area=[area[1],h-area[2],area[3],h-area[0]]
        else:
            p,q=[a,y],[b,y]
        yield dict(side=name, start_px=p, end_px=q, label_box_px=area, text=text,
                   value_mm=int(text) if accepted else None, length_px=span, font=font,
                   glyph_match=round(score,4), weakest_match=round(weakest,4),
                   min_margin=round(margin,4), top3_agreement=votes,
                   status='image_estimate' if accepted else 'uncertain')


def _calibrate(reads,issues):
    trusted={r['side']:r for r in reads if r['value_mm'] is not None}
    x=[trusted[k] for k in ('top','bottom') if k in trusted]
    y=[trusted[k] for k in ('left','right') if k in trusted]
    if not x or not y or len(trusted)<3:
        issues.append('可靠总尺寸不足。需要横竖两向且至少一对对边互证，请重读标注。')
        return None
    for axis,rows in enumerate([x,y]):
        if len(rows)==2:
            a,b=rows
            delta=abs(a['value_mm']-b['value_mm'])
            if delta:
                msg=f"{_NAMES[a['side']]}和{_NAMES[b['side']]}总标注相差 {delta} mm，须复核尺寸及量取端点"
                issues.append(msg)
            drift=max(abs(a[key][axis]-b[key][axis]) for key in ('start_px','end_px'))
            if drift>max(3,a['length_px']*.01) or delta>max(a['value_mm'],b['value_mm'])*.01:
                issues.append('对边总标注或投影端点不一致，未自动采用比例。')
                return None
    ratios=[r['value_mm']/r['length_px'] for r in trusted.values()]
    if max(ratios)/min(ratios)>1.015:
        issues.append('横向与纵向比例矛盾，可能存在拉伸、错字或不同量取基准。')
        return None
    ref=x[0]
    basis='，'.join(_NAMES[r['side']]+str(r['value_mm'])+' mm' for r in x+y)
    return dict(origin_px=[ref['start_px'][0],y[0]['end_px'][1]],
                estimated_mm_per_pixel=ref['value_mm']/ref['length_px'],
                reference_width_mm=ref['value_mm'],reference_width_px=ref['length_px'],
                reference_height_mm=y[0]['value_mm'],reference_height_px=y[0]['length_px'],
                axis_spread_pct=round((max(ratios)/min(ratios)-1)*100,3),
                basis_source='图面数字估读，'+basis,
                method='按'+_NAMES[ref['side']]+'总标注与投影线外沿像素跨度等比换算，以左下为原点，向右、向上为正。图面单位暂按毫米。',
                design_assumption=True)


def read_dimensions(path):
    """Return tentative scale only when two axes and at least one opposite pair agree."""
    with Image.open(path) as raw:
        if raw.width*raw.height>50_000_000:
            raise ValueError('底图超过 5000 万像素，请先按比例缩小')
        upright=ImageOps.exif_transpose(raw)
        if 'A' in upright.getbands() or 'transparency' in raw.info:
            rgba=upright.convert('RGBA')
            image=Image.new('L',rgba.size,255)
            image.paste(rgba.convert('L'),mask=rgba.getchannel('A'))
        else:
            image=upright.convert('L')
    ink=255-np.asarray(image)
    if sum(image.histogram()[:90])>ink.size/2:
        ink=255-ink
    reads=[]
    cols=np.flatnonzero((ink>50).sum(axis=0)>=3)
    rows=np.flatnonzero((ink>50).sum(axis=1)>=3)
    if len(cols) and len(rows):
        # Trim blank margins before looking for the outer ruling pairs. All
        # label boxes and segment endpoints below remain in source pixels.
        x0=max(0,int(cols[0])-8)
        y0=max(0,int(rows[0])-8)
        part=ink[y0:rows[-1]+9,x0:cols[-1]+9]
        if min(part.shape)>=64:
            for rotated,matrix in enumerate((part,np.rot90(part,-1))):
                for hit in _read_axis(matrix,bool(rotated)):
                    for key in ('start_px','end_px','label_box_px'):
                        hit[key]=[round(v+(x0 if i%2==0 else y0),2) for i,v in enumerate(hit[key])]
                    reads.append(hit)
    issues=[_NAMES[r['side']]+'标注字符不够清晰，未参与比例计算。' for r in reads if r['value_mm'] is None]
    cal=_calibrate(reads,issues)
    return dict(reads=reads,calibration=cal,issues=issues,size_px=list(image.size),
                scope='仅识别正向正交图上成对尺寸线中央的整数总标注，未确定实际单位。数值用于图面初排，仍需复尺。')
