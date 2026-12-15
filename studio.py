"""Versioned design projects and the local workflow API."""
import copy
import hashlib
import json
import math
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

from studio_files import FORMATS, prepare_file

STORE = Path(__file__).resolve().parent / "projects" / "studio"
LOCK = threading.RLock()
RUNS = threading.BoundedSemaphore(2)
ROUTE = re.compile(r"/api/studio(?:/([a-f0-9]{32})(?:/(action|upload|asset)(?:/([a-f0-9]{32}))?)?)?")
ASYNC = {"recognize", "auto_zone", "plan", "revise", "sketch", "cad", "partition"}


class Conflict(ValueError):
    pass


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


def blank():
    return {"zones": [], "routes": [], "outlines": [], "calibration": None}


def string(value, limit, label, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"{label}为空或超出长度限制。")
    return value.strip()


def load(pid):
    path = STORE / pid / "project.json"
    if not path.exists():
        raise FileNotFoundError("找不到该项目。")
    return json.loads(path.read_text(encoding="utf-8"))


def persist(p):
    folder = STORE / p["id"]
    folder.mkdir(exist_ok=True, parents=True)
    history = folder / "versions"
    history.mkdir(exist_ok=True)
    p["rev"] += 1
    p["updated_at"] = now()
    serial = json.dumps(p, ensure_ascii=False, indent=2, allow_nan=False)
    (history / f"{p['rev']:05d}.json").write_text(serial, encoding="utf-8")
    temp = folder / "project.tmp"
    temp.write_text(serial, encoding="utf-8")
    temp.replace(folder / "project.json")


def recover():
    STORE.mkdir(exist_ok=True, parents=True)
    for file in STORE.glob("*/project.json"):
        p = load(file.parent.name)
        if (p["task"] or {}).get("status") == "running":
            p["task"].update(status="failed", error="服务已重新启动。请检查当前版本并重新执行此步骤。")
            workflow = STORE / p['id'] / 'workflow.json'
            if workflow.exists():
                from workflow_orchestrator import ProjectSession, WorkflowState
                session = ProjectSession.load(workflow)
                if session.state not in (WorkflowState.HUMAN_GATE_1, WorkflowState.HUMAN_GATE_2, WorkflowState.DELIVERED):
                    session.resume_state = session.state.value
                    session.state = WorkflowState.FAILED
                    session.error = '服务重新启动，点击重试以恢复当前阶段。'
                    session.save(workflow)
            persist(p)


def public(p):
    data = copy.deepcopy(p)
    data.pop("provider", None)
    data.pop("owner_id", None)
    data.pop("assets", None)
    data.pop("partition_evidence", None)
    for f in data["files"]:
        for key in ("local_path", "preview_path", "text"):
            f.pop(key, None)
    return data


def owned_project(pid, owner):
    p = load(pid)
    # Records saved before the team edition belong to the original workstation owner.
    if p.get("owner_id","owner") != owner:
        raise FileNotFoundError("找不到该项目。")
    return p


def new_project(data, owner):
    p = dict(id=uid(), owner_id=owner, rev=0, name=string(data.get("name", "新设计项目"), 120, "项目名", True),
             brief=string(data.get("brief", ""), 50000, "需求"), stage="intake", files=[], assets={},
             base_id=None, annotations=blank(), recognition="", direction="", options=[], selected_id=None,
             sketch_url=None, sketch_confirmed=False, change_plan="", checks=[], cad_url=None,
             cad_bundle_url=None, feedback=[], conversation=[], task=None, updated_at=now(), approvals=[])
    persist(p)
    return p


def register(p, path, mime, filename=None):
    path = Path(path).resolve()
    if not path.is_relative_to(STORE / p["id"]) or not path.is_file():
        raise ValueError("无法读取本项目生成的文件。")
    token = uid()
    p["assets"][token] = dict(path=str(path), mime=mime, filename=filename)
    return f"/api/studio/{p['id']}/asset/{token}"


def dirty(p, level):
    """Clear current pointers only. Each older snapshot remains addressable on disk."""
    workflow = STORE / p['id'] / 'workflow.json'
    if workflow.exists():
        archive = workflow.parent / 'workflow-history'
        archive.mkdir(exist_ok=True)
        workflow.replace(archive / (uid()+'.json'))
        for key in ('workflow_state','workflow_sketch','workflow_delivery','workflow_overlay','workflow_case'):
            p.pop(key, None)
    p.pop("pilot", None)
    if level <= 0:
        p.update(recognition="",suggested_annotations=None)
    if level <= 1:
        p.update(direction="", options=[], selected_id=None, change_plan="")
    if level <= 2:
        p.update(sketch_url=None)
    p.update(sketch_confirmed=False, checks=[], cad_url=None, cad_bundle_url=None)


def version_check(p, rev):
    if type(rev) is not int or p["rev"] != rev:
        raise Conflict("项目版本已更新，请刷新后再提交。")
    if (p["task"] or {}).get("status") == "running":
        raise Conflict("项目正在执行任务，请等待本次结果。")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def points(seq, minimum):
    require(isinstance(seq, list) and minimum <= len(seq) <= 1000, "几何点数不符合要求。")
    for pair in seq:
        require(isinstance(pair, list) and len(pair) == 2 and
                all(type(v) in (float, int) and math.isfinite(v) and 0 <= v <= 1 for v in pair),
                "点位须落在底图范围内。")
    return seq


def shapes(seq, key):
    require(isinstance(seq, list) and len(seq) <= 300, "标注列表无效。")
    result = []
    seen = set()
    for item in seq:
        require(isinstance(item, dict), "标注格式无效。")
        i = string(item.get("id") or uid(), 160, "标注编号", True)
        require(i not in seen, "同一图层的对象编号重复。")
        seen.add(i)
        result.append(dict(id=i, name=string(item.get("name", ""), 200, "对象名称", True),
                           points=points(item.get("points"), 2 if key == "routes" else 3)))
    return result


def annotations(value):
    require(isinstance(value, dict), "请在底图上标注。")
    a = {k: shapes(value.get(k, []), k) for k in ("zones", "routes", "outlines")}
    c = value.get("calibration")
    if c:
        require(isinstance(c, dict), "请标记一段已知尺寸。")
        pair = points(c.get("points"), 2)
        mm = c.get("mm", c.get("length_mm"))
        require(len(pair) == 2 and pair[0] != pair[1] and type(mm) in (int,float) and
                math.isfinite(mm) and 0 < mm <= 1e7, "请输入有效的校准线与毫米长度。")
        c = {"points": pair, "mm": mm}
    a["calibration"] = c or None
    return a


def options(value):
    require(isinstance(value, list) and 1 <= len(value) <= 3, "请选择一至三个设计方案。")
    result = []
    for opt in value:
        require(isinstance(opt, dict), "方案格式无效。")
        out = {k: string(opt.get(k, ""), n, name, True) for k,n,name in (
            ("title", 250, "方案名称"), ("description", 40000, "方案说明"), ("prompt", 40000, "生图提示词"))}
        out["id"] = string(opt.get("id") or uid(), 160, "方案编号", True)
        for k in ("zones","routes","furniture","outlines"):
            out[k] = shapes(opt.get(k, []), k)
        entry = opt.get("entry")
        if entry is not None:
            require(isinstance(entry, dict), "入口标注格式无效。")
            marks = points(entry.get("points"), 4)
            require(len(marks) == 4 and marks[0] != marks[1], "请标明门铰、门端和通道尽端两侧。")
            for key in ("target", "thickness"):
                number = entry.get(key)
                require(type(number) in (int, float) and math.isfinite(number) and 0 < number <= 100000,
                        "请填写有效的项目净宽目标和门扇厚度（mm）。")
            out["entry"] = dict(points=marks, target=entry["target"], thickness=entry["thickness"],
                                fixed=shapes(entry.get("fixed", []), "fixed"))
        result.append(out)
    require(len(set(o["id"] for o in result)) == len(result), "方案编号重复。")
    return result


def record(p, action):
    p["approvals"].append(dict(action=action, revision=p["rev"], time=now(), option=p["selected_id"]))


def selection(p):
    return next((o for o in p["options"] if o["id"] == p["selected_id"]), None)


def save_action(p, d):
    act = d["action"]
    if act == "set_provider":
        raise ValueError("模型已按阶段分工，请刷新工作台。")
    elif act == "save_brief":
        value = string(d["brief"], 50000, "需求")
        if p["brief"] != value:
            dirty(p, 0)
            p.update(brief=value, stage="annotate" if p["base_id"] else "intake")
    elif act == "save_annotations":
        require(p["base_id"], "请上传底图。")
        a = annotations(d["annotations"])
        old, new = ({x["id"] for k in ("zones", "routes", "outlines") for x in group.get(k, [])}
                    for group in (p["annotations"], a))
        require((old-new).issubset(set(d.get("approved_delete_ids", []))), "请逐项或批量确认要删除的标注。")
        if p["annotations"] != a:
            if all(p["annotations"].get(k, []) == a[k] for k in ("zones","routes","outlines")):
                p.update(checks=[], cad_url=None, cad_bundle_url=None)
                if p["sketch_confirmed"]:
                    p["stage"] = "approved"
                p["annotations"] = a
            else:
                dirty(p, 1)
                p.update(annotations=a, stage="annotate")
        p["suggested_annotations"] = None
    elif act == "delete_files":
        ids = set(d["ids"])
        require(ids and ids == set(d.get("approved_delete_ids", [])) and
                ids <= {f["id"] for f in p["files"]}, "请选择要删除的资料并确认。")
        if p["base_id"] in ids:
            p.update(base_id=None, annotations=blank())
        affects_plan = any(f["id"] in ids and f["role"] != "material_photo" for f in p["files"])
        p["files"] = [f for f in p["files"] if f["id"] not in ids]
        if (p.get("cabinet_comparison") or {}).get("source_id") in ids:
            p.pop("cabinet_comparison", None)
        if affects_plan:
            dirty(p, 0)
            p.update(stage="annotate" if p["base_id"] else "intake")
        record(p, "已确认移除资料 " + ",".join(sorted(ids)))
    elif act == "save_direction":
        value = string(d["direction"], 50000, "方向单", True)
        if value != p["direction"]:
            dirty(p, 1)
            p.update(direction=value, stage="proposals")
    elif act in {"save_options", "manual_plan"}:
        require(p["base_id"], "请先上传底图。")
        opts = options(d["options"])
        if act == "save_options":
            def editable_ids(values):
                ids = set()
                for value in values:
                    ids.add(value["id"])
                    for key in ("zones","routes","furniture","outlines"):
                        ids.update(item["id"] for item in value.get(key, []))
                    ids.update(item["id"] for item in (value.get("entry") or {}).get("fixed", []))
                return ids
            removed = editable_ids(p["options"]) - editable_ids(opts)
            require(removed <= set(d.get("approved_delete_ids", [])), "请确认待删除的方案或图上对象。")
        direction = string(d.get("direction", p["direction"]), 50000, "方向单", True)
        if opts != p["options"] or direction != p["direction"]:
            dirty(p, 2)
            p.update(direction=direction, options=opts, stage="proposals", selected_id=None)
    elif act == "select":
        require(any(o["id"] == d.get("selected_id") for o in p["options"]), "请选择当前版本中的方案。")
        dirty(p, 2)
        p.update(selected_id=d["selected_id"], stage="selected")
        record(p, "确认方案与提示词")
    elif act == "approve_sketch":
        require(p["sketch_url"] and selection(p), "请核对所选方案和草图。")
        p.update(sketch_confirmed=True, stage="approved")
        record(p, "确认草图意向")
    elif act == "check":
        from project_geometry import check_project
        require(p["sketch_confirmed"], "请先确认草图。")
        p.update(checks=check_project(p), stage="checked", cad_url=None, cad_bundle_url=None)
    else:
        raise ValueError("未识别的项目动作。")


def start_task(p, data, executor):
    action = data["action"]
    if action == "partition":
        from partition_detail import construction_card, validate
        card = construction_card()
        require(data.get("card_revision") == card["revision"], "构造卡已变更，请刷新并重新核对。")
        validate(data.get("spec"))
    elif action == "recognize":
        require(p["brief"].strip() or p["base_id"] or any(f["role"]=="reference" for f in p["files"]),
                "请先填写设计需求，或上传底图、参考资料。")
    else:
        require(p["base_id"], "请先上传可预览的底图。")
    if action in {"plan","revise","auto_zone"}:
        require(p["brief"] or any(f["role"] == "reference" for f in p["files"]), "请填写设计需求或上传设计资料。")
    if action == "revise":
        require(p["options"], "请先生成待修改的方案。")
        msg = string(data.get("feedback",""), 8000, "修改意见", True)
        p["feedback"].append(msg)
        p.setdefault("conversation", []).append(dict(role="user",text=msg,time=now()))
    if action == "sketch":
        require(selection(p), "请先选择并确认方案。")
    if action == "cad":
        require(p["sketch_confirmed"] and p["checks"] and
                not any(row["status"] == "fail" for row in p["checks"]), "请完成草图确认与尺寸校审，解决阻塞项后再出图。")
        record(p, "确认校审并开始 CAD")
    token = uid()
    p["task"] = dict(id=token, action=action, status="running", error=None)
    persist(p)
    snapshot = copy.deepcopy(p)
    if action == "partition":
        snapshot["detail_request"] = {"card":card, "spec":copy.deepcopy(data["spec"])}
    if action in ("partition", "cad"):
        executor.submit(worker, snapshot, action, token)
    else:
        threading.Thread(target=worker,args=(snapshot,action,token),daemon=True).start()


def worker(snapshot, action, token):
    pid = snapshot["id"]
    output = STORE / pid / "runs" / token
    try:
        output.mkdir(parents=True)
        if action == "partition":
            from partition_detail import draw_detail
            request = snapshot["detail_request"]
            result = draw_detail(request["spec"], output, request["card"])
        elif action == "cad":
            from project_geometry import draw_project
            result = draw_project(snapshot, output)
            require(result.get("verified") and (output/"room.dwg").is_file(), "图纸未通过重开检查。")
        else:
            from project_engine import execute
            with RUNS:
                result = execute(action, snapshot, output, source_directory=STORE/pid)
        with LOCK:
            p = load(pid)
            if (p["task"] or {}).get("id") != token:
                return
            if action == "partition":
                p["partition"] = dict(spec=result["adopted"], card_revision=result["card"]["revision"],
                                      dwg=register(p, output/"room.dwg","application/octet-stream","W01-D01.dwg"),
                                      report=register(p, output/"detail.json","application/json","W01-D01.json"))
            elif action == "cad":
                p["cad_url"] = register(p, output/"room.dwg", "application/octet-stream", "design.dwg")
                if (output/"room.zip").is_file():
                    p["cad_bundle_url"] = register(p, output/"room.zip", "application/zip", "design-package.zip")
                p["stage"] = "delivered"
            elif action == "recognize":
                value = string(result["recognition"], 50000, "识别报告", True)
                dirty(p, 1)
                p.update(recognition=value, stage="annotate" if p["base_id"] else "intake")
            elif action == "auto_zone":
                # AI suggestions are appended to existing user marks; calibration stays user-owned.
                suggestions = annotations(result["annotations"])
                current = copy.deepcopy(p["annotations"])
                for k in ("zones", "routes"):
                    for item in suggestions[k]:
                        if any(x["name"] == item["name"] and x["points"] == item["points"] for x in current[k]):
                            continue
                        item["id"] = uid()
                        current[k].append(item)
                p["suggested_annotations"] = current
            elif action in {"plan","revise"}:
                opts = options(result["options"])
                direction = string(result["direction"], 50000, "设计方向单", True)
                dirty(p, 2)
                p.update(direction=direction, options=opts, change_plan=result.get("change_plan",""),
                         stage="proposals", selected_id=None)
                if action == "revise":
                    p.setdefault("conversation", []).append(dict(role="assistant",text=p["change_plan"],time=now()))
            elif action == "sketch":
                generated = Path(result["sketch_path"]).resolve()
                require(generated.is_relative_to(output), "草图文件必须位于本次任务目录。")
                image = prepare_file(generated,"方案草图","sketch")
                url = register(p, image["preview_path"], "image/png")
                dirty(p, 2)
                p.update(sketch_url=url, sketch_meta=result.get("sketch_meta",{}), stage="sketch")
            p["task"].update(status="done", error=None)
            persist(p)
    except Exception as exc:
        with LOCK:
            p = load(pid)
            if (p["task"] or {}).get("id") == token:
                p["task"].update(status="failed", error=str(exc)[:3500] or type(exc).__name__)
                persist(p)


def upload(handler, pid):
    role = handler.headers.get("X-File-Role")
    require(role in {"reference","base","sketch","render"}, "请选择资料用途。")
    rev = int(handler.headers.get("X-Revision", "-1"))
    name = Path(unquote(handler.headers.get("X-File-Name",""))).name
    string(name, 255, "文件名", True)
    suffix = Path(name).suffix.lower()
    if role=="render":
        require(suffix in {".jpg",".jpeg",".png",".webp"}, "效果图仅支持 JPG、PNG 或 WebP 图片。")
    require(suffix in FORMATS, "文件格式暂不支持。")
    length = int(handler.headers.get("Content-Length", "0"))
    require(0 < length <= 32*1024**2, "单个文件允许 1 字节至 32 MB。")
    with LOCK:
        p = owned_project(pid, handler.user["id"])
        version_check(p, rev)
        if role == "sketch":
            require(selection(p), "请先确认要配图的方案。")
    file_id = uid()
    folder = STORE / pid / "files"
    folder.mkdir(exist_ok=True)
    path = folder / (file_id+suffix)
    body = handler.rfile.read(length)
    require(len(body) == length, "文件传输中断。")
    path.write_bytes(body)
    try:
        entry = prepare_file(path,name,role)
    except Exception as exc:
        raise ValueError(f"资料读取失败。{exc}") from exc
    with LOCK:
        p = owned_project(pid, handler.user["id"])
        version_check(p, rev)
        entry["id"] = file_id
        entry["url"] = register(p,path,"application/octet-stream",file_id+suffix)
        entry["preview_url"] = register(p,entry["preview_path"],"image/png") if entry["preview_path"] else None
        p["files"].append(entry)
        if role == "base":
            dirty(p, 0 if p["base_id"] else 1)
            p.update(base_id=file_id, annotations=blank(), stage="annotate")
        elif role in ("reference","render"):
            dirty(p, 0)
            p["stage"] = "annotate" if p["base_id"] else "intake"
        elif role == "sketch":
            dirty(p, 2)
            p.update(sketch_url=entry["preview_url"],stage="sketch")
        p["task"] = None
        persist(p)
        return public(p)


def serve(h, post=False):
    match = ROUTE.fullmatch(urlsplit(h.path).path)
    if not match:
        return h.data({"error":"无效项目地址。"},404)
    pid, op, asset = match.groups()
    try:
        if post and op == "upload" and not asset:
            return h.data(upload(h,pid))
        if post:
            require(h.headers.get_content_type() == "application/json", "请提交 JSON。")
            length = int(h.headers.get("Content-Length","0"))
            require(0 < length <= 2*1024**2, "请求大小无效。")
            data = json.loads(h.rfile.read(length))
            require(isinstance(data,dict), "参数无效。")
        if not pid and not post:
            from project_engine import capabilities
            cap = capabilities()
            with LOCK:
                projects = [load(f.parent.name) for f in STORE.glob("*/project.json")]
            rows = [{k:p[k] for k in ("id","name","stage","updated_at")} for p in projects
                    if p.get("owner_id","owner") == h.user["id"]]
            return h.data(dict(projects=sorted(rows,key=lambda r:r["updated_at"],reverse=True),capabilities=cap))
        with LOCK:
            if not pid and post:
                return h.data(public(new_project(data,h.user["id"])),201)
            p = owned_project(pid,h.user["id"])
            if not post and not op:
                return h.data(public(p))
            if not post and op == "asset" and asset in p["assets"]:
                info = p["assets"][asset]
            elif post and op == "action" and not asset:
                version_check(p,data.get("rev"))
                if data.get("action") == "preview_entry":
                    from project_geometry import check_entrance
                    option = options([data["option"]])[0]
                    return h.data({"checks": check_entrance(p, option)})
                if data.get("action") == "partition_card":
                    from partition_detail import construction_card
                    return h.data(construction_card())
                if data.get("action") in ASYNC:
                    start_task(p,data,h.server.executor)
                    return h.data(public(p),202)
                save_action(p,data)
                p["task"] = None
                persist(p)
                return h.data(public(p))
            else:
                return h.data({"error":"找不到该项目资源。"},404)
        path = Path(info["path"])
        content=path.read_bytes()
        if info.get("verified_sha256") and hashlib.sha256(content).hexdigest()!=info["verified_sha256"]:
            return h.data({"error":"文件已偏离通过重开校验的版本，请重新生成。"},409)
        return h.reply(200,content,info["mime"],info.get("filename"))
    except Conflict as exc:
        return h.data({"error":str(exc)},409)
    except FileNotFoundError:
        return h.data({"error":"找不到此项目或文件。"},404)
    except (ValueError,TypeError,KeyError) as exc:
        return h.data({"error":str(exc)},400)
    except Exception as exc:
        return h.data({"error":f"项目操作失败。{exc}"},500)
