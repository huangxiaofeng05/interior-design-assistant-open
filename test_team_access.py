"""Check the team edition against isolated accounts, projects and legacy drawings."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from auth_local import AuthStore
import studio
import workbench


class TeamAccess(unittest.TestCase):
    def test_member_boundaries_and_legacy_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(workbench,"DATA",root), patch.object(studio,"STORE",root/"studio"):
                workbench.setup()
                studio.recover()
                store = AuthStore(root/"auth.sqlite")
                with workbench.TeamServer(("127.0.0.1",0)) as server:
                    server.auth, server.lan_url = store, "https://192.168.1.20:8766"
                    thread = threading.Thread(target=server.serve_forever,daemon=True)
                    thread.start()
                    try:
                        self.exercise(server,store,root)
                    finally:
                        server.shutdown()
                        thread.join()

    def exercise(self,server,store,root):
        def req(path, data=None, session=None, status=200):
            c = http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=8)
            headers = {"Content-Type":"application/json"}
            if session:
                headers["Cookie"] = session
            c.request("GET" if data is None else "POST",path,
                      None if data is None else json.dumps(data),headers)
            r = c.getresponse()
            body = r.read()
            c.close()
            self.assertEqual(r.status,status,(path,body[:250]))
            value = json.loads(body) if r.getheader("Content-Type","").startswith("application/json") else body
            return value, r.getheader("Set-Cookie","").split(";")[0]

        req("/",status=303)
        req("/api/studio",status=401)
        password = "Regression test only"
        account = {"username":"自行注册成员","password":password}
        user, first = req("/api/auth/register",account)
        self.assertEqual(user["user"]["role"],"member")
        self.assertNotEqual(user["user"]["id"],"owner")
        self.assertFalse(store.admin_exists())
        req("/api/auth/register",account,status=409)
        req("/api/auth/invite",{},first,403)
        req("/api/auth/logout",{},first)
        _, first = req("/api/auth/login",account)
        personal, _ = req("/api/studio",{"name":"个人项目"},first,201)
        _, second = req("/api/auth/register",{"username":"第二位自行注册成员","password":password})
        self.assertEqual(req("/api/studio",session=second)[0]["projects"],[])
        req("/api/studio/"+personal["id"],session=second,status=404)
        self.assertEqual(req("/api/studio",session=first)[0]["projects"][0]["id"], personal["id"])
        _, admin = req("/api/auth/register",{"token":store.bootstrap_token(),"username":"测试管理员","password":password})
        data, _ = req("/api/auth/invite",{},admin,201)
        key = data["url"].split("#invite=")[1]
        user, member = req("/api/auth/register",{"token":key,"username":"测试成员","password":password})
        req("/api/auth/register",{"token":key,"username":"无效邀请","password":password},status=403)
        req("/api/auth/invite",{},member,403)
        # A snapshot created by the older single-user release has no owner column.
        legacy = studio.new_project({"name":"旧版项目"},"owner")
        legacy.pop("owner_id")
        artifact = root/"studio"/legacy["id"]/"test.dwg"
        artifact.write_bytes(b"demo")
        url = studio.register(legacy,artifact,"application/octet-stream","drawing.dwg")
        studio.persist(legacy)
        own, _ = req("/api/studio",{"name":"成员项目","owner_id":"owner"},member,201)
        for session, expected in [(admin,legacy),(member,own)]:
            index, _ = req("/api/studio",session=session)
            self.assertEqual([p["id"] for p in index["projects"]],[expected["id"]])
        req("/api/studio/"+own["id"],session=admin,status=404)
        target = "/api/studio/"+legacy["id"]
        req(target,session=member,status=404)
        req(target+"/action",{"action":"save_brief","brief":"edit","rev":legacy["rev"]},member,404)
        req(url,session=member,status=404)
        req(url,status=401)
        self.assertEqual(req(url,session=admin)[0],b"demo")
        job_id = "5"*32
        with workbench.closing(workbench.connect()) as db, db:
            db.execute("INSERT INTO jobs(id,status,created_at,params) VALUES(?,'done','2026-01-01','{}')",(job_id,))
        self.assertEqual(req("/api/jobs",session=member)[0]["jobs"],[])
        self.assertEqual(req("/api/jobs",session=admin)[0]["jobs"][0]["id"],job_id)
        req("/api/jobs/"+job_id+"/download",session=member,status=404)
        req("/api/auth/disable",{"id":user["user"]["id"]},admin)
        req("/api/studio/"+own["id"],session=member,status=401)
        req("/api/auth/logout",{},admin)
        req(target,session=admin,status=401)


if __name__ == "__main__":
    unittest.main()
