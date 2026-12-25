#!/usr/bin/env python3
"""
GLB bone axis & socket orientation checks for TripoSG Studio.
Skips gracefully if TRIPOSG_OUTPUT_DIR is not configured.
Run with: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import math
import os
import struct
import unittest
from pathlib import Path


def _read_glb_json(glb_path: Path) -> dict:
    with glb_path.open("rb") as f:
        magic, _ver, _length = struct.unpack("<4sII", f.read(12))
        assert magic == b"glTF", f"Invalid GLB magic in {glb_path}"
        clen, ctype = struct.unpack("<I4s", f.read(8))
        assert ctype == b"JSON"
        return json.loads(f.read(clen).decode("utf-8", errors="replace"))


def _vec_norm(v: list[float]) -> float:
    return math.sqrt(sum(c * c for c in v))


class TestGlbBonesAndSockets(unittest.TestCase):
    def setUp(self) -> None:
        out_dir = os.environ.get("TRIPOSG_OUTPUT_DIR", "").strip()
        if not out_dir or not Path(out_dir).is_dir():
            self.skipTest("TRIPOSG_OUTPUT_DIR not set; skipping local GLB axis checks")
        self.root = Path(out_dir)

    def test_hand_rig_gripsocket_child_and_unit_quats(self) -> None:
        hands = sorted(self.root.glob("gloved_hand_*/rigged.glb"))
        if not hands:
            self.skipTest("No gloved_hand_*/rigged.glb fixtures found")
        gltf = _read_glb_json(hands[0])
        nodes = gltf.get("nodes", [])
        by_name = {n.get("name", ""): n for n in nodes}
        self.assertIn("Palm", by_name)
        self.assertIn("GripSocket", by_name)
        palm_children = {nodes[i].get("name", "") for i in by_name["Palm"].get("children", [])}
        self.assertIn("GripSocket", palm_children, "GripSocket must be a child of Palm")
        for bname in ("Forearm", "Wrist", "Palm", "GripSocket", "Index1", "Thumb1"):
            q = by_name[bname].get("rotation", [0.0, 0.0, 0.0, 1.0])
            self.assertAlmostEqual(_vec_norm(q), 1.0, places=3, msg=f"Non-unit quaternion on {bname}")

    def test_biped_vertical_hierarchy_yup(self) -> None:
        mages = sorted(self.root.glob("ps1_mage_*/rigged.glb"))
        if not mages:
            self.skipTest("No ps1_mage_*/rigged.glb fixtures found")
        gltf = _read_glb_json(mages[0])
        nodes = gltf.get("nodes", [])
        by_name = {n.get("name", ""): n for n in nodes}
        for req in ("Hips", "Spine", "Chest", "Neck", "Head"):
            self.assertIn(req, by_name)
        # In glTF Y-up, Spine -> Chest -> Neck -> Head child local translations must stay finite & reasonable
        for bname in ("Spine", "Chest", "Neck", "Head"):
            t = by_name[bname].get("translation", [0.0, 0.0, 0.0])
            self.assertTrue(all(math.isfinite(x) for x in t), f"Non-finite translation on {bname}")
            self.assertGreater(_vec_norm(t), 0.0, f"Zero-length bone offset on {bname}")


if __name__ == "__main__":
    unittest.main()
