"""Optional FastAPI router. Mount with the existing AuthStore and trusted origin list."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, Response
import studio
import workflow_api


def create_app(auth_store, allowed_origins):
    executor=ThreadPoolExecutor(max_workers=2)
    @asynccontextmanager
    async def lifespan(app):
        yield
        executor.shutdown(wait=False)
    app=FastAPI(title='室内设计助理双闭环 API',lifespan=lifespan)

    def owner(request):
        origin=request.headers.get('origin')
        base=str(request.base_url).rstrip('/')
        if base not in allowed_origins or (origin and origin not in allowed_origins):
            raise HTTPException(403,'请求来源不允许')
        user=auth_store.session(request.headers.get('cookie'))
        if not user:raise HTTPException(401,'请登录工作台')
        return user['id']

    async def dispatch(pid,op,request):
        who=owner(request)
        body=await request.body()
        if len(body)>workflow_api.request_limit(op):raise HTTPException(413,'请求过大')
        try:return await asyncio.to_thread(workflow_api.submit,pid,who,op,json.loads(body),executor)
        except studio.Conflict as exc:raise HTTPException(409,str(exc))
        except FileNotFoundError:raise HTTPException(404,'项目不存在')
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError) as exc:raise HTTPException(400,str(exc))

    @app.get('/api/projects/{pid}/designer-check',include_in_schema=False)
    @app.get('/projects/{pid}/designer-check')
    async def check_designer(pid:str,request:Request,version:str,response:Response):
        try:
            response.headers['Cache-Control']='no-store'
            return await asyncio.to_thread(workflow_api.designer_check,pid,owner(request),version)
        except studio.Conflict as exc:raise HTTPException(409,str(exc))
        except FileNotFoundError:raise HTTPException(404,'项目不存在')
        except (ValueError,KeyError,TypeError) as exc:raise HTTPException(400,str(exc))

    @app.get('/api/projects/{pid}/designer-preview',include_in_schema=False)
    @app.get('/projects/{pid}/designer-preview')
    async def preview_designer(pid:str,request:Request,version:str,response:Response):
        try:
            response.headers['Cache-Control']='no-store'
            return await asyncio.to_thread(workflow_api.designer_preview,pid,owner(request),version)
        except studio.Conflict as exc:raise HTTPException(409,str(exc))
        except FileNotFoundError:raise HTTPException(404,'项目不存在')
        except (ValueError,KeyError,TypeError) as exc:raise HTTPException(400,str(exc))

    @app.get('/api/projects/{pid}/designer',include_in_schema=False)
    @app.get('/projects/{pid}/designer')
    async def download_designer(pid:str,request:Request,version:str):
        try:
            body=await asyncio.to_thread(workflow_api.designer_download,pid,owner(request),version)
            return Response(body,media_type='application/octet-stream',headers={
                'Content-Disposition':'attachment; filename="designer.html"',
                'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
        except studio.Conflict as exc:raise HTTPException(409,str(exc))
        except FileNotFoundError:raise HTTPException(404,'项目不存在')
        except (ValueError,KeyError,TypeError) as exc:raise HTTPException(400,str(exc))

    @app.post('/api/projects/{pid}/gate1/designer',status_code=202,include_in_schema=False)
    @app.post('/projects/{pid}/gate1/designer',status_code=202)
    async def designer_edit(pid:str,request:Request):return await dispatch(pid,'gate1/designer',request)

    @app.post('/api/projects/{pid}/gate1/optimize',status_code=202,include_in_schema=False)
    @app.post('/projects/{pid}/gate1/optimize',status_code=202)
    async def designer_optimize(pid:str,request:Request):return await dispatch(pid,'gate1/optimize',request)

    @app.post('/projects/{pid}/run',status_code=202)
    async def run(pid:str,request:Request):return await dispatch(pid,'run',request)

    @app.post('/projects/{pid}/gate1/review',status_code=202)
    async def gate1(pid:str,request:Request):return await dispatch(pid,'gate1/review',request)

    @app.post('/projects/{pid}/gate2/review',status_code=202)
    async def gate2(pid:str,request:Request):return await dispatch(pid,'gate2/review',request)

    @app.get('/projects/{pid}/stream')
    async def stream(pid:str,request:Request):
        who=owner(request)
        try:workflow_api.view(pid,who)
        except FileNotFoundError:raise HTTPException(404,'项目不存在')
        async def events():
            for _ in range(30):
                if await request.is_disconnected():return
                data=workflow_api.view(pid,who)
                yield 'data: '+json.dumps(data,ensure_ascii=False)+'\n\n'
                if not data['busy']:return
                await asyncio.sleep(1)
        return StreamingResponse(events(),media_type='text/event-stream')

    return app
