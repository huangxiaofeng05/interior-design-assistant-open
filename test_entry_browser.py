"""Exercise the web editor, preview endpoint and saved checks on an isolated server."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image
from playwright.sync_api import expect, sync_playwright

import studio
import workbench
from auth_local import AuthStore
from test_entry_clearance import fixture, normalized, box


class EntryBrowser(unittest.TestCase):
    def test_edit_save_reopen_and_recheck(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (patch.object(workbench, "DATA", root), patch.object(studio, "STORE", root/"studio"),
                  workbench.TeamServer(("127.0.0.1", 0)) as server, sync_playwright() as pw):
                workbench.setup()
                server.auth, server.lan_url = AuthStore(root/"accounts.sqlite"), None
                server.executor = None
                threading.Thread(target=server.serve_forever, daemon=True).start()
                browser = pw.chromium.launch(channel="msedge", headless=True)
                try:
                    page = browser.new_page(viewport={"width":1440, "height":1000})
                    url = f"http://127.0.0.1:{server.server_port}"
                    registered = page.request.post(url+"/api/auth/register",data={
                        "username":"测试设计师","password":"Temporary test password"})
                    self.assertTrue(registered.ok)
                    with patch("project_engine._call",return_value=({"recognition":"需保留入口，预算待确认。"},None)) as intake:
                        page.goto(url)
                        expect(page.locator("#start")).to_be_visible()
                        page.locator("#legacy").click()
                        page.locator("#briefEntry").fill("入口需要接待区")
                        page.get_by_role("button",name="分析需求").click()
                        expect(page.get_by_text("需保留入口，预算待确认。",exact=True)).to_be_visible()
                        self.assertEqual(intake.call_args.args[1],[])
                    page.goto("about:blank")
                    project = studio.new_project({"name":"入口复测"},registered.json()["user"]["id"])
                    data, option = fixture()
                    option["furniture"] = [box("鞋柜",-180,380,1650,2230)]
                    path = studio.STORE/project["id"]/"base.png"
                    Image.new("RGB",(800,800),"white").save(path)
                    src = studio.register(project,path,"image/png","base.png")
                    data["files"][0].update(name="入口底图",preview_path=str(path),preview_url=src)
                    project.update(**data,options=studio.options([option]),direction="接待区",stage="proposals")
                    studio.persist(project)
                    page.goto(url+"/legacy.html#project="+project["id"])
                    btn = lambda label: page.get_by_role("button",name=label,exact=True)
                    model_panel = page.locator("summary").filter(has_text="模型与绘图环境")
                    model_panel.click()
                    expect(model_panel.locator("..")).to_contain_text("需求分析、分区、方案与草图　Codex")
                    expect(model_panel.locator("..")).to_contain_text("需求分析、分区、方案与草图　Codex")
                    btn("比较与修改方案（1）").click()
                    btn("调整方案落位").click()
                    btn("试算入口").click()
                    report = page.locator(".ae-stage .ae-status")
                    expect(report).to_contain_text("还差 180.0 mm")
                    # Redraw the current shoe cabinet on the actual registered plansheet.
                    surface = page.locator("dialog.ae-dialog .ae-surface svg")
                    def click_mark(x,y):
                        px,py = normalized(x,y)
                        coords=surface.evaluate("""(s,p)=>{const pt=new DOMPoint(p[0]*800,p[1]*800)
                            .matrixTransform(s.getScreenCTM());return [pt.x,pt.y]}""",[px,py])
                        page.mouse.click(*coords)
                    btn("入口与直通道").click()
                    for x,y in [(0,0),(1200,0),(-499,3050),(2600,3050)]:
                        click_mark(x,y)
                    btn("完成圈画").click()
                    page.get_by_label("选择 鞋柜",exact=True).locator("..").get_by_text("矩形重画",exact=True).click()
                    for x,y in [(-460,1650),(100,2230)]:
                        click_mark(x,y)
                    btn("完成圈画").click()
                    btn("试算入口").click()
                    expect(report).to_contain_text("通过 · 门口净宽")
                    btn("保存圈画").click()
                    btn("采用选中方案").click()
                    expect(page.locator("#stageTitle")).to_have_text("方案草图")
                    page.locator("#sketchFile").set_input_files(str(path))
                    btn("根据这张草图继续 CAD").click()
                    btn("确认草图，进入校审").click()
                    btn("运行出图检查").click()
                    expect(page.locator(".checks")).to_contain_text("通过 · 入口 · 直线通行净宽")
                    page.reload()
                    expect(page.locator(".checks")).to_contain_text("通过 · 入口 · 直线通行净宽")
                    btn("查看入口检查位置").click()
                    expect(page.locator("#entryBoard svg text").filter(has_text="最窄截面")).to_be_visible()
                    page.locator("#closeDialog").click()
                    btn("返回底图校准").click()
                    btn("编辑底图标注").click()
                    btn("撤销尺寸校准").click()
                    btn("保存圈画").click()
                    page.locator('[data-step="4"]').click()
                    expect(page.locator(".checks")).not_to_contain_text("通过 · 入口")
                    btn("运行出图检查").click()
                    expect(page.locator(".checks")).to_contain_text("待核实 · 入口 · 直线通行净宽")
                finally:
                    browser.close()
                    server.shutdown()
