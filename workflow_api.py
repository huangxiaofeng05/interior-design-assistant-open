"""Authenticated workflow transport shared by the existing server and FastAPI."""
import copy
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import studio
import house_bridge
import dwelling
from workflow_orchestrator import ProjectSession, WorkflowState, InteriorDesignOrchestrator
from workflow_adapters import RealAdapters
from design_director.decisions import guard

EDITS=('gate1/designer','gate1/optimize')
POSTS=('run','gate1/review','gate2/review',*EDITS)
ROUTE=re.compile(r'/(?:api/)?projects/([a-f0-9]{32})/('+'|'.join((*POSTS,'stream','status','designer','designer-preview','designer-check'))+')')


def request_limit(op):
    return house_bridge.LIMIT+1024 if op=='gate1/designer' else 100000


def session_path(pid):
    if not re.fullmatch('[a-f0-9]{32}',pid): raise FileNotFoundError('项目编号无效')
    return studio.STORE/pid/'workflow.json'


def spatial_summary(s,p):
    from space_assignment import route_widths
    from design_director import scenes
    audit=s.brief.get('base_audit')
    if not audit:
        return None
    base=s.brief.get('parsed_layout',{})
    env=base.get('envelope',{})
    study=s.brief.get('research',{})
    selected=s.locked_layout or {}
    candidates=[]
    for row in s.brief.get('_pool',[]):
        layout=row['layout']
        review=layout.get('use_review') or {}
        compact=None
        if review:
            import use_diagram
            compact=dict(before=review['before'],after=review['after'],moves=review['moves'],
                         preview=use_diagram.uri(layout),
                         previous=use_diagram.uri(layout,True) if review['moves'] else None,
                         checks=[{k:c[k] for k in ('id','label','status','side','depth_mm','approach_mm','reason','level')
                                  if k in c} for c in review['checks']])
        candidates.append(dict(id=layout['meta']['candidate_id'],
            use_review=compact,scene_review=scenes.for_workbench(layout),
            placed=len(layout.get('placements',[])),unplaced=len(layout.get('unplaced_items',[])),
            routes=len(layout.get('circulation',[])),missing_routes=len(layout.get('unresolved_routes',[])),
            issues=len(row['report']['hard_conflicts']),reason=row.get('repair_error'),
            allocation_notes=layout.get('allocation_notes',[]),widths=route_widths(dict(layout,validation=row['report'])),
            opening_risks=[item['hint'] for item in layout.get('opening_risks',[])]))
    overlay=p.get('workflow_overlay') or {}
    return dict(ready=audit['ready'],attempts=len(audit['attempts']),issues=audit['issues'],local_scan=audit.get('local_scan'),
                matched=len(audit.get('matched_ids',[])),strips=audit.get('strip_count',0),
                walls=len(env.get('walls',[])),openings=len(env.get('openings',[])), rooms=len(base.get('rooms',[])),
                overlay_url=overlay.get('url') if overlay.get('revision')==audit.get('base_revision') else None,
                knowledge_count=study.get('match_count'),case_count=len(study.get('case_summaries',[])),
                sources=[re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',line.split('|')[1].strip())
                         for line in study.get('matches',[])[:6] if '|' in line],
                concept=(selected.get('design_basis') or {}).get('concept'),candidates=candidates,
                repairs=s.brief.get('_repairs',[])[-10:],notes=s.brief.get('_planning_notes',[]),
                archived=s.state==WorkflowState.DELIVERED and bool(p.get('workflow_case')))


def view(pid,owner):
    session_path(pid)
    with studio.LOCK:
        p=studio.owned_project(pid,owner)
        if not session_path(pid).exists(): return dict(state='NOT_STARTED',revision=0,project_revision=p['rev'],busy=False,director=None)
        s=ProjectSession.load(session_path(pid))
        director={k:v for k,v in s.director.items() if k not in ('history','source_hash')} if s.director else None
        if director and s.locked_layout:
            from design_director.architecture import report
            director['architecture'] = report(s)
            if director.get('route_study'):
                from design_director.route_study import current
                director['route_study']=current(s)
            if director.get('motion_review'):
                from design_director.motion_review import current
                director['motion_review']=current(s)
            if director.get('flex_review'):
                from design_director import flex_review
                director['flex_review']=flex_review.current(s,preview=True) if s.state==WorkflowState.HUMAN_GATE_1 else None
            if director.get('layout_search'):
                from design_director.layout_search import current
                director['layout_search']=current(s)
            if director.get('home_review'):
                from design_director.home_review import current as current_home
                director['home_review']=current_home(s)
            if director.get('daily_review'):
                from design_director.day_repair import current
                director['daily_review']=current(s)
            if director.get('plan_comparison'):
                from design_director.plan_selection import for_workbench
                director['plan_comparison']=for_workbench(s)
        zoning=(s.brief.get('research') or {}).get('zoning')
        concepts=(s.brief.get('research') or {}).get('concepts')
        if director and concepts and s.locked_layout:
            from design_research.concepts import comparison as concept_comparison
            director['concepts']=concept_comparison(concepts,s.locked_layout,s.brief.get('_pool',[]),
                                                     bool(s.brief.get('_style_feedback')))
        if director and zoning and s.locked_layout:
            from design_research.zoning import summary as zoning_summary
            selected=s.locked_layout.get('meta',{}).get('candidate_id')
            others=[r['layout'] for r in s.brief.get('_pool',[]) if r['layout'].get('meta',{}).get('candidate_id')!=selected]
            director['zoning']=zoning_summary(zoning,[s.locked_layout,*others],selected)
        if director and s.brief.get('_space_options') and s.locked_layout:
            from design_research.space_options import summary
            current=s.locked_layout.get('meta',{}).get('candidate_id')
            peers=[r['layout'] for r in s.brief.get('_pool',[]) if r['layout'].get('meta',{}).get('candidate_id')!=current]
            director['space_options']=summary(s.brief['_space_options'],[s.locked_layout,*peers],current)
        if director and (s.brief.get('research') or {}).get('references'):
            refs = dict(s.brief['research']['references'])
            if refs.get('methods') and s.locked_layout:
                from design_research.case_studies import comparison
                selected = s.locked_layout.get('meta',{}).get('candidate_id')
                layouts = [r['layout'] for r in s.brief.get('_pool',[])
                           if r['layout'].get('meta',{}).get('candidate_id')!=selected]
                refs['comparisons'] = comparison(refs,[s.locked_layout,*layouts],selected)
            director['references'] = refs
        sketch=p.get('workflow_sketch')
        if not s.sketch_package or (sketch or {}).get('bound_layout_hash')!=s.locked_layout_hash:
            sketch=None
        spatial=spatial_summary(s,p)
        from design_director import dispatch
        conflicts=(s.locked_layout or {}).get('validation',{}).get('hard_conflicts',[])
        if spatial and not spatial['ready']:
            conflicts=[dict(code='原始底图识别师',hint=issue) for issue in spatial['issues']]
        return dict(state=s.state.value,revision=s.revision,project_revision=p['rev'],locked_layout_hash=s.locked_layout_hash,
                    sketch_package=sketch,last_dwg_report=s.last_dwg_report,director=director,
                    designer=house_bridge.status(s,p),dispatch=dispatch.report(s),dwelling=dwelling.report(s.brief),
                    pending_verify=(s.locked_layout or {}).get('pending_verify',[]),spatial=spatial,
                    conflicts=conflicts,
                    execution_log=s.execution_log,error=s.error or (p.get('task') or {}).get('error'),
                    delivery=p.get('workflow_delivery') if s.last_verified_dwg else None,
                    busy=(p.get('task') or {}).get('status')=='running')


def delivery_files(s):
    dxf=Path(s.last_verified_dwg)
    files={'dwg':dxf.with_name('drawing.dwg'),'dxf':dxf}
    if (s.director or {}).get('coordination'):
        files['pdf']=dxf.with_name('coordination-review.pdf')
    if (s.director or {}).get('drawing_atlas'):
        import atlas_publish
        files.update(atlas_publish.paths(s))
    return files


def check_delivery(s,p):
    if not s.last_verified_dwg or set(p.get('workflow_delivery') or {})!=set(delivery_files(s)):
        raise ValueError('缺少核验通过的 DWG、DXF 或联动校审册')
    files=delivery_files(s)
    hashes=dict((s.last_dwg_report or {}).get('coordination',{}).get('files',{}))
    hashes.update((s.last_dwg_report or {}).get('drawing_atlas',{}).get('files',{}))
    for kind,url in p['workflow_delivery'].items():
        asset=p['assets'][url.rsplit('/',1)[-1]]
        path=files[kind]
        if Path(asset['path']).resolve()!=path.resolve():
            raise ValueError('图纸与核验版本不符')
        actual=hashlib.sha256(path.read_bytes()).hexdigest()
        if actual!=asset.get('verified_sha256') or (('pdf' in files or kind.startswith('atlas_')) and actual!=hashes.get(kind)):
            raise ValueError('图纸文件在核验后已改变，请重新出图')


def _designer_session(pid,owner,stamp):
    file=session_path(pid)
    with studio.LOCK:
        p=studio.owned_project(pid,owner)
        studio.version_check(p,p['rev'])
        if not file.is_file():
            raise ValueError('请先生成草图。')
        s=ProjectSession.load(file)
        dwelling.verify_files(s.brief,p,file.parent)
        house_bridge.ensure(s,p,stamp)
        return s,p,file.parent/'runs'/'autonomous'/'designer'


def designer_preview(pid,owner,stamp):
    from design_director.house import compare
    s,p,folder=_designer_session(pid,owner,stamp)
    data=compare(s,p,stamp,folder)
    _designer_session(pid,owner,stamp)
    return data


def designer_download(pid,owner,stamp):
    s,p,folder=_designer_session(pid,owner,stamp)
    # No project lock during local browser startup. Recheck the snapshot before sending.
    layer=house_bridge.background(s,p,session_path(pid).parent)
    payload=house_bridge.render(s.locked_layout,stamp,folder,layer)
    _designer_session(pid,owner,stamp)
    return payload


def designer_check(pid,owner,stamp):
    from house_bridge.optimize import proposal
    s,p,folder=_designer_session(pid,owner,stamp)
    report,_=proposal(s,stamp)
    _designer_session(pid,owner,stamp)
    return report


def _edited(pid,owner,data,op):
    from house_bridge.review import check
    auto=op=='gate1/optimize'
    if set(data)-{'rev','revision','token' if auto else 'plan','version'}:
        raise ValueError('试摆回传不能附带审批或其他指令。')
    stamp=data.get('version')
    s,p,folder=_designer_session(pid,owner,stamp)
    studio.version_check(p,data.get('rev'))
    if s.revision!=data.get('revision'):
        raise studio.Conflict('工作流版本已更新')
    if auto:
        from house_bridge.optimize import proposal
        report,candidate=proposal(s,stamp)
        if not report['available'] or not candidate:
            raise ValueError('当前草图没有可应用的避让建议。')
        if report['token']!=data.get('token'):
            raise studio.Conflict('避让建议已变化，请重新检查。')
        return dict(version=stamp,ids=[r['id'] for r in report['moves']],candidate=candidate)
    else:
        edits=house_bridge.poses(s.locked_layout,stamp,data.get('plan'),folder)
    return dict(version=stamp,ids=list(edits),candidate=check(s,edits))


def submit(pid,owner,op,data,executor):
    session_path(pid)
    if not isinstance(data,dict):raise ValueError('参数应为 JSON 对象')
    if op not in POSTS:
        raise ValueError('请求方法无效')
    if not isinstance(data.get('feedback',''),str) or len(data.get('feedback',''))>8000:raise ValueError('修改意见格式无效')
    if op in EDITS:
        checked=_edited(pid,owner,data,op)
    with studio.LOCK:
        p=studio.owned_project(pid,owner)
        studio.version_check(p,data.get('rev'))
        exists=session_path(pid).exists()
        s=ProjectSession.load(session_path(pid)) if exists else ProjectSession(pid,dict(text=p['brief']))
        if data.get('revision',0)!= (s.revision if exists else 0): raise studio.Conflict('工作流版本已更新')
        if op=='run':
            if s.state in (WorkflowState.HUMAN_GATE_1,WorkflowState.HUMAN_GATE_2,WorkflowState.DELIVERED):
                raise ValueError('请在对应审核卡提交意见')
            if s.state==WorkflowState.FAILED:
                s.state=WorkflowState(s.resume_state or 'INGEST_PARSE');s.error=None
                if 'base_audit' not in s.brief and s.state in (WorkflowState.PLAN_GENERATE,WorkflowState.HARD_VALIDATE,
                                                               WorkflowState.SCORE_RANK,WorkflowState.SKETCH_RENDER):
                    s=ProjectSession(pid,{key:copy.deepcopy(s.brief[key]) for key in ('text','feedback_constraints')
                                          if key in s.brief},revision=s.revision,execution_log=s.execution_log)
                if s.state==WorkflowState.DWG_REOPEN_VERIFY:
                    s.state=WorkflowState.CAD_DEEPEN;s.cad_retry_count=0
        elif op in EDITS:
            house_bridge.ensure(s,p,checked['version'])
            data=checked
            # Save an independent restore point before the edit, excluding browser input.
            s.save(session_path(pid).parent/'workflow-history'/('before-'+checked['version']+'.json'))
        else:
            expected=WorkflowState.HUMAN_GATE_1 if op=='gate1/review' else WorkflowState.HUMAN_GATE_2
            if s.state!=expected: raise ValueError('审核阶段不匹配')
            if type(data.get('approved')) is not bool: raise ValueError('approved 必须为布尔值')
            if data['approved']:
                dwelling.verify_files(s.brief,p,session_path(pid).parent)
                guard(s,final=op=='gate2/review')
                if op=='gate1/review':
                    from design_director.visual import check_version
                    check_version(p,studio.STORE/pid/'runs'/'autonomous',s.sketch_package)
            if op=='gate2/review' and data['approved']:
                check_delivery(s,p)
            if not data['approved'] and not str(data.get('feedback','')).strip(): raise ValueError('请填写修改意见')
            if not data['approved']:
                dwelling.prepare(s.brief,data['feedback'])
                p.pop('workflow_delivery',None)
                if op=='gate1/review':
                    p.pop('workflow_sketch',None)
        token=studio.uid()
        p['task']=dict(id=token,action='autonomous',status='running',error=None)
        studio.persist(p)
        s.revision+=1;s.save(session_path(pid))
        executor.submit(worker,copy.deepcopy(p),s,op,data,token)
        return dict(accepted=True,rev=p['rev'])


def worker(project,s,op,data,token):
    pid=project['id'];directory=studio.STORE/pid/'runs'/'autonomous'
    engine=InteriorDesignOrchestrator(RealAdapters(project,directory).build(),checkpoint=lambda s:s.save(session_path(pid)))
    error=None
    try:
        with studio.RUNS:
            if data.get('approved'):
                dwelling.verify_files(s.brief,project,directory.parent.parent)
            if op=='run': engine.run_until_pause(s)
            elif op in EDITS:
                from house_bridge.review import redraw
                # No intermediate checkpoints. Any failure leaves the original approved-to-review sketch intact.
                s=redraw(s,data['candidate'],data['ids'],engine.adapters)
            elif op=='gate1/review':
                if data['approved']:
                    from design_director.visual import check_version
                    check_version(project,directory,s.sketch_package)
                engine.submit_human_gate_1(s,data['approved'],data.get('feedback',''))
            else:
                # Cosmetic/annotation changes only; geometric changes must restart gate 1.
                if data['approved']:
                    check_delivery(s,project)
                engine.submit_human_gate_2(s,data['approved'],data.get('retry_tools'),data.get('feedback',''))
    except Exception as exc:
        error=str(exc)
    finally:
        s.save(session_path(pid))
        with studio.LOCK:
            p=studio.load(pid)
            if (p.get('task') or {}).get('id')!=token:return
            overlay=s.brief.get('_source_overlay')
            if overlay and Path(overlay).is_file():
                prev=p.get('workflow_overlay',{})
                asset=p['assets'].get(prev.get('url','').rsplit('/',1)[-1],{})
                if asset.get('path')!=overlay:
                    p['workflow_overlay']=dict(revision=s.brief['base_audit']['base_revision'],
                                               url=studio.register(p,overlay,'image/png'))
            if s.state==WorkflowState.DELIVERED:
                from design_context import summarize_case
                p['workflow_case']=summarize_case(s)
            if s.sketch_package and not (op in EDITS and error):
                package=copy.deepcopy(s.sketch_package)
                for field in ('sketch_path','plan_path'):
                    if field in package:
                        package[field.replace('_path','_url')]=studio.register(p,package.pop(field),'image/png')
                from design_director.sketch_revision import publish
                publish(p,package,studio.register)
                p['workflow_sketch']=package
            if s.state==WorkflowState.HUMAN_GATE_2 and s.last_dwg_report and s.last_dwg_report['release_to_human_gate_2']:
                files=delivery_files(s)
                if all(path.is_file() for path in files.values()):
                    links={}
                    for name,path in files.items():
                        mime='application/pdf' if name in ('pdf','atlas_pdf') else 'application/octet-stream'
                        url=studio.register(p,path,mime,path.name)
                        p['assets'][url.rsplit('/',1)[1]]['verified_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
                        links[name]=url
                    p['workflow_delivery']=links
            p['workflow_state']=s.state.value
            p['task'].update(status='failed' if error else 'done',error=error)
            studio.persist(p)


def serve(h,post=False):
    match=ROUTE.fullmatch(urlsplit(h.path).path)
    if not match:return h.data({'error':'工作流地址无效'},404)
    pid,op=match.groups()
    try:
        if post:
            if op not in POSTS:raise ValueError('请求方法无效')
            size=int(h.headers.get('Content-Length','0'))
            if h.headers.get_content_type()!='application/json' or not 0<size<=request_limit(op):raise ValueError('提交 JSON 格式参数或文件过大')
            return h.data(submit(pid,h.user['id'],op,json.loads(h.rfile.read(size)),h.server.executor),202)
        if op=='designer-check':
            stamp=parse_qs(urlsplit(h.path).query).get('version',[''])[0]
            return h.data(designer_check(pid,h.user['id'],stamp))
        if op=='designer-preview':
            stamp=parse_qs(urlsplit(h.path).query).get('version',[''])[0]
            return h.data(designer_preview(pid,h.user['id'],stamp))
        if op=='designer':
            stamp=parse_qs(urlsplit(h.path).query).get('version',[''])[0]
            return h.reply(200,designer_download(pid,h.user['id'],stamp),'application/octet-stream','designer.html')
        payload=view(pid,h.user['id'])
        if op=='status':return h.data(payload)
        if op!='stream':raise ValueError('请求方法无效')
        h.send_response(200);h.send_header('Content-Type','text/event-stream; charset=utf-8')
        h.send_header('Cache-Control','no-cache');h.send_header('Connection','close');h.end_headers()
        h.close_connection=True
        last=None
        for _ in range(30):
            payload=view(pid,h.user['id'])
            event=json.dumps(payload,ensure_ascii=False)
            if event!=last:
                h.wfile.write(('data: '+event+'\n\n').encode());last=event
            else:h.wfile.write(b': heartbeat\n\n')
            h.wfile.flush()
            if not payload['busy']:break
            time.sleep(1)
    except studio.Conflict as exc:h.data({'error':str(exc)},409)
    except FileNotFoundError:h.data({'error':'项目不存在'},404)
    except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError) as exc:h.data({'error':str(exc)},400)
