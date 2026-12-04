"""Single-room plan geometry shared by the drawing preview and the DWG writer."""

LIMITS = {"length": (3600, 12000), "width": (2800, 10000), "door_width": (700, 1200)}
DEFAULT_PARAMS = {"length": 6000, "width": 4000, "door_width": 900, "furniture": True}
FIELD_NAMES = {"length": "房间净长", "width": "房间净宽", "door_width": "门洞宽度"}
WALL_THICKNESS = 200


def make_layout(params):
    """Coordinates in mm, x east and y north. Dim offset follows the left normal."""
    if not isinstance(params, dict):
        raise ValueError("房间参数必须为对象。")
    extra = set(params) - DEFAULT_PARAMS.keys()
    if extra:
        raise ValueError("包含未知的房间参数。")
    settings = DEFAULT_PARAMS | params
    for name, (low, high) in LIMITS.items():
        value = settings[name]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{FIELD_NAMES[name]}需为 {low} 至 {high} 毫米之间的整数。")
    if type(settings["furniture"]) is not bool:
        raise ValueError("家具开关必须为布尔值。")

    length = settings["length"]
    width = settings["width"]
    opening = settings["door_width"]
    hinge = 450
    jamb = hinge + opening
    t = WALL_THICKNESS
    walls = [
        {"x": -t, "y": -t, "w": hinge + t, "h": t},
        {"x": jamb, "y": -t, "w": length + t - jamb, "h": t},
        {"x": -t, "y": 0, "w": t, "h": width},
        {"x": length, "y": 0, "w": t, "h": width},
        {"x": -t, "y": width, "w": length + t * 2, "h": t},
    ]
    lines = []
    arcs = []
    furnishings = []

    def path(layer, points):
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            lines.append(dict(layer=layer, x1=x1, y1=y1, x2=x2, y2=y2))

    def rectangle(layer, x, y, w, h):
        path(layer, [(x, y), (x+w, y), (x+w, y+h), (x, y+h), (x, y)])

    # Draw the wall perimeter as one loop. No seam lines or sill cross the opening.
    path("WALL", [
        (hinge, 0), (0, 0), (0, width), (length, width), (length, 0),
        (jamb, 0), (jamb, -t), (length+t, -t), (length+t, width+t),
        (-t, width+t), (-t, -t), (hinge, -t), (hinge, 0),
    ])
    rectangle("DOOR", hinge, 0, 35, opening)
    arcs.append(dict(layer="DOOR", cx=hinge, cy=0, r=opening, start=0, end=90))

    def furniture(kind, x, y, w, h):
        furnishings.append(dict(kind=kind, x=x, y=y, w=w, h=h))
        rectangle("FURNITURE", x, y, w, h)

    if settings["furniture"]:
        # A sofa and coffee table form a seating group on the north side.
        sofa_w = 2100
        sofa_x = max(200, round(length * 0.38) - sofa_w // 2)
        sofa_y = width - 900
        furniture("sofa", sofa_x, sofa_y, sofa_w, 800)
        for arm_x in (sofa_x+100, sofa_x+sofa_w-100):
            path("FURNITURE", [(arm_x, sofa_y), (arm_x, sofa_y+800)])
        path("FURNITURE", [(sofa_x+100, sofa_y+640), (sofa_x+sofa_w-100, sofa_y+640)])
        for cushion in (1, 2):
            x = sofa_x + 100 + round((sofa_w-200)*cushion/3)
            path("FURNITURE", [(x, sofa_y), (x, sofa_y+640)])

        table_x = max(jamb+150, sofa_x+(sofa_w-1000)//2)
        table_y = sofa_y-820
        furniture("coffee_table", table_x, table_y, 1000, 450)

        shelf_x = length-400
        shelf_y = width-1750
        furniture("shelf", shelf_x, shelf_y, 350, 1450)
        for offset in (360, 725, 1090):
            path("FURNITURE", [(shelf_x, shelf_y+offset), (shelf_x+350, shelf_y+offset)])

    dimensions = [
        dict(x1=0, y1=0, x2=length, y2=0, offset=-620),
        dict(x1=0, y1=0, x2=0, y2=width, offset=620),
    ]
    labels = [dict(x=round(length*0.61), y=round(width*0.20), text="起居室")]
    return dict(params=settings, lines=lines, arcs=arcs, dimensions=dimensions,
                labels=labels, area=round(length*width/1_000_000, 6),
                walls=walls, furnishings=furnishings)
