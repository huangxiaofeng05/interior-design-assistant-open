"""Build model context from the workbench's own Markdown knowledge base."""
import json
import re
from pathlib import Path


KNOWLEDGE_FILE = Path(__file__).with_name("室内设计助理知识库.md")

# Search vocabulary only. Dimensions, qualifications and course links stay in Markdown.
RELATED_TERMS = (
    ("衣柜", "衣橱", "衣帽间", "柜门分扇", "wardrobe", "closet"),
    ("柜体", "定制柜", "木作"),
    ("鞋柜", "玄关柜"), ("通行", "通道", "走道", "过道", "动线"),
    ("室内门", "门洞", "房门", "卧室门", "门扇"),
    ("坐便器", "马桶"), ("洗面台", "洗手台", "台盆"), ("卫生间", "洗浴", "卫浴"),
    ("天花", "吊顶"), ("墙面饰件", "踢脚线", "踢脚板", "挂镜线"),
    ("地面铺贴", "铺砖"), ("拆除", "拆墙", "拆改"), ("梳妆台", "化妆台"),
)


def _section(document, heading):
    match = re.search(rf"^{re.escape(heading)}[^\n]*\n", document, re.MULTILINE)
    if not match:
        raise ValueError(f"室内设计助理知识库缺少章节：{heading}")
    depth = len(heading.split(" ", 1)[0])
    return re.split(rf"^#{{1,{depth}}} ", document[match.end():], maxsplit=1,
                    flags=re.MULTILINE)[0].strip()


def knowledge_context(action, project, sources):
    try:
        document = KNOWLEDGE_FILE.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError("无法读取工作台目录中的室内设计助理知识库.md，请检查文件和 UTF-8 编码。") from exc

    contract = _section(document, "## 项目执行约定").split("### 项目记录示例", 1)[0].strip()
    dimensions = _section(document, "## 附录 A")
    drawings = _section(document, "### 四、逐图种绘制与验收")
    fields = [project.get("brief", ""), *(s.get("text_excerpt", "") for s in sources)]
    if action != "recognize":
        fields.extend(project.get(k) for k in ("recognition", "direction", "annotations"))
    if action in ("revise", "sketch"):
        fields.extend(project.get("feedback") or [])
        selected = next((o for o in project.get("options", []) if o.get("id") == project.get("selected_id")), {})
        fields.append(selected)
    query = json.dumps(fields, ensure_ascii=False).casefold()
    expanded = query + " " + " ".join(" ".join(group) for group in RELATED_TERMS
                                       if any(term in query for term in group))

    rows = []
    room_rows = []
    room_match = False
    for line in (drawings + "\n" + dimensions).splitlines():
        if line.startswith("#### "):
            rooms = re.split(r"[、与及]", line[5:].strip())
            room_match = any(len(room) >= 2 and room in query for room in rooms)
        if not line.startswith("|"):
            continue
        label = line.split("|", 2)[1].strip()
        if "[P" not in label and not re.match(r"\d{2} ", label):
            continue
        name = re.split(r" \[P|，P|（", label, maxsplit=1)[0]
        words = re.findall(r"[\u4e00-\u9fff]+", name)
        terms = {word[i:i+2] for word in words for i in range(len(word)-1)}
        terms.update(word for word in words if len(word) == 1)
        if any(term in expanded for term in terms):
            rows.append(line)
        elif room_match:
            room_rows.append(line)

    # Room-only requests use the room's table. A named object takes precedence.
    if not rows:
        rows = room_rows
    parts = ["《室内设计助理知识库》项目执行约定", contract]
    if rows:
        parts.extend(["本次命中的图种和尺寸条目（尺寸单位 mm）。采用时保留出处及待核条件。"
                      "案例用于初排，项目确认值优先。",
                      *rows])
    return "\n".join(parts) + "\n"
