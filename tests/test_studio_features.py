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
        fake_proc = mock.Mock(returncode=0, stdout=json.dumps({"active_device": "cpu"}), stderr="")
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


if __name__ == "__main__":
    unittest.main()
