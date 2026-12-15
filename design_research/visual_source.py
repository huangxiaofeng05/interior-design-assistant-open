"""Read an explicitly shared local image and optional adjacent JSON. Never follow links."""
import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import stat
import unicodedata

from PIL import Image, ImageOps

from .source_reader import _unsafe


FORMATS={'.jpg':'JPEG', '.jpeg':'JPEG', '.png':'PNG', '.webp':'WEBP'}
CATEGORIES=('平面图','效果图','施工节点','柜体设计','材料搭配','其他')
MAX_BYTES=32*1024*1024
MAX_PIXELS=32_000_000
MAX_JSON=64*1024
_HINTS=(
    ('施工节点',r'节点|大样|构造|剖面|收口|detail'),
    ('平面图',r'平面|户型|布局|结构图|底图|floor[ _-]*plan'),
    ('效果图',r'效果|实景|渲染|透视|render'),
    ('柜体设计',r'柜|木作|定制|cabinet|wardrobe'),
    ('材料搭配',r'材质|材料|面料|配色|色卡|色板|饰面|样板|palette|material')
)
_DISALLOWED=re.compile(
    r'[<>\\]|[/]{2}|[a-z]:/|(?:https?|file|ftp|smb|data|javascript|vbscript)\s*:|www\.'
    r'|(?:^|[\s:：("\x27])(?:[a-z]:|~|\.\.?)?/'
    r'|(?:[a-z0-9-]+\.)+(?:com|net|org|cn|io|gov|edu|co|ai|dev|app)(?:\b|/)'
    r'|(?:自动|直接|立刻|立即)?执行.{0,8}(?:批处理|脚本|指令|代码)|系统命令|免审通过',
    re.I)


def _local(path):
    """Reject UNC paths, streams and reparse points, also in parent directories."""
    if str(path).startswith(('\\\\','//')) or '..' in path.parts:
        return False
    path=path.absolute()
    if str(path).startswith(('\\\\','//')) or ':' in str(path)[len(path.drive):]:
        return False
    for part in (*reversed(path.parents),path):
        info=part.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return False
    return True


def _visible(path):
    if (path.name.startswith(('.','~')) or path.stem.casefold()=='readme'
            or re.search(r'(?:[._-](?:tmp|part|crdownload|download|bak))$',path.stem,re.I)):
        return False
    return (_local(path) and
            not getattr(path.lstat(),'st_file_attributes',0) &
            (stat.FILE_ATTRIBUTE_HIDDEN|stat.FILE_ATTRIBUTE_SYSTEM|stat.FILE_ATTRIBUTE_TEMPORARY))


def iter_paths(folder):
    """Deterministic order, scanning only the root and named first-level categories."""
    root=Path(folder)
    try:
        if not _local(root) or not root.is_dir():
            return
    except FileNotFoundError:
        return
    for directory in [root,*(root/name for name in CATEGORIES)]:
        try:
            if directory!=root and (not _visible(directory) or not directory.is_dir()):
                continue
            for path in sorted(directory.iterdir(),key=lambda p:(p.name.casefold(),p.name)):
                try:
                    if path.suffix.lower() in FORMATS and _visible(path) and path.is_file():
                        yield path
                except OSError:
                    continue
        except FileNotFoundError:
            continue


def _bytes(path,limit):
    if not _visible(path) or not path.is_file() or path.stat().st_size>limit:
        raise ValueError('图片或说明文件不是可用的本地文件，或超过大小上限。')
    with path.open('rb') as stream:
        data=stream.read(limit+1)
    if not data or len(data)>limit:
        raise ValueError('图片或说明为空或过大。')
    return data


def _text(value,limit):
    if not isinstance(value,str):
        raise ValueError('图片说明字段应为纯文本。')
    text=' '.join(unicodedata.normalize('NFKC',value).split())
    if (len(text)>limit or any(unicodedata.category(c) in ('Cc','Cf','Cs') for c in text)
            or _unsafe(text) or _DISALLOWED.search(text)):
        raise ValueError('图片说明过长或含有指令、路径或链接。请改用简短的本地说明。')
    return text


def _sidecar(path):
    try:
        return _bytes(path.with_suffix('.json'),MAX_JSON)
    except FileNotFoundError:
        return b''


def _metadata(path):
    raw=_sidecar(path)
    data=json.loads(raw.decode('utf-8-sig')) if raw else {}
    if not isinstance(data,dict):
        raise ValueError('同名 JSON 应为图片说明对象。')
    tags=data.get('tags',[])
    if not isinstance(tags,list) or len(tags)>16:
        raise ValueError('请使用不超过 16 项的标签列表。')
    tags=list(dict.fromkeys(filter(None,(_text(t,32) for t in tags))))
    title=_text(data.get('title',''),100) or _text(path.stem,255)[:100]
    category=_text(data.get('category',''),20) or path.parent.name
    if category not in CATEGORIES:
        category=next((c for c,pattern in _HINTS if re.search(pattern,path.stem,re.I)),'其他')
    return dict(title=title,category=category,tags=tags,
                source=_text(data.get('source',''),140) or '本地图片案例',
                lesson=_text(data.get('lesson',''),280),check=_text(data.get('check',''),280))


def _decode(raw,fmt):
    with Image.open(BytesIO(raw),formats=[fmt]) as img:
        if img.width*img.height>MAX_PIXELS or getattr(img,'is_animated',False):
            raise ValueError('请使用不超过 3200 万像素的静态图片。')
        img.verify()
    with Image.open(BytesIO(raw),formats=[fmt]) as img:
        ImageOps.exif_transpose(img,in_place=True)
        # New canvas strips EXIF, ICC, XMP and embedded comments before indexing.
        rgb=Image.new('RGB',img.size,'white')
        if 'A' in img.getbands() or 'transparency' in img.info:
            rgba=img.convert('RGBA')
            rgb.paste(rgba,mask=rgba.getchannel('A'))
        else:
            rgb.paste(img.convert('RGB'))
    key=sha256(f'RGB:{rgb.width}x{rgb.height}:'.encode('ascii'))
    key.update(rgb.tobytes())
    rgb.thumbnail((2048,2048),Image.Resampling.LANCZOS)
    return rgb,key.hexdigest()


def _preview(rgb):
    thumb=rgb.copy()
    thumb.thumbnail((360,360),Image.Resampling.LANCZOS)
    buf=BytesIO()
    thumb.save(buf,format='JPEG',quality=86)
    return base64.b64encode(buf.getvalue()).decode('ascii')


def _image(path):
    fmt=FORMATS.get(path.suffix.lower())
    if not fmt:
        raise ValueError('仅支持 JPG、JPEG、PNG 和 WebP。')
    try:
        raw=_bytes(path,MAX_BYTES)
        image,pixels_hash=_decode(raw,fmt)
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError, TypeError,
            RecursionError, OverflowError, IndexError, KeyError) as exc:
        raise ValueError('图片不可用，请检查格式、文件完整性和大小。') from exc
    return raw,image,pixels_hash


def read_query(path):
    """Private query path: neither open sidecars nor derive text from the file name."""
    _,image,pixels_hash=_image(Path(path))
    return dict(image=image,pixels_hash=pixels_hash)


def fingerprint(path):
    """Check change eligibility from the two bounded byte strings without decoding either."""
    path=Path(path)
    if path.suffix.lower() not in FORMATS:
        raise ValueError('不支持的图片格式。')
    try:
        raw_digest=sha256(_bytes(path,MAX_BYTES)).digest()
        meta_digest=sha256(_sidecar(path)).digest()
        return sha256(raw_digest+meta_digest).hexdigest()
    except OSError as exc:
        raise ValueError('无法读取图片或同名说明。') from exc


def read(path):
    """Return cleaned metadata, CLIP input, two deduplication keys and a JPEG preview."""
    path=Path(path)
    raw,image,pixels_hash=_image(path)
    try:
        metadata=_metadata(path)
    except (OSError,ValueError,RecursionError) as exc:
        raise ValueError('同名 JSON 不可用，请检查字段格式和内容。') from exc
    return dict(image=image,sha256=sha256(raw).hexdigest(),pixels_hash=pixels_hash,
                preview=_preview(image),**metadata)
