"""Whole-page archetype detection, planning and validation tests."""
from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
import tempfile
from pathlib import Path
from unittest.mock import patch

import server
from qet_layout import detect_archetype, plan_folio, render_svg, review_plan
from qet_semantic import extract_project
from qet_xml.model import ElementDefinition, QetProject


def part(path: str, names: list[str]) -> ElementDefinition:
    root = ET.Element("definition", {"width": "80", "height": "60"})
    terminals = ET.SubElement(root, "terminals")
    for index, name in enumerate(names):
        ET.SubElement(terminals, "terminal", {
            "uuid": f"{{t{index}}}", "name": name,
            "x": str(index * 10), "y": "0", "orientation": "n",
        })
    return ElementDefinition(path, root)


class LayoutPlanning(unittest.TestCase):
    def test_power_page_is_detected_and_every_device_is_placed(self):
        project = QetProject.new("power")
        diagram = project.diagram()
        diagram.attrs["title"] = "总电入柜"
        breaker = part("import/circuit_breakers/disjonct.elmt", ["1", "2"])
        lamp = part("import/signaling/lampe.elmt", ["1", "2"])
        diagram.place_element(breaker, 20, 20, "-QA1")
        diagram.place_element(lamp, 80, 20, "-H1")
        model = extract_project(project)

        plan = plan_folio(model, 0)
        result = review_plan(plan)

        self.assertEqual(plan.archetype, "power")
        self.assertEqual(len(plan.placements), 2)
        self.assertTrue(result["summary"]["passed"], result["findings"])

    def test_terminal_page_uses_strip_archetype(self):
        project = QetProject.new("terminal")
        diagram = project.diagram()
        terminal = part("import/terminals/borne.elmt", ["1", "2"])
        for number in range(20):
            diagram.place_element(terminal, number * 20, 50, f"-X1:{number+1}")
        model = extract_project(project)

        plan = plan_folio(model, 0)

        self.assertEqual(detect_archetype(model, 0), "terminal")
        self.assertEqual(plan.archetype, "terminal")
        self.assertEqual(len(plan.placements), 20)
        self.assertTrue(review_plan(plan)["summary"]["passed"])

    def test_plc_channels_get_unique_ordered_vertical_lanes(self):
        project = QetProject.new("plc")
        diagram = project.diagram()
        diagram.attrs["title"] = "输入模块（A2）"
        module = part(
            "import/plc/input_output/module.elmt",
            ["I0.2", "I0.0", "I0.1"],
        )
        diagram.place_element(module, 100, 100, "-A2")
        model = extract_project(project)

        plan = plan_folio(model, 0)
        result = review_plan(plan)

        self.assertEqual(plan.archetype, "plc_io")
        self.assertEqual(len(plan.port_lanes), 3)
        self.assertEqual(
            [item.order for item in plan.port_lanes], [0, 1, 2])
        self.assertEqual(len({item.x for item in plan.port_lanes}), 3)
        self.assertTrue(result["summary"]["passed"], result["findings"])

    def test_plan_rejects_unknown_archetype(self):
        project = QetProject.new("generic")
        model = extract_project(project)
        with self.assertRaises(ValueError):
            plan_folio(model, 0, archetype="beauty")

    def test_preview_svg_contains_zones_and_device_ids(self):
        project = QetProject.new("preview")
        device = project.diagram().place_element(
            part("import/motor/motor.elmt", ["1", "2"]),
            10, 20, "-M1",
        )
        plan = plan_folio(extract_project(project), 0)

        svg = render_svg(plan)

        self.assertIn("<svg", svg)
        self.assertIn("class=\"zone\"", svg)
        self.assertIn(device.uuid.strip("{}")[:10], svg)

    def test_apply_layout_requires_transaction_and_can_rollback_exact_bytes(self):
        project = QetProject.new("apply")
        diagram = project.diagram()
        diagram.attrs["title"] = "总电入柜"
        breaker = part("import/circuit_breakers/disjonct.elmt", ["1", "2"])
        first = diagram.place_element(breaker, 10, 20, "-QA1")
        second = diagram.place_element(breaker, 100, 20, "-QA2")
        diagram.connect(first.terminal("2"), second.terminal("1"),
                        path=[("h", 90)])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "layout.qet"
            project.save(path)
            original = path.read_bytes()
            server.tool_open_project(str(path))
            revision = server._disk_revision()

            blocked = server.tool_apply_layout(
                0, expected_revision=revision, apply=True)
            self.assertFalse(blocked["applied"])
            self.assertIn("transaction", blocked["reason"])

            server._transactions.begin(path, {
                "summary": {"errors": 0}, "findings": []})
            snapshot = {
                "source": "qet_gui_scene",
                "scene_sync": "synchronized",
                "document_revision": revision,
            }
            try:
                with patch.object(server, "tool_scene_snapshot",
                                  return_value=snapshot):
                    applied = server.tool_apply_layout(
                        0, expected_revision=revision, apply=True)
                self.assertTrue(applied["applied"])
                self.assertEqual(applied["moved"], 2)
                changed = QetProject.open(path)
                self.assertIsNone(changed.diagram().conductors[0].path)
            finally:
                if server._transactions.active:
                    server.tool_transaction_rollback()
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
