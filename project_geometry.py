"""Build a registered concept plan from project evidence and the chosen option."""
from functools import lru_cache
from itertools import groupby
import json
import math
import os
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from PIL import Image, ImageOps, ImageStat
from cad_worker import generate_dwg
from entry_clearance import entry_checks


STANDARDS = Path(os.environ.get("INTERIOR_STANDARDS", Path(__file__).parent / "制图标准"))
DRAWING_SKILL = Path.home() / ".codex/skills/pingmiansheji-1/references/drawing-knowledge"
EPS = 1e-10
CATEGORIES = {"zones": "功能区", "routes": "人流动线", "outlines": "现状轮廓", "furniture": "家具"}
LAYER = {"zones": "A-PLAN-ZONE", "routes": "A-PLAN-ROUTE",
         "outlines": "A-EXIST-OUTLINE", "furniture": "A-FURN"}


def _sources():
    return [(STANDARDS / "GBT 50001-2017 房屋建筑制图统一标准.pdf", "尺寸与单位，§11"),
            (STANDARDS / "JGJ／T 244-2011 房屋建筑室内装饰装修制图标准.pdf", "尺寸标注位置，§3.10.3–4"),
            (DRAWING_SKILL / "common-rules.md", "DIM-01 / DIM-02 尺寸基准与实长"),
            (STANDARDS / "毕设平面图问题与修改记录.md", "案例 C 旧洞边残线、案例 D 家具与通行复核")]


@lru_cache(maxsize=16)
def _source_evidence(path, modified):
    if path.suffix == ".pdf":
        from pypdf import PdfReader
        index = 51 if "50001" in path.name else 23
        with path.open("rb") as stream:
            pdf = PdfReader(stream)
            page = pdf.pages[min(len(pdf.pages)-1,index)]
            # Some local standard pages are scanned, so retain the actual page
            # location even if it contains no searchable text.
            sample = " ".join((page.extract_text() or "").split())[:75]
            return (f"PDF 第 {index+1} 页" + (" · "+sample if sample else "（扫描页，条文需人工核对）"),bool(sample))
    lines=path.read_text(encoding="utf-8-sig").splitlines()
    pattern="DIM-01" if "common" in path.name else "### 案例 D"
    match=next((line for line in lines if pattern in line),"")
    if pattern=="### 案例 D":
        match=" ".join(l.lstrip("* ") for l in lines if l.startswith("修订30封窗后") or "不是无障碍通道宽度" in l)
    return match.strip("| #")[:130],bool(match)


def _rule_rows():
    rows=[]
    for file, topic in _sources():
        try:
            evidence,searchable=_source_evidence(file,file.stat().st_mtime_ns)
            detail=f"{file.name} · {topic} · {evidence}"
            status="pass" if searchable else "review"
        except (ValueError, OSError, ImportError, RuntimeError, IndexError):
            detail=f"{file.name} · 本机未能读取，请核对适用版本。"; status="review"
        rows.append({"name":"来源检索 · "+topic,"status":status,"detail":detail})
    return rows


def _base(project):
    return next((f for f in project.get("files",[]) if f["id"]==project.get("base_id")), {})


def _features(project):
    notes=project.get("annotations") or {}
    selected=next((v for v in project.get("options",[]) if v.get("id")==project.get("selected_id")),None)
    if selected is None:
        raise ValueError("请先确认要绘制的方案。")
    return {k:selected.get(k,notes.get(k,[])) if k!="outlines" else notes.get(k,[]) for k in CATEGORIES}


def _point(value):
    if (not isinstance(value,(list,tuple)) or len(value)!=2 or
        any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1 for n in value)):
        raise ValueError("标注坐标必须位于底图范围内。")
    return tuple(value)


def _cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def _on(a,b,p):
    return abs(_cross(a,b,p))<=EPS and all(min(a[i],b[i])-EPS<=p[i]<=max(a[i],b[i])+EPS for i in (0,1))


def _intersection(a,b,c,d):
    ab,ba,cd,dc=_cross(a,b,c),_cross(a,b,d),_cross(c,d,a),_cross(c,d,b)
    return ab*ba < -EPS and cd*dc < -EPS or _on(a,b,c) or _on(a,b,d) or _on(c,d,a) or _on(c,d,b)


def _inside(p,poly):
    edges=list(zip(poly,poly[1:]+poly[:1]))
    if any(_on(a,b,p) for a,b in edges):
        return True
    x,y=p
    return sum((a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0] for a,b in edges)%2==1


def _overlap(first,second):
    bounds=lambda poly: (min(p[0] for p in poly),min(p[1] for p in poly),
                         max(p[0] for p in poly),max(p[1] for p in poly))
    a=bounds(first);b=bounds(second)
    if a[2]<=b[0] or b[2]<=a[0] or a[3]<=b[1] or b[3]<=a[1]:return False
    e1=list(zip(first,first[1:]+first[:1]));e2=list(zip(second,second[1:]+second[:1]))
    if any(_cross(a,b,c)*_cross(a,b,d)<-EPS and _cross(c,d,a)*_cross(c,d,b)<-EPS
           for a,b in e1 for c,d in e2):return True
    def strictly_inside(p,poly,edges):
        return not any(_on(a,b,p) for a,b in edges) and _inside(p,poly)
    return (any(strictly_inside(p,second,e2) for p in first+[_label_pos(first)]) or
            any(strictly_inside(p,first,e1) for p in second+[_label_pos(second)]))


def _path(item,kind):
    if not isinstance(item,dict): raise ValueError("标注格式无效。")
    name=item.get("name")
    if not isinstance(name,str) or not name.strip() or len(name)>100 or any(ord(c)<32 for c in name):
        raise ValueError("标注名称需为 1 至 100 个可显示字符。")
    raw=item.get("points")
    if not isinstance(raw,list) or not 2<=len(raw)<=200: raise ValueError(name+" 的顶点数量无效。")
    pts=[_point(v) for v in raw]
    closed=kind!="routes"
    if closed and pts[0]==pts[-1]: pts.pop()
    edges=list(zip(pts,pts[1:]+(pts[:1] if closed else [])))
    if (closed and len(pts)<3) or any(math.dist(a,b)<1e-6 for a,b in edges): raise ValueError(name+" 含重复点或无法闭合。")
    if closed:
        area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in edges))/2
        if area<1e-8: raise ValueError(name+" 的圈画面积为零。")
        for i,(a,b) in enumerate(edges):
            for j in range(i+2,len(edges)):
                if i==0 and j==len(edges)-1: continue
                if _intersection(a,b,*edges[j]): raise ValueError(name+" 的边界自相交，请重新圈画。")
    return pts


def _calibration(project):
    base=_base(project)
    dims=(base.get("width"),base.get("height"))
    if any(type(v) not in (int,float) or not 0<v<=100000 for v in dims):
        raise ValueError("底图预览缺少可靠的像素宽高。")
    w,h=dims
    c=project.get("annotations",{}).get("calibration") or {}
    if not isinstance(c,dict) or not isinstance(c.get("points"),list) or len(c["points"])!=2: raise ValueError("请在底图标出两个尺寸端点并输入已知长度。")
    a,b=map(_point,c["points"]);mm=c.get("mm")
    px=math.hypot((a[0]-b[0])*w,(a[1]-b[1])*h)
    if type(mm) not in (int,float) or not math.isfinite(mm) or not 1<=mm<=1_000_000 or px<1:
        raise ValueError("参照点至少相隔一个像素，长度需在 1 至 1,000,000 毫米之间。")
    scale=mm/px
    if max(w,h)*scale>5_000_000: raise ValueError("底图换算尺寸异常，请复核校准端点和毫米值。")
    return a,b,mm,w*scale,h*scale


def _previewfile(project):
    base=_base(project)
    filename=base.get("preview_path") or base.get("local_path")
    if not filename or not Path(filename).is_file(): raise ValueError("未找到这一版底图的本地预览。")
    return Path(filename)


def check_entrance(project, option):
    try:
        calibration = _calibration(project)[-2:]
    except (ValueError, TypeError, KeyError):
        calibration = None
    return entry_checks(option.get("entry"), option.get("furniture", []), calibration)


def check_project(project):
    rows=[]
    def check(name,func):
        try: detail=func();status="pass"
        except (ValueError,TypeError,KeyError,OSError) as ex: detail=str(ex);status="fail"
        rows.append(dict(name=name,status=status,detail=detail))
    def verify_base():
        path=_previewfile(project)
        with Image.open(path) as img:
            w,h=img.size; f=_base(project)
            if w!=f.get("width") or h!=f.get("height"): raise ValueError("底图预览尺寸已改变，需重新确认圈画。")
        return f"{f['name']}，{w} × {h} px；现状、分区和动线共用此底图坐标。"
    check("底图版本与坐标",verify_base)
    def dimension():
        _,_,mm,w,h=_calibration(project)
        return f"校准段 {mm:g} mm；图幅换算为 {w:.1f} × {h:.1f} mm，模型单位为毫米。"
    check("实长校准",dimension)
    def geometry():
        features=_features(project)
        if any(not isinstance(g,list) or len(g)>100 for g in features.values()): raise ValueError("单类对象最多 100 个。")
        if not features["zones"]: raise ValueError("当前方案缺少可定位的功能区。")
        paths={k:[_path(item,k) for item in group] for k,group in features.items()}
        for poly in paths["zones"]+paths["furniture"]:
            if paths["outlines"] and not any(all(_inside(p,o) for p in poly) for o in paths["outlines"]):
                raise ValueError("存在超出已描现状轮廓的分区或家具，请沿底图修订。")
        return "、".join(f"{len(v)} 个{CATEGORIES[k]}" for k,v in features.items())+"。边界及顶点检查通过。"
    check("功能与方案几何",geometry)
    if rows[-1]["status"]=="pass":
        furniture=_features(project)["furniture"]
        shapes=[_path(item,"furniture") for item in furniture]
        overlap=next(((furniture[i]["name"],furniture[j]["name"]) for i,p in enumerate(shapes)
                      for j in range(i+1,len(shapes)) if _overlap(p,shapes[j])),None)
        if furniture:
            rows.append(dict(name="家具实际外廓",status="review" if overlap else "pass",
                       detail="图上投影重叠，请核实组合或层高关系："+"/".join(overlap) if overlap else
                       f"已核对 {len(shapes)} 个家具外廓，未发现家具之间的平面重叠。"))
    option = next((o for o in project.get("options", []) if o.get("id") == project.get("selected_id")), {})
    rows.extend(check_entrance(project, option))
    rows.extend(_rule_rows())
    rows.append(dict(name="通行与现场复核",status="review",detail="图种为功能布置方案图。由设计者核对底图变形、门窗与现场固定物、家具净距和操作空间；本图采用单段尺寸校准。"))
    return rows


def _base_rectangles(file):
    # Merge adjacent horizontal ink runs into one face when their bounds agree.
    # Keep reference density bounded for photographs, scans and large PDF pages.
    with Image.open(file) as original:
        img=original.convert("RGBA")
        sheet=Image.new("RGBA",img.size,"white");sheet.alpha_composite(img);gray=ImageOps.grayscale(sheet)
        if ImageStat.Stat(gray.resize((48,48))).median[0]<120: gray=ImageOps.invert(gray)
    limit=980
    while True:
        im=gray.copy();im.thumbnail((limit,limit),Image.Resampling.LANCZOS)
        w,h=im.size;data=im.point(lambda v:255 if v<190 else 0).tobytes()
        open_runs={};rects=[]
        for y in range(h):
            active={};x=0
            for filled,group in groupby(data[y*w:(y+1)*w]):
                count=sum(1 for _ in group)
                if filled: active[(x,x+count)]=open_runs.pop((x,x+count),y)
                x+=count
            rects.extend((a,start,b,y) for (a,b),start in open_runs.items())
            open_runs=active
        rects.extend((a,start,b,h) for (a,b),start in open_runs.items())
        if len(rects)<=4200 or limit<220: return [(x/w,y/h,xx/w,yy/h) for x,y,xx,yy in rects],w,h
        limit=int(limit*.75)


def _label_pos(poly):
    # Midpoint of the longest horizontal slice inside even a concave polygon.
    ys=sorted(set(y for _,y in poly));edges=list(zip(poly,poly[1:]+poly[:1]));best=None
    for low,high in zip(ys,ys[1:]):
        y=(low+high)*.5
        xs=sorted(a[0]+(b[0]-a[0])*(y-a[1])/(b[1]-a[1]) for a,b in edges if (a[1]>y)!=(b[1]>y))
        for l,r in zip(xs[::2],xs[1::2]):
            score=(r-l)*(high-low)
            if best is None or score>best[0]: best=(score,(l+r)*.5,y)
    return best[1:]


def draw_project(project,directory):
    directory=Path(directory);rows=check_project(project)
    errors=[r["detail"] for r in rows if r["status"]=="fail"]
    if errors: raise ValueError("；".join(errors))
    a,b,mm,w,h=_calibration(project); groups=_features(project)
    def model(p):return round((p[0]-a[0])*w,3),round((a[1]-p[1])*h,3)
    pen=round(max(3,min(50,max(w,h)*.0015)),3)
    layout={"lines":[],"arcs":[],"labels":[],"dimensions":[],"underlay":[],
            "stroke_widths":{LAYER[k]:round(pen*factor,3) for k,factor in
                             (("outlines",.7),("zones",1),("routes",1.3),("furniture",.75))}}
    def line(p,q,layer):
        layout["lines"].append(dict(x1=p[0],y1=p[1],x2=q[0],y2=q[1],layer=layer))
    source=_previewfile(project);background,bw,bh=_base_rectangles(source)
    with Image.open(source) as src:
        guide=ImageOps.grayscale(src).resize((700, max(16, min(1000,round(700*h/w)))))
    dark=ImageStat.Stat(guide).median[0]<120
    writing=[]
    planned_edges=[]
    for kind,items in groups.items():
        for item in items:
            vertices=[model(p) for p in _path(item,kind)]
            planned_edges.extend(zip(vertices,vertices[1:]+(vertices[:1] if kind!="routes" else [])))
    def label_position(poly,ideal,text,kind):
        # Look for space near the preferred point, clear of original printed
        # lines, door swings and names. Keep area labels inside their polygon.
        iw,ih=guide.size
        halfw=max(190,60*len(text));halfh=86
        if kind=="routes":
            candidates=[(ideal[0]+dx*halfw,ideal[1]+dy*halfh) for dx in (0,-1,1,-2,2) for dy in (2,-2,4,-4,7)]
        else:
            xs,ys=zip(*poly);xmin,xmax=min(xs),max(xs);ymin,ymax=min(ys),max(ys)
            candidates=[ideal]+[(xmin+(xmax-xmin)*i/8,ymin+(ymax-ymin)*j/8)
                                 for i in range(1,8) for j in range(1,8)]
        def rank(p):
            x,y=p;left,bottom,right,top=x-halfw,y-halfh,x+halfw,y+halfh
            corners=[(left,bottom),(left,top),(right,bottom),(right,top)]
            outside=(kind!="routes" and not all(_inside(c,poly) for c in corners))
            collides=any(left<r and right>l and bottom<t and top>b for l,b,r,t in writing)
            border=list(zip(corners,corners[1:]+corners[:1]))
            crossing=any(min(p[0],q[0])<=right and max(p[0],q[0])>=left and min(p[1],q[1])<=top and
                         max(p[1],q[1])>=bottom and
                         (left<=p[0]<=right and bottom<=p[1]<=top or any(_intersection(p,q,s,t) for s,t in border))
                         for p,q in planned_edges)
            rx=lambda v: round((v/w+a[0])*iw)
            ry=lambda v: round((a[1]-v/h)*ih)
            x0,y0,x1,y1=rx(left),ry(top),rx(right),ry(bottom)
            x0=max(0,min(iw-1,x0));y0=max(0,min(ih-1,y0))
            box=guide.crop((x0,y0,min(iw,max(x1,x0+1)),min(ih,max(y1,y0+1))))
            hist=box.histogram(); ink=sum(hist[130:] if dark else hist[:130])/(box.width*box.height)
            return (outside,collides,crossing,ink*20 + math.dist(p,ideal)/max(w,h))
        x,y=min(candidates,key=rank);writing.append((x-halfw,y-halfh,x+halfw,y+halfh));return x,y
    for x,y,xx,yy in background:
        layout["underlay"].append((*model([x,yy]),*model([xx,y])))
    for k,items in groups.items():
        for i,item in enumerate(items,1):
            pts=[model(pt) for pt in _path(item,k)];closed=k!="routes"
            for p,q in zip(pts,pts[1:]+(pts[:1] if closed else [])):line(p,q,LAYER[k])
            if k=="outlines":
                # Leave the original survey's central room label and area legible.
                x,y=model((.5,1));y-=max(240,h*.03)*(i+1)
            elif closed:x,y=_label_pos(pts)
            else:
                p,q=pts[-2:];x,y=pts[0];angle=math.atan2(q[1]-p[1],q[0]-p[0]);length=min(math.dist(p,q)*.25,max(w,h)*.012)
                for offset in (-.45,.45):line(q,(round(q[0]-length*math.cos(angle+offset),3),round(q[1]-length*math.sin(angle+offset),3)),LAYER[k])
            code={"zones":"Z","routes":"R","outlines":"E","furniture":"F"}[k]
            caption=f"{code}{i:02d} {item['name']}"
            if k!="outlines": x,y=label_position(pts,(x,y),caption,k)
            layout["labels"].append(dict(x=round(x,3),y=round(y,3),text=caption))
    p,q=model(a),model(b)
    layout["dimensions"].append(dict(x1=p[0],y1=p[1],x2=q[0],y2=q[1],offset=max(120,mm*.04)))
    tx,ty=model((.5,1))
    option=next(v for v in project["options"] if v["id"]==project["selected_id"])
    title=" ".join(str(option.get("title","设计方案")).split())[:60]
    layout["labels"].append(dict(x=tx,y=round(ty-max(240,h*.03),3),text=f"{title} | 功能布置方案图 | mm"))
    result=generate_dwg(layout,directory)
    original=Path(_base(project).get("local_path") or source)
    has_cad=original.is_file() and original.suffix.lower() in {".dwg",".dxf"}
    result.update(drawing_type="功能分区、家具及动线方案图",checked_rules=rows,
                  reference=f"现状按 {bw} × {bh} 采样生成单色参考层。独立设计图层内可编辑分区、动线和家具。交付包附所用底图预览。"
                            + ("原始可编辑 CAD 随包保存于 source 文件夹。" if has_cad else ""),
                  design_objects={k:len(v) for k,v in groups.items()})
    (directory/"review.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    with ZipFile(directory/"room.zip","w",ZIP_DEFLATED) as pack:
        pack.write(directory/"room.dwg","room.dwg");pack.write(directory/"review.json","review.json")
        pack.write(source,"base-preview"+source.suffix.lower())
        if has_cad:
            pack.write(original,"source/original"+original.suffix.lower())
        pack.writestr("layout.json",json.dumps({"selected":option,"annotations":project["annotations"]},ensure_ascii=False,indent=2))
    return result
