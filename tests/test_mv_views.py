"""Unit tests for optional MV-Adapter / custom hook multi-view generator (mv_views.py)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import mv_views


class TestMvViews(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="triposg_mv_test_")
        self.td = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_status_unconfigured_reports_apache_install(self) -> None:
        with mock.patch.dict(os.environ, {"TRIPOSG_MV_CMD": "", "TRIPOSG_MVADAPTER_DIR": ""}, clear=False):
            with mock.patch.object(mv_views, "locate_mvadapter_dir", return_value=None):
                st = mv_views.get_mv_status()
        self.assertFalse(st["ready"])
        self.assertIn("Apache-2.0", st["license"])
        self.assertIn("MV-Adapter", st["install_cmd"])

    def test_status_custom_cmd_detected(self) -> None:
        with mock.patch.dict(os.environ, {"TRIPOSG_MV_CMD": "echo fake-mv"}, clear=False):
            st = mv_views.get_mv_status()
        self.assertTrue(st["ready"])
        self.assertEqual(st["backend"], "custom_cmd")

    def test_slice_6_view_strip(self) -> None:
        # 6 views of 64x64 horizontally -> 384x64
        colors = [
            (255, 0, 0),    # 0 front
            (255, 255, 0),  # 1 45
            (0, 255, 0),    # 2 90 -> right
            (0, 0, 255),    # 3 180 -> back
            (255, 0, 255),  # 4 270 -> left
            (0, 255, 255),  # 5 315
        ]
        strip = np.zeros((64, 64 * 6, 3), dtype=np.uint8)
        for i, col in enumerate(colors):
            strip[:, i * 64:(i + 1) * 64] = col
        grid_p = self.td / "grid6.png"
        Image.fromarray(strip, mode="RGB").save(grid_p)

        saved = mv_views.slice_mvadapter_grid(grid_p, self.td / "out", num_views=6)
        self.assertEqual(set(saved.keys()), {"right", "back", "left"})
        l_px = np.asarray(Image.open(saved["left"]))[32, 32]
        b_px = np.asarray(Image.open(saved["back"]))[32, 32]
        r_px = np.asarray(Image.open(saved["right"]))[32, 32]
        self.assertEqual(tuple(int(c) for c in l_px), (0, 255, 0))
        self.assertEqual(tuple(int(c) for c in b_px), (0, 0, 255))
        self.assertEqual(tuple(int(c) for c in r_px), (255, 0, 255))

    def test_slice_4_view_strip(self) -> None:
        colors = [(200, 10, 10), (10, 200, 10), (10, 10, 200), (200, 200, 10)]
        strip = np.zeros((48, 48 * 4, 3), dtype=np.uint8)
        for i, col in enumerate(colors):
            strip[:, i * 48:(i + 1) * 48] = col
        grid_p = self.td / "grid4.png"
        Image.fromarray(strip, mode="RGB").save(grid_p)

        saved = mv_views.slice_mvadapter_grid(grid_p, self.td / "out4", num_views=4)
        self.assertEqual(tuple(int(c) for c in np.asarray(Image.open(saved["left"]))[24, 24]), (10, 200, 10))
        self.assertEqual(tuple(int(c) for c in np.asarray(Image.open(saved["back"]))[24, 24]), (10, 10, 200))
        self.assertEqual(tuple(int(c) for c in np.asarray(Image.open(saved["right"]))[24, 24]), (200, 200, 10))

    def test_prepare_reference_image_gray_canvas(self) -> None:
        arr = np.full((120, 120, 3), 255, dtype=np.uint8)
        arr[25:95, 40:80] = (180, 60, 40)
        src = self.td / "front.png"
        Image.fromarray(arr, mode="RGB").save(src)
        ref = mv_views._prepare_reference_image(src, size=256)
        self.assertEqual(ref.size, (256, 256))
        ref_arr = np.asarray(ref)
        # Corner should be neutral gray (128, 128, 128) matching MV-Adapter training distribution
        self.assertEqual(tuple(int(c) for c in ref_arr[4, 4]), (128, 128, 128))
        # Center should contain foreground red
        self.assertGreater(int(ref_arr[128, 128, 0]), 150)

    def test_cross_gpu_stubs_and_device_picker(self) -> None:
        import importlib.util
        import sys
        mv_views._ensure_mvadapter_stubs()
        self.assertIn("nvdiffrast", sys.modules)
        self.assertIn("nvdiffrast.torch", sys.modules)
        if importlib.util.find_spec("torch") is not None:
            self.assertEqual(mv_views._pick_device("cpu"), "cpu")
            _dt, dt_name = mv_views._pick_dtype("cpu")
            self.assertEqual(dt_name, "fp32")

    def test_low_ram_12gb_guardrails_present(self) -> None:
        mv_src = (Path(mv_views.__file__).resolve()).read_text(encoding="utf-8")
        code_only = "\n".join(ln for ln in mv_src.splitlines() if not ln.lstrip().startswith("#"))
        self.assertIn('"low_cpu_mem_usage": True', code_only)
        self.assertIn('pipe_load_kwargs["variant"] = "fp16"', code_only)
        self.assertIn("enable_model_cpu_offload", code_only)
        # enable_attention_slicing() MUST NEVER be called (replaces MV-Adapter attention processors!)
        self.assertNotIn("pipe.enable_attention_slicing(", code_only)
        self.assertNotIn("pipe.enable_sequential_cpu_offload(", code_only)
        self.assertIn('"cross_attention_kwargs": {"scale": 1.0}', code_only)
        # Streaming non-mmap adapter loader prevents Windows os error 1455
        self.assertIn("_load_custom_adapter_low_mem", code_only)

    def test_streaming_non_mmap_adapter_loader(self) -> None:
        import importlib.util
        import json
        import struct

        if importlib.util.find_spec("torch") is None:
            self.skipTest("torch not installed in system python")
        import torch

        t_unet = np.linspace(-1.0, 1.0, 12, dtype=np.float32).reshape(3, 4)
        t_cond = np.full((2, 2), 0.5, dtype=np.float32)
        blob = t_unet.tobytes() + t_cond.tobytes()
        header = {
            "layer.weight": {"dtype": "F32", "shape": [3, 4], "data_offsets": [0, t_unet.nbytes]},
            "adapter.bias": {"dtype": "F32", "shape": [2, 2], "data_offsets": [t_unet.nbytes, len(blob)]},
            "unused.extra": {"dtype": "F32", "shape": [2, 2], "data_offsets": [t_unet.nbytes, len(blob)]},
        }
        hdr_b = json.dumps(header).encode("utf-8")
        st_path = self.td / "tiny.safetensors"
        st_path.write_bytes(struct.pack("<Q", len(hdr_b)) + hdr_b + blob)

        class _FakeMod(torch.nn.Module):
            def __init__(self, key: str, shape: tuple[int, ...]) -> None:
                super().__init__()
                self.register_parameter(key, torch.nn.Parameter(torch.zeros(shape, dtype=torch.float32)))

        class _FakePipe:
            def __init__(self) -> None:
                self.unet = torch.nn.Module()
                self.unet.layer = torch.nn.Module()
                self.unet.layer.register_parameter("weight", torch.nn.Parameter(torch.zeros((3, 4), dtype=torch.float32)))
                self.cond_encoder = torch.nn.Module()
                self.cond_encoder.adapter = torch.nn.Module()
                self.cond_encoder.adapter.register_parameter("bias", torch.nn.Parameter(torch.zeros((2, 2), dtype=torch.float32)))

        pipe = _FakePipe()
        n = mv_views._load_custom_adapter_low_mem(
            pipe, "unused/repo", "tiny.safetensors", dtype=torch.float16, model_file_override=st_path
        )
        self.assertEqual(n, 2)
        self.assertEqual(pipe.unet.layer.weight.dtype, torch.float16)
        self.assertEqual(pipe.cond_encoder.adapter.bias.dtype, torch.float16)
        self.assertTrue(np.allclose(pipe.unet.layer.weight.detach().float().numpy(), t_unet, atol=1e-3))
        self.assertTrue(np.allclose(pipe.cond_encoder.adapter.bias.detach().float().numpy(), t_cond, atol=1e-3))


if __name__ == "__main__":
    unittest.main()
