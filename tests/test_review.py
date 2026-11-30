"""Deterministic review and safe-edit transaction tests."""
from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import server
from qet_review import (points_to_segments, preview_route, review_folio,
                        review_snapshot, snapshot_folio, suggest_route)
from qet_review.transactions import TransactionManager
from qet_xml.model import ElementDefinition, QetProject


def definition(name: str = "part.elmt") -> ElementDefinition:
    dom = ET.fromstring(
        """
        <definition width="40" height="40" hotspot_x="20" hotspot_y="20">
          <terminals>
            <terminal uuid="{left}" name="1" x="-20" y="0"
                      orientation="w"/>
            <terminal uuid="{right}" name="2" x="20" y="0"
                      orientation="e"/>
          </terminals>
        </definition>
        """
    )
    return ElementDefinition(f"import/{name}", dom)


class GeometryReview(unittest.TestCase):
    def test_snapshot_has_stable_object_ids_and_route_source(self):
        project = QetProject.new("review")
        diagram = project.diagram()
        part = definition()
        first = diagram.place_element(part, 100, 100, label="-A1")
        second = diagram.place_element(part, 200, 100, label="-A2")
        diagram.connect(first.terminal("2"), second.terminal("1"))

        snapshot = snapshot_folio(diagram)
        self.assertEqual(snapshot["source"], "qet_xml_estimate")
        self.assertEqual(snapshot["elements"][0]["id"], first.uuid)
        self.assertEqual(
            snapshot["conductors"][0]["route_source"], "xml_estimate")
        self.assertEqual(len(snapshot["conductors"][0]["points"]), 2)

    def test_element_overlap_is_actionable(self):
        project = QetProject.new("review")
        diagram = project.diagram()
        part = definition()
        first = diagram.place_element(part, 100, 100, label="-A1")
        second = diagram.place_element(part, 110, 100, label="-A2")

        result = review_folio(diagram)
        finding = next(item for item in result["findings"]
                       if item["rule"] == "G001")
        self.assertEqual(finding["severity"], "error")
        self.assertEqual(set(finding["objects"]), {first.uuid, second.uuid})
        self.assertGreater(finding["measurement"]["overlap_area"], 0)
        self.assertTrue(finding["suggestions"])
        self.assertFalse(result["summary"]["passed"])

    def test_wire_through_unrelated_element_is_reported(self):
        project = QetProject.new("review")
        diagram = project.diagram()
        part = definition()
        first = diagram.place_element(part, 100, 100, label="-A1")
        middle = diagram.place_element(part, 200, 100, label="-A2")
        last = diagram.place_element(part, 300, 100, label="-A3")
        diagram.connect(first.terminal("2"), last.terminal("1"))

        result = review_folio(diagram)
        finding = next(item for item in result["findings"]
                       if item["rule"] == "G004")
        self.assertIn(middle.uuid, finding["objects"])
        self.assertEqual(finding["suggestions"][0]["avoid"], middle.uuid)
        self.assertEqual(result["repair_batches"][0]["operation"],
                         "reroute_conductor")

    def test_element_shape_avoids_bbox_only_false_positive(self):
        snapshot = {
            "source": "qet_gui_scene",
            "folio": 0,
            "elements": [
                {"id": "left", "bbox": [0, 0, 10, 10]},
                {
                    "id": "arrow",
                    "bbox": [40, 30, 30, 20],
                    "shape_polygons": [[
                        [40, 30], [70, 30], [70, 50], [40, 50],
                    ]],
                    "ink_rects": [[55, 35, 15, 10]],
                },
                {"id": "right", "bbox": [90, 0, 10, 10]},
            ],
            "conductors": [{
                "id": "wire",
                "element1": "left",
                "element2": "right",
                "points": [[42, 0], [42, 100]],
                "bend_count": 0,
                "route_source": "gui_scene",
            }],
        }
        result = review_snapshot(snapshot)
        self.assertFalse(any(item["rule"] == "G004"
                             for item in result["findings"]))

        snapshot["conductors"][0]["points"] = [[60, 0], [60, 100]]
        result = review_snapshot(snapshot)
        self.assertTrue(any(item["rule"] == "G004"
                            for item in result["findings"]))

    def test_gui_snapshot_routes_are_high_confidence(self):
        snapshot = {
            "source": "qet_gui_scene",
            "folio": 2,
            "elements": [
                {"id": "left", "bbox": [0, 0, 10, 10]},
                {"id": "middle", "bbox": [40, 0, 20, 20]},
                {"id": "right", "bbox": [90, 0, 10, 10]},
            ],
            "conductors": [{
                "id": "wire",
                "element1": "left",
                "element2": "right",
                "points": [[10, 10], [90, 10]],
                "bend_count": 0,
                "route_source": "gui_scene",
            }],
        }
        result = review_snapshot(snapshot)
        finding = next(item for item in result["findings"]
                       if item["rule"] == "G004")
        self.assertEqual(finding["severity"], "error")
        self.assertEqual(finding["confidence"], "high")
        self.assertEqual(result["metrics"]["exact_routes"], 1)

    def test_text_overlap_identifies_text_and_obstacle(self):
        snapshot = {
            "source": "qet_gui_scene",
            "folio": 0,
            "elements": [
                {
                    "id": "owner",
                    "bbox": [0, 0, 20, 20],
                    "texts": [{
                        "id": "label",
                        "parent_element": "owner",
                        "text": "-K1",
                        "bbox": [45, 5, 20, 10],
                    }],
                },
                {"id": "obstacle", "bbox": [50, 0, 20, 20]},
            ],
            "conductors": [],
        }
        result = review_snapshot(snapshot)
        finding = next(item for item in result["findings"]
                       if item["rule"] == "G002")
        self.assertEqual(finding["objects"], ["label", "obstacle"])
        self.assertEqual(finding["suggestions"][0]["operation"], "move_text")

    def test_unjoined_wire_crossing_is_reported(self):
        snapshot = {
            "source": "qet_gui_scene",
            "folio": 0,
            "elements": [],
            "conductors": [
                {
                    "id": "horizontal",
                    "points": [[0, 50], [100, 50]],
                    "bend_count": 0,
                    "route_source": "gui_scene",
                    "junctions": [],
                },
                {
                    "id": "vertical",
                    "points": [[50, 0], [50, 100]],
                    "bend_count": 0,
                    "route_source": "gui_scene",
                    "junctions": [],
                },
            ],
        }
        result = review_snapshot(snapshot)
        finding = next(item for item in result["findings"]
                       if item["rule"] == "G005")
        self.assertEqual(finding["confidence"], "high")
        self.assertEqual(finding["measurement"], {"x": 50, "y": 50})

        snapshot["conductors"][0]["junctions"] = [[50, 50]]
        result = review_snapshot(snapshot)
        self.assertFalse(any(item["rule"] == "G005"
                             for item in result["findings"]))

    def test_route_suggestion_resolves_obstacle_without_mutating_snapshot(self):
        snapshot = {
            "source": "qet_gui_scene",
            "scene_sync": "synchronized",
            "folio": 0,
            "scene_rect": [-20, -20, 140, 140],
            "elements": [
                {"id": "left", "bbox": [-5, 45, 10, 10]},
                {"id": "obstacle", "bbox": [40, 40, 20, 20]},
                {"id": "right", "bbox": [95, 45, 10, 10]},
            ],
            "conductors": [{
                "id": "wire",
                "element1": "left",
                "element2": "right",
                "points": [[0, 50], [100, 50]],
                "bend_count": 0,
                "route_source": "gui_scene",
                "junctions": [],
            }],
        }
        suggestion = suggest_route(snapshot, "wire", grid=10, clearance=5)
        result = preview_route(snapshot, suggestion, review_snapshot)
        self.assertTrue(result["found"])
        self.assertTrue(result["safe_candidate"])
        self.assertGreaterEqual(result["bend_count"], 2)
        self.assertTrue(result["resolved_findings"])
        self.assertEqual(snapshot["conductors"][0]["points"],
                         [[0, 50], [100, 50]])
        self.assertEqual(
            points_to_segments([(0, 0), (20, 0), (20, -10)]),
            [["h", 20], ["v", -10]],
        )


class Transactions(unittest.TestCase):
    def test_preview_and_rollback_restore_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project.qet"
            path.write_text("original", encoding="utf-8")
            manager = TransactionManager()
            baseline = {
                "summary": {"errors": 1},
                "findings": [{"key": "G001|0|a,b"}],
            }
            manager.begin(path, baseline)
            path.write_text("changed", encoding="utf-8")
            current = {
                "summary": {"errors": 0},
                "findings": [],
            }
            preview = manager.preview(current)
            self.assertTrue(preview["changed"])
            self.assertTrue(preview["safe_to_commit"])
            self.assertEqual(len(preview["resolved"]), 1)

            result = manager.rollback()
            self.assertTrue(result["rolled_back"])
            self.assertEqual(path.read_text(encoding="utf-8"), "original")

    def test_preview_rejects_new_findings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project.qet"
            path.write_text("original", encoding="utf-8")
            manager = TransactionManager()
            manager.begin(path, {"summary": {"errors": 0},
                                 "findings": []})
            preview = manager.preview({
                "summary": {"errors": 1},
                "findings": [{"key": "G004|0|wire,part"}],
            })
            self.assertFalse(preview["safe_to_commit"])
            self.assertEqual(len(preview["introduced"]), 1)
            manager.rollback()

    def test_server_preview_blocks_unsynchronized_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "project.qet"
            path.write_text("original", encoding="utf-8")
            old_manager = server._transactions
            try:
                server._transactions = TransactionManager()
                server._transactions.begin(
                    path, {"summary": {"errors": 0}, "findings": []})
                review = {
                    "scene_sync": "unknown",
                    "document_revision": "abc",
                    "summary": {"errors": 0},
                    "findings": [],
                }
                with patch.object(server, "tool_review_folio",
                                  return_value=review):
                    preview = server.tool_transaction_preview()
                self.assertFalse(preview["safe_to_commit"])
                self.assertFalse(preview["sync_gate"]["passed"])
            finally:
                if server._transactions.active:
                    server._transactions.rollback()
                server._transactions = old_manager


if __name__ == "__main__":
    unittest.main(verbosity=2)
