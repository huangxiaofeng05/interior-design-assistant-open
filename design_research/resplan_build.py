"""Build a read-only ResPlan retrieval library from the pinned CC BY 4.0 data.
Run as python -m design_research.resplan_build archive.zip. Never unpickle data.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import pickletools
import sqlite3
import struct
import zipfile
import zlib
from PIL import Image, ImageDraw

from .plan_features import INDEX, SIZE, VERSION, descriptor

ARCHIVE_SHA = 'f718de8865e51bbe93b49b584798e3c536ed6b4b8a5d32f01b56812f389aeb46'
LAYERS = ('inner','living','kitchen','bathroom','bedroom','storage','stair','wall','window','door','front_door')


def records(stream):
    # Scan primitive data opcodes for the fields of this exact release. No VM, imports or REDUCE calls.
    row = {}
    key = ''
    labels = {}
    memo_index = 0
    for op, value, _ in pickletools.genops(stream):
        name = op.name
        if name == 'MEMOIZE':
            memo_index += 1
            continue
        if name in ('BINGET','LONG_BINGET') and value in labels:
            name, value = 'SHORT_BINUNICODE', labels[value]
        elif name in ('SHORT_BINUNICODE','BINUNICODE'):
            labels[memo_index] = value
        if name == 'SETITEMS':
            yield row
            row, key = {}, ''
        elif name in ('SHORT_BINUNICODE','BINUNICODE'):
            key = value
            if key == 'area_change_sqft':
                row['augmented'] = True
        elif key == 'id' and name in ('BININT','BININT1','BININT2'):
            row[key] = value
        elif key in LAYERS and name in ('BINBYTES','SHORT_BINBYTES'):
            row[key] = value
            key = ''


def polygons(data):
    """Read little-endian 2D WKB polygons, multipolygons and polygon collections."""
    pos = 0
    def read(fmt):
        nonlocal pos
        values = struct.unpack_from(fmt, data, pos)
        pos += struct.calcsize(fmt)
        return values

    def geometry():
        nonlocal pos
        endian, kind, n = read('<BII')
        if endian != 1:
            raise ValueError('endianness')
        if kind in (6,7):
            for _ in range(n):
                yield from geometry()
        elif kind == 3:
            rings = []
            for _ in range(n):
                length, = read('<I')
                rings.append(list(struct.iter_unpack('<dd',memoryview(data)[pos:pos+16*length])))
                pos += length*16
            if rings and len(rings[0]) >= 4:
                yield rings
        else:
            raise ValueError('geometry type')
    result = list(geometry())
    if pos != len(data):
        raise ValueError('WKB length')
    return result


def encode(row):
    layers = {name:polygons(row[name]) for name in LAYERS if name in row}
    bounds = [p for name in ('wall','window','front_door') for poly in layers.get(name,[]) for p in poly[0]]
    if not bounds or not layers.get('wall'):
        raise ValueError('missing walls')
    x,y = zip(*bounds)
    x0,y0 = min(x),min(y)
    w,h = max(x)-x0,max(y)-y0
    if w<=0 or h<=0 or not .18 < w/h < 5.6:
        raise ValueError('invalid bounds')
    sx, sy = (SIZE-1)/w,(SIZE-1)/h
    mask = Image.new('L',(SIZE,SIZE))
    wall = Image.new('L',mask.size)
    preview = Image.new('L',mask.size)
    outline, ink, color = ImageDraw.Draw(mask),ImageDraw.Draw(wall),ImageDraw.Draw(preview)
    for code, name in enumerate(LAYERS,1):
        for rings in layers.get(name,[]):
            pts = [[(round((a-x0)*sx), SIZE-1-round((b-y0)*sy)) for a,b in ring] for ring in rings]
            if len(pts[0]) < 3:
                continue
            if len(pts)==1:
                outline.polygon(pts[0],255)
                color.polygon(pts[0],code)
                if name=='wall':
                    ink.polygon(pts[0],255)
            else:
                shape = Image.new('1', mask.size)
                draw = ImageDraw.Draw(shape)
                draw.polygon(pts[0],1)
                for hole in pts[1:]:
                    if len(hole)>=3:
                        draw.polygon(hole,0)
                mask.paste(255,mask=shape)
                preview.paste(code,mask=shape)
                if name == 'wall':
                    wall.paste(255,mask=shape)
    vector = descriptor(mask,wall)
    return (row['id'], len(layers.get('bedroom',[])), len(layers.get('bathroom',[])),
            len(layers.get('window',[])), len(layers.get('storage',[])), w/h,
            vector, zlib.compress(preview.tobytes(),3))


def build(archive, path):
    with archive.open('rb') as fh:
        checksum = sha256()
        for chunk in iter(lambda:fh.read(1048576),b''):
            checksum.update(chunk)
    if checksum.hexdigest()!=ARCHIVE_SHA:
        raise ValueError('非已核对的 ResPlan 版本，停止转换')
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists() and path.stat().st_size:
        raise FileExistsError('请选用新的输出文件，避免覆盖已建索引')
    skipped = Counter()
    db=sqlite3.connect(path)
    try:
        with db, zipfile.ZipFile(archive) as z, z.open('ResPlan.pkl') as stream:
            db.execute('BEGIN')
            db.execute('CREATE TABLE plans(id INTEGER PRIMARY KEY,beds INT,baths INT,windows INT,storage INT,ratio REAL,vector BLOB,preview BLOB)')
            db.execute('CREATE TABLE metadata(value TEXT)')
            n = 0
            for row in records(stream):
                n+=1
                if row.get('augmented'):
                    skipped['augmented']+=1
                    continue
                try:
                    values=encode(row)
                except (ValueError, KeyError) as ex:
                    skipped[str(ex)]+=1
                    continue
                db.execute('INSERT INTO plans VALUES(?,?,?,?,?,?,?,?)',values)
                if n%3000==0:
                    print(n,flush=True)
            count=db.execute('SELECT count(*) FROM plans').fetchone()[0]
            if n!=17000 or count < 14500:
                raise ValueError(f'数据量异常 {n} {count} {skipped}')
            info = dict(source='ResPlan / The ResPlan Authors', url='https://github.com/m-agour/ResPlan',
                        license='https://creativecommons.org/licenses/by/4.0/', archive_sha256=ARCHIVE_SHA,
                        changes='按室内墙窗范围归一化，栅格化分区，生成检索特征，过滤部分样本。',
                        version=VERSION, total=n, count=count, skipped=skipped)
            print(info)
            db.execute('INSERT INTO metadata VALUES(?)',(json.dumps(info,ensure_ascii=False),))
    finally:
        db.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('archive',type=Path)
    parser.add_argument('--out',type=Path,default=INDEX)
    args=parser.parse_args()
    build(args.archive,args.out)
