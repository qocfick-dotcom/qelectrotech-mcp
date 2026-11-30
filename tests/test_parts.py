"""Tests for qet_xml.parts split/merge."""
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from qet_xml.parts import (  # noqa: E402
    build_diagram,
    merge_parts,
    split_diagram,
    validate_parts,
)

DEMO001 = Path(os.environ.get("QET_PARTS_TEST_FIXTURE", str(REPO / "tests/fixtures/parts.qet")))


class PartsRoundTrip(unittest.TestCase):
    @unittest.skipUnless(DEMO001.is_file(), "DEMO001.qet not present")
    def test_p20_split_merge_roundtrip_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            parts_dir = Path(tmp) / "folio_20"
            split = split_diagram(
                DEMO001,
                order=3,
                out_dir=parts_dir,
                target_qet=DEMO001,
                folio_key="20",
            )
            self.assertTrue(split["ok"])
            self.assertGreater(split["elements"], 10)
            self.assertGreater(split["conductors"], 10)

            val = validate_parts(parts_dir / "manifest.yaml")
            self.assertTrue(val["ok"], val.get("issues"))

            built = build_diagram(
                __import__("qet_xml.parts", fromlist=["PartsManifest"]).PartsManifest.load(
                    parts_dir / "manifest.yaml"
                )
            )
            self.assertEqual(len(built.findall("elements/element")), split["elements"])
            self.assertEqual(len(built.findall("conductors/conductor")), split["conductors"])
            self.assertEqual(len(built.findall("inputs/input")), split["inputs"])

    @unittest.skipUnless(DEMO001.is_file(), "DEMO001.qet not present")
    def test_p20_element_uuids_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            parts_dir = Path(tmp) / "folio_20"
            split_diagram(DEMO001, order=3, out_dir=parts_dir, target_qet=DEMO001)
            orig = ET.parse(DEMO001).getroot()
            orig_diag = None
            for d in orig.findall("diagram"):
                if int(d.get("order") or 0) == 3:
                    orig_diag = d
                    break
            self.assertIsNotNone(orig_diag)
            orig_uuids = {e.get("uuid") for e in orig_diag.findall("elements/element")}

            from qet_xml.parts import PartsManifest
            built = build_diagram(PartsManifest.load(parts_dir / "manifest.yaml"))
            built_uuids = {e.get("uuid") for e in built.findall("elements/element")}
            self.assertEqual(orig_uuids, built_uuids)


if __name__ == "__main__":
    unittest.main()
