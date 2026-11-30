"""Electrical IR extraction and conservative semantic rule tests."""
from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from qet_semantic import (SCHEMA, bind_io_records, extract_project,
                          parse_io_list, review_project)
from qet_xml.model import ElementDefinition, QetProject


def definition(path: str, terminals: list[tuple[str, str]]) -> ElementDefinition:
    root = ET.Element("definition", {"width": "40", "height": "40"})
    wrapper = ET.SubElement(root, "terminals")
    for number, (uuid, name) in enumerate(terminals):
        ET.SubElement(wrapper, "terminal", {
            "uuid": uuid, "name": name,
            "x": str(number * 10), "y": "0", "orientation": "e",
        })
    return ElementDefinition(path, root)


class SemanticExtraction(unittest.TestCase):
    def test_extracts_typed_devices_ports_connections_and_nets(self):
        project = QetProject.new("semantic")
        diagram = project.diagram()
        breaker = definition(
            "import/circuit_breakers/disjonct.elmt",
            [("{b1}", "L1"), ("{b2}", "1")],
        )
        terminal = definition(
            "import/terminals/borne.elmt",
            [("{t1}", "1")],
        )
        first = diagram.place_element(breaker, 10, 20, "-QA1")
        second = diagram.place_element(terminal, 100, 20, "-X1")
        diagram.connect(first.terminal("1"), second.terminal("1"))

        model = extract_project(project)

        self.assertEqual(model.schema, SCHEMA)
        self.assertEqual(model.devices[0].kind, "circuit_breaker")
        self.assertEqual(len(model.connections), 1)
        self.assertEqual(len(model.nets), 1)
        self.assertEqual(len(model.nets[0].ports), 2)

    def test_plc_terminal_address_becomes_channel(self):
        project = QetProject.new("plc")
        plc = definition(
            "import/plc/input_output/module.elmt",
            [("{i0}", "I0.0"), ("{q0}", "Q0.0"), ("{m}", "M")],
        )
        project.diagram().place_element(plc, 10, 20, "-A1")

        model = extract_project(project)

        self.assertEqual(
            [(item.address, item.direction) for item in model.plc_channels],
            [("I0.0", "input"), ("Q0.0", "output")],
        )

    def test_semantic_review_reports_missing_designation_and_isolation(self):
        project = QetProject.new("review")
        part = definition("import/motor/motor.elmt", [("{p}", "1")])
        element = project.diagram().place_element(part, 10, 20)

        result = review_project(extract_project(project))

        self.assertEqual(result["summary"]["errors"], 0)
        self.assertEqual(
            {item["rule"] for item in result["findings"]}, {"S010", "S011"})
        self.assertTrue(all(element.uuid in item["objects"]
                            for item in result["findings"]))

    def test_ir_is_json_serializable_and_deterministic(self):
        project = QetProject.new("json")
        part = definition("import/terminal/borne.elmt", [("{p}", "PE")])
        project.diagram().place_element(part, 10, 20, "-XPE")

        first = json.dumps(extract_project(project).to_dict(), sort_keys=True)
        second = json.dumps(extract_project(project).to_dict(), sort_keys=True)

        self.assertEqual(first, second)

    def test_csv_io_list_normalizes_and_binds_addresses(self):
        project = QetProject.new("io")
        plc = definition(
            "import/plc/input_output/module.elmt",
            [("{i0}", "I0.0"), ("{q0}", "Q0.0")],
        )
        project.diagram().place_element(plc, 10, 20, "-A1")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "io.csv"
            path.write_text(
                "DI,Chinese,English,DO,Chinese,English\n"
                "I0.0,系统上电,,Q0.0,运行灯,\n"
                "I0.1,备用,,,,\n",
                encoding="utf-8",
            )
            parsed = parse_io_list(path)

        binding = bind_io_records(extract_project(project), parsed)

        self.assertEqual(parsed["summary"]["records"], 3)
        self.assertEqual(parsed["summary"]["duplicates"], 0)
        self.assertEqual(binding["summary"]["bound"], 2)
        self.assertEqual(binding["unmatched"], ["I0.1"])


if __name__ == "__main__":
    unittest.main()
