import math
import unittest

import studio
from project_geometry import check_entrance


def normalized(x, y):
    return [(x+500)/4000, (3500-y)/4000]


def box(name, x, X, y, Y):
    return dict(id=name, name=name, points=[normalized(a,b) for a,b in [(x,y),(X,y),(X,Y),(x,Y)]])


def fixture():
    entry = dict(points=[normalized(x,y) for x,y in [(0,0),(1200,0),(-500,3050),(2600,3050)]],
                 thickness=40, target=1000, fixed=[box("柱",1200,1710,1550,2500)])
    option = dict(id="option", title="接待区", description="直线入口", prompt="接待区平面图",
                  entry=entry, zones=[box("接待区",-500,2600,0,3300)], furniture=[])
    annotations = studio.blank()
    annotations["calibration"] = dict(points=[[0,0],[1,0]],mm=4000)
    project = dict(base_id="base", files=[dict(id="base",width=800,height=800)],annotations=annotations)
    return project, option


class EntryClearance(unittest.TestCase):
    def test_swing_width_relocation_and_calibration(self):
        p, o = fixture()
        for x,y,swing,width,mm in [(750,450,"fail","fail",None),(380,1650,"pass","fail",820),
                                   (100,1650,"pass","pass",1100)]:
            o["furniture"]=[box("鞋柜",x-560,x,y,y+580)]
            door, route = check_entrance(p, studio.options([o])[0])
            self.assertEqual((door["status"],route["status"]),(swing,width))
            if mm is not None:
                self.assertAlmostEqual(route["width_mm"],mm)
                self.assertAlmostEqual(route["section_mm"],mm)
                self.assertEqual(len(route["points"]),2)
            else:
                self.assertIn("31°",door["detail"])
        o["entry"]["target"]=1100
        self.assertEqual(check_entrance(p,o)[1]["status"],"pass")
        o["entry"]["target"]=1101
        self.assertEqual(check_entrance(p,o)[1]["status"],"fail")
        p["annotations"]["calibration"]=None
        self.assertTrue(all(r["status"]=="review" and "width_mm" not in r for r in check_entrance(p,o)))

    def test_rotation_reflection_and_old_options(self):
        for reflected in (1,-1):
            p,o=fixture()
            o["furniture"]=[box("鞋柜",-180,380,1650,2230)]
            for obj in [o["entry"],*o["entry"]["fixed"],*o["furniture"]]:
                for pt in obj["points"]:
                    x,y=pt[0]-.5,pt[1]-.5
                    a=.19
                    pt[:]=[.5+reflected*(x*math.cos(a)-y*math.sin(a)),.5+x*math.sin(a)+y*math.cos(a)]
            self.assertAlmostEqual(check_entrance(p,o)[1]["width_mm"],820)
        del o["entry"]
        self.assertTrue(all(r["status"]=="review" for r in check_entrance(p,o)))

    def test_staggered_obstacles_and_unsupported_shapes(self):
        p,o=fixture()
        o["furniture"]=[box("鞋柜",-180,380,1350,1500)]
        o["entry"]["fixed"]=[box("柱",950,1710,1950,2500)]
        route=check_entrance(p,o)[1]
        self.assertAlmostEqual(route["width_mm"],570)
        self.assertGreater(route["section_mm"],route["width_mm"])
        o["furniture"][0]["points"].pop()
        self.assertEqual([r["status"] for r in check_entrance(p,o)],["review","fail"])
        o["entry"]["fixed"]=[]
        self.assertTrue(all(r["status"]=="review" for r in check_entrance(p,o)))
