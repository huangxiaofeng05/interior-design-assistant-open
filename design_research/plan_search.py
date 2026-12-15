"""Local floor-plan retrieval. Only public references are persistent, never the search image."""
import base64
from contextlib import closing
from functools import lru_cache
from io import BytesIO
import json
import math
from pathlib import Path
import sqlite3
import zlib

import numpy as np
from PIL import Image, ImageDraw
from .room_counts import counts
from .plan_features import GRID, SIZE, VERSION, INDEX, descriptor

PALETTE = ['#fbfaf5','#e9e7dd','#d8e7d4','#e6c48d','#9ac7de','#b5cdc8',
           '#ddbdd3','#d9d1bb','#243c40','#55a4c4','#fff8e8','#ce6034']
CAUTION = '公开案例只用于比较分区和墙线。方向经过旋转对齐，不能据此迁移尺寸、判断结构或认定门窗及采光条件。'
SOURCE = 'https://github.com/m-agour/ResPlan'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'


def _grid(data):
    return np.frombuffer(data, np.uint8).reshape(2, GRID, GRID).astype(np.float32)/255


def _extent(points):
    x,y=zip(*points)
    left,top=min(x),min(y)
    width,height=max(x)-left,max(y)-top
    if not (.15 < width/max(height,1e-10) < 6):
        raise ValueError('底图长宽无效')
    return (lambda pt:(round((pt[0]-left)*(SIZE-1)/width),round((pt[1]-top)*(SIZE-1)/height)),
            width/height,max(width,height))


def _image_lines(observation):
    lines=observation.get('strips',[])
    if len(lines)<5 or observation.get('truncated'):
        return None
    points = [line[k] for line in lines for k in ('start_px','end_px')]
    xy,ratio,span=_extent(points)
    if span<.2*max(observation['size_px']):
        return None
    ink=Image.new('L',(SIZE,SIZE))
    pen=ImageDraw.Draw(ink)
    for line in lines:
        pen.line([xy(line['start_px']),xy(line['end_px'])],255,
                 width=max(1,min(6,round(line['width_px']*SIZE/span))))
    return dict(ratio=ratio, grid=_grid(descriptor(None,ink)), strips=len(lines))


def _side(x,y):
    offsets=sorted([(x,'左'),(1-x,'右'),(y,'上'),(1-y,'下')])
    # A corner or recessed opening has no unambiguous facade from this comparison.
    return offsets[0][1] if offsets[0][0]<.18 and offsets[1][0]-offsets[0][0]>.04 else ''


def _entrance(base,xy):
    outside={c.get('opening_id') for c in base.get('connections',[]) if
             'outside' in (c.get('from_room'),c.get('to_room'))}
    options=[op for op in base['envelope'].get('openings',[]) if
             op.get('id') in outside and op.get('type') in ('door','opening')]
    if len(options)!=1:
        return ''
    a=options[0].get('start') or options[0].get('hinge_pt')
    b=options[0].get('end') or options[0].get('latch_pt')
    if not a or not b:
        return ''
    x,y=xy(((a[0]+b[0])/2,(a[1]+b[1])/2))
    return _side(x/(SIZE-1),1-y/(SIZE-1))


def extract(base=None, image=None):
    result=None
    if image:
        import plan_reader
        try:
            result=_image_lines(plan_reader.inspect_image(image))
        except (OSError, ValueError):
            pass
    env=(base or {}).get('envelope',{})
    polygon=env.get('boundary_polygon',[])
    walls=env.get('walls',[])
    if len(polygon)<3 or len(walls)<3:
        if result is None:
            raise ValueError('可用墙线不足')
        return result
    xy,ratio,span=_extent(polygon)
    mask=Image.new('L',(SIZE,SIZE))
    ink=Image.new('L',mask.size)
    ImageDraw.Draw(mask).polygon([xy(p) for p in polygon],255)
    draw=ImageDraw.Draw(ink)
    for line in walls:
        if line.get('action')=='new':
            continue
        thickness=line.get('thickness_mm') or span*.013
        draw.line([xy(line['start']),xy(line['end'])],255,
                  width=max(1,min(8,round(thickness*SIZE/span))))
    grid=np.flip(_grid(descriptor(mask,ink)),axis=1).copy()
    query=dict(ratio=ratio,grid=grid, strips=0,entry=_entrance(base,xy))
    if result and abs(math.log(result['ratio']/ratio))<.32:
        query.update(strips=result['strips'],image_lines=result['grid'][1])
    return query


@lru_cache(maxsize=1)
def _index(path, stamp):
    with closing(sqlite3.connect(path,uri=True)) as db:
        meta=json.loads(db.execute('SELECT value FROM metadata').fetchone()[0])
        if meta['version']!=VERSION:
            raise ValueError('索引版本不匹配')
        rows=db.execute('SELECT id,beds,baths,windows,storage,ratio,vector FROM plans ORDER BY id').fetchall()
    if len(rows)!=meta['count']:
        raise ValueError('索引条数不一致')
    fields=np.array([row[:6] for row in rows],dtype=np.float32).T
    grids=np.frombuffer(b''.join(r[-1] for r in rows),np.uint8).reshape(-1,2,GRID,GRID).astype(np.float32)/255
    return fields,grids


def _cos(vectors, lengths, image):
    dot=np.einsum('nij,ij->n',vectors,image)
    return np.minimum(1,dot/(lengths*(np.linalg.norm(image)+1e-8)+1e-8))


def _score(matrix, grids, query, wanted):
    _,beds,baths,windows,storage,ratio=matrix
    shape,ink=query['grid']
    use_shape=bool(shape.any())
    use_image='image_lines' in query
    outlines,walls=grids[:,0],grids[:,1]
    power=outlines.sum((1,2))+shape.sum()
    lengths=np.sqrt(np.einsum('nij,nij->n',walls,walls))
    raw=[]
    for k in range(4):
        aspect=np.exp(-2.5*np.abs(np.log((ratio if k%2==0 else 1/ratio)/query['ratio'])))
        edge=_cos(walls,lengths,np.rot90(ink,-k))
        if use_shape:
            cross=np.einsum('nij,ij->n',outlines,np.rot90(shape,-k))
            overlap=cross/np.maximum(1,power-cross)
            score=.41*overlap+.39*edge+.20*aspect
            if use_image:
                image=_cos(walls,lengths,np.rot90(query['image_lines'],-k))
                score=.84*score+.16*image
            else:
                image=np.zeros_like(score)
        else:
            overlap=np.zeros_like(edge)
            image=edge
            score=.75*edge+.25*aspect
        raw.append(np.stack([score,aspect,edge,overlap,image],axis=1))
    rotation=np.argmax(np.stack([x[:,0] for x in raw]),axis=0)
    values=np.stack(raw)[rotation,np.arange(len(ratio))]
    order=values[:,0].copy()
    for key,dims,penalty in [('beds',beds,.15),('baths',baths,.07)]:
        if key in wanted:
            order-=np.minimum(2,np.abs(dims-wanted[key]))*penalty
    return order,rotation,values


def _similar(a,b):
    return float(np.sum(a*b)/(np.linalg.norm(a)*np.linalg.norm(b)+1e-8))


def equivalent(a,b):
    """Remove near-identical records, including quarter turns and changed canvas margins."""
    for k in range(4):
        if abs(math.log(a['ratio']/(b['ratio'] if k%2==0 else 1/b['ratio'])))>.05:
            continue
        grid=np.rot90(b['grid'],k,axes=(1,2))
        if _similar(a['grid'][1],grid[1])>.952 and (
                not a['grid'][0].any() or not grid[0].any() or _similar(a['grid'][0],grid[0])>.975):
            return True
    return False


def _preview(data,ratio,rotation):
    plane=np.rot90(np.frombuffer(zlib.decompress(data),np.uint8).reshape(SIZE,SIZE),rotation)
    image=Image.fromarray(plane.copy())
    image.putpalette(bytes.fromhex(''.join(c[1:] for c in PALETTE)))
    thumb=image.resize((round(240*min(1,ratio)),round(240*min(1,1/ratio))), Image.Resampling.NEAREST)
    output=BytesIO()
    thumb.save(output,format='PNG',bits=4)
    return base64.b64encode(output.getvalue()).decode('ascii'),plane


def _observations(plane):
    def region(key):
        y,x=np.where(plane==key)
        if not len(x):
            return ''
        vertical='上' if y.mean()<SIZE*.38 else '下' if y.mean()>SIZE*.62 else ''
        horizontal='左' if x.mean()<SIZE*.38 else '右' if x.mean()>SIZE*.62 else ''
        return (horizontal+vertical or '中')+'部'
    zones=[]
    for name,code in [('起居区',2),('厨房',3),('入口',11)]:
        location=region(code)
        if location:
            zones.append(f'{name}在{location}')
    return '按图中分区重心估计，'+'，'.join(zones) if zones else '分区位置待核对'


def _entry_side(plane):
    y,x=np.where(plane==11)
    return _side(x.mean()/(SIZE-1),y.mean()/(SIZE-1)) if len(x) else ''


def _lesson(plane, entry):
    y,x=np.where(plane==11)
    if not len(x):
        return '入口位置不清，只参考功能分区，另核入户路线。'
    side=_entry_side(plane)
    if entry and side and entry!=side:
        return f'本案入口暂按{entry}侧，参考入口在{side}侧。保留本案门位，重新核对入户动线。'
    if entry and entry==side:
        return f'与本案暂定的{entry}侧入口同侧。可对照入户收纳与起居区的衔接，仍须检查实际门位及门扇。'
    ky,kx=np.where(plane==3)
    if not len(kx):
        return '厨房分区不明，不能据此确定厨卫位置。'
    distance=math.hypot(kx.mean()-x.mean(),ky.mean()-y.mean())/SIZE
    if distance<.32:
        return '图面上厨房靠近入口，可比较采买归家后的放物位置，再检查开门与取物是否冲突。'
    if distance>.63:
        return '图面上厨房与入口较远，可复查采买归家时是否穿过休息区。'
    return '比较入口、厨房和起居区的关系，再按本案实际洞口复核往返路径。'


def retrieve(query, text='', *, index=INDEX, limit=3):
    if not 1<=limit<=30:
        raise ValueError('返回数量须在 1 至 30 之间')
    path=Path(index).resolve()
    uri=path.as_uri()+'?mode=ro'
    matrix,grids=_index(uri,path.stat().st_mtime_ns)
    wanted=counts(text)
    score,rotation,values=_score(matrix,grids,query,wanted)
    shape=bool(query['grid'][0].any())
    order=np.argsort(-score,kind='stable')
    matches=matching_count=None
    if wanted:
        # The highest-ranked count match can be outside the old 120-plan shortlist.
        # Partition the whole index before applying geometric cutoffs and deduplication.
        matches=np.ones(len(grids),dtype=bool)
        for key,dims in [('beds',matrix[1]),('baths',matrix[2])]:
            if key in wanted:
                matches &= dims==wanted[key]
        matching_count=int(matches.sum())
        same=matches[order]
        order=np.concatenate((order[same],order[~same]))
    else:
        order=order[:120]
    result=dict(version=VERSION,source=SOURCE,license=LICENSE,available=len(grids),
                wanted=wanted,strips=query.get('strips',0),outline=shape,scope=CAUTION,
                matching_count=matching_count,matched_count=0,duplicates=0,items=[])
    selected=[query]
    seek_same_side=bool(query.get('entry')) and limit>1
    cut=None
    with closing(sqlite3.connect(uri,uri=True)) as db:
        for idx in order:
            raw,aspect,edge,overlap,image = values[idx]
            kind='geometry' if matches is None else ('matched' if matches[idx] else 'fallback')
            if cut is not None and (kind!=result['items'][-1]['kind'] or score[idx]<cut):
                break
            if raw<(.58 if shape else .44) or edge < .28 or aspect<.48:
                continue
            key,beds,baths,windows,storage,ratio=matrix[:,idx].tolist()
            candidate=dict(ratio=ratio,grid=grids[idx])
            if any(equivalent(prev,candidate) for prev in selected):
                result['duplicates']+=1
                continue
            k=int(rotation[idx])
            aligned=ratio if k%2==0 else 1/ratio
            packed=db.execute('SELECT preview FROM plans WHERE id=?',(int(key),)).fetchone()[0]
            try:
                thumb, plane=_preview(packed,aligned,k)
            except zlib.error as exc:
                raise ValueError('户型预览数据无效') from exc
            same_side=bool(query.get('entry')) and _entry_side(plane)==query['entry']
            if same_side:
                seek_same_side=False
            if cut is not None:
                if not same_side:
                    continue
                result['items'].pop()
                result['entry_comparison']=True
            selected.append(candidate)
            counts_found=dict(beds=int(beds),baths=int(baths))
            mismatches=[name for name,number in wanted.items() if counts_found[name]!=number]
            result['items'].append(dict(id=f'RP-{int(key)}',kind=kind,**counts_found,windows=int(windows),
                    rotation=k*90,ratio=round(aligned,2),match=round(float(raw)*100),
                    wall=round(float(edge)*100),shape=round(float(overlap)*100) if shape else None,
                    ink=round(float(image)*100) if query.get('strips') else None,
                    differences=mismatches,observation=_observations(plane),same_entry_side=same_side,
                    lesson=_lesson(plane,query.get('entry')),preview=thumb))
            if len(result['items'])>=limit:
                if not seek_same_side:
                    break
                # A tentative entrance may only replace the last result in the same tier.
                cut=score[idx]-.03
    result['matched_count']=sum(item['kind']=='matched' for item in result['items'])
    return result
