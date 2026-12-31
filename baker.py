#!/usr/bin/env python3
"""
baker.py
Standalone Blender 4+/5+ mesh cleanup, decimation, UV projection & atlas baker for TripoSG Studio.
Supports:
  - 2-stage curvature-safe decimation (dust-island removal + planar dissolve + collapse)
  - Front/Back Split UV or Box/Tri-Planar UV projection
  - Pivot origin placement (bottom / center / handle)
  - Optional Retro/PS1 Look (flat shading, RGB555 quantization, Closest/Nearest filtering)
  - Optional gltfpack compression (skipped cleanly with warning if gltfpack is not on PATH)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from rigging import locate_blender


def _locate_gltfpack() -> Optional[str]:
    env_bin = os.environ.get("GLTFPACK_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    return shutil.which("gltfpack")


def _extract_fg_mask(
    img_path: Path,
    remove_holes: bool = True,
    erode_px: int = 1,
    return_info: bool = False,
):
    """Return (rgb, fg_mask[, info]) using alpha, 4-corner backdrop detection,
    optional flat interior-hole removal, and color-aware boundary de-fringing."""
    import cv2
    import numpy as np
    from PIL import Image

    erode_px = max(0, min(3, int(erode_px)))
    rgba = np.asarray(Image.open(img_path).convert("RGBA"))
    rgb = rgba[:, :, :3].copy()
    alpha = rgba[:, :, 3]
    has_alpha = float((alpha < 250).mean()) >= 0.01

    if has_alpha:
        fg = alpha > 24
        er_applied = 0
        if erode_px > 0 and fg.any():
            kernel = np.ones((3, 3), np.uint8)
            base_sum = int(fg.sum())
            for _ in range(erode_px):
                fg_in = cv2.erode(fg.astype(np.uint8), kernel, iterations=1) > 0
                border = fg & (~fg_in)
                # Only peel semi-transparent anti-alias halo pixels; keep crisp opaque edges intact.
                fringe = border & (alpha < 215)
                if not fringe.any():
                    break
                fg_next = fg & (~fringe)
                if int(fg_next.sum()) < int(0.55 * base_sum):
                    break
                fg = fg_next
                er_applied += 1
        if return_info:
            return rgb, fg, {
                "bg_mode": "alpha",
                "bg_rgb": [0, 0, 0],
                "fg_ratio": round(float(fg.mean()), 4),
                "holes_removed_px": 0,
                "erode_applied": er_applied,
            }
        return rgb, fg

    h, w = rgb.shape[:2]
    ps = max(4, min(16, min(h, w) // 32))
    corners = np.concatenate([
        rgb[:ps, :ps].reshape(-1, 3),
        rgb[:ps, -ps:].reshape(-1, 3),
        rgb[-ps:, :ps].reshape(-1, 3),
        rgb[-ps:, -ps:].reshape(-1, 3),
    ], axis=0)
    bg_rgb = np.median(corners, axis=0).astype(np.float32)
    bg_sat = float(bg_rgb.max() - bg_rgb.min())
    is_chroma = bg_sat >= 40.0
    is_white_bg = (float(bg_rgb.min()) >= 230.0) and (bg_sat <= 20.0)
    bg_mode = "chroma" if is_chroma else ("white" if is_white_bg else "neutral")

    diff = np.abs(rgb.astype(np.float32) - bg_rgb[None, None, :]).max(axis=2)
    sat = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)

    if is_chroma:
        cand_bg = (diff <= 42.0).astype(np.uint8)
    elif is_white_bg:
        cand_bg = ((rgb.min(axis=2) >= 232) & (sat <= 18)).astype(np.uint8)
    else:
        cand_bg = (diff <= 22.0).astype(np.uint8)

    _, labels = cv2.connectedComponents(cand_bg, connectivity=4)
    border_labels = (
        set(np.unique(labels[0, :]).tolist())
        | set(np.unique(labels[-1, :]).tolist())
        | set(np.unique(labels[:, 0]).tolist())
        | set(np.unique(labels[:, -1]).tolist())
    )
    border_labels.discard(0)
    bg_outer = np.isin(labels, list(border_labels))

    bg_holes = np.zeros_like(bg_outer)
    if remove_holes:
        if is_chroma:
            bg_holes = (cand_bg > 0) & (~bg_outer)
        else:
            gray = rgb.mean(axis=2).astype(np.float32)
            mean_g = cv2.boxFilter(gray, cv2.CV_32F, (5, 5))
            sq_g = cv2.boxFilter(gray * gray, cv2.CV_32F, (5, 5))
            std_g = np.sqrt(np.maximum(0.0, sq_g - mean_g * mean_g))
            tight_bg = (diff <= 14.0) & (~bg_outer)
            if is_white_bg:
                tight_bg = tight_bg & (sat <= 12)
            n_cc, cc_lbl, cc_stats, _ = cv2.connectedComponentsWithStats(tight_bg.astype(np.uint8), connectivity=4)
            k3 = np.ones((3, 3), np.uint8)
            rgb_min = rgb.min(axis=2)
            for cid in range(1, n_cc):
                area = int(cc_stats[cid, cv2.CC_STAT_AREA])
                if area < 2:
                    continue
                cmask = cc_lbl == cid
                if area < 12:
                    # Tiny enclosed gaps (e.g. chain links / rope loops): only remove if pure flat white
                    # surrounded by clearly darker pixels so tiny specular highlights stay intact.
                    if not is_white_bg:
                        continue
                    if float(np.max(diff[cmask])) > 6.0 or float(np.max(sat[cmask])) > 6 or int(rgb_min[cmask].min()) < 246:
                        continue
                    ring = (cv2.dilate(cmask.astype(np.uint8), k3, iterations=1) > 0) & (~cmask)
                    if ring.any() and float(np.median(gray[ring])) < 205.0:
                        bg_holes |= cmask
                    continue
                if area >= 64:
                    core = cv2.erode(cmask.astype(np.uint8), k3, iterations=1) > 0
                    if not core.any():
                        core = cmask
                else:
                    core = cmask
                if float(np.median(diff[core])) <= 7.0 and float(np.median(std_g[core])) <= 3.5:
                    bg_holes |= cmask
            if bg_holes.any():
                dil = cv2.dilate(bg_holes.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=1) > 0
                bg_holes = bg_holes | (dil & (cand_bg > 0) & (~bg_outer))

    fg = ~(bg_outer | bg_holes)
    fg_sum = int(fg.sum())
    er_applied = 0
    if erode_px > 0 and fg_sum > 0:
        # Color-aware boundary de-fringing: peel ONLY halo pixels blended toward the backdrop color,
        # preserving dark ink outlines, thin iron brackets, arrows, chains, and colored details.
        kernel = np.ones((3, 3), np.uint8)
        rgb_min = rgb.min(axis=2)
        for _ in range(erode_px):
            fg_in = cv2.erode(fg.astype(np.uint8), kernel, iterations=1) > 0
            border = fg & (~fg_in)
            if is_chroma:
                fringe = border & (diff <= 90.0)
            elif is_white_bg:
                fringe = border & (rgb_min >= 180) & (sat <= 38)
            else:
                fringe = border & (diff <= 48.0)
            if not fringe.any():
                break
            fg_next = fg & (~fringe)
            if int(fg_next.sum()) < int(0.55 * fg_sum):
                break
            fg = fg_next
            er_applied += 1
    if return_info:
        return rgb, fg, {
            "bg_mode": bg_mode,
            "bg_rgb": [int(round(float(bg_rgb[0]))), int(round(float(bg_rgb[1]))), int(round(float(bg_rgb[2])))],
            "fg_ratio": round(float(fg.mean()), 4),
            "holes_removed_px": int(bg_holes.sum()),
            "erode_applied": er_applied,
        }
    return rgb, fg


def _should_flip_back(front_path: Path, back_path: Path, remove_holes: bool = True, erode_px: int = 1) -> bool:
    """Detect whether back view is already aligned with front (flip_h=False) or mirrored 180° (flip_h=True)."""
    import cv2
    import numpy as np

    _, ffg = _extract_fg_mask(front_path, remove_holes=remove_holes, erode_px=erode_px)
    _, bfg = _extract_fg_mask(back_path, remove_holes=remove_holes, erode_px=erode_px)
    if not ffg.any() or not bfg.any():
        return True

    def _crop128(mask: "np.ndarray") -> "np.ndarray":
        ys, xs = np.nonzero(mask)
        sub = mask[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1].astype(np.uint8)
        return cv2.resize(sub, (128, 128), interpolation=cv2.INTER_NEAREST) > 0

    mf = _crop128(ffg)
    mb = _crop128(bfg)
    iou_direct = float((mf & mb).sum()) / max(1.0, float((mf | mb).sum()))
    iou_flip = float((mf & mb[:, ::-1]).sum()) / max(1.0, float((mf | mb[:, ::-1]).sum()))
    res = not (iou_direct > iou_flip + 0.08)
    print(f"[BAKE] Back alignment: flip_h={res} (iou_direct={iou_direct:.2f}, iou_flip={iou_flip:.2f})", flush=True)
    return res


def _check_side_alignment(front_path: Path, side_path: Path, label: str, remove_holes: bool = True, erode_px: int = 1) -> Dict[str, Any]:
    """Compare a side view's cropped vertical framing against Front and warn on major mismatch."""
    import numpy as np

    _, ffg = _extract_fg_mask(front_path, remove_holes=remove_holes, erode_px=erode_px)
    _, sfg = _extract_fg_mask(side_path, remove_holes=remove_holes, erode_px=erode_px)
    if not ffg.any() or not sfg.any():
        return {"ok": False, "label": label, "warning": "Empty foreground mask"}

    f_ys, f_xs = np.nonzero(ffg)
    s_ys, s_xs = np.nonzero(sfg)
    f_h = max(1.0, float(f_ys.max() - f_ys.min() + 1))
    s_h = max(1.0, float(s_ys.max() - s_ys.min() + 1))
    f_w = max(1.0, float(f_xs.max() - f_xs.min() + 1))
    s_w = max(1.0, float(s_xs.max() - s_xs.min() + 1))
    f_cy = float(f_ys.mean()) / max(1.0, float(ffg.shape[0]))
    s_cy = float(s_ys.mean()) / max(1.0, float(sfg.shape[0]))
    h_frac_f = f_h / max(1.0, float(ffg.shape[0]))
    h_frac_s = s_h / max(1.0, float(sfg.shape[0]))
    cy_delta = abs(f_cy - s_cy)
    h_ratio = h_frac_s / max(1e-3, h_frac_f)
    aspect_ratio = (s_w / s_h) / max(1e-3, (f_w / f_h))
    warn = ""
    if h_ratio < 0.72 or h_ratio > 1.38:
        warn = f"height ratio {h_ratio:.2f}x vs FRONT"
    elif cy_delta > 0.14:
        warn = f"vertical center drift {cy_delta:.2f} vs FRONT"
    if warn:
        print(f"[BAKE] Side alignment warning ({label.upper()}): {warn} (aspect={aspect_ratio:.2f}x)", flush=True)
    else:
        print(f"[BAKE] Side alignment OK ({label.upper()}): h_ratio={h_ratio:.2f}x, cy_delta={cy_delta:.2f}", flush=True)
    return {
        "ok": not warn,
        "label": label,
        "h_ratio": round(h_ratio, 3),
        "cy_delta": round(cy_delta, 3),
        "aspect_ratio": round(aspect_ratio, 3),
        "warning": warn,
    }


def _prepare_ortho_bleed(
    img_path: Path,
    out_path: Path,
    flip_h: bool = False,
    remove_holes: bool = True,
    erode_px: int = 1,
    fill_mode: str = "voronoi",
    out_mask_path: Optional[Path] = None,
) -> None:
    import cv2
    import numpy as np
    from PIL import Image

    rgb, fg = _extract_fg_mask(img_path, remove_holes=remove_holes, erode_px=erode_px)

    ys, xs = np.nonzero(fg)
    if len(xs) == 0 or len(ys) == 0:
        raise ValueError(f"No foreground detected in {img_path}")
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    rgb_c = rgb[y0:y1, x0:x1]
    fg_c = fg[y0:y1, x0:x1]

    inv_mask = (~fg_c).astype(np.uint8)
    if inv_mask.any():
        # Seed outward bleed from 3px INSIDE the foreground mask so JPEG/anti-aliased
        # halo fringes on white/chroma backdrops never radiate silver-white stripes onto
        # the 3D model's side seams. Keep original rgb_c inside fg_c untouched!
        seed_fg = cv2.erode(fg_c.astype(np.uint8), np.ones((7, 7), np.uint8), iterations=1) > 0
        if int(seed_fg.sum()) < max(16, int(0.15 * int(fg_c.sum()))):
            seed_fg = cv2.erode(fg_c.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
        if not seed_fg.any():
            seed_fg = fg_c
        # Also pull outward bleed away from bright near-neutral edge pixels (common AA/ink halos)
        # when we have plenty of interior colored pixels, without modifying fg_c itself.
        rgb_min_c = rgb_c.min(axis=2)
        sat_c = rgb_c.max(axis=2).astype(np.int16) - rgb_min_c.astype(np.int16)
        border_rgb = rgb_c[~fg_c]
        is_bright_bg = border_rgb.size > 0 and float(np.median(border_rgb)) >= 215.0
        if is_bright_bg:
            clean_seed = seed_fg & (~((rgb_min_c >= 190) & (sat_c <= 36)))
            if int(clean_seed.sum()) >= max(32, int(0.35 * int(seed_fg.sum()))):
                seed_fg = clean_seed

        # Also clean the outermost 3px AA rim ring around fg_c *only* where bright desaturated halo lives
        # so Smart UV sampling right at the silhouette never grabs pale gray-white fringe rays.
        fg_keep = fg_c.copy()
        if is_bright_bg:
            fg_inner3 = cv2.erode(fg_c.astype(np.uint8), np.ones((7, 7), np.uint8), iterations=1) > 0
            halo_ring = fg_c & (~fg_inner3) & (rgb_min_c >= 165) & (sat_c <= 42)
            if int((fg_c & (~halo_ring)).sum()) >= int(0.60 * int(fg_c.sum())):
                fg_keep = fg_c & (~halo_ring)

        inv_seed = (~seed_fg).astype(np.uint8)
        if fill_mode == "inpaint":
            bled = cv2.inpaint(rgb_c, inv_seed * 255, inpaintRadius=7, flags=cv2.INPAINT_TELEA)
            bled[fg_keep] = rgb_c[fg_keep]
        else:
            _, labels = cv2.distanceTransformWithLabels(inv_seed, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            fg_rgb = rgb_c[seed_fg]
            fg_lbls = labels[seed_fg]
            lut = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
            lut[fg_lbls] = fg_rgb
            bled = lut[labels]
            bled[fg_keep] = rgb_c[fg_keep]
    else:
        bled = rgb_c

    out_img = Image.fromarray(bled, mode="RGB")
    if flip_h:
        out_img = out_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    out_img.save(out_path)
    if out_mask_path is not None:
        mask_arr = (fg_keep.astype(np.uint8) * 255) if inv_mask.any() else np.full(fg_c.shape, 255, dtype=np.uint8)
        m_img = Image.fromarray(mask_arr, mode="L")
        if flip_h:
            m_img = m_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        m_img.save(out_mask_path)


def _apply_style_post(atlas: "np.ndarray", style_name: str) -> "np.ndarray":
    import cv2
    import numpy as np

    if style_name == "ps1_retro":
        return np.clip(((atlas >> 3) << 3) + 4, 0, 255).astype(np.uint8)
    if style_name == "stylized":
        hsv = cv2.cvtColor(atlas, cv2.COLOR_RGB2HSV).astype(np.float32)
        hsv[..., 1] = np.clip(hsv[..., 1] * 1.12, 0.0, 255.0)
        hsv[..., 2] = np.clip((hsv[..., 2] - 128.0) * 1.06 + 132.0, 0.0, 255.0)
        return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB)
    return atlas


def _synthesize_auto_pbr(
    albedo_atlas_path: Path,
    out_normal_atlas: Optional[Path],
    out_roughness_atlas: Optional[Path],
    out_metallic_atlas: Optional[Path] = None,
    base_roughness: float = 0.62,
    generate_normal: bool = True,
    atlas_layout: str = "quad",
) -> None:
    """Derive multi-scale tangent-space normal, micro-roughness & metalness maps from any albedo atlas.

    Separates neutral/cool low-saturation dark-to-mid metal/iron/rivet regions (higher metallic,
    lower roughness) from warm/saturated dielectric wood, fabric, leather, and skin regions.
    """
    import cv2
    import numpy as np
    from PIL import Image

    rgb = np.asarray(Image.open(albedo_atlas_path).convert("RGB"), dtype=np.uint8)
    h, w = rgb.shape[:2]
    gray = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.float32) / 255.0
    smooth = cv2.bilateralFilter(gray, d=5, sigmaColor=0.08, sigmaSpace=3.0)

    gx3 = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3) * 1.8
    gy3 = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3) * 1.8

    if generate_normal and out_normal_atlas is not None:
        gx7 = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=7) * 0.14
        gy7 = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=7) * 0.14
        gx = 0.55 * gx3 + 0.45 * gx7
        gy = 0.55 * gy3 + 0.45 * gy7
        nz = np.ones_like(gray, dtype=np.float32)
        vec = np.stack([-gx, gy, nz], axis=2)
        vec /= np.maximum(1e-5, np.linalg.norm(vec, axis=2, keepdims=True))
        pad = max(2, int(round(min(h, w) * 0.02)))
        fade = np.ones((h, w), dtype=np.float32)
        ramp = np.linspace(0.0, 1.0, pad, dtype=np.float32)
        fade[:pad, :] = np.minimum(fade[:pad, :], ramp[:, None])
        fade[-pad:, :] = np.minimum(fade[-pad:, :], ramp[::-1, None])
        fade[:, :pad] = np.minimum(fade[:, :pad], ramp[None, :])
        fade[:, -pad:] = np.minimum(fade[:, -pad:], ramp[None, ::-1])
        # Also flatten normal across internal atlas cell dividers to prevent seam ridges
        if atlas_layout in ("split", "quad", "hex"):
            half_w = w // 2
            lo, hi = max(0, half_w - pad), min(w, half_w + pad)
            if hi > half_w:
                fade[:, half_w:hi] = np.minimum(fade[:, half_w:hi], ramp[:hi - half_w][None, :])
            if half_w > lo:
                fade[:, lo:half_w] = np.minimum(fade[:, lo:half_w], ramp[:half_w - lo][::-1][None, :])
        if atlas_layout == "quad":
            half_h = h // 2
            lo, hi = max(0, half_h - pad), min(h, half_h + pad)
            if hi > half_h:
                fade[half_h:hi, :] = np.minimum(fade[half_h:hi, :], ramp[:hi - half_h][:, None])
            if half_h > lo:
                fade[lo:half_h, :] = np.minimum(fade[lo:half_h, :], ramp[:half_h - lo][::-1][:, None])
        elif atlas_layout == "hex":
            for div in (h // 3, (2 * h) // 3):
                lo, hi = max(0, div - pad), min(h, div + pad)
                if hi > div:
                    fade[div:hi, :] = np.minimum(fade[div:hi, :], ramp[:hi - div][:, None])
                if div > lo:
                    fade[lo:div, :] = np.minimum(fade[lo:div, :], ramp[:div - lo][::-1][:, None])
        flat = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        vec = flat + (vec - flat) * fade[..., None]
        n_u8 = _renorm_tangent_normal(np.clip(np.round((vec + 1.0) * 127.5), 0, 255).astype(np.uint8))
        out_normal_atlas.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(n_u8, mode="RGB").save(out_normal_atlas, format="PNG")

    # Heuristic metal/rivet separation vs dielectric wood/cloth/skin
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV).astype(np.float32)
    hue_deg = hsv[..., 0] * 2.0  # 0..360
    sat = hsv[..., 1] / 255.0
    val = hsv[..., 2] / 255.0
    # Neutral/cool steel favors low saturation (or slight cool blue-steel tint)
    cool_steel = ((hue_deg >= 180.0) & (hue_deg <= 255.0)).astype(np.float32)
    sat_limit = 0.24 + 0.10 * cool_steel
    sat_score = np.clip((sat_limit - sat) / 0.18, 0.0, 1.0)
    # Dark-to-mid iron/steel/gunmetal peaks around val 0.34..0.55; chalk-white cloth & soot drop off
    val_score = np.clip(1.0 - np.abs(val - 0.38) / 0.38, 0.0, 1.0)
    # Bevels, rivets, specular edge spikes boost metallic confidence
    grad_e = np.sqrt(gx3 * gx3 + gy3 * gy3)
    edge_score = np.clip(0.55 + grad_e * 0.85, 0.0, 1.0)
    raw_metal = sat_score * val_score * edge_score
    # Suppress warm brown/orange/red hues strictly (wood, leather, cloth, skin)
    warm_mask = ((hue_deg >= 5.0) & (hue_deg <= 58.0) & (sat >= 0.14)).astype(np.float32)
    raw_metal *= (1.0 - 0.90 * warm_mask)
    metal_smooth = cv2.GaussianBlur(raw_metal, (0, 0), sigmaX=1.1)
    metal_map = np.clip(metal_smooth * 0.92, 0.0, 0.88)

    if out_metallic_atlas is not None:
        m_u8 = np.clip(np.round(metal_map * 255.0), 0, 255).astype(np.uint8)
        out_metallic_atlas.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(np.dstack([m_u8, m_u8, m_u8]), mode="RGB").save(out_metallic_atlas, format="PNG")

    if out_roughness_atlas is not None:
        blur_lg = cv2.GaussianBlur(smooth, (0, 0), sigmaX=max(2.0, min(h, w) * 0.02))
        cavity = np.clip(blur_lg - smooth, -0.35, 0.35)
        detail = np.abs(gray - smooth)
        rough = base_roughness + (0.5 - smooth) * 0.22 + cavity * 0.42 + detail * 0.30 - metal_map * 0.34
        rough_u8 = np.clip(np.round(np.clip(rough, 0.18, 0.94) * 255.0), 0, 255).astype(np.uint8)
        out_roughness_atlas.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(np.dstack([rough_u8, rough_u8, rough_u8]), mode="RGB").save(out_roughness_atlas, format="PNG")


def _build_split_atlas(front_bleed: Path, back_bleed: Path, out_atlas: Path, tex_size: int, ps1: bool, style_name: str = "") -> None:
    import numpy as np
    from PIL import Image

    half = tex_size // 2
    half_w = max(8, int(round(tex_size * 0.46)))
    full_h = max(8, int(round(tex_size * 0.96)))
    left_x0 = int(round(tex_size * 0.02))
    right_x0 = int(round(tex_size * 0.52))
    top_y0 = tex_size - (int(round(tex_size * 0.02)) + full_h)

    f_arr = np.asarray(Image.open(front_bleed).convert("RGB").resize((half_w, full_h), Image.Resampling.LANCZOS), dtype=np.uint8)
    b_arr = np.asarray(Image.open(back_bleed).convert("RGB").resize((half_w, full_h), Image.Resampling.LANCZOS), dtype=np.uint8)

    atlas = np.zeros((tex_size, tex_size, 3), dtype=np.uint8)
    atlas[top_y0:top_y0 + full_h, :left_x0] = f_arr[:, 0:1]
    atlas[top_y0:top_y0 + full_h, left_x0:left_x0 + half_w] = f_arr
    atlas[top_y0:top_y0 + full_h, left_x0 + half_w:half] = f_arr[:, -1:]
    atlas[:top_y0, :half] = atlas[top_y0:top_y0 + 1, :half]
    atlas[top_y0 + full_h:, :half] = atlas[top_y0 + full_h - 1:top_y0 + full_h, :half]

    atlas[top_y0:top_y0 + full_h, half:right_x0] = b_arr[:, 0:1]
    atlas[top_y0:top_y0 + full_h, right_x0:right_x0 + half_w] = b_arr
    atlas[top_y0:top_y0 + full_h, right_x0 + half_w:] = b_arr[:, -1:]
    atlas[:top_y0, half:] = atlas[top_y0:top_y0 + 1, half:]
    atlas[top_y0 + full_h:, half:] = atlas[top_y0 + full_h - 1:top_y0 + full_h, half:]

    eff_style = style_name or ("ps1_retro" if ps1 else "pbr_clean")
    atlas = _apply_style_post(atlas, eff_style)

    out_atlas.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGB").save(out_atlas)


def _place_quad(atlas: "np.ndarray", arr: "np.ndarray", row_off: int, col_off: int, half: int, pad: int, q_size: int) -> None:
    y0 = row_off + pad
    x0 = col_off + pad
    atlas[y0:y0 + q_size, x0:x0 + q_size] = arr
    atlas[y0:y0 + q_size, col_off:x0] = arr[:, 0:1]
    atlas[y0:y0 + q_size, x0 + q_size:col_off + half] = arr[:, -1:]
    atlas[row_off:y0, col_off:col_off + half] = atlas[y0:y0 + 1, col_off:col_off + half]
    atlas[y0 + q_size:row_off + half, col_off:col_off + half] = atlas[y0 + q_size - 1:y0 + q_size, col_off:col_off + half]


def _build_quad_atlas(
    front_bleed: Path,
    back_bleed: Path,
    left_bleed: Path,
    right_bleed: Path,
    out_atlas: Path,
    tex_size: int,
    ps1: bool,
    style_name: str = "",
) -> None:
    """Compose a 2x2 F/B/L/R quadrant atlas with edge-clamped gutters (no seam bleed)."""
    import numpy as np
    from PIL import Image

    half = tex_size // 2
    pad = max(2, int(round(tex_size * 0.02)))
    q_size = max(8, half - 2 * pad)

    def _load(p: Path) -> np.ndarray:
        return np.asarray(Image.open(p).convert("RGB").resize((q_size, q_size), Image.Resampling.LANCZOS), dtype=np.uint8)

    atlas = np.zeros((tex_size, tex_size, 3), dtype=np.uint8)
    _place_quad(atlas, _load(front_bleed), 0, 0, half, pad, q_size)        # Top-Left: FRONT
    _place_quad(atlas, _load(back_bleed), 0, half, half, pad, q_size)      # Top-Right: BACK
    _place_quad(atlas, _load(left_bleed), half, 0, half, pad, q_size)      # Bottom-Left: LEFT
    _place_quad(atlas, _load(right_bleed), half, half, half, pad, q_size)  # Bottom-Right: RIGHT

    eff_style = style_name or ("ps1_retro" if ps1 else "pbr_clean")
    atlas = _apply_style_post(atlas, eff_style)

    out_atlas.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGB").save(out_atlas)


def _renorm_tangent_normal(arr: "np.ndarray") -> "np.ndarray":
    import numpy as np

    v = arr.astype(np.float32) / 127.5 - 1.0
    norm = np.linalg.norm(v, axis=2, keepdims=True)
    bad = norm[..., 0] < 1e-4
    v[bad] = [0.0, 0.0, 1.0]
    norm[bad] = 1.0
    v = v / norm
    return np.clip(np.round((v + 1.0) * 127.5), 0, 255).astype(np.uint8)


def _prepare_normal_bleed(normal_path: Path, ref_img_path: Optional[Path], out_path: Path, flip_h: bool = False) -> None:
    """Crop tangent-space normal map foreground and pad outside with flat (128,128,255)."""
    import cv2
    import numpy as np
    from PIL import Image

    arr = np.asarray(Image.open(normal_path).convert("RGBA"))
    rgb = arr[..., :3].copy()
    alpha = arr[..., 3]
    h, w = rgb.shape[:2]

    fg = None
    if float((alpha < 250).mean()) >= 0.01:
        cand = alpha > 15
        frac = float(cand.mean())
        if 0.03 <= frac <= 0.96:
            fg = cand
    if fg is None:
        dev = (
            np.abs(rgb[..., 0].astype(np.int16) - 128)
            + np.abs(rgb[..., 1].astype(np.int16) - 128)
            + np.abs(rgb[..., 2].astype(np.int16) - 255)
        )
        cand = dev > 18
        frac = float(cand.mean())
        if 0.03 <= frac <= 0.96:
            fg = cand
    if fg is None and ref_img_path and ref_img_path.is_file():
        _, rfg = _extract_fg_mask(ref_img_path)
        if rfg.any():
            fg = cv2.resize(rfg.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0

    if fg is not None and fg.any():
        # Filter out small isolated corner watermarks (e.g. Gemini diamond) on flat purple bg
        n_cc, cc_lbl, cc_stats, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8), connectivity=8)
        if n_cc > 2:
            areas = cc_stats[1:, cv2.CC_STAT_AREA]
            max_area = int(areas.max())
            keep_ids = [i + 1 for i, a in enumerate(areas) if a >= max(32, int(max_area * 0.015))]
            if keep_ids:
                fg = np.isin(cc_lbl, keep_ids)
        ys, xs = np.nonzero(fg)
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        rgb_c = rgb[y0:y1, x0:x1].copy()
        fg_c = fg[y0:y1, x0:x1]
        rgb_c[~fg_c] = (128, 128, 255)
    else:
        rgb_c = rgb

    if flip_h:
        rgb_c = rgb_c[:, ::-1, :].copy()
        rgb_c[..., 0] = 255 - rgb_c[..., 0]

    Image.fromarray(_renorm_tangent_normal(rgb_c), mode="RGB").save(out_path, format="PNG")


def _place_cell(
    atlas: "np.ndarray",
    arr: "np.ndarray",
    row0: int,
    row1: int,
    col0: int,
    col1: int,
    pad: int,
) -> tuple[float, float, float, float]:
    """Place an image inside [row0:row1, col0:col1] with edge-clamped gutters; return Blender UV (u0, u1, v0, v1)."""
    import numpy as np
    from PIL import Image

    tex_h, tex_w = atlas.shape[:2]
    inner_h = max(4, (row1 - row0) - 2 * pad)
    inner_w = max(4, (col1 - col0) - 2 * pad)
    resized = np.asarray(Image.fromarray(arr, mode="RGB").resize((inner_w, inner_h), Image.Resampling.LANCZOS), dtype=np.uint8)
    y0, x0 = row0 + pad, col0 + pad
    atlas[y0:y0 + inner_h, x0:x0 + inner_w] = resized
    atlas[y0:y0 + inner_h, col0:x0] = resized[:, 0:1]
    atlas[y0:y0 + inner_h, x0 + inner_w:col1] = resized[:, -1:]
    atlas[row0:y0, col0:col1] = atlas[y0:y0 + 1, col0:col1]
    atlas[y0 + inner_h:row1, col0:col1] = atlas[y0 + inner_h - 1:y0 + inner_h, col0:col1]
    u0 = x0 / float(tex_w)
    u1 = (x0 + inner_w) / float(tex_w)
    v0 = 1.0 - ((y0 + inner_h) / float(tex_h))
    v1 = 1.0 - (y0 / float(tex_h))
    return (u0, u1, v0, v1)


def _build_hex_atlas(
    front_bleed: Path,
    back_bleed: Path,
    left_bleed: Path,
    right_bleed: Path,
    top_bleed: Path,
    out_atlas: Path,
    tex_size: int,
    ps1: bool,
    style_name: str = "",
) -> Dict[str, tuple[float, float, float, float]]:
    """Compose a 2x3 F/B, L/R, TOP/BOTTOM atlas with edge-clamped gutters; return UV rect map."""
    import numpy as np
    from PIL import Image

    half = tex_size // 2
    r1 = tex_size // 3
    r2 = (2 * tex_size) // 3
    pad = max(2, int(round(tex_size * 0.015)))

    def _load(p: Path) -> np.ndarray:
        return np.asarray(Image.open(p).convert("RGB"), dtype=np.uint8)

    top_arr = _load(top_bleed)
    bot_arr = np.clip(top_arr.astype(np.float32) * 0.72, 0, 255).astype(np.uint8)

    atlas = np.zeros((tex_size, tex_size, 3), dtype=np.uint8)
    rects = {
        "front": _place_cell(atlas, _load(front_bleed), 0, r1, 0, half, pad),
        "back": _place_cell(atlas, _load(back_bleed), 0, r1, half, tex_size, pad),
        "left": _place_cell(atlas, _load(left_bleed), r1, r2, 0, half, pad),
        "right": _place_cell(atlas, _load(right_bleed), r1, r2, half, tex_size, pad),
        "top": _place_cell(atlas, top_arr, r2, tex_size, 0, half, pad),
        "bottom": _place_cell(atlas, bot_arr, r2, tex_size, half, tex_size, pad),
    }

    eff_style = style_name or ("ps1_retro" if ps1 else "pbr_clean")
    atlas = _apply_style_post(atlas, eff_style)

    out_atlas.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGB").save(out_atlas)
    return rects


def _build_normal_atlas(
    normal_path: Optional[Path],
    ref_front_path: Path,
    out_normal_atlas: Path,
    tex_size: int,
    use_quad_atlas: bool,
    normal_mode: str,
    work_dir: Path,
    normal_back_path: Optional[Path] = None,
    ref_back_path: Optional[Path] = None,
    back_flip_h: bool = True,
    has_top: bool = False,
) -> None:
    """Build lossless non-quantized tangent-space normal atlas matching the color atlas UV layout."""
    import numpy as np
    from PIL import Image

    out_normal_atlas.parent.mkdir(parents=True, exist_ok=True)
    if normal_mode == "uv":
        src_uv = normal_path or normal_back_path
        if not src_uv:
            return
        img = Image.open(src_uv).convert("RGB")
        if img.size != (tex_size, tex_size):
            img = img.resize((tex_size, tex_size), Image.Resampling.LANCZOS)
        Image.fromarray(_renorm_tangent_normal(np.asarray(img, dtype=np.uint8)), mode="RGB").save(out_normal_atlas, format="PNG")
        return

    n_front = work_dir / "n_front.png"
    n_back = work_dir / "n_back.png"
    if normal_path:
        _prepare_normal_bleed(normal_path, ref_front_path, n_front, flip_h=False)
    elif normal_back_path:
        _prepare_normal_bleed(normal_back_path, ref_back_path or ref_front_path, n_front, flip_h=back_flip_h)
    else:
        return

    if normal_back_path:
        _prepare_normal_bleed(normal_back_path, ref_back_path or ref_front_path, n_back, flip_h=back_flip_h)
    else:
        _prepare_normal_bleed(normal_path, ref_front_path, n_back, flip_h=True)

    atlas = np.full((tex_size, tex_size, 3), (128, 128, 255), dtype=np.uint8)
    half = tex_size // 2
    if has_top:
        r1 = tex_size // 3
        pad = max(2, int(round(tex_size * 0.015)))
        f_arr = _renorm_tangent_normal(np.asarray(Image.open(n_front).convert("RGB"), dtype=np.uint8))
        b_arr = _renorm_tangent_normal(np.asarray(Image.open(n_back).convert("RGB"), dtype=np.uint8))
        _place_cell(atlas, f_arr, 0, r1, 0, half, pad)
        _place_cell(atlas, b_arr, 0, r1, half, tex_size, pad)
    elif use_quad_atlas:
        pad = max(2, int(round(tex_size * 0.02)))
        q_size = max(8, half - 2 * pad)
        f_arr = _renorm_tangent_normal(np.asarray(Image.open(n_front).convert("RGB").resize((q_size, q_size), Image.Resampling.LANCZOS), dtype=np.uint8))
        b_arr = _renorm_tangent_normal(np.asarray(Image.open(n_back).convert("RGB").resize((q_size, q_size), Image.Resampling.LANCZOS), dtype=np.uint8))
        _place_quad(atlas, f_arr, 0, 0, half, pad, q_size)
        _place_quad(atlas, b_arr, 0, half, half, pad, q_size)
    else:
        half_w = max(8, int(round(tex_size * 0.46)))
        full_h = max(8, int(round(tex_size * 0.96)))
        left_x0 = int(round(tex_size * 0.02))
        right_x0 = int(round(tex_size * 0.52))
        top_y0 = tex_size - (int(round(tex_size * 0.02)) + full_h)
        f_arr = _renorm_tangent_normal(np.asarray(Image.open(n_front).convert("RGB").resize((half_w, full_h), Image.Resampling.LANCZOS), dtype=np.uint8))
        b_arr = _renorm_tangent_normal(np.asarray(Image.open(n_back).convert("RGB").resize((half_w, full_h), Image.Resampling.LANCZOS), dtype=np.uint8))
        atlas[top_y0:top_y0 + full_h, left_x0:left_x0 + half_w] = f_arr
        atlas[top_y0:top_y0 + full_h, right_x0:right_x0 + half_w] = b_arr

    Image.fromarray(atlas, mode="RGB").save(out_normal_atlas, format="PNG")


def _build_seamless_blend_atlas(
    geom_npz: Path,
    view_paths: Dict[str, Path],
    out_atlas: Path,
    tex_size: int,
    ps1: bool,
    style_name: str = "",
    view_masks: Optional[Dict[str, Path]] = None,
) -> None:
    """Bake a single seamless multi-view texture onto Smart-UV-Project islands.

    Uses smooth cosine-power normal weighting, orthographic Z-buffer visibility checks
    (preventing bleed-through from occluded limbs/bodies), and soft Telea inpainting
    across narrow grazing side-seam strips so Front+Back models avoid zig-zag seams
    and horizontal barcode stretching.
    """
    import cv2
    import numpy as np
    from PIL import Image

    with np.load(str(geom_npz)) as data:
        tri_pos = data["tri_pos"].astype(np.float32)  # (T, 3, 3)
        tri_nrm = data["tri_nrm"].astype(np.float32)  # (T, 3, 3)
        tri_uv = data["tri_uv"].astype(np.float32)    # (T, 3, 2)
        bmin = data["bmin"].astype(np.float32)
        bmax = data["bmax"].astype(np.float32)
    span = np.maximum(1e-5, bmax - bmin)

    H = W = max(64, int(tex_size))
    T = int(tri_pos.shape[0])

    # 1. Rasterize Smart UV triangles into tri_id buffer via OpenCV C++
    uv_px = np.empty_like(tri_uv)
    uv_px[..., 0] = np.clip(tri_uv[..., 0], 0.0, 1.0) * (W - 1)
    uv_px[..., 1] = np.clip(1.0 - tri_uv[..., 1], 0.0, 1.0) * (H - 1)
    tri_id = np.full((H, W), -1, dtype=np.int32)
    pts_int = np.rint(uv_px).astype(np.int32)
    for ti in range(T):
        cv2.fillConvexPoly(tri_id, pts_int[ti], ti)

    ys, xs = np.nonzero(tri_id >= 0)
    if len(xs) == 0:
        Image.new("RGB", (W, H), (128, 128, 128)).save(out_atlas)
        return

    tids = tri_id[ys, xs]
    p0 = uv_px[tids, 0]
    p1 = uv_px[tids, 1]
    p2 = uv_px[tids, 2]
    px = np.stack([xs.astype(np.float32), ys.astype(np.float32)], axis=1)

    v0 = p1 - p0
    v1 = p2 - p0
    v2 = px - p0
    denom = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
    safe = np.where(np.abs(denom) > 1e-8, denom, 1.0)
    w1 = (v2[:, 0] * v1[:, 1] - v1[:, 0] * v2[:, 1]) / safe
    w2 = (v0[:, 0] * v2[:, 1] - v2[:, 0] * v0[:, 1]) / safe
    w0 = 1.0 - w1 - w2
    w0 = np.clip(w0, 0.0, 1.0)
    w1 = np.clip(w1, 0.0, 1.0)
    w2 = np.clip(w2, 0.0, 1.0)
    wsum = np.maximum(1e-8, w0 + w1 + w2)
    w0 /= wsum
    w1 /= wsum
    w2 /= wsum

    # Smooth interpolated world position & unit normal per covered texel
    pos = (
        w0[:, None] * tri_pos[tids, 0]
        + w1[:, None] * tri_pos[tids, 1]
        + w2[:, None] * tri_pos[tids, 2]
    )
    nrm = (
        w0[:, None] * tri_nrm[tids, 0]
        + w1[:, None] * tri_nrm[tids, 1]
        + w2[:, None] * tri_nrm[tids, 2]
    )
    nrm_len = np.maximum(1e-6, np.linalg.norm(nrm, axis=1, keepdims=True))
    nrm /= nrm_len

    # Normalized [0, 1] bbox coords
    nx = np.clip((pos[:, 0] - bmin[0]) / span[0], 0.0, 1.0)
    ny = np.clip((pos[:, 1] - bmin[1]) / span[1], 0.0, 1.0)
    nz = np.clip((pos[:, 2] - bmin[2]) / span[2], 0.0, 1.0)

    # Triangle normalized coords for fast Z-buffer visibility checks
    tnx = np.clip((tri_pos[..., 0] - bmin[0]) / span[0], 0.0, 1.0)
    tny = np.clip((tri_pos[..., 1] - bmin[1]) / span[1], 0.0, 1.0)
    tnz = np.clip((tri_pos[..., 2] - bmin[2]) / span[2], 0.0, 1.0)

    has_side = ("left" in view_paths) or ("right" in view_paths)
    Z = 384

    def _build_zbuf(tu: np.ndarray, tv: np.ndarray, td: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        # Fast painter's-order back-to-front orthographic depth buffer (smallest td = closest)
        # Also returns winning triangle ID so curved triangles NEVER falsely self-occlude!
        order = np.argsort(-td.mean(axis=1))
        zbuf = np.ones((Z, Z), dtype=np.float32)
        ztri = np.full((Z, Z), -1, dtype=np.int32)
        pts = np.empty((T, 3, 2), dtype=np.int32)
        pts[..., 0] = np.clip(np.rint(tu * (Z - 1)), 0, Z - 1).astype(np.int32)
        pts[..., 1] = np.clip(np.rint(tv * (Z - 1)), 0, Z - 1).astype(np.int32)
        dmean = td.mean(axis=1).astype(np.float32)
        for ti in order:
            cv2.fillConvexPoly(zbuf, pts[ti], float(dmean[ti]))
            cv2.fillConvexPoly(ztri, pts[ti], int(ti))
        return zbuf, ztri

    def _fit_silhouette_shift(
        zbuf_arr: np.ndarray,
        fg_mask_u8: np.ndarray,
        view_name: str,
    ) -> Tuple[float, float, float]:
        """Coarse-to-fine IoU fit mapping (u,v) -> aligned input (u_in, v_in).

        Snaps slightly drifted Nano Banana / AI-generated side & back views back onto
        the real 3D mesh silhouette (paws, ears, scarf, tail) in ~0.06s.
        Returns (scale, dx_norm, dy_norm) where u_in = (u - 0.5) / s + 0.5 - dx_norm.
        """
        M = 96
        target = cv2.resize((zbuf_arr < 0.999).astype(np.uint8), (M, M), interpolation=cv2.INTER_NEAREST) > 0
        src = cv2.resize((fg_mask_u8 > 127).astype(np.uint8), (M, M), interpolation=cv2.INTER_NEAREST)
        t_area = int(target.sum())
        s_area = int(src.sum())
        if t_area < 20 or s_area < int(0.06 * M * M) or s_area > int(0.96 * M * M):
            return (1.0, 0.0, 0.0)

        def _iou(s: float, dx: float, dy: float) -> float:
            c = (M - 1) * 0.5
            mat = np.array([[s, 0.0, c * (1.0 - s) + dx], [0.0, s, c * (1.0 - s) + dy]], dtype=np.float32)
            warped = cv2.warpAffine(src, mat, (M, M), flags=cv2.INTER_NEAREST, borderValue=0) > 0
            inter = int((target & warped).sum())
            union = int((target | warped).sum())
            return float(inter) / max(1, union)

        base_iou = _iou(1.0, 0.0, 0.0)
        if base_iou >= 0.89:
            return (1.0, 0.0, 0.0)

        best_iou, best_s, best_dx, best_dy = base_iou, 1.0, 0.0, 0.0
        # Coarse search (bounded so genuinely mismatched views never blow up)
        for s in (0.90, 0.95, 1.00, 1.05, 1.10, 1.15):
            for dy in range(-10, 11, 2):
                for dx in range(-14, 15, 2):
                    sc = _iou(s, float(dx), float(dy))
                    if sc > best_iou:
                        best_iou, best_s, best_dx, best_dy = sc, s, float(dx), float(dy)
        # Fine 1px refine around best
        s0, dx0, dy0 = best_s, best_dx, best_dy
        for ds in (-0.025, 0.0, 0.025):
            s = max(0.86, min(1.18, s0 + ds))
            for dy in (dy0 - 1.0, dy0, dy0 + 1.0):
                for dx in (dx0 - 1.0, dx0, dx0 + 1.0):
                    sc = _iou(s, dx, dy)
                    if sc > best_iou:
                        best_iou, best_s, best_dx, best_dy = sc, s, dx, dy

        if best_iou < base_iou + 0.03:
            return (1.0, 0.0, 0.0)
        print(
            f"[BAKE] Auto-aligned {view_name.upper()} silhouette: "
            f"IoU {base_iou:.3f} -> {best_iou:.3f} (scale={best_s:.2f}, dx={best_dx/M:+.3f}, dy={best_dy/M:+.3f})",
            flush=True,
        )
        return (best_s, best_dx / float(M), best_dy / float(M))

    # View specs: (name, outward_cam_dir, u_tex, v_tex, depth_tex, tu_tri, tv_tri, td_tri)
    specs = [
        ("front", np.array([0.0, -1.0, 0.0], np.float32), nx, 1.0 - nz, ny, tnx, 1.0 - tnz, tny),
        ("back",  np.array([0.0,  1.0, 0.0], np.float32), nx, 1.0 - nz, 1.0 - ny, tnx, 1.0 - tnz, 1.0 - tny),
        ("left",  np.array([ 1.0, 0.0, 0.0], np.float32), ny, 1.0 - nz, 1.0 - nx, tny, 1.0 - tnz, 1.0 - tnx),
        ("right", np.array([-1.0, 0.0, 0.0], np.float32), 1.0 - ny, 1.0 - nz, nx, 1.0 - tny, 1.0 - tnz, tnx),
        ("top",   np.array([0.0,  0.0, 1.0], np.float32), nx, 1.0 - ny, 1.0 - nz, tnx, 1.0 - tny, 1.0 - tnz),
    ]

    accum_rgb = np.zeros((len(xs), 3), dtype=np.float32)
    accum_w = np.zeros((len(xs),), dtype=np.float32)
    best_vis_dot = np.full((len(xs),), -1.0, dtype=np.float32)
    min_edge_dist = np.full((len(xs),), 999.0, dtype=np.float32)
    dot_floor = 0.22 if not has_side else 0.04
    power = 3.2 if not has_side else 5.5

    for name, cdir, u_v, v_v, d_v, tu_t, tv_t, td_t in specs:
        vp = view_paths.get(name)
        if not vp or not Path(vp).is_file():
            continue
        v_img = np.asarray(Image.open(vp).convert("RGB"), dtype=np.uint8)
        vh, vw = v_img.shape[:2]

        raw_dot = nrm @ cdir
        zbuf, ztri = _build_zbuf(tu_t, tv_t, td_t)

        # Load silhouette mask early so we can snap slightly drifted side/back views to 3D geometry
        fg_m_full: Optional[np.ndarray] = None
        mp = (view_masks or {}).get(name)
        if mp and Path(mp).is_file():
            m_arr = np.asarray(Image.open(mp).convert("L"), dtype=np.uint8)
            if m_arr.shape[:2] != (vh, vw):
                m_arr = cv2.resize(m_arr, (vw, vh), interpolation=cv2.INTER_NEAREST)
            fg_m_full = (m_arr > 127).astype(np.uint8)

        # Snap BACK/LEFT/RIGHT gently onto the 3D silhouette (never shifts FRONT)
        u_samp, v_samp = u_v, v_v
        if name in ("left", "right", "back") and fg_m_full is not None:
            sc_a, dx_a, dy_a = _fit_silhouette_shift(zbuf, fg_m_full * 255, name)
            if sc_a != 1.0 or dx_a != 0.0 or dy_a != 0.0:
                u_samp = (u_v - 0.5) / sc_a + 0.5 - dx_a
                v_samp = (v_v - 0.5) / sc_a + 0.5 - dy_a

        fx = np.clip(u_samp * (vw - 1), 0.0, float(vw - 1))
        fy = np.clip(v_samp * (vh - 1), 0.0, float(vh - 1))
        x0 = fx.astype(np.int32)
        y0 = fy.astype(np.int32)
        x1 = np.minimum(x0 + 1, vw - 1)
        y1 = np.minimum(y0 + 1, vh - 1)
        dx_f = (fx - x0)[:, None]
        dy_f = (fy - y0)[:, None]
        sampled = (
            v_img[y0, x0].astype(np.float32) * ((1.0 - dx_f) * (1.0 - dy_f))
            + v_img[y0, x1].astype(np.float32) * (dx_f * (1.0 - dy_f))
            + v_img[y1, x0].astype(np.float32) * ((1.0 - dx_f) * dy_f)
            + v_img[y1, x1].astype(np.float32) * (dx_f * dy_f)
        )

        # Compute distance inside the 2D silhouette mask so outer contour ink lines
        # get downweighted on side-facing geometry (never erasing front/back details!).
        edge_d_sample: Optional[np.ndarray] = None
        if fg_m_full is not None:
            dist_in = cv2.distanceTransform(fg_m_full, cv2.DIST_L2, 5)
            # Normalize to 512px reference so outline rejection is resolution-independent
            dist_norm = dist_in * (512.0 / max(1.0, float(max(vh, vw))))
            edge_d_sample = dist_norm[y0, x0]

        zy = np.clip(np.rint(v_v * (Z - 1)).astype(np.int32), 0, Z - 1)
        zx = np.clip(np.rint(u_v * (Z - 1)).astype(np.int32), 0, Z - 1)
        # Slightly expand foreground occluder depth by 2 Z-buffer px so thin 1px white arm/paw
        # silhouette rims never print onto ribcages right alongside or behind limbs!
        zbuf_occ = cv2.erode(zbuf, np.ones((5, 5), np.uint8), iterations=1)
        z_ref = np.where(zbuf_occ[zy, zx] + 0.03 < d_v, zbuf_occ[zy, zx], zbuf[zy, zx])
        z_diff = d_v - z_ref
        t_vis = np.clip((0.032 - z_diff) / (0.032 - 0.008), 0.0, 1.0)
        vis = np.where(ztri[zy, zx] == tids, 1.0, t_vis * t_vis * (3.0 - 2.0 * t_vis)).astype(np.float32)

        # Strict zero-occlusion when 4 views exist (eliminates ghost second paw on ribs behind arms!);
        # on Front+Back-only models keep a tiny fallback so curved muscle/hip sides never turn into confetti holes.
        if has_side:
            eff_dot = np.where(vis > 0.25, raw_dot, -1.0)
            w = np.power(np.maximum(0.0, raw_dot + dot_floor), power) * vis
        else:
            eff_dot = np.where(vis > 0.25, raw_dot, raw_dot - 0.35)
            w = np.power(np.maximum(0.0, raw_dot + dot_floor), power) * (0.04 + 0.96 * vis)
        best_vis_dot = np.maximum(best_vis_dot, eff_dot)
        if edge_d_sample is not None and not has_side:
            edge_ok = np.clip((edge_d_sample - 2.0) / 5.0, 0.0, 1.0)
            front_keep = np.clip((raw_dot - 0.42) / 0.25, 0.0, 1.0)
            edge_factor = np.maximum(front_keep, 0.12 + 0.88 * edge_ok)
            w = w * edge_factor
            side_outline = (raw_dot < 0.55) & (edge_d_sample < 4.5)
            min_edge_dist = np.where(side_outline, np.minimum(min_edge_dist, edge_d_sample), min_edge_dist)
        accum_rgb += sampled * w[:, None]
        accum_w += w

    occluded_px = (accum_w < 1e-4)
    blended = np.where(
        occluded_px[:, None],
        0.0,
        accum_rgb / np.maximum(1e-6, accum_w[:, None]),
    )
    blended = np.clip(blended, 0.0, 255.0).astype(np.uint8)

    atlas = np.zeros((H, W, 3), dtype=np.uint8)
    cov = np.zeros((H, W), dtype=bool)
    cov_vis = np.zeros((H, W), dtype=bool)
    atlas[ys, xs] = blended
    cov[ys, xs] = True
    cov_vis[ys[~occluded_px], xs[~occluded_px]] = True

    # Voronoi-pad uncovered UV gutters AND strictly occluded ribcage/armpit pixels
    # from the nearest VISIBLE fur/cloth color (zero ghost second-paw bleed!).
    inv_vis = (~cov_vis).astype(np.uint8)
    inv_cov = (~cov).astype(np.uint8)
    dist_cov = None
    if inv_cov.any():
        dist_cov, _ = cv2.distanceTransformWithLabels(inv_cov, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    if inv_vis.any() and cov_vis.any():
        _, labels = cv2.distanceTransformWithLabels(inv_vis, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        lut = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
        lut[labels[cov_vis]] = atlas[cov_vis]
        atlas = lut[labels]

    # Bridge grazing side-seam strips, occluded armpit/ribcage spots, AND side-facing 2D ink contour lines
    # with Telea inpainting so hidden spots wrap cleanly in matching fur/cloth/leather colors.
    graze_thresh = 0.34 if not has_side else 0.14
    fade_end = 0.48 if not has_side else 0.24
    graze_px = occluded_px | (best_vis_dot < graze_thresh) | ((not has_side) & (min_edge_dist < 4.5))
    if graze_px.any() and (~graze_px).any():
        graze_mask = np.zeros((H, W), dtype=np.uint8)
        graze_mask[ys[graze_px], xs[graze_px]] = 255
        graze_mask = cv2.dilate(graze_mask, np.ones((5, 5), np.uint8), iterations=1)
        inpainted = cv2.inpaint(atlas, graze_mask, inpaintRadius=12, flags=cv2.INPAINT_TELEA).astype(np.float32)
        alpha_g = np.clip((fade_end - best_vis_dot) / max(1e-4, fade_end - graze_thresh), 0.0, 1.0)
        if not has_side:
            alpha_e = np.clip((5.0 - min_edge_dist) / 3.0, 0.0, 1.0)
            alpha_raw = np.maximum(alpha_g, alpha_e)
        else:
            alpha_raw = alpha_g
        alpha_v = (alpha_raw * alpha_raw * (3.0 - 2.0 * alpha_raw))[:, None]
        cur_f = atlas[ys, xs].astype(np.float32)
        atlas[ys, xs] = np.clip(cur_f * (1.0 - alpha_v) + inpainted[ys, xs] * alpha_v, 0.0, 255.0).astype(np.uint8)

        # Re-pad gutters cleanly after seam smoothing (keep 10px dilation bleed, neutralize far empty gutters)
        if inv_cov.any():
            dist_cov, labels = cv2.distanceTransformWithLabels(inv_cov, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            lut = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
            lut[labels[cov]] = atlas[cov]
            atlas = lut[labels]
    if dist_cov is not None:
        far_gutter = (~cov) & (dist_cov > 10.0)
        if far_gutter.any():
            bg_col = np.median(atlas[cov], axis=0).astype(np.uint8) if cov.any() else np.array([128, 128, 128], np.uint8)
            atlas[far_gutter] = bg_col

    eff_style = style_name or ("ps1_retro" if ps1 else "pbr_clean")
    atlas = _apply_style_post(atlas, eff_style)
    out_atlas.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(atlas, mode="RGB").save(out_atlas)


_BLENDER_BAKE_SCRIPT = r"""
import bpy, bmesh, json, math, os, sys
from collections import deque

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.import_scene.gltf(filepath=cfg["in_glb"])

meshes = [o for o in scene.objects if o.type == "MESH"]
if not meshes:
    raise RuntimeError("No mesh objects found in input GLB.")

bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
obj = bpy.context.view_layer.objects.active
obj.name = "BakedModel"

bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

yaw_map = {"-y": 0.0, "+y": math.pi, "+x": -math.pi * 0.5, "-x": math.pi * 0.5}
yaw = yaw_map.get(cfg.get("front_axis", "-y"), 0.0)
if abs(yaw) > 1e-5:
    obj.rotation_euler.z += yaw
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
xs = [c.x for c in coords]
ys = [c.y for c in coords]
zs = [c.z for c in coords]
span_x0 = max(1e-5, max(xs) - min(xs))
span_y0 = max(1e-5, max(ys) - min(ys))
span_z0 = max(1e-5, max(zs) - min(zs))
scale_mode = str(cfg.get("scale_mode", "height"))
target_h = float(cfg.get("target_height", 1.75))
snap_grid = max(0.1, float(cfg.get("snap_grid", 2.0)))
if scale_mode == "longest":
    ref_span = max(span_x0, span_y0, span_z0)
    s = target_h / ref_span if ref_span > 1e-5 and target_h > 0 else 1.0
elif scale_mode == "grid":
    ref_span = max(span_x0, span_y0)
    s = snap_grid / ref_span if ref_span > 1e-5 else 1.0
else:
    s = target_h / span_z0 if span_z0 > 1e-5 and target_h > 0 else 1.0
if abs(s - 1.0) > 1e-5:
    obj.scale = (s, s, s)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
xs = [c.x for c in coords]
ys = [c.y for c in coords]
zs = [c.z for c in coords]
pivot_mode = str(cfg.get("pivot", "bottom"))
sx_p = max(1e-5, max(xs) - min(xs))
sz_p = max(1e-5, max(zs) - min(zs))
if pivot_mode == "wrist":
    if sx_p >= sz_p:
        lo_band = [c for c in coords if c.x <= min(xs) + 0.25 * sx_p]
        hi_band = [c for c in coords if c.x >= max(xs) - 0.25 * sx_p]
        lo_y = (max(c.y for c in lo_band) - min(c.y for c in lo_band)) if lo_band else 0.0
        hi_y = (max(c.y for c in hi_band) - min(c.y for c in hi_band)) if hi_band else 0.0
        wrist_x = min(xs) if lo_y >= hi_y else max(xs)
        obj.location.x -= wrist_x
        obj.location.y -= 0.5 * (min(ys) + max(ys))
        obj.location.z -= 0.5 * (min(zs) + max(zs))
    else:
        obj.location.x -= 0.5 * (min(xs) + max(xs))
        obj.location.y -= 0.5 * (min(ys) + max(ys))
        obj.location.z -= min(zs)
else:
    obj.location.x -= 0.5 * (min(xs) + max(xs))
    obj.location.y -= 0.5 * (min(ys) + max(ys))
    if pivot_mode == "center":
        obj.location.z -= 0.5 * (min(zs) + max(zs))
    elif pivot_mode == "handle":
        obj.location.z -= (min(zs) + 0.15 * (max(zs) - min(zs)))
    else:
        obj.location.z -= min(zs)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

# Clean duplicate verts & tiny floating dust islands before repair/decimation
bm = bmesh.new()
bm.from_mesh(obj.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()

def _prune_small_islands(bmesh_obj, frac=0.005):
    bmesh_obj.verts.ensure_lookup_table()
    bmesh_obj.edges.ensure_lookup_table()
    total_v = len(bmesh_obj.verts)
    if total_v <= 0:
        return 0
    visited = set()
    comps = []
    for v in bmesh_obj.verts:
        if v.index in visited:
            continue
        comp = []
        q = deque([v])
        visited.add(v.index)
        while q:
            curr = q.popleft()
            comp.append(curr)
            for e in curr.link_edges:
                other = e.other_vert(curr)
                if other.index not in visited:
                    visited.add(other.index)
                    q.append(other)
        comps.append(comp)
    removed = 0
    if len(comps) > 1:
        comps.sort(key=len, reverse=True)
        min_keep = max(8, int(total_v * frac))
        to_del = []
        for comp in comps[1:]:
            if len(comp) < min_keep:
                to_del.extend(comp)
        if to_del:
            removed = len(to_del)
            bmesh.ops.delete(bmesh_obj, geom=to_del, context="VERTS")
    return removed

removed_dust = _prune_small_islands(bm, 0.005)
if removed_dust:
    print(f"[BAKE] Removed {removed_dust} dust vertices across small floating islands.", flush=True)

raw_nm = sum(1 for e in bm.edges if not e.is_manifold)
raw_tris_est = sum(max(1, len(f.verts) - 2) for f in bm.faces)
raw_vol = abs(bm.calc_volume(signed=True))
bm.to_mesh(obj.data)
bm.free()
obj.data.update()

dx, dy, dz = obj.dimensions.x, obj.dimensions.y, obj.dimensions.z
ref_span = max(1e-4, dx, dy, dz)
bbox_vol = max(1e-6, dx * dy * dz)
raw_fill = raw_vol / bbox_vol
target_faces = int(cfg.get("target_faces", 0) or 0)
req_repair = str(cfg.get("mesh_repair", "auto") or "auto").lower()
if req_repair not in ("auto", "solid", "remesh", "direct"):
    req_repair = "auto"

if req_repair == "solid":
    repair_used = "solid_full"
elif req_repair == "remesh":
    repair_used = "vox_only"
elif req_repair == "direct":
    repair_used = "direct"
else:
    # Already-watertight meshes (like A-pose humanoids/monsters with raw_fill ~0.09-0.15)
    # MUST skip SOLIDIFY + VOXEL remesh so thin fingers, claws, teeth & ears stay razor-sharp!
    if raw_nm <= 16 and raw_fill >= 0.05:
        repair_used = "direct"
    elif raw_fill < 0.08 or raw_nm > 100:
        repair_used = "solid_full"
    elif raw_fill < 0.16:
        repair_used = "solid_thin"
    else:
        repair_used = "vox_only"

print(
    f"[BAKE] Raw mesh: tris~{raw_tris_est}, non_manifold={raw_nm}, fill={raw_fill:.3f}, "
    f"repair={repair_used} (req={req_repair})",
    flush=True,
)

# Apply watertight repair (eliminates Swiss-cheese hollow shells, pinholes & non-manifold tears)
if repair_used in ("solid_full", "solid_thin", "vox_only") and (target_faces <= 0 or raw_tris_est > max(500, target_faces // 2) or raw_nm > 0):
    try:
        if repair_used == "solid_full":
            sol = obj.modifiers.new("BakeSolidify", type="SOLIDIFY")
            sol.thickness = 0.028 * ref_span
            sol.offset = 0.0
            sol.use_rim = True
            bpy.ops.object.modifier_apply(modifier=sol.name)
            vox_size = 0.007 * ref_span
            sm_fac, sm_iters = 0.45, 2
        elif repair_used == "solid_thin":
            sol = obj.modifiers.new("BakeSolidify", type="SOLIDIFY")
            sol.thickness = 0.020 * ref_span
            sol.offset = 0.0
            sol.use_rim = True
            bpy.ops.object.modifier_apply(modifier=sol.name)
            vox_size = 0.0062 * ref_span
            sm_fac, sm_iters = 0.45, 2
        else:
            vox_size = (0.0045 if target_faces >= 12000 else 0.0055) * ref_span
            sm_fac, sm_iters = 0.40, 1

        rm = obj.modifiers.new("BakeVoxelRemesh", type="REMESH")
        rm.mode = "VOXEL"
        rm.voxel_size = max(1e-4, vox_size)
        rm.use_smooth_shade = False
        bpy.ops.object.modifier_apply(modifier=rm.name)

        bm_r = bmesh.new()
        bm_r.from_mesh(obj.data)
        rm_dust = _prune_small_islands(bm_r, 0.01)
        bm_r.to_mesh(obj.data)
        bm_r.free()
        obj.data.update()
        if rm_dust:
            print(f"[BAKE] Pruned {rm_dust} stray voxel vertices.", flush=True)

        if sm_iters > 0:
            sm = obj.modifiers.new("BakeSmooth", type="SMOOTH")
            sm.factor = sm_fac
            sm.iterations = sm_iters
            bpy.ops.object.modifier_apply(modifier=sm.name)
    except Exception as e:
        print(f"[BAKE] Watertight repair skipped ({e}); falling back to direct collapse.", flush=True)
        repair_used = "direct_fallback"

bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.object.mode_set(mode="OBJECT")

# 2-stage triangulated COLLAPSE hits exact target_faces cleanly (no concave n-gon DISSOLVE tearing)
if target_faces > 0 and len(obj.data.polygons) > target_faces:
    if len(obj.data.polygons) > target_faces * 3:
        d1 = obj.modifiers.new("BakeDecimatePre", type="DECIMATE")
        d1.decimate_type = "COLLAPSE"
        d1.ratio = max(0.0005, float(target_faces * 2.5) / float(len(obj.data.polygons)))
        d1.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=d1.name)
    if len(obj.data.polygons) > target_faces:
        d2 = obj.modifiers.new("BakeDecimate", type="DECIMATE")
        d2.decimate_type = "COLLAPSE"
        d2.ratio = max(0.0005, float(target_faces) / float(len(obj.data.polygons)))
        d2.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=d2.name)

bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.mesh.normals_make_consistent(inside=False)
bpy.ops.object.mode_set(mode="OBJECT")
obj.data.validate(clean_customdata=False)

bm_out = bmesh.new()
bm_out.from_mesh(obj.data)
out_nm = sum(1 for e in bm_out.edges if not e.is_manifold)
out_bd = sum(1 for e in bm_out.edges if e.is_boundary)
out_vol = abs(bm_out.calc_volume(signed=True))
bm_out.free()
print(f"[BAKE] Result topology: tris={len(obj.data.polygons)}, non_manifold={out_nm}, boundary={out_bd}, vol={out_vol:.4f}", flush=True)

ps1_mode = bool(cfg.get("ps1", False))
style_name = str(cfg.get("style") or ("ps1_retro" if ps1_mode else "pbr_clean"))
STYLE_CFG = {
    "pbr_clean":    (False, "Linear",  0.62),
    "hd_sculpt":    (False, "Linear",  0.55),
    "stylized":     (False, "Linear",  0.78),
    "lowpoly_flat": (True,  "Linear",  0.72),
    "ps1_retro":    (True,  "Closest", 0.88),
    "pixel_3d":     (True,  "Closest", 0.82),
}
flat_shade, tex_interp, base_rough = STYLE_CFG.get(style_name, STYLE_CFG["pbr_clean"])
if flat_shade:
    bpy.ops.object.shade_flat()
else:
    bpy.ops.object.shade_smooth()

mesh = obj.data
if not mesh.uv_layers:
    mesh.uv_layers.new(name="UVMap")
uv_layer = mesh.uv_layers.active.data

v_coords = [v.co for v in mesh.vertices]
min_x, max_x = min(c.x for c in v_coords), max(c.x for c in v_coords)
min_y, max_y = min(c.y for c in v_coords), max(c.y for c in v_coords)
min_z, max_z = min(c.z for c in v_coords), max(c.z for c in v_coords)
span_x = max(1e-5, max_x - min_x)
span_y = max(1e-5, max_y - min_y)
span_z = max(1e-5, max_z - min_z)
uv_mode = str(cfg.get("uv_mode", "front_back"))
use_quad_atlas = bool(cfg.get("use_quad_atlas", False))
uv_rects = cfg.get("uv_rects") or None

if uv_mode == "blend" and cfg.get("blend_geom_npz"):
    import numpy as np
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # Adaptive Smart UV:
    # - High-detail sculpts (>12k tris) or Front+Back-only use angle_limit=66° to keep large, cohesive
    #   continuous muscle/armor islands instead of shattering into 2,000 confetti shards.
    # - Smooth/low-poly 4-view models (<=12k tris) use angle_limit=48° so curved paws/ears never overlap.
    n_raw_polys = len(obj.data.polygons)
    has_side_cfg = bool(cfg.get("has_side", False))
    use_tight_angle = has_side_cfg and (n_raw_polys <= 12000)
    ang_deg = 48.0 if use_tight_angle else 66.0
    pack_m = 0.003 if use_tight_angle else 0.005
    bpy.ops.uv.smart_project(angle_limit=math.radians(ang_deg), island_margin=pack_m, scale_to_bounds=False)
    try:
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands(rotate=False, margin=pack_m, scale=True, margin_method="SCALED")
    except Exception:
        pass
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = obj.data
    uv_layer = mesh.uv_layers.active.data
    n_polys = len(mesh.polygons)
    tri_pos = np.empty((n_polys, 3, 3), dtype=np.float32)
    tri_nrm = np.empty((n_polys, 3, 3), dtype=np.float32)
    tri_uv = np.empty((n_polys, 3, 2), dtype=np.float32)
    verts = mesh.vertices
    loops = mesh.loops
    for pi, poly in enumerate(mesh.polygons):
        lis = poly.loop_indices
        for k in range(3):
            li = lis[k]
            v = verts[loops[li].vertex_index]
            tri_pos[pi, k] = (v.co.x, v.co.y, v.co.z)
            # Use smooth vertex normal for seamless cross-view blending (even on flat-shaded styles)
            tri_nrm[pi, k] = (v.normal.x, v.normal.y, v.normal.z)
            uv = uv_layer[li].uv
            tri_uv[pi, k] = (uv[0], uv[1])
    np.savez(
        cfg["blend_geom_npz"],
        tri_pos=tri_pos,
        tri_nrm=tri_nrm,
        tri_uv=tri_uv,
        bmin=np.array([min_x, min_y, min_z], dtype=np.float32),
        bmax=np.array([max_x, max_y, max_z], dtype=np.float32),
    )
    bpy.ops.wm.save_as_mainfile(filepath=cfg["pre_blend_path"])
    print("BLEND_UNWRAP_JSON=" + json.dumps({
        "faces": n_polys,
        "verts": len(verts),
        "mesh_repair_used": repair_used,
        "raw_fill": round(raw_fill, 4),
        "raw_non_manifold": raw_nm,
        "out_non_manifold": out_nm,
        "out_boundary": out_bd,
    }), flush=True)
    sys.exit(0)

for poly in mesh.polygons:
    anx, any_, anz = abs(poly.normal.x), abs(poly.normal.y), abs(poly.normal.z)
    if uv_rects:
        if anz > anx and anz > any_:
            r = uv_rects["top"] if poly.normal.z >= 0.0 else uv_rects["bottom"]
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = r[0] + ((co.x - min_x) / span_x) * (r[1] - r[0])
                v = r[2] + ((co.y - min_y) / span_y) * (r[3] - r[2])
                uv_layer[li].uv = (u, v)
        elif any_ >= anx:
            r = uv_rects["back"] if poly.normal.y > 0.0 else uv_rects["front"]
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = r[0] + ((co.x - min_x) / span_x) * (r[1] - r[0])
                v = r[2] + ((co.z - min_z) / span_z) * (r[3] - r[2])
                uv_layer[li].uv = (u, v)
        else:
            is_left = poly.normal.x > 0.0
            r = uv_rects["left"] if is_left else uv_rects["right"]
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                t_y = ((co.y - min_y) / span_y) if is_left else ((max_y - co.y) / span_y)
                u = r[0] + t_y * (r[1] - r[0])
                v = r[2] + ((co.z - min_z) / span_z) * (r[3] - r[2])
                uv_layer[li].uv = (u, v)
    elif use_quad_atlas:
        # Without a dedicated TOP image, projecting top/bottom faces with (X,Y) onto FRONT paints
        # roofs and shafts with walls/sky bleed. Use the strongest horizontal view axis with (X/Y, Z).
        if any_ >= anx:
            is_back = poly.normal.y > 0.0
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = (0.52 if is_back else 0.02) + ((co.x - min_x) / span_x) * 0.46
                v = 0.52 + ((co.z - min_z) / span_z) * 0.46
                uv_layer[li].uv = (u, v)
        else:
            is_left = poly.normal.x > 0.0
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                if is_left:
                    u = 0.02 + ((co.y - min_y) / span_y) * 0.46
                else:
                    u = 0.52 + ((max_y - co.y) / span_y) * 0.46
                v = 0.02 + ((co.z - min_z) / span_z) * 0.46
                uv_layer[li].uv = (u, v)
    elif uv_mode == "box":
        if any_ >= anx and any_ >= anz:
            is_back = poly.normal.y > 0.0
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = (0.52 if is_back else 0.02) + ((co.x - min_x) / span_x) * 0.46
                v = 0.02 + ((co.z - min_z) / span_z) * 0.96
                uv_layer[li].uv = (u, v)
        elif anx >= anz:
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = 0.02 + ((co.y - min_y) / span_y) * 0.46
                v = 0.02 + ((co.z - min_z) / span_z) * 0.96
                uv_layer[li].uv = (u, v)
        else:
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                u = 0.02 + ((co.x - min_x) / span_x) * 0.46
                v = 0.02 + ((co.y - min_y) / span_y) * 0.96
                uv_layer[li].uv = (u, v)
    else:
        is_back = poly.normal.y > 0.0
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            u = (0.52 if is_back else 0.02) + ((co.x - min_x) / span_x) * 0.46
            v = 0.02 + ((co.z - min_z) / span_z) * 0.96
            uv_layer[li].uv = (u, v)

final_img = bpy.data.images.load(cfg["final_atlas_path"], check_existing=False)
final_img.colorspace_settings.name = "sRGB"
final_img.pack()

mat = bpy.data.materials.new(name=f"TripoSG_{style_name}")
mat.use_nodes = True
mnt = mat.node_tree
bsdf = mnt.nodes.get("Principled BSDF")
if bsdf is None:
    mnt.nodes.clear()
    out_m = mnt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = mnt.nodes.new("ShaderNodeBsdfPrincipled")
    mnt.links.new(bsdf.outputs["BSDF"], out_m.inputs["Surface"])

tex_node = mnt.nodes.new("ShaderNodeTexImage")
tex_node.image = final_img
tex_node.interpolation = tex_interp
tex_node.extension = "EXTEND"
mnt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
bsdf.inputs["Roughness"].default_value = base_rough
bsdf.inputs["Metallic"].default_value = 0.05

roughness_atlas_path = cfg.get("roughness_atlas_path")
if roughness_atlas_path and os.path.isfile(roughness_atlas_path):
    r_img = bpy.data.images.load(roughness_atlas_path, check_existing=False)
    r_img.colorspace_settings.name = "Non-Color"
    r_img.pack()
    r_tex = mnt.nodes.new("ShaderNodeTexImage")
    r_tex.image = r_img
    r_tex.interpolation = "Linear"
    r_tex.extension = "EXTEND"
    mnt.links.new(r_tex.outputs["Color"], bsdf.inputs["Roughness"])
    print("[BAKE] Attached auto roughness map.", flush=True)

metallic_atlas_path = cfg.get("metallic_atlas_path")
if metallic_atlas_path and os.path.isfile(metallic_atlas_path):
    m_img = bpy.data.images.load(metallic_atlas_path, check_existing=False)
    m_img.colorspace_settings.name = "Non-Color"
    m_img.pack()
    m_tex = mnt.nodes.new("ShaderNodeTexImage")
    m_tex.image = m_img
    m_tex.interpolation = "Linear"
    m_tex.extension = "EXTEND"
    mnt.links.new(m_tex.outputs["Color"], bsdf.inputs["Metallic"])
    print("[BAKE] Attached auto metallic map.", flush=True)

normal_atlas_path = cfg.get("normal_atlas_path")
normal_strength = max(0.0, min(2.0, float(cfg.get("normal_strength", 1.0))))
if normal_atlas_path and os.path.isfile(normal_atlas_path):
    n_img = bpy.data.images.load(normal_atlas_path, check_existing=False)
    n_img.colorspace_settings.name = "Non-Color"
    n_img.pack()
    n_tex = mnt.nodes.new("ShaderNodeTexImage")
    n_tex.image = n_img
    n_tex.interpolation = "Linear"
    n_tex.extension = "EXTEND"
    n_map = mnt.nodes.new("ShaderNodeNormalMap")
    n_map.space = "TANGENT"
    n_map.inputs["Strength"].default_value = normal_strength
    mnt.links.new(n_tex.outputs["Color"], n_map.inputs["Color"])
    mnt.links.new(n_map.outputs["Normal"], bsdf.inputs["Normal"])
    print(f"[BAKE] Attached tangent-space normal map (strength={normal_strength:.2f}).", flush=True)

obj.data.materials.clear()
obj.data.materials.append(mat)

out_glb = cfg["out_glb"]
os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=out_glb,
    export_format="GLB",
    export_yup=True,
    export_apply=True,
    export_texcoords=True,
    export_normals=True,
    export_materials="EXPORT",
)
print("BAKE_RESULT_JSON=" + json.dumps({
    "out": out_glb,
    "faces": len(obj.data.polygons),
    "verts": len(obj.data.vertices),
    "tex_size": int(cfg.get("tex_size", 512)),
    "ps1": ps1_mode,
    "uv_mode": uv_mode,
    "pivot": pivot_mode,
    "mesh_repair_used": repair_used,
    "raw_fill": round(raw_fill, 4),
    "raw_non_manifold": raw_nm,
    "out_non_manifold": out_nm,
    "out_boundary": out_bd,
}), flush=True)
"""

_BLENDER_FINALIZE_BLEND_SCRIPT = r"""
import bpy, json, os, sys

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

bpy.ops.wm.open_mainfile(filepath=cfg["pre_blend_path"])
obj = [o for o in bpy.context.scene.objects if o.type == "MESH"][0]
ps1_mode = bool(cfg.get("ps1", False))
style_name = str(cfg.get("style") or ("ps1_retro" if ps1_mode else "pbr_clean"))
STYLE_CFG = {
    "pbr_clean":    (False, "Linear",  0.62),
    "hd_sculpt":    (False, "Linear",  0.55),
    "stylized":     (False, "Linear",  0.78),
    "lowpoly_flat": (True,  "Linear",  0.72),
    "ps1_retro":    (True,  "Closest", 0.88),
    "pixel_3d":     (True,  "Closest", 0.82),
}
flat_shade, tex_interp, base_rough = STYLE_CFG.get(style_name, STYLE_CFG["pbr_clean"])

final_img = bpy.data.images.load(cfg["final_atlas_path"], check_existing=False)
final_img.colorspace_settings.name = "sRGB"
final_img.pack()

mat = bpy.data.materials.new(name=f"TripoSG_{style_name}")
mat.use_nodes = True
mnt = mat.node_tree
bsdf = mnt.nodes.get("Principled BSDF")
if bsdf is None:
    mnt.nodes.clear()
    out_m = mnt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = mnt.nodes.new("ShaderNodeBsdfPrincipled")
    mnt.links.new(bsdf.outputs["BSDF"], out_m.inputs["Surface"])

tex_node = mnt.nodes.new("ShaderNodeTexImage")
tex_node.image = final_img
tex_node.interpolation = tex_interp
tex_node.extension = "EXTEND"
mnt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
bsdf.inputs["Roughness"].default_value = base_rough
bsdf.inputs["Metallic"].default_value = 0.05

roughness_atlas_path = cfg.get("roughness_atlas_path")
if roughness_atlas_path and os.path.isfile(roughness_atlas_path):
    r_img = bpy.data.images.load(roughness_atlas_path, check_existing=False)
    r_img.colorspace_settings.name = "Non-Color"
    r_img.pack()
    r_tex = mnt.nodes.new("ShaderNodeTexImage")
    r_tex.image = r_img
    r_tex.interpolation = "Linear"
    r_tex.extension = "EXTEND"
    mnt.links.new(r_tex.outputs["Color"], bsdf.inputs["Roughness"])

metallic_atlas_path = cfg.get("metallic_atlas_path")
if metallic_atlas_path and os.path.isfile(metallic_atlas_path):
    m_img = bpy.data.images.load(metallic_atlas_path, check_existing=False)
    m_img.colorspace_settings.name = "Non-Color"
    m_img.pack()
    m_tex = mnt.nodes.new("ShaderNodeTexImage")
    m_tex.image = m_img
    m_tex.interpolation = "Linear"
    m_tex.extension = "EXTEND"
    mnt.links.new(m_tex.outputs["Color"], bsdf.inputs["Metallic"])

normal_atlas_path = cfg.get("normal_atlas_path")
normal_strength = max(0.0, min(2.0, float(cfg.get("normal_strength", 1.0))))
if normal_atlas_path and os.path.isfile(normal_atlas_path):
    n_img = bpy.data.images.load(normal_atlas_path, check_existing=False)
    n_img.colorspace_settings.name = "Non-Color"
    n_img.pack()
    n_tex = mnt.nodes.new("ShaderNodeTexImage")
    n_tex.image = n_img
    n_tex.interpolation = "Linear"
    n_tex.extension = "EXTEND"
    n_map = mnt.nodes.new("ShaderNodeNormalMap")
    n_map.space = "TANGENT"
    n_map.inputs["Strength"].default_value = normal_strength
    mnt.links.new(n_tex.outputs["Color"], n_map.inputs["Color"])
    mnt.links.new(n_map.outputs["Normal"], bsdf.inputs["Normal"])

obj.data.materials.clear()
obj.data.materials.append(mat)

out_glb = cfg["out_glb"]
os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=out_glb,
    export_format="GLB",
    export_yup=True,
    export_apply=True,
    export_texcoords=True,
    export_normals=True,
    export_materials="EXPORT",
)
print("BAKE_RESULT_JSON=" + json.dumps({
    "out": out_glb,
    "faces": len(obj.data.polygons),
    "verts": len(obj.data.vertices),
    "tex_size": int(cfg.get("tex_size", 512)),
    "ps1": ps1_mode,
    "uv_mode": "blend",
    "pivot": str(cfg.get("pivot", "bottom")),
    "mesh_repair_used": cfg.get("mesh_repair_used"),
    "raw_fill": cfg.get("raw_fill"),
    "raw_non_manifold": cfg.get("raw_non_manifold"),
    "out_non_manifold": cfg.get("out_non_manifold"),
    "out_boundary": cfg.get("out_boundary"),
}), flush=True)
"""


def optimize_glb(in_glb: Path, out_glb: Path, on_line: Optional[Callable[[str], None]] = None) -> bool:
    gp = _locate_gltfpack()
    if not gp:
        if on_line:
            on_line("[BAKE] gltfpack not found on PATH; skipping compression (optional).\n")
        if in_glb != out_glb:
            shutil.copy2(in_glb, out_glb)
        return False
    cmd = [gp, "-i", str(in_glb), "-o", str(out_glb), "-cc", "-kn"]
    if on_line:
        on_line("$ " + " ".join(cmd) + "\n")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_glb.is_file():
        raise RuntimeError(f"gltfpack failed (exit={proc.returncode}): {proc.stderr.strip()}")
    return True


def project_bake(
    input_glb: Path | str,
    front_path: Path | str,
    output_glb: Path | str,
    back_path: Optional[Path | str] = None,
    left_path: Optional[Path | str] = None,
    right_path: Optional[Path | str] = None,
    top_path: Optional[Path | str] = None,
    normal_path: Optional[Path | str] = None,
    normal_back_path: Optional[Path | str] = None,
    normal_mode: str = "project",
    normal_strength: float = 1.0,
    auto_pbr: bool = False,
    out_normal_atlas: Optional[Path | str] = None,
    out_roughness_atlas: Optional[Path | str] = None,
    out_metallic_atlas: Optional[Path | str] = None,
    out_atlas: Optional[Path | str] = None,
    target_faces: int = 8000,
    target_height: float = 1.75,
    scale_mode: str = "height",
    snap_grid: float = 2.0,
    tex_size: int = 512,
    uv_mode: str = "blend",
    pivot: str = "bottom",
    front_axis: str = "-y",
    ps1: bool = False,
    style: Optional[str] = None,
    optimize: bool = False,
    remove_holes: bool = True,
    erode_px: int = 1,
    hole_fill: str = "voronoi",
    mesh_repair: str = "auto",
    mirror_side: bool = True,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    blender = locate_blender()
    if not blender:
        raise RuntimeError("Blender not found (set BLENDER_BIN or install Blender 4+/5+).")

    in_glb = Path(input_glb).resolve()
    front_p = Path(front_path).resolve()
    back_p = Path(back_path).resolve() if back_path else front_p
    left_p = Path(left_path).resolve() if left_path else None
    right_p = Path(right_path).resolve() if right_path else None
    top_p = Path(top_path).resolve() if top_path else None
    normal_p = Path(normal_path).resolve() if normal_path else None
    normal_back_p = Path(normal_back_path).resolve() if normal_back_path else None
    out_glb = Path(output_glb).resolve()
    if not in_glb.is_file():
        raise FileNotFoundError(f"Input GLB not found: {in_glb}")
    if not front_p.is_file():
        raise FileNotFoundError(f"Front image not found: {front_p}")
    if left_p and not left_p.is_file():
        raise FileNotFoundError(f"Left image not found: {left_p}")
    if right_p and not right_p.is_file():
        raise FileNotFoundError(f"Right image not found: {right_p}")
    if top_p and not top_p.is_file():
        raise FileNotFoundError(f"Top image not found: {top_p}")
    if normal_p and not normal_p.is_file():
        raise FileNotFoundError(f"Normal map not found: {normal_p}")
    if normal_back_p and not normal_back_p.is_file():
        raise FileNotFoundError(f"Back normal map not found: {normal_back_p}")

    eff_fill = "inpaint" if str(hole_fill).lower() == "inpaint" else "voronoi"
    eff_erode = max(0, min(3, int(erode_px)))
    eff_holes = bool(remove_holes)
    use_blend_mode = (str(uv_mode) == "blend")
    use_hex_atlas = bool(top_p) and not use_blend_mode
    use_quad_atlas = bool(left_p or right_p or uv_mode == "quad") and not use_hex_atlas and not use_blend_mode
    style_name = str(style) if style else ("ps1_retro" if ps1 else "pbr_clean")
    ps1_compat = (style_name == "ps1_retro")
    base_rough_map = {
        "pbr_clean": 0.62, "hd_sculpt": 0.55, "stylized": 0.78,
        "lowpoly_flat": 0.72, "ps1_retro": 0.88, "pixel_3d": 0.82,
    }
    base_rough = base_rough_map.get(style_name, 0.62)

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="triposg_bake_") as td:
        td_p = Path(td)
        front_bleed = td_p / "front_bleed.png"
        back_bleed = td_p / "back_bleed.png"
        front_mask_p = td_p / "front_mask.png"
        back_mask_p = td_p / "back_mask.png"
        back_flip_h = _should_flip_back(front_p, back_p, remove_holes=eff_holes, erode_px=eff_erode) if back_path else False
        _prepare_ortho_bleed(front_p, front_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=front_mask_p)
        _prepare_ortho_bleed(back_p, back_bleed, flip_h=back_flip_h, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=back_mask_p)

        final_atlas = Path(out_atlas).resolve() if out_atlas else (td_p / "atlas.png")
        final_atlas.parent.mkdir(parents=True, exist_ok=True)
        uv_rects = None
        blend_view_paths: Dict[str, Path] = {"front": front_bleed, "back": back_bleed}
        blend_view_masks: Dict[str, Path] = {"front": front_mask_p, "back": back_mask_p}
        side_checks: List[Dict[str, Any]] = []
        if left_p:
            sc_l = _check_side_alignment(front_p, left_p, "left", remove_holes=eff_holes, erode_px=eff_erode)
            side_checks.append(sc_l)
            if on_line and sc_l.get("warning"):
                on_line(f"[BAKE] Warning: LEFT view {sc_l['warning']}\n")
        if right_p:
            sc_r = _check_side_alignment(front_p, right_p, "right", remove_holes=eff_holes, erode_px=eff_erode)
            side_checks.append(sc_r)
            if on_line and sc_r.get("warning"):
                on_line(f"[BAKE] Warning: RIGHT view {sc_r['warning']}\n")
        if use_blend_mode:
            left_bleed = td_p / "left_bleed.png"
            left_mask_p = td_p / "left_mask.png"
            right_bleed = td_p / "right_bleed.png"
            right_mask_p = td_p / "right_mask.png"
            if left_p and right_p:
                _prepare_ortho_bleed(left_p, left_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=left_mask_p)
                _prepare_ortho_bleed(right_p, right_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=right_mask_p)
                blend_view_paths["left"] = left_bleed
                blend_view_masks["left"] = left_mask_p
                blend_view_paths["right"] = right_bleed
                blend_view_masks["right"] = right_mask_p
            elif left_p:
                _prepare_ortho_bleed(left_p, left_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=left_mask_p)
                blend_view_paths["left"] = left_bleed
                blend_view_masks["left"] = left_mask_p
                if mirror_side:
                    _prepare_ortho_bleed(left_p, right_bleed, flip_h=True, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=right_mask_p)
                    blend_view_paths["right"] = right_bleed
                    blend_view_masks["right"] = right_mask_p
                    if on_line:
                        on_line("[BAKE] Auto-mirrored LEFT view to RIGHT for Seamless Blend.\n")
            elif right_p:
                _prepare_ortho_bleed(right_p, right_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=right_mask_p)
                blend_view_paths["right"] = right_bleed
                blend_view_masks["right"] = right_mask_p
                if mirror_side:
                    _prepare_ortho_bleed(right_p, left_bleed, flip_h=True, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=left_mask_p)
                    blend_view_paths["left"] = left_bleed
                    blend_view_masks["left"] = left_mask_p
                    if on_line:
                        on_line("[BAKE] Auto-mirrored RIGHT view to LEFT for Seamless Blend.\n")
            if top_p:
                top_bleed = td_p / "top_bleed.png"
                top_mask_p = td_p / "top_mask.png"
                _prepare_ortho_bleed(top_p, top_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill, out_mask_path=top_mask_p)
                blend_view_paths["top"] = top_bleed
                blend_view_masks["top"] = top_mask_p
        elif use_hex_atlas or use_quad_atlas:
            left_bleed = td_p / "left_bleed.png"
            right_bleed = td_p / "right_bleed.png"
            if left_p and right_p:
                _prepare_ortho_bleed(left_p, left_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
                _prepare_ortho_bleed(right_p, right_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
            elif left_p:
                _prepare_ortho_bleed(left_p, left_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
                _prepare_ortho_bleed(left_p, right_bleed, flip_h=True, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
            elif right_p:
                _prepare_ortho_bleed(right_p, left_bleed, flip_h=True, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
                _prepare_ortho_bleed(right_p, right_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
            else:
                _prepare_ortho_bleed(front_p, left_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
                _prepare_ortho_bleed(front_p, right_bleed, flip_h=True, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
            if use_hex_atlas and top_p:
                top_bleed = td_p / "top_bleed.png"
                _prepare_ortho_bleed(top_p, top_bleed, flip_h=False, remove_holes=eff_holes, erode_px=eff_erode, fill_mode=eff_fill)
                uv_rects = _build_hex_atlas(front_bleed, back_bleed, left_bleed, right_bleed, top_bleed, final_atlas, int(tex_size), ps1_compat, style_name)
            else:
                _build_quad_atlas(front_bleed, back_bleed, left_bleed, right_bleed, final_atlas, int(tex_size), ps1_compat, style_name)
        else:
            _build_split_atlas(front_bleed, back_bleed, final_atlas, int(tex_size), ps1_compat, style_name)

        if use_blend_mode:
            # 2-pass Smart UV + smooth cosine-weighted multi-view blend + grazing seam inpaint
            geom_npz = td_p / "blend_geom.npz"
            pre_blend = td_p / "mesh_pre.blend"
            baked_tmp = (td_p / "baked.glb") if optimize else out_glb
            cfg_file = td_p / "bake_cfg.json"
            scr_file = td_p / "bake_run.py"
            cfg_file.write_text(
                json.dumps({
                    "in_glb": str(in_glb),
                    "out_glb": str(baked_tmp),
                    "final_atlas_path": str(final_atlas),
                    "target_faces": int(target_faces),
                    "target_height": float(target_height),
                    "scale_mode": str(scale_mode),
                    "snap_grid": float(snap_grid),
                    "tex_size": int(tex_size),
                    "uv_mode": "blend",
                    "has_side": bool(left_p or right_p),
                    "pivot": str(pivot),
                    "front_axis": str(front_axis),
                    "ps1": ps1_compat,
                    "style": style_name,
                    "mesh_repair": str(mesh_repair or "auto").lower(),
                    "blend_geom_npz": str(geom_npz),
                    "pre_blend_path": str(pre_blend),
                }),
                encoding="utf-8",
            )
            scr_file.write_text(_BLENDER_BAKE_SCRIPT, encoding="utf-8")
            cmd1 = [blender, "-b", "-t", "4", "--factory-startup", "--python", str(scr_file), "--", str(cfg_file)]
            if on_line:
                on_line("$ " + " ".join(cmd1) + "\n")
            kw: Dict[str, Any] = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
            }
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
            proc = subprocess.Popen(cmd1, **kw)
            if on_proc:
                on_proc(proc)
            unwrap_info: Dict[str, Any] = {}
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    if line.startswith("BLEND_UNWRAP_JSON="):
                        try:
                            unwrap_info = json.loads(line[len("BLEND_UNWRAP_JSON="):].strip())
                        except json.JSONDecodeError:
                            pass
                    if on_line:
                        on_line(line)
                rc1 = proc.wait()
            finally:
                if on_proc:
                    on_proc(None)
            if rc1 != 0 or not geom_npz.is_file() or not pre_blend.is_file():
                raise RuntimeError(f"Blender Smart UV unwrap failed (exit={rc1}).")

            if on_line:
                on_line(f"[BAKE] Blending {len(blend_view_paths)} view(s) onto {tex_size}x{tex_size} Smart UV atlas...\n")
            _build_seamless_blend_atlas(
                geom_npz=geom_npz,
                view_paths=blend_view_paths,
                out_atlas=final_atlas,
                tex_size=int(tex_size),
                ps1=ps1_compat,
                style_name=style_name,
                view_masks=blend_view_masks,
            )

            normal_atlas_out: Optional[Path] = None
            roughness_atlas_out: Optional[Path] = None
            metallic_atlas_out: Optional[Path] = None
            if auto_pbr:
                normal_atlas_out = Path(out_normal_atlas).resolve() if out_normal_atlas else (td_p / "normal_atlas.png")
                roughness_atlas_out = Path(out_roughness_atlas).resolve() if out_roughness_atlas else (td_p / "roughness_atlas.png")
                metallic_atlas_out = Path(out_metallic_atlas).resolve() if out_metallic_atlas else (td_p / "metallic_atlas.png")
                _synthesize_auto_pbr(
                    albedo_atlas_path=final_atlas,
                    out_normal_atlas=normal_atlas_out,
                    out_roughness_atlas=roughness_atlas_out,
                    out_metallic_atlas=metallic_atlas_out,
                    base_roughness=base_rough,
                    generate_normal=True,
                    atlas_layout="single",
                )

            cfg2 = td_p / "bake_fin_cfg.json"
            scr2 = td_p / "bake_fin.py"
            cfg2.write_text(
                json.dumps({
                    "pre_blend_path": str(pre_blend),
                    "out_glb": str(baked_tmp),
                    "final_atlas_path": str(final_atlas),
                    "normal_atlas_path": str(normal_atlas_out) if normal_atlas_out else None,
                    "roughness_atlas_path": str(roughness_atlas_out) if roughness_atlas_out else None,
                    "metallic_atlas_path": str(metallic_atlas_out) if metallic_atlas_out else None,
                    "normal_strength": float(normal_strength),
                    "tex_size": int(tex_size),
                    "pivot": str(pivot),
                    "ps1": ps1_compat,
                    "style": style_name,
                    **unwrap_info,
                }),
                encoding="utf-8",
            )
            scr2.write_text(_BLENDER_FINALIZE_BLEND_SCRIPT, encoding="utf-8")
            cmd2 = [blender, "-b", "-t", "4", "--factory-startup", "--python", str(scr2), "--", str(cfg2)]
            if on_line:
                on_line("$ " + " ".join(cmd2) + "\n")
            proc2 = subprocess.Popen(cmd2, **kw)
            if on_proc:
                on_proc(proc2)
            res_json: Optional[Dict[str, Any]] = None
            try:
                assert proc2.stdout is not None
                for line in proc2.stdout:
                    if line.startswith("BAKE_RESULT_JSON="):
                        try:
                            res_json = json.loads(line[len("BAKE_RESULT_JSON="):].strip())
                        except json.JSONDecodeError:
                            pass
                    if on_line:
                        on_line(line)
                rc = proc2.wait()
            finally:
                if on_proc:
                    on_proc(None)
            if rc != 0 or not baked_tmp.is_file():
                raise RuntimeError(f"Blender blend-finalize failed (exit={rc}).")

            if optimize:
                optimize_glb(baked_tmp, out_glb, on_line=on_line)

            info = res_json or {"out": str(out_glb)}
            info["bytes"] = out_glb.stat().st_size
            return info

        normal_atlas_out: Optional[Path] = None
        roughness_atlas_out: Optional[Path] = None
        metallic_atlas_out: Optional[Path] = None
        if normal_p or normal_back_p:
            normal_atlas_out = Path(out_normal_atlas).resolve() if out_normal_atlas else (td_p / "normal_atlas.png")
            _build_normal_atlas(
                normal_path=normal_p,
                ref_front_path=front_p,
                out_normal_atlas=normal_atlas_out,
                tex_size=int(tex_size),
                use_quad_atlas=use_quad_atlas,
                normal_mode=str(normal_mode),
                work_dir=td_p,
                normal_back_path=normal_back_p,
                ref_back_path=back_p,
                back_flip_h=back_flip_h,
                has_top=use_hex_atlas,
            )
        if auto_pbr:
            need_auto_n = (normal_p is None and normal_back_p is None)
            if need_auto_n:
                normal_atlas_out = Path(out_normal_atlas).resolve() if out_normal_atlas else (td_p / "normal_atlas.png")
            roughness_atlas_out = Path(out_roughness_atlas).resolve() if out_roughness_atlas else (td_p / "roughness_atlas.png")
            metallic_atlas_out = Path(out_metallic_atlas).resolve() if out_metallic_atlas else (td_p / "metallic_atlas.png")
            _synthesize_auto_pbr(
                albedo_atlas_path=final_atlas,
                out_normal_atlas=normal_atlas_out if need_auto_n else None,
                out_roughness_atlas=roughness_atlas_out,
                out_metallic_atlas=metallic_atlas_out,
                base_roughness=base_rough,
                generate_normal=need_auto_n,
                atlas_layout="hex" if use_hex_atlas else ("quad" if use_quad_atlas else "split"),
            )

        baked_tmp = (td_p / "baked.glb") if optimize else out_glb
        cfg_file = td_p / "bake_cfg.json"
        scr_file = td_p / "bake_run.py"
        cfg_file.write_text(
            json.dumps({
                "in_glb": str(in_glb),
                "out_glb": str(baked_tmp),
                "final_atlas_path": str(final_atlas),
                "normal_atlas_path": str(normal_atlas_out) if normal_atlas_out else None,
                "roughness_atlas_path": str(roughness_atlas_out) if roughness_atlas_out else None,
                "metallic_atlas_path": str(metallic_atlas_out) if metallic_atlas_out else None,
                "normal_strength": float(normal_strength),
                "use_quad_atlas": use_quad_atlas,
                "uv_rects": uv_rects,
                "target_faces": int(target_faces),
                "target_height": float(target_height),
                "scale_mode": str(scale_mode),
                "snap_grid": float(snap_grid),
                "tex_size": int(tex_size),
                "uv_mode": str(uv_mode),
                "pivot": str(pivot),
                "front_axis": str(front_axis),
                "ps1": ps1_compat,
                "style": style_name,
                "mesh_repair": str(mesh_repair or "auto").lower(),
            }),
            encoding="utf-8",
        )
        scr_file.write_text(_BLENDER_BAKE_SCRIPT, encoding="utf-8")

        cmd = [
            blender, "-b", "-t", "4", "--factory-startup",
            "--python", str(scr_file), "--", str(cfg_file),
        ]
        if on_line:
            on_line("$ " + " ".join(cmd) + "\n")
        kwargs: Dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
        proc = subprocess.Popen(cmd, **kwargs)
        if on_proc:
            on_proc(proc)
        res_json: Optional[Dict[str, Any]] = None
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if line.startswith("BAKE_RESULT_JSON="):
                    try:
                        res_json = json.loads(line[len("BAKE_RESULT_JSON="):].strip())
                    except json.JSONDecodeError:
                        pass
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if on_proc:
                on_proc(None)
        if rc != 0 or not baked_tmp.is_file():
            raise RuntimeError(f"Blender project-bake failed (exit={rc}).")

        if optimize:
            optimize_glb(baked_tmp, out_glb, on_line=on_line)

    info = res_json or {"out": str(out_glb)}
    info["bytes"] = out_glb.stat().st_size
    return info


def _load_glb_mesh_data(glb_path: Path | str) -> Dict[str, Any]:
    """Load triangle positions (converted glTF Y-up -> Blender Z-up), normals & UVs from a GLB."""
    import struct
    import numpy as np

    raw = Path(glb_path).read_bytes()
    if len(raw) < 20:
        raise ValueError("Invalid GLB file (too short).")
    magic, ver, _total = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or ver != 2:
        raise ValueError("Not a valid glTF 2.0 binary (.glb).")
    j_len, j_type = struct.unpack_from("<II", raw, 12)
    if j_type != 0x4E4F534A:
        raise ValueError("Missing GLB JSON chunk.")
    gltf = json.loads(raw[20 : 20 + j_len].decode("utf-8"))
    b_off = 20 + j_len
    b_len, b_type = struct.unpack_from("<II", raw, b_off)
    if b_type != 0x004E4942:
        raise ValueError("Missing GLB BIN chunk.")
    bin_data = raw[b_off + 8 : b_off + 8 + b_len]

    accessors = gltf.get("accessors") or []
    bvs = gltf.get("bufferViews") or []
    ctype_map = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    ncomp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}

    def _read_acc(idx: int) -> np.ndarray:
        acc = accessors[idx]
        bv = bvs[int(acc["bufferView"])]
        dt = ctype_map[int(acc["componentType"])]
        nc = ncomp_map[str(acc["type"])]
        cnt = int(acc["count"])
        off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        stride = int(bv.get("byteStride") or 0)
        item_sz = np.dtype(dt).itemsize * nc
        if stride and stride != item_sz:
            out = np.empty((cnt, nc), dtype=dt)
            for i in range(cnt):
                out[i] = np.frombuffer(bin_data, dtype=dt, count=nc, offset=off + i * stride)
            return out
        arr = np.frombuffer(bin_data, dtype=dt, count=cnt * nc, offset=off)
        return arr.reshape((cnt, nc)) if nc > 1 else arr

    all_pos: List[np.ndarray] = []
    all_nrm: List[np.ndarray] = []
    all_uv: List[np.ndarray] = []
    for mesh in gltf.get("meshes") or []:
        for prim in mesh.get("primitives") or []:
            attrs = prim.get("attributes") or {}
            if "POSITION" not in attrs:
                continue
            pos_g = _read_acc(int(attrs["POSITION"])).astype(np.float32)
            # glTF Y-up (gx, gy, gz) -> Blender Z-up (gx, -gz, gy)
            pos_b = np.stack([pos_g[:, 0], -pos_g[:, 2], pos_g[:, 1]], axis=1)
            if "NORMAL" in attrs:
                nrm_g = _read_acc(int(attrs["NORMAL"])).astype(np.float32)
                nrm_b = np.stack([nrm_g[:, 0], -nrm_g[:, 2], nrm_g[:, 1]], axis=1)
            else:
                nrm_b = np.zeros_like(pos_b)
            if "TEXCOORD_0" in attrs:
                uv_g = _read_acc(int(attrs["TEXCOORD_0"])).astype(np.float32)
            else:
                uv_g = np.zeros((len(pos_b), 2), dtype=np.float32)
            if "indices" in prim:
                idx = _read_acc(int(prim["indices"])).reshape(-1).astype(np.int32)
            else:
                idx = np.arange(len(pos_b), dtype=np.int32)
            n_tri = len(idx) // 3
            if n_tri <= 0:
                continue
            ti = idx[: n_tri * 3].reshape((n_tri, 3))
            all_pos.append(pos_b[ti])
            all_nrm.append(nrm_b[ti])
            all_uv.append(uv_g[ti])

    if not all_pos:
        raise ValueError("No triangle geometry found in GLB.")
    tri_pos = np.concatenate(all_pos, axis=0)
    tri_nrm = np.concatenate(all_nrm, axis=0)
    tri_uv = np.concatenate(all_uv, axis=0)
    if np.linalg.norm(tri_nrm) < 1e-4:
        e1 = tri_pos[:, 1] - tri_pos[:, 0]
        e2 = tri_pos[:, 2] - tri_pos[:, 0]
        fn = np.cross(e1, e2)
        fl = np.maximum(1e-6, np.linalg.norm(fn, axis=1, keepdims=True))
        tri_nrm = np.repeat((fn / fl)[:, None, :], 3, axis=1)

    return {
        "tri_pos": tri_pos,
        "tri_nrm": tri_nrm,
        "tri_uv": tri_uv,
        "bmin": tri_pos.reshape(-1, 3).min(axis=0),
        "bmax": tri_pos.reshape(-1, 3).max(axis=0),
    }


def render_4view_sheet(
    glb_path: Path | str,
    out_png: Path | str,
    atlas_path: Optional[Path | str] = None,
    cell_size: int = 512,
    mode: str = "textured",
    margin: float = 0.08,
) -> Path:
    """Render a pixel-locked 2x2 orthographic sheet (FRONT/BACK/LEFT/RIGHT) straight from a GLB.

    Matches `_build_seamless_blend_atlas()` axes identically so repainted sheets from Nano Banana
    or Photoshop slice back in with 0% silhouette mismatch. Fast pure Python/OpenCV (~0.15s).
    """
    import cv2
    import numpy as np
    from PIL import Image

    data = _load_glb_mesh_data(glb_path)
    tri_pos = data["tri_pos"]
    tri_nrm = data["tri_nrm"]
    tri_uv = data["tri_uv"]
    bmin = data["bmin"]
    bmax = data["bmax"]
    span = np.maximum(1e-5, bmax - bmin)

    # Preserve true aspect ratio inside each square cell with margin
    nx = (tri_pos[..., 0] - bmin[0]) / span[0]
    ny = (tri_pos[..., 1] - bmin[1]) / span[1]
    nz = (tri_pos[..., 2] - bmin[2]) / span[2]

    atlas_arr: Optional[np.ndarray] = None
    if mode == "textured" and atlas_path and Path(atlas_path).is_file():
        atlas_arr = np.asarray(Image.open(atlas_path).convert("RGB"), dtype=np.uint8)

    C = max(128, int(cell_size))
    inner = max(32, int(round(C * (1.0 - 2.0 * margin))))
    pad = (C - inner) // 2
    max_xy = float(max(span[0], span[1], span[2]))
    T = int(tri_pos.shape[0])

    # Unflipped user-facing orthographic views matching baker.py:
    # FRONT (-Y): nose/chest forward, LEFT (+X) on right of image -> u=nx
    # BACK (+Y):  unflipped rear view -> u=1-nx (matches user dropzone!)
    # LEFT (+X):  nose on LEFT edge -> u=ny
    # RIGHT (-X): nose on RIGHT edge -> u=1-ny
    view_defs = [
        ("FRONT", 0, 0, np.array([0.0, -1.0, 0.0], np.float32), nx, 1.0 - nz, ny, float(span[0]), float(span[2])),
        ("BACK",  0, C, np.array([0.0,  1.0, 0.0], np.float32), 1.0 - nx, 1.0 - nz, 1.0 - ny, float(span[0]), float(span[2])),
        ("LEFT",  C, 0, np.array([1.0,  0.0, 0.0], np.float32), ny, 1.0 - nz, 1.0 - nx, float(span[1]), float(span[2])),
        ("RIGHT", C, C, np.array([-1.0, 0.0, 0.0], np.float32), 1.0 - ny, 1.0 - nz, nx, float(span[1]), float(span[2])),
    ]

    sheet = np.full((C * 2, C * 2, 3), 255, dtype=np.uint8)
    light_dir = np.array([0.28, -0.62, 0.73], np.float32)
    light_dir /= np.linalg.norm(light_dir)

    for label, row0, col0, cdir, tu, tv, td, sx, sz in view_defs:
        # Uniform orthographic scale using longest axis so proportions match across all 4 cells
        w_px = max(8, int(round(inner * (sx / max_xy))))
        h_px = max(8, int(round(inner * (sz / max_xy))))
        ox = (C - w_px) * 0.5
        oy = (C - h_px) * 0.5

        pts = np.empty((T, 3, 2), dtype=np.int32)
        pts[..., 0] = np.clip(np.rint(ox + tu * (w_px - 1)), 0, C - 1).astype(np.int32)
        pts[..., 1] = np.clip(np.rint(oy + tv * (h_px - 1)), 0, C - 1).astype(np.int32)

        order = np.argsort(-td.mean(axis=1))
        tri_id = np.full((C, C), -1, dtype=np.int32)
        for ti in order:
            cv2.fillConvexPoly(tri_id, pts[ti], int(ti))

        cell = np.full((C, C, 3), 255, dtype=np.uint8)
        ys, xs = np.nonzero(tri_id >= 0)
        if len(xs):
            tids = tri_id[ys, xs]
            p0 = pts[tids, 0].astype(np.float32)
            p1 = pts[tids, 1].astype(np.float32)
            p2 = pts[tids, 2].astype(np.float32)
            px = np.stack([xs.astype(np.float32), ys.astype(np.float32)], axis=1)
            v0 = p1 - p0
            v1 = p2 - p0
            v2 = px - p0
            den = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
            safe = np.where(np.abs(den) > 1e-6, den, 1.0)
            w1 = np.clip((v2[:, 0] * v1[:, 1] - v1[:, 0] * v2[:, 1]) / safe, 0.0, 1.0)
            w2 = np.clip((v0[:, 0] * v2[:, 1] - v2[:, 0] * v0[:, 1]) / safe, 0.0, 1.0)
            w0 = np.clip(1.0 - w1 - w2, 0.0, 1.0)
            ws = np.maximum(1e-6, w0 + w1 + w2)
            w0 /= ws; w1 /= ws; w2 /= ws

            nrm = (w0[:, None] * tri_nrm[tids, 0] + w1[:, None] * tri_nrm[tids, 1] + w2[:, None] * tri_nrm[tids, 2])
            nl = np.maximum(1e-6, np.linalg.norm(nrm, axis=1, keepdims=True))
            nrm /= nl
            facing = np.clip(np.abs(nrm @ cdir), 0.15, 1.0)
            shade = np.clip(0.55 + 0.45 * facing, 0.50, 1.0)

            if atlas_arr is not None:
                ah, aw = atlas_arr.shape[:2]
                uv = w0[:, None] * tri_uv[tids, 0] + w1[:, None] * tri_uv[tids, 1] + w2[:, None] * tri_uv[tids, 2]
                ux = np.clip(uv[:, 0] * (aw - 1), 0.0, float(aw - 1)).astype(np.int32)
                uy = np.clip(uv[:, 1] * (ah - 1), 0.0, float(ah - 1)).astype(np.int32)
                base_col = atlas_arr[uy, ux].astype(np.float32)
                lit = np.clip(base_col * (0.82 + 0.18 * shade[:, None]), 0.0, 255.0).astype(np.uint8)
            else:
                # Clean clay silhouette shading (ideal for repainting from scratch in Nano Banana)
                clay_shade = np.clip(0.32 + 0.62 * np.clip(nrm @ cdir, 0.0, 1.0) + 0.12 * np.clip(nrm @ light_dir, 0.0, 1.0), 0.25, 0.96)
                lit = np.stack([
                    np.clip(clay_shade * 228.0, 0, 255),
                    np.clip(clay_shade * 224.0, 0, 255),
                    np.clip(clay_shade * 220.0, 0, 255),
                ], axis=1).astype(np.uint8)
            cell[ys, xs] = lit

        # Tiny subtle corner label outside sprite area
        cv2.putText(cell, label, (12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.58, (180, 180, 190), 2, cv2.LINE_AA)
        sheet[row0 : row0 + C, col0 : col0 + C] = cell

    # Thin quadrant divider lines
    cv2.line(sheet, (C, 0), (C, C * 2 - 1), (225, 228, 236), 1)
    cv2.line(sheet, (0, C), (C * 2 - 1, C), (225, 228, 236), 1)

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(sheet, mode="RGB").save(out_p, format="PNG")
    return out_p


def slice_4view_sheet(sheet_path: Path | str, out_dir: Path | str) -> Dict[str, Path]:
    """Slice a 2x2 (FRONT/BACK/LEFT/RIGHT) sheet back into 4 individual PNGs."""
    import numpy as np
    from PIL import Image

    img = Image.open(sheet_path).convert("RGB")
    w, h = img.size
    hw, hh = w // 2, h // 2
    if hw < 32 or hh < 32:
        raise ValueError(f"4-view sheet too small ({w}x{h}).")
    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)
    quads = {
        "front": (0, 0, hw, hh),
        "back":  (hw, 0, hw * 2, hh),
        "left":  (0, hh, hw, hh * 2),
        "right": (hw, hh, hw * 2, hh * 2),
    }
    saved: Dict[str, Path] = {}
    for slot, box in quads.items():
        crop = img.crop(box)
        # Wipe faint 2x2 divider lines (outer 4px border) + tiny corner label tag on white sheets
        arr = np.asarray(crop, dtype=np.uint8).copy()
        if float(arr[4:10, -24:-4].mean()) > 235.0:
            arr[0:4, :] = (255, 255, 255)
            arr[-4:, :] = (255, 255, 255)
            arr[:, 0:4] = (255, 255, 255)
            arr[:, -4:] = (255, 255, 255)
            arr[0:36, 0:96] = (255, 255, 255)
        dst = out_p / f"{slot}.png"
        Image.fromarray(arr, mode="RGB").save(dst, format="PNG")
        saved[slot] = dst
    return saved


def build_uv_template_png(
    glb_path: Path | str,
    out_png: Path | str,
    atlas_path: Optional[Path | str] = None,
    tex_size: int = 1024,
    overlay_atlas: bool = True,
) -> Path:
    """Export a Smart UV wireframe PNG (optionally overlaid on the baked atlas) for Nano Banana / Photoshop."""
    import cv2
    import numpy as np
    from PIL import Image

    data = _load_glb_mesh_data(glb_path)
    tri_uv = data["tri_uv"]
    S = max(256, int(tex_size))

    if overlay_atlas and atlas_path and Path(atlas_path).is_file():
        base = np.asarray(Image.open(atlas_path).convert("RGB").resize((S, S), Image.Resampling.LANCZOS), dtype=np.uint8).copy()
        wire = np.zeros((S, S, 3), dtype=np.uint8)
        pts = np.empty((tri_uv.shape[0], 3, 2), dtype=np.int32)
        pts[..., 0] = np.clip(np.rint(tri_uv[..., 0] * (S - 1)), 0, S - 1).astype(np.int32)
        pts[..., 1] = np.clip(np.rint(tri_uv[..., 1] * (S - 1)), 0, S - 1).astype(np.int32)
        cv2.polylines(wire, pts, isClosed=True, color=(120, 235, 255), thickness=1, lineType=cv2.LINE_AA)
        mask = wire.max(axis=2) > 0
        out = base.astype(np.float32)
        out[mask] = out[mask] * 0.58 + wire[mask].astype(np.float32) * 0.42
        out_img = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB")
    else:
        rgba = np.zeros((S, S, 4), dtype=np.uint8)
        pts = np.empty((tri_uv.shape[0], 3, 2), dtype=np.int32)
        pts[..., 0] = np.clip(np.rint(tri_uv[..., 0] * (S - 1)), 0, S - 1).astype(np.int32)
        pts[..., 1] = np.clip(np.rint(tri_uv[..., 1] * (S - 1)), 0, S - 1).astype(np.int32)
        cv2.polylines(rgba, pts, isClosed=True, color=(235, 245, 255, 210), thickness=1, lineType=cv2.LINE_AA)
        out_img = Image.fromarray(rgba, mode="RGBA")

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(out_p, format="PNG")
    return out_p


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone Blender mesh baker & UV projector for TripoSG Studio")
    parser.add_argument("--input", required=True)
    parser.add_argument("--front", required=True)
    parser.add_argument("--back", default=None)
    parser.add_argument("--left", default=None)
    parser.add_argument("--right", default=None)
    parser.add_argument("--top", default=None)
    parser.add_argument("--normal", default=None)
    parser.add_argument("--normal-back", default=None)
    parser.add_argument("--normal-mode", choices=["project", "uv"], default="project")
    parser.add_argument("--normal-strength", type=float, default=1.0)
    parser.add_argument("--out-normal-atlas", default=None)
    parser.add_argument("--out-roughness-atlas", default=None)
    parser.add_argument("--out-metallic-atlas", default=None)
    parser.add_argument("--auto-pbr", action="store_true")
    parser.add_argument("--keep-holes", action="store_true")
    parser.add_argument("--erode-px", type=int, default=1, choices=[0, 1, 2, 3])
    parser.add_argument("--hole-fill", choices=["voronoi", "inpaint"], default="voronoi")
    parser.add_argument("--mesh-repair", choices=["auto", "solid", "remesh", "direct"], default="auto")
    parser.add_argument("--style", choices=["pbr_clean", "hd_sculpt", "stylized", "lowpoly_flat", "ps1_retro", "pixel_3d"], default=None)
    parser.add_argument("--scale-mode", choices=["height", "longest", "grid"], default="height")
    parser.add_argument("--snap-grid", type=float, default=2.0)
    parser.add_argument("--out", required=True)
    parser.add_argument("--out-atlas", default=None)
    parser.add_argument("--target-faces", type=int, default=8000)
    parser.add_argument("--target-height", type=float, default=1.75)
    parser.add_argument("--tex-size", type=int, default=512)
    parser.add_argument("--uv-mode", choices=["front_back", "quad", "box", "blend"], default="blend")
    parser.add_argument("--pivot", choices=["bottom", "center", "handle", "wrist"], default="bottom")
    parser.add_argument("--front-axis", choices=["-y", "+y", "-x", "+x"], default="-y")
    parser.add_argument("--ps1", action="store_true")
    parser.add_argument("--optimize", action="store_true")
    args = parser.parse_args()

    res = project_bake(
        input_glb=args.input,
        front_path=args.front,
        output_glb=args.out,
        back_path=args.back,
        left_path=args.left,
        right_path=args.right,
        top_path=args.top,
        normal_path=args.normal,
        normal_back_path=args.normal_back,
        normal_mode=args.normal_mode,
        normal_strength=args.normal_strength,
        auto_pbr=args.auto_pbr,
        out_normal_atlas=args.out_normal_atlas,
        out_roughness_atlas=args.out_roughness_atlas,
        out_metallic_atlas=args.out_metallic_atlas,
        out_atlas=args.out_atlas,
        target_faces=args.target_faces,
        target_height=args.target_height,
        scale_mode=args.scale_mode,
        snap_grid=args.snap_grid,
        tex_size=args.tex_size,
        uv_mode=args.uv_mode,
        pivot=args.pivot,
        front_axis=args.front_axis,
        ps1=args.ps1,
        style=args.style,
        optimize=args.optimize,
        remove_holes=not args.keep_holes,
        erode_px=args.erode_px,
        hole_fill=args.hole_fill,
        mesh_repair=args.mesh_repair,
        on_line=lambda ln: sys.stdout.write(ln),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
