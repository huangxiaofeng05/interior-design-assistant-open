"""The opening is a gap in both faces; rejected edits leave the last verified revision intact."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import studio
from partition_detail import construction_card, make_detail


class PartitionDetail(unittest.TestCase):
    def setUp(self):
        self.card = construction_card()
        self.spec = {k:v for k,v in self.card.items() if k not in ("id","revision")}

    def test_plan_gap_moves_and_dimensions_keep_the_same_basis(self):
        for offset in (800, 1000):
            layout = make_detail(dict(self.spec, offset=offset))
            for y in (-60,60):
                spans = sorted(tuple(sorted((e["x1"], e["x2"]))) for e in layout["lines"]
                               if e["y1"] == e["y2"] == y)
                self.assertEqual(spans, [(0,offset),(offset+900,4200)])
            self.assertEqual(len(layout["dimensions"]), 6)
            d = layout["dimensions"][1]
            self.assertEqual((d["x1"],d["x2"]), (offset, offset+900))

    def test_bad_revision_or_geometry_keeps_previous_result(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(studio, "STORE", Path(tmp)):
            project = studio.new_project({"name":"直墙校验"}, "test-owner")
            project["partition"] = {"dwg":"previous", "spec":self.spec}
            studio.persist(project)
            rev = project["rev"]
            executor = Mock()
            for delta,version,msg in [
                ({"offset":3500},self.card["revision"],"4400 mm"),
                ({"opening_height":2800},self.card["revision"],"洞高"),
                ({"thickness":False},self.card["revision"],"thickness"),
                ({"source":""},self.card["revision"],"依据"),
                ({}, "old-card", "构造卡已变更")]:
                with self.assertRaisesRegex(ValueError,msg):
                    studio.start_task(project,{"action":"partition","card_revision":version,
                                               "spec":dict(self.spec,**delta)}, executor)
                self.assertEqual(studio.load(project["id"])["partition"]["dwg"], "previous")
                self.assertEqual(project["rev"], rev)
            executor.submit.assert_not_called()
