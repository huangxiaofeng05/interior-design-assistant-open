"""Read-only side by side review, generated from exactly the downloadable editor."""
from base64 import b64encode
from hashlib import sha256
import json
import threading
from uuid import uuid4

import house_bridge
from . import house_furniture, house_walls


_CAPTURE = threading.Lock()


def _findings(issues):
    """The editor tests a sparse projection. Missing features may exist on site."""
    warnings,notes=[],[]
    for issue in issues:
        msg=issue['msg']
        if '没有地漏' in msg:
            msg=msg.replace('没有地漏','未标注地漏，请核对原始排水点。')
        elif '挡住了窗户' in msg:
            msg=msg.replace('挡住了窗户','可能遮挡窗户').replace('「fridge」','')
        elif '没有净宽' in msg:
            msg='按设计器的通行检查，'+msg
        if issue['level'] in ('warn','error'):
            warnings.append(msg)
        elif issue['level']=='info':
            notes.append('模型提示 · '+msg)
    return warnings,notes


def _capture(payload):
    from playwright.sync_api import sync_playwright, Error
    url='http://localhost/house-audit?debug'
    with sync_playwright() as pw:
        for channel in ('msedge','chrome',None):
            try:
                browser=pw.chromium.launch(channel=channel,headless=True,timeout=12000,chromium_sandbox=True)
                break
            except Error:
                continue
        else:
            raise ValueError('本机找不到用于生成对照图的浏览器。')
        try:
            page=browser.new_page(viewport=dict(width=1560,height=1000),service_workers='block')
            page.route('**/*',lambda r:r.fulfill(body=payload,content_type='text/html; charset=utf-8')
                       if r.request.url==url and r.request.is_navigation_request() else r.abort())
            return _views(page,url)
        except Error as exc:
            raise ValueError('无法在本机生成对照图，请重试或下载设计器复核。') from exc
        finally:
            browser.close()


def _views(page,url):
    """No remote connections, local account state, user-supplied HTML or project scripts."""
    page.set_default_timeout(25000)
    page.goto(url)
    page.wait_for_function('!!window.__designer?.app?.plan')
    page.add_style_tag(content='.pane .overlay,.pane .fold,.pane .collapse{visibility:hidden!important}')
    page.evaluate('window.__designer.fit2D()')
    page.wait_for_timeout(380)
    result=page.evaluate("""()=>{
        const api=window.__designer, app=api.app, plan=app.plan;
        const drawn=new Set([...app.geo.active].flatMap(g=>g.ops.map(x=>x.o.id)));
        const rooms=app.rooms.regions.filter(r=>r.area>=0.6);
        const labeled=new Set(rooms.flatMap(r=>r.labels.map(l=>l.id)));
        return {version:plan.agentVersion, furniture:plan.furniture,visible:drawn.size,
          hidden:plan.openings.filter(o=>!drawn.has(o.id)).length,
          unlabeled:plan.rooms.filter(l=>!labeled.has(l.id)).map(l=>l.name),
          issues:api.runChecks().issues.map(({level,msg})=>({level,msg}))};
    }""")
    result['warnings'],result['details']=_findings(result.pop('issues'))
    def shot(selector):
        raw=page.locator(selector).screenshot(type='png')
        return 'data:image/png;base64,'+b64encode(raw).decode('ascii')
    images={'plan2d':shot('#pane2d')}
    if page.evaluate("""()=>{
        const d=window.__designer,u=d.app.underlay;
        if(!u)return false;
        u.visible=true;u.opacity=.55;d.emit('underlay');return true;
    }"""):
        page.wait_for_timeout(450)
        images['overlay']=shot('#pane2d')
        page.evaluate("window.__designer.app.underlay.visible=false;window.__designer.emit('underlay')")
    from playwright.sync_api import Error
    try:
        page.evaluate("window.__designer.setView('3d')")
        page.wait_for_function("""()=>{
            const c=document.querySelector('#pane3d canvas');
            return c && c.width>0 && c.height>0 && c.clientWidth>0;
        }""",timeout=9000)
        page.wait_for_function('window.__designer.S3.ready && !window.__designer.S3.isAnimating()',timeout=12000)
        page.evaluate("""()=>{
            const scene=window.__designer.S3, pose=scene.dioramaPose();
            pose.r*=1.27;
            scene.animatePose(pose,100);
        }""")
        page.wait_for_function('!window.__designer.S3.isAnimating()',timeout=6000)
        page.evaluate('window.__designer.S3.renderNow()')
        page.wait_for_timeout(550)
        images['view3d']=shot('#pane3d')
    except Error:
        result['warnings'].append('本机未能渲染三维视图，可在下载的设计器中复查。')
    return result,images


def compare(s, project, stamp, folder):
    """Cache locally for this project/version only. Caller checks ownership before and after."""
    house_bridge.ensure(s,project,stamp)
    q=s.locked_layout
    layer=house_bridge.background(s,project,folder.parents[2])
    with _CAPTURE:
        payload=house_bridge.render(q,stamp,folder,layer)
        key=sha256(b'views-3'+payload).hexdigest()
        cache=folder/('views-'+key+'.json')
        if cache.is_file():
            return json.loads(cache.read_text(encoding='utf8'))
        try:
            state,images=_capture(payload)
        except ImportError:
            raise ValueError('请检查本机浏览器与 Playwright 依赖。') from None
        if state['version']!=stamp:
            raise ValueError('设计器打开的版本与草图不符。')
        spec=house_bridge.spec(q,stamp)
        def xy(p):
            return [p[0],house_bridge.top(q)-p[1]]
        item_notes,mapping=house_furniture.inspect(q,state['furniture'],xy)
        wall_notes,counts=house_walls.compare(q,xy,spec)
        warnings=state['warnings']
        if state['unlabeled']:
            warnings.append('未形成独立围合的标签有 '+'、'.join(state['unlabeled']))
        if state['hidden'] or state['visible']<counts['openings']:
            warnings.append(f"源投影有 {counts['openings']} 处开口，浏览器显示 {state['visible']} 处，须与底图逐一核对。")
        scale=q['meta'].get('scale_calibration') or {}
        notes=([str(scale['basis_source'])[:160]] if scale.get('basis_source') else [])
        if not layer:
            notes.append('未取得与当前标定匹配的底图，暂不提供叠合图。')
        notes.extend(wall_notes+item_notes)
        notes.extend(state['details'])
        notes.append('设计器的净宽和设备提示采用其内置条件，与工作台试排目标分开核对。未复尺，不能作为施工依据。')
        data=dict(version=stamp,candidate=q['meta'].get('candidate_id'),count=len(mapping),
                  height=spec['height'],estimated=spec.get('heightFrom')=='estimated',
                  counts=counts,images=images,warnings=warnings,notes=notes)
        if 'view3d' in images:
            tmp=folder/(uuid4().hex+'.tmp')
            tmp.write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
            tmp.replace(cache)
        return data
