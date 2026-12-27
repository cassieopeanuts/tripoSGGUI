"""Unit tests for Apple Silicon (macOS arm64 / PyTorch MPS) support paths."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import mv_views
import rigging
import worker


class TestAppleSiliconSupport(unittest.TestCase):
    def test_mps_fallback_env_set_in_worker_and_mv_views(self) -> None:
        self.assertEqual(os.environ.get("PYTORCH_ENABLE_MPS_FALLBACK"), "1")
        worker_src = (HERE / "worker.py").read_text(encoding="utf-8")
        mv_src = (HERE / "mv_views.py").read_text(encoding="utf-8")
        srv_src = (HERE / "server.py").read_text(encoding="utf-8")
        start_sh = (HERE / "start.sh").read_text(encoding="utf-8")
        self.assertIn("PYTORCH_ENABLE_MPS_FALLBACK", worker_src)
        self.assertIn("PYTORCH_ENABLE_MPS_FALLBACK", mv_src)
        self.assertIn("PYTORCH_ENABLE_MPS_FALLBACK", srv_src)
        self.assertIn("PYTORCH_ENABLE_MPS_FALLBACK", start_sh)

    def test_install_sh_handles_mps_rosetta_and_cur_backend(self) -> None:
        install_sh = (HERE / "install.sh").read_text(encoding="utf-8")
        wizard_src = (HERE / "setup_wizard.py").read_text(encoding="utf-8")
        self.assertIn("PYTORCH_ENABLE_MPS_FALLBACK", install_sh)
        self.assertIn("setup_wizard.py", install_sh)
        self.assertIn("sysctl.proc_translated", wizard_src)
        self.assertIn("arch -arm64 ./install.sh mps", wizard_src)
        self.assertIn("t.backends.mps.is_available()", wizard_src)
        self.assertIn("brew install --cask blender", wizard_src)
        self.assertIn("Intel Mac detected", wizard_src)

    def test_rigging_locates_macos_blender_app_bundles(self) -> None:
        with mock.patch.object(rigging.sys, "platform", "darwin"):
            with mock.patch.dict(os.environ, {"BLENDER_BIN": ""}, clear=False):
                with mock.patch.object(
                    rigging.glob,
                    "glob",
                    side_effect=lambda pat: (
                        ["/Applications/Blender.app/Contents/MacOS/Blender"]
                        if pat.startswith("/Applications/")
                        else []
                    ),
                ):
                    self.assertEqual(
                        rigging.locate_blender(),
                        "/Applications/Blender.app/Contents/MacOS/Blender",
                    )

    def test_worker_reports_apple_silicon_info_shape(self) -> None:
        with mock.patch.object(worker.sys, "platform", "darwin"):
            with mock.patch("subprocess.check_output", side_effect=["Apple M3 Max", "38654705664"]):
                chip, ram_mb = worker._apple_silicon_info()
        self.assertEqual(chip, "Apple M3 Max")
        self.assertEqual(ram_mb, 36864.0)

    def test_ui_displays_apple_silicon_chip_and_ram(self) -> None:
        app_js = (HERE / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("d.mps_device", app_js)
        self.assertIn("d.mps_memory_mb", app_js)


if __name__ == "__main__":
    unittest.main()
