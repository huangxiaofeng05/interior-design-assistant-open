"""Normalize local design evidence to a preview and searchable text."""
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from threading import Lock

from PIL import Image, ImageOps

MAX_PIXELS = 45_000_000
PDF_LOCK = Lock()
FORMATS = {".png", ".jpg", ".jpeg", ".webp", ".pdf", ".dwg", ".dxf", ".txt", ".md", ".docx"}


def store_pixels(image, target):
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("底图像素过大，请缩小或裁切后再上传。")
    image = ImageOps.exif_transpose(image)
    image.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
    rgba = image.convert("RGBA")
    result = Image.new("RGB", rgba.size, "white")
    result.paste(rgba, mask=rgba.getchannel("A"))
    result.save(target, "PNG")
    return result.size


def cad_preview(path, preview):
    from ezdxf import readfile
    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg
    from playwright.sync_api import sync_playwright
    from cad_worker import engine_paths
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir=path.parent) as tmp:
        work = Path(tmp)
        dxf = path
        if path.suffix == ".dwg":
            core, _ = engine_paths()
            copy = work / "source.dwg"
            shutil.copyfile(path, copy)
            dxf = work / "base.dxf"
            script = work / "convert.scr"
            script.write_text('(setvar "FILEDIA" 0)\n(command "_.DXFOUT" (getenv "PLAN_DXF") "16")\n_.QUIT\n_N\n', encoding="ascii")
            subprocess.run([str(core), "/i", str(copy), "/s", str(script), "/l", "zh-CN"],
                           cwd=work, env=dict(os.environ, PLAN_DXF=str(dxf)),
                           stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=75)
            if not dxf.is_file():
                raise ValueError("AutoCAD 未能读取 DWG 模型空间。请上传同一平面的 PDF 或 PNG。")
        doc = readfile(dxf)
        backend = svg.SVGBackend()
        cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                                   color_policy=config.ColorPolicy.BLACK)
        Frontend(RenderContext(doc), backend, config=cfg).draw_layout(doc.modelspace())
        content = backend.get_string(layout.Page(0, 0))
        node = ET.fromstring(content)
        _, _, w, h = (float(s) for s in node.attrib["viewBox"].split())
        if min(w, h) <= 0:
            raise ValueError("模型空间缺少可见几何。")
        longest = max(w, h)
        width, height = (max(1, round(v / longest * 2000)) for v in (w, h))
        node.set("width", str(width))
        node.set("height", str(height))
        edge = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(edge))
            page = browser.new_page(viewport={"width": width, "height": height})
            page.route("**/*", lambda route: route.abort())
            svg_bytes = ET.tostring(node, encoding="utf-8")
            import base64
            page.set_content('<body style="margin:0"><img style="display:block" src="data:image/svg+xml;base64,' +
                             base64.b64encode(svg_bytes).decode("ascii") + '">')
            page.locator("img").evaluate("(img) => img.decode()")
            page.screenshot(path=str(preview))
            browser.close()
        return width, height


def prepare_file(path, name, role):
    ext = path.suffix.lower()
    if ext not in FORMATS:
        raise ValueError("支持 PNG、JPG、WebP、PDF、DWG、DXF、TXT、MD 和 DOCX。")
    preview = path.with_suffix(".preview.png")
    result = dict(name=name, role=role, local_path=str(path), preview_path="", width=0, height=0, text="")
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        with Image.open(path) as im:
            result["width"], result["height"] = store_pixels(im, preview)
    elif role == "sketch":
        raise ValueError("草图请上传 PNG、JPG 或 WebP 图片。")
    elif ext == ".pdf":
        import pypdfium2 as pdfium
        # PDFium's C API must not run concurrently in one process.
        with PDF_LOCK, pdfium.PdfDocument(str(path)) as doc:
            if not len(doc):
                raise ValueError("PDF 没有可读取的页面。")
            p = doc[0]
            scale = min(3, 2400/max(p.get_size()))
            rendered = p.render(scale=scale)
            result["width"], result["height"] = store_pixels(rendered.to_pil(), preview)
            rendered.close()
            p.close()
            snippets = []
            for i in range(min(50, len(doc))):
                page = doc[i]
                text_page = page.get_textpage()
                snippets.append(f"第{i+1}页 " + text_page.get_text_bounded()[:5000])
                text_page.close()
                page.close()
            result["text"] = "\n".join(snippets)[:50000]
            result["pages"] = len(doc)
    elif ext in {".dwg", ".dxf"}:
        result["width"], result["height"] = cad_preview(path, preview)
    elif role == "base":
        raise ValueError("底图需要图片、PDF 或 CAD 文件。文字材料请作为设计资料上传。")
    elif ext == ".docx":
        from docx import Document
        with zipfile.ZipFile(path) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 80*1024**2:
                raise ValueError("Word 文件解压后过大。")
        doc = Document(path)
        data = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            data += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
        result["text"] = "\n".join(data)[:50000]
    else:
        raw = path.read_bytes()
        for encoding in ("utf-8-sig", "gb18030", "utf-16"):
            try:
                result["text"] = raw.decode(encoding)[:50000]
                break
            except UnicodeError:
                continue
        else:
            raise ValueError("请将文字资料保存为 UTF-8 后上传。")
    if preview.is_file():
        result["preview_path"] = str(preview)
    return result
