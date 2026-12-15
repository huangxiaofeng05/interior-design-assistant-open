"""One-way HouseSpec projection, plus a narrow native-file pose import at sketch review."""
import base64
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import threading
import uuid

import layout_validator as lv
from project_engine import SKILLS

TEMPLATE = SKILLS / 'house-plan-designer' / 'assets' / 'template.html'
if not TEMPLATE.is_file():
    TEMPLATE = Path(__file__).with_name('template.html')
TEMPLATE_SHA = '4dff2ab1d1123bb5555d3799ecc63919d15dbbc2be9754065f980afdc046cbb0'
LIMIT = 4 * 1024 * 1024
_BUILD = threading.Lock()


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _template():
    try:
        data = TEMPLATE.read_bytes()
    except OSError:
        raise ValueError('本机缺少交互设计器模板，仍可按原流程审图。') from None
    if sha256(data).hexdigest() != TEMPLATE_SHA:
        raise ValueError('设计器版本已改变，需重新核对导入格式。')
    return data.decode('utf-8')


def version(session, project):
    # Include the project id and both counters even for geometrically identical revisions.
    key = ['house-2', TEMPLATE_SHA, project.get('id',session.project_id), project['rev'], session.revision,
           session.locked_layout_hash, session.locked_layout.get('meta',{}).get('candidate_id')]
    return sha256(_json(key).encode()).hexdigest()[:32]


def status(s, p):
    if s.state.value != 'HUMAN_GATE_1' or not s.locked_layout:
        return None
    q = s.locked_layout
    reason = ''
    if not TEMPLATE.is_file():
        reason = '本机未找到交互设计器，仍可查看原草图。'
    elif not s.locked_layout_hash or (s.sketch_package or {}).get('bound_layout_hash') != s.locked_layout_hash:
        reason = '草图与当前布局不一致，请重新生成。'
    elif q.get('validation', {}).get('hard_conflicts') or s.brief.get('_escalated_conflict'):
        reason = '方案仍有冲突，请先提交修改意见。'
    elif not q.get('placements') or not q.get('envelope', {}).get('boundary_polygon'):
        reason = '当前方案缺少户型轮廓或家具。'
    elif lv.exact_layout_hash(q) != s.locked_layout_hash:
        reason = '当前布局已变化，请重新生成草图。'
    return dict(available=not reason, reason=reason, version=version(s,p),
                candidate=q.get('meta',{}).get('candidate_id'), count=len(q.get('placements',[])),
                feedback=s.brief.get('_designer_receipt',{}).get('message',''))


def ensure(s, p, stamp):
    from design_director.decisions import guard
    from studio import Conflict
    record = status(s,p)
    if not record or not record['available']:
        raise ValueError(record['reason'] if record else '只能在草图审核时使用设计器。')
    if stamp != record['version']:
        raise Conflict('设计器版本已过期，请下载当前草图的设计器。')
    guard(s)


def top(q):
    return max(y for x,y in q['envelope']['boundary_polygon'])


def _plain(value):
    # No user markup in the template's panels. Restrict labels, not the source data.
    if isinstance(value,dict):
        return {k:_plain(v) for k,v in value.items()}
    if isinstance(value,list):
        return [_plain(v) for v in value]
    if isinstance(value,str):
        return re.sub(r'''[<>"'&\x00-\x1f]''',' ',value)
    return value


def spec(q, stamp):
    from . import shell, furniture, mep
    if q['meta'].get('unit','mm') != 'mm':
        raise ValueError('交互设计器要求毫米坐标。')
    y0 = top(q)
    data = shell.export(q, y0)
    data.update(name='室内草图 '+stamp[:10], phase='renovate', furniture=furniture.export(q,y0),
                autoElec=False, look=dict(style='real',palette='plan'))
    if not data.get('walls'):
        raise ValueError('无可展示的墙体，请补全底图。')
    mep.attach(q,data,y0)
    height = q['meta'].get('clear_height_mm')
    if type(height) in (int,float) and 1500 <= height <= 10000:
        data['height'] = height
    else:
        data.update(height=2800,heightFrom='estimated')
    notes=data.setdefault('comments',[])
    notes.append(dict(at=data['walls'][0]['a'],text='草图复核。请仅移动或旋转活动家具，使用右上角菜单导出方案文件后回传工作台。推定墙体、门向和窗台需现场核对。'))
    return _plain(data)


def underlay(q, path, digest):
    # Never open a model-supplied file name. Path is chosen by the project owner record.
    scale = q['meta'].get('scale_calibration') or {}
    origin = scale.get('origin_px')
    ratio = scale.get('estimated_mm_per_pixel')
    if (not path or not digest or not isinstance(origin,list) or len(origin)!=2
            or not all(type(v) in (int,float) and math.isfinite(v) for v in [*origin,ratio]) or ratio<=0):
        return None
    try:
        from PIL import Image
        from io import BytesIO
        path = Path(path)
        if path.stat().st_size>12*1024*1024:
            return None
        raw = path.read_bytes()
        if sha256(raw).hexdigest()!=digest:
            return None
        with Image.open(BytesIO(raw)) as im:
            width,height=im.size
            if width*height>45000000 or im.format not in ('PNG','JPEG','WEBP') or im.getexif().get(274,1)!=1:
                return None
            mime=Image.MIME[im.format]
        return dict(src='data:'+mime+';base64,'+base64.b64encode(raw).decode(),
                    imgW=width,imgH=height,mmPerPx=ratio,x=-origin[0]*ratio,y=top(q)-origin[1]*ratio)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def background(s, project, root):
    from project_engine import _safe_path
    scan=s.brief.get('_scan') or {}
    digest=scan.get('source_sha256') or s.locked_layout['meta'].get('source_sha256')
    for f in project.get('files',[]):
        if f['id']==project.get('base_id') and f.get('role')=='base':
            for key in ('preview_path','local_path'):
                layer=underlay(s.locked_layout,_safe_path(f.get(key),root),digest)
                if layer:
                    return layer


def _page(template,preset):
    # Same __PRESET__ contract as the installed builder, never modify its template on disk.
    code=_json(preset).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    tag='<script id="__preset">window.__PRESET__='+code+'</script>'
    pos=template.index('>',template.index('<meta charset'))+1
    notice=Path(__file__).with_name('LICENSE-house-plan-designer.txt').read_text(encoding='utf-8')
    return (template[:pos]+'<!--\n'+notice+'\n-->'+tag+template[pos:]).encode('utf-8')


def _materialize(page_bytes):
    """Let the pinned editor resolve wall intersections once. No uploaded JS or native plan is run."""
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise ValueError('本机缺少 Playwright，无法核对设计器模型。') from None
    url='http://localhost/agent-preview?debug'
    with sync_playwright() as pw:
        for channel in ('msedge','chrome',None):
            try:
                browser=pw.chromium.launch(channel=channel,headless=True,timeout=12000,chromium_sandbox=True)
                break
            except Error:
                continue
        else:
            raise ValueError('未找到可用的 Edge 或 Chrome 浏览器，无法核对设计器模型。')
        try:
            page=browser.new_page(service_workers='block')
            page.route('**/*',lambda r:r.fulfill(body=page_bytes,content_type='text/html; charset=utf-8')
                       if r.request.url==url and r.request.is_navigation_request() else r.abort())
            page.goto(url,timeout=20000)
            page.wait_for_function('!!window.__designer?.app?.plan',timeout=12000)
            return page.evaluate('JSON.parse(JSON.stringify(window.__designer.app.plan))')
        except Error:
            raise ValueError('设计器无法载入本版户型，请检查墙体、洞口和家具。') from None
        finally:
            browser.close()


def native(q, description, stamp, template):
    plan=_materialize(_page(template,dict(spec=description,id=stamp)))
    points=description.get('elec',[])
    rendered=plan.get('elec',[])
    if len(points)!=len(rendered):
        raise ValueError('设计器机电点位数量与草图不符。')
    keys={r['id']:m['id'] for r,m in zip(points,rendered)}
    for r,m in zip(points,rendered):
        if (r['kind']!=m['kind'] or math.dist(r['at'],[m['x'],m['y']])>0.1
                or set(m.get('links',[]))!={keys[k] for k in r.get('links',[])}):
            raise ValueError('设计器点位坐标或开关联动与草图不符。')
    items=plan.get('furniture',[])
    if len(items)!=len(q['placements']) or len(items)!=len(description['furniture']):
        raise ValueError('设计器家具数量与当前草图不符。')
    # The editor generates random ids and can shift a piece at a wall on load.
    # Retain the approved coordinate system and the original placement identity.
    for src,projected,dst in zip(q['placements'],description['furniture'],items):
        if projected['key']!=dst['key']:
            raise ValueError('设计器家具映射异常。')
        dst.update(id=src['id'],x=projected['at'][0],y=projected['at'][1],rot=projected.get('rot',0),
                   w=projected['w'],d=projected['d'])
        if 'h' in projected:
            dst['h']=projected['h']
    plan['agentVersion']=stamp
    if len(_json(plan).encode())>LIMIT:
        raise ValueError('模型超过回传大小限制，仍可按原流程审核。')
    return plan


def render(q, stamp, folder, layer=None):
    if not re.fullmatch('[a-f0-9]{32}',stamp):
        raise ValueError('设计器版本号无效。')
    template=_template()
    description=spec(q,stamp)
    path=folder/(stamp+'.json')
    with _BUILD:
        if path.exists():
            packet=json.loads(path.read_text('utf8'))
            if packet['spec']!=description:
                raise ValueError('模型转换规则已变化，请重新生成草图。')
        else:
            plan=native(q,description,stamp,template)
            packet=dict(id=stamp,plan=plan,spec=description)
            folder.mkdir(parents=True,exist_ok=True)
            temp=folder/(uuid.uuid4().hex+'.tmp')
            temp.write_text(_json(packet),encoding='utf8')
            temp.replace(path)
    if layer:
        packet['underlay']=layer
    return _page(template,packet)


def poses(q, stamp, plan, folder):
    from . import furniture
    if not isinstance(plan,dict) or plan.get('agentVersion')!=stamp or not re.fullmatch('[a-f0-9]{32}',stamp):
        raise ValueError('请回传从本项目当前版本导出的方案文件。')
    path=folder/(stamp+'.json')
    if not path.is_file():
        raise ValueError('缺少本版下载记录，请重新下载设计器。')
    base=json.loads(path.read_text('utf8'))['plan']
    if len(_json(plan).encode())>LIMIT:
        raise ValueError('方案文件不能超过 4 MB。')
    def structure(p):
        return {k:v for k,v in p.items() if k not in ('furniture','measures','look')}
    if structure(base)!=structure(plan):
        raise ValueError('墙体、洞口、房间、设备或其他方案属性已变化。本次仅支持调整活动家具位置和角度。')
    def fixed(p):
        rows=p.get('furniture')
        if not isinstance(rows,list) or any(not isinstance(x,dict) or not isinstance(x.get('id'),str) for x in rows):
            raise ValueError('家具列表无效。')
        by_id={x['id']:{k:v for k,v in x.items() if k not in ('x','y','rot')} for x in rows}
        if len(by_id)!=len(rows):
            raise ValueError('家具编号重复。')
        return by_id
    if fixed(plan)!=fixed(base):
        raise ValueError('家具清单、尺寸或属性发生变化，请仅移动或旋转原有活动家具。')
    edits=furniture.changes(q,top(q),plan)
    if not edits:
        raise ValueError('未发现家具位置或角度变化，无需重新审核。')
    return edits
