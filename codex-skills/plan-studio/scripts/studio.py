"""Authenticated bridge to the local Plan Studio HTTP API for Codex workspaces."""
import argparse
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import sys
from time import monotonic, sleep
from urllib.parse import quote

BASE = "http://127.0.0.1:8765"
ID = re.compile(r"[a-f0-9]{32}")


def project_id(value):
    if not ID.fullmatch(value):
        raise argparse.ArgumentTypeError("项目 ID 无效")
    return value


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="cmd", required=True)
    for name in ("status", "login", "projects"):
        subs.add_parser(name)
    create = subs.add_parser("create")
    create.add_argument("name")
    create.add_argument("--brief", default="")
    for name in ("show", "upload", "action", "download"):
        sub = subs.add_parser(name)
        sub.add_argument("project", type=project_id)
        if name in ("upload", "action"):
            sub.add_argument("rev", type=int)
        if name == "upload":
            sub.add_argument("role", choices=("base","reference","sketch"))
            sub.add_argument("file", type=Path)
        if name == "action":
            sub.add_argument("action", choices=("recognize","auto_zone","plan","revise","select","sketch","approve_sketch","check","cad"))
            sub.add_argument("--feedback")
            sub.add_argument("--selection")
        if name == "download":
            sub.add_argument("artifact", choices=("sketch","cad","bundle"))
            sub.add_argument("file", type=Path)
    return p


@contextmanager
def browser(visible):
    from playwright.sync_api import sync_playwright
    profile = Path(os.environ["LOCALAPPDATA"]) / "PlanStudio" / "CodexEdge"
    executable = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(str(profile), executable_path=str(executable),
                                                        headless=not visible, args=["--no-first-run"])
        try:
            yield context
        finally:
            context.close()


def fetch(api, route, **kwargs):
    response = api.fetch(BASE+route, max_redirects=0, timeout=120_000, **kwargs)
    if response.status == 401:
        raise ValueError("请先运行 login，并在独立窗口登录工作台。")
    if not response.ok:
        raise ValueError(f"HTTP {response.status} {response.text()[:450]}")
    return response


def run(args):
    if args.cmd == "status":
        conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=5)
        try:
            conn.request("GET","/api/status")
            response = conn.getresponse()
            status = json.load(response)
            if response.status != 200 or status.get("app") != "room-workbench":
                raise ValueError("此端口没有返回室内设计助理状态。")
            return status
        finally:
            conn.close()
    with browser(args.cmd == "login") as ctx:
        api = ctx.request
        if args.cmd == "login":
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(BASE+"/login.html")
            deadline = monotonic()+300
            while monotonic()<deadline and not page.is_closed():
                user = fetch(api,"/api/auth/me").json()["user"]
                if user:
                    return {"user":user["username"]}
                sleep(1)
            raise ValueError("尚未完成登录。请重新运行 login。")
        route = "/api/studio"
        if args.cmd == "projects":
            return fetch(api,route).json()["projects"]
        if args.cmd == "create":
            return fetch(api,route,method="POST",data={"name":args.name,"brief":args.brief}).json()
        route += "/" + args.project
        if args.cmd == "show":
            return fetch(api,route).json()
        if args.cmd == "action":
            body = {"rev":args.rev,"action":args.action}
            if args.feedback:
                body["feedback"] = args.feedback
            if args.selection:
                body["selected_id"] = args.selection
            return fetch(api,route+"/action",method="POST",data=body).json()
        if args.cmd == "upload":
            if not 0 < args.file.stat().st_size <= 32*1024**2:
                raise ValueError("单个文件应在 1 字节至 32 MB 之间。")
            headers = {"X-File-Name":quote(args.file.name,safe=""),"X-File-Role":args.role,
                       "X-Revision":str(args.rev),"Content-Type":"application/octet-stream"}
            return fetch(api,route+"/upload",method="POST",headers=headers,data=args.file.read_bytes()).json()
        project = fetch(api,route).json()
        asset = project.get({"cad":"cad_url","sketch":"sketch_url","bundle":"cad_bundle_url"}[args.artifact])
        if not asset or not re.fullmatch(route+r"/asset/[a-f0-9]{32}",asset):
            raise ValueError("当前项目还没有此成果。")
        raw = fetch(api,asset).body()
        with args.file.open("xb") as target:
            target.write(raw)
        return {"file":str(args.file.resolve()),"bytes":len(raw)}


if __name__ == "__main__":
    try:
        print(json.dumps(run(parser().parse_args()),ensure_ascii=False))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
