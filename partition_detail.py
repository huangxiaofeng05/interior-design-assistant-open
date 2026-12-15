"""Local-coordinate W01 / D01 detail, drawn from a versioned construction card."""
import json
import re
from pathlib import Path

from cad_worker import generate_dwg


def construction_card():
    book = Path(__file__).with_name("室内设计助理知识库.md")
    match = re.search(r"^```partition-card\n(.+?)\n```$", book.read_text(encoding="utf-8-sig"),
                      re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError("知识库缺少直墙单洞构造卡。")
    return json.loads(match[1])


def validate(spec):
    if not isinstance(spec, dict):
        raise ValueError("请提供 W01 直墙及 D01 门洞参数。")
    fields = ("length", "thickness", "height", "offset", "opening_width", "opening_height")
    if set(spec) != set(fields) | {"source"}:
        raise ValueError("W01 参数需包含墙长、墙厚、墙高、洞口定位、洞宽、洞高及依据。")
    for field in fields:
        if type(spec[field]) is not int or not 0 < spec[field] < 100000:
            raise ValueError(f"W01/D01 字段 {field} 须为 1 至 99999 的整数毫米。")
    if not isinstance(spec["source"], str) or not spec["source"].strip() or len(spec["source"]) > 240:
        raise ValueError("请注明采用依据、图号或演示卡版本（最多 240 字）。")
    end = spec["offset"] + spec["opening_width"]
    if end >= spec["length"]:
        raise ValueError(f"W01/D01 洞口越界或无端墙：偏移 {spec['offset']} + 洞宽 {spec['opening_width']}"
                         f" = {end} mm，须小于墙长 {spec['length']} mm。")
    if spec["opening_height"] >= spec["height"]:
        raise ValueError("W01/D01 洞高须小于墙高，以保留洞口上方墙段。")


def make_detail(spec):
    validate(spec)
    length, thickness, height = (spec[k] for k in ("length", "thickness", "height"))
    left, width, opening_height = (spec[k] for k in ("offset", "opening_width", "opening_height"))
    right = left + width
    top = thickness / 2
    # Plan uses wall centreline y=0. Elevation has a separate model-space origin.
    floor = -top - 1250 - height
    lines = []
    def outline(points):
        for (x1,y1), (x2,y2) in zip(points, points[1:] + points[:1]):
            lines.append(dict(layer="WALL", x1=x1, y1=y1, x2=x2, y2=y2))
    for start, end in ((0,left), (right,length)):
        outline([(start,-top),(end,-top),(end,top),(start,top)])
    outline([(0,floor),(left,floor),(left,floor+opening_height),(right,floor+opening_height),
             (right,floor),(length,floor),(length,floor+height),(0,floor+height)])
    def dim(x1,y1,x2,y2,offset):
        return dict(x1=x1,y1=y1,x2=x2,y2=y2,offset=offset)
    return dict(lines=lines, arcs=[], dimensions=[
        dim(0,top,left,top,230), dim(left,top,right,top,230), dim(0,top,length,top,520),
        dim(length,-top,length,top,-250), dim(0,floor,0,floor+height,320),
        dim(right,floor,right,floor+opening_height,-220)],
        labels=[dict(x=length/2,y=top+840,text="W01 / D01   隔墙平面   mm"),
                dict(x=length/2,y=floor+height+350,text="W01 / D01   洞口立面"),
                dict(x=length/2,y=floor-320,text="几何校核图 · 墙厚按两完成面 · 门扇及连接节点另详")])


def draw_detail(spec, directory, card):
    layout = make_detail(spec)
    result = generate_dwg(layout, directory)
    evidence = dict(card=card, adopted=spec, wall_id="W01", opening_id="D01",
                    scope="局部平面及洞口立面；墙轴左端为局部原点；未校核结构及耐火性能",
                    verification=result)
    (Path(directory) / "detail.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2),
                                                 encoding="utf-8")
    return evidence
