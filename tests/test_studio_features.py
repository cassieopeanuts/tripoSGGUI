import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


class TestStudioConfigAndPresets(unittest.TestCase):
    def test_studio_config_roundtrip_and_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            cfg_path = td_path / ".triposg_studio_config.json"
            chosen_dir = td_path / "custom_assets"
            chosen_dir.mkdir()
            env_dir = td_path / "env_assets"
            env_dir.mkdir()

            with mock.patch.object(server, "STUDIO_CONFIG_PATH", cfg_path):
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("TRIPOSG_OUTPUT_DIR", None)
                    self.assertEqual(server._load_studio_config(), {})
                    server._save_studio_config({"output_dir": str(chosen_dir)})
                    self.assertEqual(server._load_studio_config()["output_dir"], str(chosen_dir))
                    self.assertEqual(server._resolve_initial_storage_dir(), chosen_dir.resolve())

                with mock.patch.dict(os.environ, {"TRIPOSG_OUTPUT_DIR": str(env_dir)}, clear=False):
                    self.assertEqual(server._resolve_initial_storage_dir(), env_dir.resolve())

    def test_rig_presets_roundtrip_and_corrupt_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            with mock.patch.object(server, "STORAGE_DIR", td_path):
                self.assertEqual(server._load_rig_presets(), [])
                sample = [
                    {
                        "id": "chibi_cat_25b",
                        "name": "Chibi Cat 25b",
                        "base_preset": "creature_tail",
                        "offsets": {
                            "hip_offset": -0.15,
                            "shoulder_offset": -0.15,
                            "shoulder_scale": 0.8,
                            "leg_scale": 1.5,
                            "tail_pitch": 0.0,
                        },
                        "joint_overrides": {"Tail1.tail": [0.5, 0.8, 0.35]},
                    }
                ]
                server._save_rig_presets(sample)
                loaded = server._load_rig_presets()
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded[0]["id"], "chibi_cat_25b")
                self.assertEqual(loaded[0]["base_preset"], "creature_tail")
                self.assertEqual(loaded[0]["offsets"]["leg_scale"], 1.5)
                self.assertEqual(loaded[0]["joint_overrides"]["Tail1.tail"], [0.5, 0.8, 0.35])

                # Corrupt JSON must gracefully fall back to empty list
                server._rig_presets_path().write_text("{broken json", encoding="utf-8")
                self.assertEqual(server._load_rig_presets(), [])

    def test_doctor_exposes_unirig_ready_and_mv_ready(self):
        import studio_config

        fake_proc = mock.Mock(returncode=0, stdout=json.dumps({"active_device": "cpu"}), stderr="")
        with tempfile.TemporaryDirectory() as td:
            fake_cache = Path(td) / ".triposg_doctor_cache.json"
            with mock.patch.object(studio_config, "DOCTOR_DISK_CACHE_PATH", fake_cache):
                with mock.patch.object(server.subprocess, "run", return_value=fake_proc):
                    with mock.patch.object(server, "get_mv_status", return_value={"ready": False}):
                        with mock.patch.dict(os.environ, {}, clear=False):
                            os.environ.pop("TRIPOSG_UNIRIG_CMD", None)
                            d1 = server._get_doctor(force=True)
                            self.assertFalse(d1["unirig_ready"])
                            self.assertFalse(d1["mv_ready"])

                        with mock.patch.dict(os.environ, {"TRIPOSG_UNIRIG_CMD": "python unirig.py"}, clear=False):
                            d2 = server._get_doctor(force=True)
                            self.assertTrue(d2["unirig_ready"])

    def test_server_no_undefined_mv_helpers(self):
        import ast

        src = (Path(server.__file__).resolve()).read_text(encoding="utf-8")
        tree = ast.parse(src, "server.py")
        loaded = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        self.assertNotIn("BASE_DIR", loaded)
        self.assertNotIn("_decode_data_url", loaded)
        self.assertIn("_decode_data_url_to_png", loaded)
        self.assertIn("HERE", loaded)
        self.assertIn("VENV_PY", loaded)

    def test_setup_wizard_and_launcher_config_env(self):
        import launcher
        import setup_wizard

        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / ".triposg_studio_config.json"
            cfg_p.write_text(
                json.dumps({
                    "backend": "xpu",
                    "device": "xpu",
                    "weights_dir": str(Path(td) / "w"),
                    "output_dir": str(Path(td) / "o"),
                }),
                encoding="utf-8",
            )
            with mock.patch.object(launcher, "CONFIG_PATH", cfg_p):
                with mock.patch.dict(os.environ, {}, clear=False):
                    for k in ("TRIPOSG_WEIGHTS_DIR", "TRIPOSG_OUTPUT_DIR", "TRIPOSG_DEVICE"):
                        os.environ.pop(k, None)
                    env = launcher.build_env()
                    self.assertEqual(env["TRIPOSG_DEVICE"], "xpu")
                    self.assertTrue(env["TRIPOSG_WEIGHTS_DIR"].endswith("w"))
                    self.assertTrue(env["TRIPOSG_OUTPUT_DIR"].endswith("o"))
                    self.assertEqual(env["PYTORCH_ENABLE_MPS_FALLBACK"], "1")

        self.assertIn("cuda", setup_wizard.BACKEND_META)
        self.assertIn("xpu", setup_wizard.BACKEND_META)
        self.assertIn("mps", setup_wizard.BACKEND_META)
        self.assertIn("rocm", setup_wizard.BACKEND_META)

    def test_rename_model_folder_on_disk_and_collision(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            f1 = root / "3e504c9a_20261225"
            f1.mkdir()
            (f1 / "meta.json").write_text(json.dumps({"name": "old name"}), encoding="utf-8")
            f2 = root / "first_cat_16k"
            f2.mkdir()
            (f2 / "meta.json").write_text(json.dumps({"name": "first cat 16k"}), encoding="utf-8")

            with mock.patch.object(server, "STORAGE_DIR", root):
                new_f, new_id, renamed = server._rename_model_folder(f1, f1.name, "First Cat 16k", builtin=False)
                self.assertTrue(renamed)
                self.assertEqual(new_id, "first_cat_16k_2")
                self.assertTrue(new_f.is_dir())
                self.assertFalse(f1.exists())
                meta = json.loads((new_f / "meta.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["name"], "First Cat 16k")

    def test_ortho_bleed_seeds_away_from_white_halo_and_writes_mask(self):
        import numpy as np
        from PIL import Image
        import baker

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            arr = np.full((128, 128, 3), 255, dtype=np.uint8)
            # Saturated orange circle with 2px pale anti-aliased halo ring on pure white bg
            yy, xx = np.ogrid[:128, :128]
            r = np.sqrt((xx - 64) ** 2 + (yy - 64) ** 2)
            arr[r <= 34] = (232, 226, 220)  # pale halo
            arr[r <= 31] = (210, 100, 35)   # rich orange interior
            src = td_p / "orange.png"
            out_b = td_p / "bleed.png"
            out_m = td_p / "mask.png"
            Image.fromarray(arr, mode="RGB").save(src)
            baker._prepare_ortho_bleed(src, out_b, remove_holes=True, erode_px=1, out_mask_path=out_m)
            self.assertTrue(out_m.is_file())
            bled = np.asarray(Image.open(out_b).convert("RGB"))
            # Corner bleed must carry rich orange interior (R-B > 100), NOT pale gray/white halo!
            corner = bled[0, 0].astype(int)
            self.assertGreater(corner[0] - corner[2], 100)

    def test_worker_uses_offline_mask_before_mit_u2net(self):
        worker_src = (Path(server.HERE) / "worker.py").read_text(encoding="utf-8")
        self.assertIn("from baker import _extract_fg_mask", worker_src)
        self.assertIn('new_session("u2net")', worker_src)

    def test_studio_config_disk_doctor_and_builtin_presets(self):
        import studio_config

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            cache_p = td_p / ".triposg_doctor_cache.json"
            with mock.patch.object(studio_config, "DOCTOR_DISK_CACHE_PATH", cache_p):
                studio_config.save_disk_doctor_cache(td_p / "py", "xpu", td_p / "w", {"ready": True, "active_device": "xpu"})
                got = studio_config.load_disk_doctor_cache(td_p / "py", "xpu", td_p / "w")
                self.assertIsNotNone(got)
                self.assertEqual(got["active_device"], "xpu")
                # Key mismatch must miss cache
                self.assertIsNone(studio_config.load_disk_doctor_cache(td_p / "py", "cuda", td_p / "w"))
        self.assertGreaterEqual(len(studio_config.BUILTIN_RIG_PRESETS), 5)
        for bp in studio_config.BUILTIN_RIG_PRESETS:
            self.assertTrue(bp["id"].startswith("builtin_"))
            self.assertIn(bp["base_preset"], server.RIG_PRESETS)

    def test_baker_side_alignment_and_mirror_contract(self):
        import numpy as np
        from PIL import Image
        import baker

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            arr = np.full((128, 128, 3), 255, dtype=np.uint8)
            arr[20:108, 35:93] = (200, 100, 40)
            f_p = td_p / "f.png"
            s_ok = td_p / "s_ok.png"
            s_bad = td_p / "s_bad.png"
            Image.fromarray(arr).save(f_p)
            Image.fromarray(arr).save(s_ok)
            bad = np.full((128, 128, 3), 255, dtype=np.uint8)
            bad[5:45, 50:80] = (200, 100, 40)
            Image.fromarray(bad).save(s_bad)
            self.assertTrue(baker._check_side_alignment(f_p, s_ok, "left")["ok"])
            self.assertFalse(baker._check_side_alignment(f_p, s_bad, "right")["ok"])

    def test_exporter_replace_glb_albedo_png_and_godot_bonemap(self):
        import io
        import struct
        from PIL import Image
        import exporter

        buf1 = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 20, 30)).save(buf1, format="PNG")
        png1 = buf1.getvalue()
        buf2 = io.BytesIO()
        Image.new("RGB", (16, 16), (220, 80, 40)).save(buf2, format="PNG")
        png2 = buf2.getvalue()

        pad1 = (4 - (len(png1) % 4)) % 4
        bin_data = png1 + (b"\x00" * pad1)
        gltf = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(bin_data)}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(png1)}],
            "images": [{"bufferView": 0, "mimeType": "image/png"}],
            "textures": [{"source": 0}],
            "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        }
        jb = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        jb += b" " * ((4 - (len(jb) % 4)) % 4)
        total = 12 + 8 + len(jb) + 8 + len(bin_data)
        glb_bytes = struct.pack("<III", 0x46546C67, 2, total) + struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bin_data), 0x004E4942) + bin_data

        with tempfile.TemporaryDirectory() as td:
            gp = Path(td) / "test.glb"
            gp.write_bytes(glb_bytes)
            ok = exporter.replace_glb_albedo_png(gp, png2)
            self.assertTrue(ok)
            self.assertIn(png2, gp.read_bytes())

        tres = exporter._build_godot_bonemap_tres(["Root", "Hips", "Spine", "Head"])
        self.assertIn("SkeletonProfileHumanoid", tres)
        self.assertIn('bone_map/Hips = &"Hips"', tres)

    def test_mv_quality_presets(self):
        import mv_views

        self.assertEqual(mv_views.QUALITY_STEPS["fast"], 16)
        self.assertEqual(mv_views.QUALITY_STEPS["balanced"], 20)
        self.assertEqual(mv_views.QUALITY_STEPS["quality"], 28)

    def test_octree_dense_depth_and_default_pref(self):
        import studio_config
        import worker

        self.assertEqual(studio_config.DEFAULT_PREFS["octree_depth"], 0)
        self.assertEqual(worker._compute_dense_depth(7, 12000.0), 7)
        self.assertEqual(worker._compute_dense_depth(8, 12000.0), 7)
        self.assertEqual(worker._compute_dense_depth(9, 11946.0), 8)  # Arc B580 / >=10GB VRAM
        self.assertEqual(worker._compute_dense_depth(9, 8000.0), 7)   # tighter 8GB GPU
        self.assertEqual(worker._compute_dense_depth(10, 24000.0), 8)


if __name__ == "__main__":
    unittest.main()
