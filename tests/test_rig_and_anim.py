#!/usr/bin/env python3
"""
Unit tests for TripoSG Studio rigging presets, animation clips, and UniRig hook behavior.
Run with: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import struct
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import animator
import rigging


def _read_glb_json(glb_path: Path) -> dict:
    with glb_path.open("rb") as f:
        magic, _ver, _length = struct.unpack("<4sII", f.read(12))
        assert magic == b"glTF", f"Not a GLB: {glb_path}"
        clen, ctype = struct.unpack("<I4s", f.read(8))
        assert ctype == b"JSON"
        return json.loads(f.read(clen).decode("utf-8", errors="replace"))


class TestRiggingAndAnimatorContracts(unittest.TestCase):
    def test_all_valid_clips_defined_in_blender_script(self) -> None:
        script = animator._BLENDER_ANIM_SCRIPT
        for clip in animator.VALID_CLIPS:
            self.assertIn(f'"{clip}":', script, f"Missing CLIP_FRAMES entry for {clip}")

    def test_new_fps_grip_presets_present(self) -> None:
        for grip in ("Grip_Pistol", "Grip_Sword", "Grip_Torch", "Grip_TwoHanded"):
            self.assertIn(grip, animator.VALID_CLIPS)
            self.assertIn(f'name == "{grip}"', animator._BLENDER_ANIM_SCRIPT)

    def test_all_rig_presets_handled(self) -> None:
        script = rigging._BLENDER_RIG_SCRIPT
        for preset in rigging.VALID_PRESETS:
            if preset == "prop":
                continue
            self.assertIn(f'preset == "{preset}"', script, f"Rig script missing handler for {preset}")

    def test_prop_skip_and_unirig_guard(self) -> None:
        r_skip = rigging.rig_mesh("nonexistent.glb", "out.glb", preset="prop", rig_mode="blender_auto")
        self.assertFalse(r_skip["rigged"])
        self.assertTrue(r_skip["skipped"])

        r_none = rigging.rig_mesh("nonexistent.glb", "out.glb", preset="biped", rig_mode="none")
        self.assertFalse(r_none["rigged"])
        self.assertTrue(r_none["skipped"])

        old_env = os.environ.pop("TRIPOSG_UNIRIG_CMD", None)
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            dummy = Path(td) / "in.glb"
            dummy.write_bytes(b"glTF")
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    rigging.rig_mesh(dummy, Path(td) / "out.glb", preset="biped", rig_mode="unirig_worker")
                self.assertIn("TRIPOSG_UNIRIG_CMD", str(ctx.exception))
            finally:
                if old_env is not None:
                    os.environ["TRIPOSG_UNIRIG_CMD"] = old_env

    def test_new_procedural_clips_present(self) -> None:
        new_clips = (
            "Zombie_Walk", "Heavy_Attack", "Block", "Dodge_Roll", "Crouch",
            "Crouch_Walk", "Sneak", "Roar", "Cast_Spell", "Wave", "Dance",
            "Sit", "Swim", "Interact",
        )
        for clip in new_clips:
            self.assertIn(clip, animator.VALID_CLIPS)
            self.assertIn(f'name == "{clip}"', animator._BLENDER_ANIM_SCRIPT)
            self.assertIn(f'"{clip}":', animator._BLENDER_ANIM_SCRIPT)

    def test_anim_library_zip_import_and_traversal_guards(self) -> None:
        import io
        import tempfile
        import zipfile
        import server

        orig_dir = server.ANIM_LIB_DIR
        with tempfile.TemporaryDirectory() as td:
            server.ANIM_LIB_DIR = Path(td).resolve()
            try:
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as zf:
                    zf.writestr("Pack/Walk.glb", b"glTF_walk")
                    zf.writestr("Pack/Hero.gltf", b"{}")
                    zf.writestr("Pack/Hero.bin", b"\x00\x01")
                    zf.writestr("Pack/readme.txt", b"ignore me")
                    zf.writestr("__MACOSX/._Walk.glb", b"junk")
                    zf.writestr("../evil.glb", b"escape")
                res = server._import_anim_library_bytes("Quaternius Test.zip", buf.getvalue())
                self.assertTrue(res["ok"])
                rels = sorted(res["added"])
                self.assertEqual(len(rels), 2)
                self.assertTrue(any(r.endswith("Pack/Walk.glb") for r in rels))
                self.assertTrue(any(r.endswith("Pack/Hero.gltf") for r in rels))
                # Ensure .bin sidecar was extracted next to .gltf, while traversal/junk were skipped
                self.assertTrue((Path(td) / "quaternius_test" / "Pack" / "Hero.bin").is_file())
                self.assertFalse((Path(td) / "quaternius_test" / "Pack" / "readme.txt").exists())
                self.assertFalse((Path(td).parent / "evil.glb").exists())
                # Ensure resolver accepts valid rel and rejects traversal/absolute
                self.assertIsNotNone(server._resolve_anim_library_file(rels[0]))
                self.assertIsNone(server._resolve_anim_library_file("../evil.glb"))
                self.assertIsNone(server._resolve_anim_library_file("/etc/passwd"))
                self.assertIsNone(server._resolve_anim_library_file("C:/Windows/win.ini"))
                # Ensure single GLB drop works
                res_single = server._import_anim_library_bytes("Jump_Roll.glb", b"glTF_jump")
                self.assertEqual(len(res_single["added"]), 1)
                self.assertIn("custom/", res_single["added"][0])
            finally:
                server.ANIM_LIB_DIR = orig_dir

    def test_optional_local_glb_skeleton_and_sockets(self) -> None:
        out_dir = os.environ.get("TRIPOSG_OUTPUT_DIR", "").strip()
        if not out_dir or not Path(out_dir).is_dir():
            self.skipTest("TRIPOSG_OUTPUT_DIR not set; skipping local GLB integration check")
        root = Path(out_dir)

        hands = sorted(root.glob("gloved_hand_*/rigged.glb"))
        if hands:
            gltf = _read_glb_json(hands[0])
            node_names = {n.get("name", "") for n in gltf.get("nodes", [])}
            for req in ("Forearm", "Wrist", "Palm", "GripSocket", "Index1", "Thumb1"):
                self.assertIn(req, node_names, f"Hand GLB {hands[0]} missing bone {req}")

        mages = sorted(root.glob("ps1_mage_*/rigged.glb"))
        if mages:
            gltf = _read_glb_json(mages[0])
            node_names = {n.get("name", "") for n in gltf.get("nodes", [])}
            for req in ("Hips", "Spine", "Chest", "Head", "LeftUpperArm", "RightUpperArm", "LeftUpperLeg", "RightUpperLeg"):
                self.assertIn(req, node_names, f"Biped GLB {mages[0]} missing bone {req}")


if __name__ == "__main__":
    unittest.main()
