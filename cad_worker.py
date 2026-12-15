"""Write and independently reopen an editable room drawing with AutoCAD 2025."""
import math
import hashlib
import os
from collections import Counter
from pathlib import Path
import shutil
import subprocess
import tempfile


LAYERS = {
    "WALL": (7, 50),
    "DOOR": (32, 25),
    "FURNITURE": (152, 18),
    "DIMS": (4, 13),
    "NOTES": (7, 18),
}
DESIGN_LAYERS = {
    "A-BASE-REF": (8, 0), "A-EXIST-OUTLINE": (7, 35), "A-PLAN-ZONE": (4, 35),
    "A-PLAN-ROUTE": (30, 35), "A-FURN": (3, 25),
}


def engine_paths():
    """The workshop is configured for Simplified Chinese AutoCAD 2025."""
    candidates = [Path(r"D:\AutoCAD 2025\accoreconsole.exe"),
                  Path(os.environ.get("ProgramFiles", "C:/Program Files")) /
                  "Autodesk/AutoCAD 2025/accoreconsole.exe"]
    if os.environ.get("CAD_CORE_EXE"):
        candidates.insert(0, Path(os.environ["CAD_CORE_EXE"]))
    core = next((path for path in candidates if path.is_file()), None)
    template = Path(os.environ.get("LOCALAPPDATA", "")) / (
        "Autodesk/AutoCAD 2025/R25.0/chs/Template/acadiso.dwt")
    if not core or not template.is_file():
        raise RuntimeError("找不到 AutoCAD 2025 核心控制台或当前用户的 acadiso.dwt 公制模板。")
    return core, template


def _number(value):
    number = float(value)
    if not math.isfinite(number) or abs(number) >= 1e8:
        raise ValueError("绘图坐标超出范围。")
    return f"{number:.8f}"


def _point(x, y):
    return f"'({_number(x)} {_number(y)} 0.0)"


def _geometry_layer(item):
    layer = item["layer"]
    if layer not in ("WALL", "DOOR", "FURNITURE") and layer not in DESIGN_LAYERS:
        raise ValueError("未识别的绘图图层。")
    return layer


def _create_script(layout):
    script = ['(setq previous-filedia (getvar "FILEDIA") previous-osmode (getvar "OSMODE"))',
              '(setvar "FILEDIA" 0)', '(setvar "CMDECHO" 0)', '(setvar "TILEMODE" 1)',
              '(setvar "INSUNITS" 4)', '(setvar "OSMODE" 0)', '(setvar "DIMASSOC" 1)',
              '(setvar "DIMTXT" 100.0)', '(setvar "DIMSCALE" 1.0)', '(setvar "DIMASZ" 65.0)',
              '(setvar "DIMDEC" 0)', '(setvar "DIMLFAC" 1.0)']
    layers = LAYERS | DESIGN_LAYERS if "underlay" in layout else LAYERS
    for name, (color, weight) in layers.items():
        script.append(f'''(entmake '((0 . "LAYER")(100 . "AcDbSymbolTableRecord")(100 . "AcDbLayerTableRecord")(2 . "{name}")(70 . 0)(62 . {color})(6 . "Continuous")(370 . {weight})))''')
    script.append('''(entmake '((0 . "STYLE")(100 . "AcDbSymbolTableRecord")(100 . "AcDbTextStyleTableRecord")(2 . "ROOM_LABEL")(70 . 0)(40 . 0.0)(41 . 1.0)(50 . 0.0)(71 . 0)(42 . 100.0)(3 . "simhei.ttf")(4 . "")))''')
    # Native faces embed the calibrated monochrome reference even when the
    # recipient opens the DWG without the original scanned plan.
    for x, y, xx, yy in layout.get("underlay", []):
        pairs = [(10,x,y), (11,xx,y), (12,x,yy), (13,xx,yy)]
        points = " ".join(f"(cons {key} {_point(px,py)})" for key,px,py in pairs)
        script.append(f"""(entmake (list '(0 . "SOLID") '(8 . "A-BASE-REF") {points}))""")
    for line in layout["lines"]:
        layer = _geometry_layer(line)
        p = _point(line["x1"], line["y1"])
        q = _point(line["x2"], line["y2"])
        if layer in layout.get("stroke_widths",{}):
            width = _number(layout["stroke_widths"][layer])
            script.append(f"""(entmake (list '(0 . "LWPOLYLINE") '(100 . "AcDbEntity") '(8 . "{layer}") '(100 . "AcDbPolyline") '(90 . 2) '(70 . 0) '(43 . {width}) (cons 10 {p}) (cons 10 {q})))""")
        else:
            script.append(f"""(entmake (list '(0 . "LINE") '(8 . "{layer}") (cons 10 {p}) (cons 11 {q})))""")
    for arc in layout["arcs"]:
        layer = _geometry_layer(arc)
        p = _point(arc["cx"], arc["cy"])
        radius = _number(arc["r"])
        start, end = (_number(math.radians(arc[key])) for key in ("start", "end"))
        script.append(f"""(entmake (list '(0 . "ARC") '(8 . "{layer}") (cons 10 {p}) (cons 40 {radius}) (cons 50 {start}) (cons 51 {end})))""")
    for i, label in enumerate(layout["labels"]):
        p = _point(label["x"], label["y"])
        script.append(f"""(entmake (list '(0 . "TEXT") '(8 . "NOTES") '(7 . "ROOM_LABEL") (cons 10 {p}) (cons 11 {p}) '(40 . 110.0) '(72 . 1) '(73 . 2) (cons 1 (getenv "ROOM_NOTE_{i}"))))""")
    script.append('(setvar "CLAYER" "DIMS")')
    for dim in layout["dimensions"]:
        x, y, xx, yy = (dim[key] for key in ("x1", "y1", "x2", "y2"))
        dx, dy = xx - x, yy - y
        length = math.hypot(dx, dy)
        offset = dim["offset"]
        placement = _point((x+xx)/2 - dy * offset / length, (y+yy)/2 + dx * offset / length)
        script.append(f'(command "_.DIMALIGNED" {_point(x,y)} {_point(xx,yy)} {placement})')
    script += ['(setvar "CLAYER" "0")', '(command "_.ZOOM" "_Extents")',
               '(command "_.SAVEAS" "2018" (getenv "ROOM_DWG"))',
               '(setvar "OSMODE" previous-osmode)', '(setvar "FILEDIA" previous-filedia)', '_.QUIT']
    return script


# A new Core Console process opens the saved drawing and reads back model space.
READBACK = """
(setq f (open (getenv "ROOM_READBACK") "w"))
(defun field (k d) (cdr (assoc k d)))
(defun fmt (n) (rtos n 2 6))
(defun xy (p) (strcat (fmt (car p)) "|" (fmt (cadr p))))
(defun row (d / typ lay p q prefix) (setq typ (field 0 d) lay (field 8 d) prefix (strcat typ "|" lay "|")) (cond ((= typ "LINE") (strcat prefix (xy (field 10 d)) "|" (xy (field 11 d)))) ((= typ "ARC") (strcat prefix (xy (field 10 d)) "|" (fmt (field 40 d)) "|" (fmt (field 50 d)) "|" (fmt (field 51 d)))) ((= typ "DIMENSION") (strcat prefix (xy (field 13 d)) "|" (xy (field 14 d)) "|" (fmt (field 42 d)))) ((= typ "TEXT") (strcat prefix (xy (field 11 d)) "|" (itoa (orindex (field 1 d))))) (T typ)))
(defun orindex (s / i hit) (setq i 0 hit -1) (while (< i (atoi (getenv "ROOM_NOTE_COUNT"))) (if (= s (getenv (strcat "ROOM_NOTE_" (itoa i)))) (setq hit i)) (setq i (1+ i))) hit)
(write-line (strcat "UNITS|" (itoa (getvar "INSUNITS"))) f)
(setq s (ssget "_X" '((410 . "Model"))))
(if s (progn (setq i 0) (repeat (sslength s) (write-line (row (entget (ssname s i))) f) (setq i (1+ i)))))
(close f)
_.QUIT
"""


def _run(core, drawing, script, directory, env):
    result = subprocess.run([str(core), "/i", str(drawing), "/s", str(script), "/l", "zh-CN"],
                            cwd=directory, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=90)
    log = result.stdout.decode("utf-16le", errors="replace")
    if "Problem with setting up current profile" in log:
        raise RuntimeError("AutoCAD 无法读取当前用户配置。请使用安装 AutoCAD 的 Windows 账户启动工作台。")
    if result.returncode:
        raise RuntimeError(f"AutoCAD 核心控制台运行失败（{result.returncode}）。")
    return log


def _normalized(kind, layer, *values):
    return (kind, layer, *(round(float(value), 4) for value in values))


def _expected(layout):
    rows = []
    for x,y,xx,yy in layout.get("underlay",[]):
        rows.append(_normalized("SOLID","A-BASE-REF",x,y,xx,y,x,yy,xx,yy))
    for item in layout["lines"]:
        coords = [item[k] for k in ("x1","y1","x2","y2")]
        if item["layer"] in layout.get("stroke_widths",{}):
            rows.append(_normalized("LWPOLYLINE",item["layer"],*coords,layout["stroke_widths"][item["layer"]]))
        else:
            rows.append(_normalized("LINE", item["layer"], *coords))
    for item in layout["arcs"]:
        angles = [math.radians(item[k] % 360) for k in ("start", "end")]
        rows.append(_normalized("ARC", item["layer"], item["cx"], item["cy"], item["r"], *angles))
    for i, item in enumerate(layout["labels"]):
        rows.append(_normalized("TEXT", "NOTES", item["x"], item["y"], i))
    for item in layout["dimensions"]:
        x,y,xx,yy = (item[k] for k in ("x1", "y1", "x2", "y2"))
        rows.append(_normalized("DIMENSION", "DIMS", x,y,xx,yy,math.hypot(xx-x, yy-y)))
    return Counter(rows)


def verify_saved(core, drawing, layout, work, env):
    """Compare a real DWG against the expected native model-space entities."""
    report = Path(env["ROOM_READBACK"])
    report.unlink(missing_ok=True)
    verify = work / "verify.scr"
    solid_query = '((= typ "SOLID") (strcat prefix (xy (field 10 d)) "|" (xy (field 11 d)) "|" (xy (field 12 d)) "|" (xy (field 13 d)))) '
    stroke_query = '((= typ "LWPOLYLINE") (strcat prefix (xy (field 10 d)) "|" (xy (field 10 (cdr (member (assoc 10 d) d)))) "|" (fmt (field 43 d)))) '
    readback = READBACK.replace('(cond ((= typ "LINE")', '(cond ' + solid_query + stroke_query + '((= typ "LINE")')
    verify.write_text(readback.strip()+"\n", encoding="ascii")
    _run(core, drawing, verify, work, env)
    if not report.is_file():
        raise RuntimeError("AutoCAD 重开图纸后没有返回校验结果。")
    rows = report.read_text(encoding="ascii").splitlines()
    if not rows or rows[0] != "UNITS|4":
        raise RuntimeError("DWG 重开后读到的单位与毫米设置不符。")
    actual = Counter(_normalized(*line.split("|")) for line in rows[1:])
    expected = _expected(layout)
    if actual != expected:
        raise RuntimeError(f"重开校验发现实体差异：缺少 {sum((expected-actual).values())} 个，多出 {sum((actual-expected).values())} 个。")
    return rows, actual


def generate_dwg(layout, outdir):
    """Publish room.dwg only after a second AutoCAD process confirms its contents."""
    core, template = engine_paths()
    directory = Path(outdir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "room.dwg"
    if target.exists():
        raise FileExistsError("该版本的 DWG 已存在。")
    # An Autodesk helper can briefly hold the now-empty scratch directory on Windows.
    with tempfile.TemporaryDirectory(prefix="cad-", dir=directory, ignore_cleanup_errors=True) as scratch:
        work = Path(scratch)
        seed = work / "seed.dwt"
        shutil.copyfile(template, seed)
        drawing = work / "room.dwg"
        report = work / "readback.tsv"
        env = dict(os.environ, ROOM_DWG=str(drawing), ROOM_READBACK=str(report),
                   ROOM_NOTE_COUNT=str(len(layout["labels"])))
        env.update({f"ROOM_NOTE_{i}": item["text"] for i, item in enumerate(layout["labels"])})
        build = work / "build.scr"
        build.write_text("\n".join(_create_script(layout))+"\n", encoding="ascii")
        _run(core, seed, build, work, env)
        if not drawing.is_file():
            raise RuntimeError("AutoCAD 未能保存 2018 格式的 DWG。")
        with drawing.open("rb") as saved:
            if saved.read(6) != b"AC1032":
                raise RuntimeError("AutoCAD 未能保存 2018 格式的 DWG。")
        rows, actual = verify_saved(core, drawing, layout, work, env)
        verified_digest = hashlib.sha256(drawing.read_bytes()).hexdigest()
        drawing.rename(target)
    return {"dwg": "room.dwg", "verified": True, "engine": "AutoCAD 2025", "units": "mm",
            "entityCount": sum(actual.values()), "verified_sha256": verified_digest,
            "measurements": [float(line.split("|")[-1]) for line in rows if line.startswith("DIMENSION|")],
            "validation": "AutoCAD 已重开 DWG 并核对模型空间的单位、实体坐标、房间文字与尺寸标注。"}
