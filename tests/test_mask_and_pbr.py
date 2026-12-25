#!/usr/bin/env python3
"""
Unit tests for TripoSG Studio masking, hole-fill, atlas layout, and Auto PBR heuristics.
Run with: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import baker


def _save_img(arr: np.ndarray, path: Path) -> Path:
    mode = "RGBA" if arr.shape[2] == 4 else "RGB"
    Image.fromarray(arr.astype(np.uint8), mode=mode).save(path)
    return path


def _make_spoked_wheel(bg_rgb=(255, 255, 255), fg_rgb=(110, 72, 42), size=160) -> np.ndarray:
    """Square image with a colored ring + spokes and clear interior backdrop holes."""
    img = np.full((size, size, 3), bg_rgb, dtype=np.uint8)
    yy, xx = np.mgrid[:size, :size]
    cy = cx = size // 2
    r = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    ring = (r >= 40) & (r <= 62)
    hub = r <= 12
    spoke_h = (np.abs(yy - cy) <= 4) & (r <= 58)
    spoke_v = (np.abs(xx - cx) <= 4) & (r <= 58)
    img[ring | hub | spoke_h | spoke_v] = fg_rgb
    return img


def _make_shaded_white_bone(size=160) -> np.ndarray:
    """White-background image with a shaded off-white/ivory bone object (must NOT be eaten as hole)."""
    img = np.full((size, size, 3), (255, 255, 255), dtype=np.uint8)
    yy, xx = np.mgrid[:size, :size]
    cy = cx = size // 2
    # Oval skull-like shape with subtle lighting gradient and dark outline
    dx = (xx - cx) / 42.0
    dy = (yy - cy) / 50.0
    d = np.sqrt(dx * dx + dy * dy)
    inside = d <= 1.0
    outline = (d >= 0.90) & (d <= 1.0)
    # Shaded warm-white interior with gradient variance so std_g > 3.5 or tinted
    lum = np.clip(246.0 - 48.0 * ((dx + 0.3) ** 2 + (dy + 0.2) ** 2), 185, 248)
    img[inside, 0] = lum[inside].astype(np.uint8)
    img[inside, 1] = np.clip(lum[inside] - 6, 0, 255).astype(np.uint8)
    img[inside, 2] = np.clip(lum[inside] - 18, 0, 255).astype(np.uint8)
    img[outline] = (90, 82, 74)
    # Add two subtle shading bands
    eye_l = ((xx - (cx - 14)) ** 2 + (yy - (cy - 6)) ** 2) <= 64
    eye_r = ((xx - (cx + 14)) ** 2 + (yy - (cy - 6)) ** 2) <= 64
    img[eye_l | eye_r] = (45, 40, 38)
    return img


class TestMaskExtraction(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="triposg_test_")
        self.td = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_white_bg_removes_interior_holes(self) -> None:
        p = _save_img(_make_spoked_wheel((255, 255, 255)), self.td / "wheel_white.png")
        _rgb, fg_on = baker._extract_fg_mask(p, remove_holes=True)
        _rgb2, fg_off = baker._extract_fg_mask(p, remove_holes=False)
        # Quadrant hole inside the ring center (e.g. around (cx+20, cy+20))
        self.assertFalse(bool(fg_on[100, 100]), "Interior white hole should be removed when remove_holes=True")
        self.assertTrue(bool(fg_off[100, 100]), "Interior white hole should be kept when remove_holes=False")
        # Outer rim pixel should remain foreground
        self.assertTrue(bool(fg_on[80, 130]), "Wheel rim must remain foreground")
        # Corner background must be False
        self.assertFalse(bool(fg_on[5, 5]), "Corner background must be removed")

    def test_chroma_key_magenta_and_green(self) -> None:
        for name, bg in (("magenta", (255, 0, 255)), ("green", (0, 255, 0))):
            p = _save_img(_make_spoked_wheel(bg), self.td / f"wheel_{name}.png")
            _rgb, fg = baker._extract_fg_mask(p, remove_holes=True)
            self.assertFalse(bool(fg[5, 5]), f"{name} outer background must be removed")
            self.assertFalse(bool(fg[100, 100]), f"{name} interior hole must be removed")
            self.assertTrue(bool(fg[80, 130]), f"{name} rim must remain foreground")

    def test_neutral_gray_backdrop_with_holes(self) -> None:
        p = _save_img(_make_spoked_wheel((128, 128, 128)), self.td / "wheel_gray.png")
        _rgb, fg = baker._extract_fg_mask(p, remove_holes=True)
        self.assertFalse(bool(fg[5, 5]), "Gray outer bg must be removed")
        self.assertFalse(bool(fg[100, 100]), "Gray interior hole must be removed")
        self.assertTrue(bool(fg[80, 130]), "Rim must remain foreground")

    def test_white_bone_regression_not_eaten(self) -> None:
        p = _save_img(_make_shaded_white_bone(), self.td / "bone.png")
        _rgb, fg = baker._extract_fg_mask(p, remove_holes=True)
        # Bright forehead area inside the skull outline must stay foreground
        self.assertTrue(bool(fg[56, 80]), "Shaded ivory forehead must NOT be eaten as hole")
        self.assertTrue(bool(fg[98, 80]), "Lower shaded bone interior must NOT be eaten as hole")
        self.assertFalse(bool(fg[5, 5]), "White corner bg must be removed")

    def test_alpha_rgba_input(self) -> None:
        rgba = np.zeros((100, 100, 4), dtype=np.uint8)
        rgba[25:75, 25:75, :3] = (200, 80, 60)
        rgba[25:75, 25:75, 3] = 255
        p = _save_img(rgba, self.td / "alpha.png")
        _rgb, fg = baker._extract_fg_mask(p, remove_holes=True)
        self.assertFalse(bool(fg[5, 5]))
        self.assertTrue(bool(fg[50, 50]))

    def test_erode_px_monotonic(self) -> None:
        p = _save_img(_make_spoked_wheel((255, 255, 255)), self.td / "wheel_er.png")
        counts = []
        for e in (0, 1, 2, 3):
            _rgb, fg = baker._extract_fg_mask(p, remove_holes=True, erode_px=e)
            counts.append(int(fg.sum()))
        self.assertGreaterEqual(counts[0], counts[1])
        self.assertGreaterEqual(counts[1], counts[2])
        self.assertGreaterEqual(counts[2], counts[3])

    def test_thin_dark_outline_and_sign_bracket_preserved(self) -> None:
        img = np.full((120, 120, 3), 255, dtype=np.uint8)
        # 1px near-white anti-alias fringe around a 3px dark iron bracket + hanging wooden sign
        img[29:34, 20:90] = (218, 218, 218)
        img[30:33, 20:90] = (28, 26, 24)
        # Chain loop with a tiny enclosed pure-white 3x3 hole
        img[33:42, 42:49] = (32, 32, 32)
        img[36:39, 44:47] = (255, 255, 255)
        # Solid wooden sign
        img[42:72, 30:75] = (112, 78, 48)
        p = _save_img(img, self.td / "sign.png")
        _rgb, fg = baker._extract_fg_mask(p, remove_holes=True, erode_px=2)
        self.assertTrue(bool(fg[31, 60]), "Thin 3px dark bracket must NOT be eroded away")
        self.assertTrue(bool(fg[56, 52]), "Hanging wooden sign must remain foreground")
        self.assertFalse(bool(fg[29, 60]), "Near-white anti-alias fringe should be trimmed")
        self.assertFalse(bool(fg[37, 45]), "Tiny enclosed pure-white chain-link gap should be removed")

    def test_return_info_diagnostics(self) -> None:
        p = _save_img(_make_spoked_wheel((255, 0, 255)), self.td / "info_chroma.png")
        _rgb, _fg, info = baker._extract_fg_mask(p, remove_holes=True, erode_px=2, return_info=True)
        self.assertEqual(info["bg_mode"], "chroma")
        self.assertGreater(info["holes_removed_px"], 0)
        self.assertTrue(0.0 < info["fg_ratio"] < 1.0)


class TestBleedAtlasAndPBR(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="triposg_pbr_")
        self.td = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_bleed_voronoi_and_inpaint(self) -> None:
        src = _save_img(_make_spoked_wheel((255, 0, 255)), self.td / "src.png")
        out_v = self.td / "voronoi.png"
        out_i = self.td / "inpaint.png"
        baker._prepare_ortho_bleed(src, out_v, fill_mode="voronoi")
        baker._prepare_ortho_bleed(src, out_i, fill_mode="inpaint")
        self.assertTrue(out_v.is_file())
        self.assertTrue(out_i.is_file())
        arr_v = np.asarray(Image.open(out_v).convert("RGB"))
        arr_i = np.asarray(Image.open(out_i).convert("RGB"))
        # Neither output should contain pure magenta background bleed in the interior
        self.assertLess(int(((arr_v[..., 0] > 230) & (arr_v[..., 1] < 25) & (arr_v[..., 2] > 230)).sum()), 10)
        self.assertLess(int(((arr_i[..., 0] > 230) & (arr_i[..., 1] < 25) & (arr_i[..., 2] > 230)).sum()), 10)

    def test_auto_pbr_distinguishes_metal_from_wood(self) -> None:
        # Left half: dark neutral steel/iron with crisp rivets; Right half: warm matte brown wood grain
        atlas = np.zeros((128, 128, 3), dtype=np.uint8)
        atlas[:, :64] = (78, 82, 88)
        for ry in range(16, 128, 24):
            for rx in range(12, 60, 20):
                atlas[ry - 2:ry + 2, rx - 2:rx + 2] = (145, 150, 156)
        atlas[:, 64:] = (132, 84, 46)
        atlas[:, 64::8] = (108, 66, 36)
        albedo_p = _save_img(atlas, self.td / "albedo.png")
        norm_p = self.td / "normal.png"
        rough_p = self.td / "rough.png"
        metal_p = self.td / "metal.png"
        baker._synthesize_auto_pbr(
            albedo_atlas_path=albedo_p,
            out_normal_atlas=norm_p,
            out_roughness_atlas=rough_p,
            out_metallic_atlas=metal_p,
            base_roughness=0.62,
            generate_normal=True,
        )
        m_arr = np.asarray(Image.open(metal_p).convert("L"), dtype=np.float32) / 255.0
        r_arr = np.asarray(Image.open(rough_p).convert("L"), dtype=np.float32) / 255.0
        self.assertTrue(norm_p.is_file())
        self.assertGreater(float(m_arr[:, 10:54].mean()), float(m_arr[:, 74:118].mean()) + 0.25,
                           "Metal region should have noticeably higher metallic value than warm wood")
        self.assertLess(float(r_arr[:, 10:54].mean()), float(r_arr[:, 74:118].mean()) - 0.10,
                        "Metal region should be smoother (lower roughness) than warm matte wood")

    def test_hex_atlas_with_top_view(self) -> None:
        colors = [
            ("f", (220, 40, 40)),
            ("b", (40, 220, 40)),
            ("l", (40, 80, 220)),
            ("r", (220, 200, 40)),
            ("t", (40, 220, 220)),
        ]
        paths = {}
        for k, col in colors:
            paths[k] = _save_img(np.full((64, 64, 3), col, dtype=np.uint8), self.td / f"{k}.png")
        out_a = self.td / "hex_atlas.png"
        baker._build_hex_atlas(
            paths["f"], paths["b"], paths["l"], paths["r"], paths["t"],
            out_a, tex_size=256, ps1=False, style_name="pbr_clean",
        )
        arr = np.asarray(Image.open(out_a).convert("RGB"))
        self.assertEqual(arr.shape, (256, 256, 3))
        # Row 0 (front/back), Row 1 (left/right), Row 2 (top / darkened bottom)
        self.assertGreater(int(arr[40, 64, 0]), 200)   # Front red
        self.assertGreater(int(arr[40, 192, 1]), 200)  # Back green
        self.assertGreater(int(arr[128, 64, 2]), 200)  # Left blue
        self.assertGreater(int(arr[128, 192, 0]), 200) # Right yellow
        self.assertGreater(int(arr[216, 64, 1]), 200)  # Top cyan
        self.assertLess(int(arr[216, 192, 1]), int(arr[216, 64, 1])) # Bottom darkened top


class TestMeshRepairContract(unittest.TestCase):
    def test_bake_script_uses_adaptive_watertight_repair_without_dissolve(self) -> None:
        script = baker._BLENDER_BAKE_SCRIPT
        self.assertIn("BakeVoxelRemesh", script)
        self.assertIn("BakeSolidify", script)
        self.assertIn("mesh_repair_used", script)
        self.assertNotIn("BakePlanar", script)
        self.assertNotIn('decimate_type = "DISSOLVE"', script)

    def test_seamless_blend_mode_wired(self) -> None:
        self.assertTrue(callable(getattr(baker, "_build_seamless_blend_atlas", None)))
        self.assertIn("smart_project", baker._BLENDER_BAKE_SCRIPT)
        self.assertIn("BLEND_UNWRAP_JSON=", baker._BLENDER_BAKE_SCRIPT)


if __name__ == "__main__":
    unittest.main()
