#!/usr/bin/env python3
"""
tools/triposg_studio/rigging.py
Decoupled multi-archetype auto-rigging stage for TripoSG Studio.

Supports 10 presets (8 rigged archetypes + static/prop skip):
  - biped          (21 bones) : Canonical Godot 4 SkeletonProfileHumanoid
  - creature_tail  (25 bones) : Humanoid + Tail1..Tail4
  - humanoid_wings (27 bones) : Humanoid + Left/RightWing1..3
  - quadruped      (21 bones) : Horizontal spine + 4 legs (Front/Back Left/Right) + Tail1..4
  - avian          (19 bones) : Bird / Wyvern (pitched spine + talons + wings + tail)
  - arachnid       (29 bones) : Cephalothorax + Abdomen1..2 + 8 3-seg radial legs
  - serpent        (10 bones) : Principal-axis chain Spine1..Spine10
  - prop_hinge     (2 bones)  : Base + Lid split-weight hinge (chests, doors, boxes)
  - prop_root      (1 bone)   : Single Root bone (weapons, pickups, attachments)
  - prop           (0 bones)  : Skip rigging cleanly

Rig modes:
  - blender_auto   : Deterministic headless Blender 5.2 (default, GPU-agnostic CPU)
  - unirig_worker  : Optional CUDA contributor hook via TRIPOSG_UNIRIG_CMD env var
  - none           : Skip rigging cleanly
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

VALID_PRESETS = (
    "biped",
    "creature_tail",
    "humanoid_wings",
    "quadruped",
    "avian",
    "arachnid",
    "serpent",
    "hand_right",
    "hand_left",
    "head_bust",
    "prop_sockets",
    "prop_hinge",
    "prop_root",
    "prop",
)
VALID_RIG_MODES = ("none", "blender_auto", "unirig_worker")


def locate_blender(custom_path: Optional[str] = None) -> Optional[str]:
    env_bin = os.environ.get("BLENDER_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    if custom_path and os.path.isfile(custom_path):
        return custom_path
    if sys.platform == "darwin":
        mac_cands = sorted(
            glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender")
            + glob.glob(os.path.expanduser("~/Applications/Blender*.app/Contents/MacOS/Blender")),
            reverse=True,
        )
        if mac_cands:
            return mac_cands[0]
    cands = sorted(
        glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"),
        reverse=True,
    )
    return cands[0] if cands else shutil.which("blender")


_BLENDER_RIG_SCRIPT = r"""
import bpy
import bmesh
import json
import math
import os
import sys
from collections import deque
from mathutils import Vector

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

in_glb = cfg["input_glb"]
out_glb = cfg["output_glb"]
preset = cfg.get("preset", "biped")
do_normalize = bool(cfg.get("normalize", True))
front_axis = str(cfg.get("front_axis", "-y"))
hip_offset = max(-0.15, min(0.15, float(cfg.get("hip_offset", 0.0))))
shoulder_offset = max(-0.15, min(0.15, float(cfg.get("shoulder_offset", 0.0))))
shoulder_scale = max(0.65, min(1.40, float(cfg.get("shoulder_scale", 1.0))))
leg_scale = max(0.65, min(1.50, float(cfg.get("leg_scale", 1.0))))
tail_pitch = max(-0.45, min(0.45, float(cfg.get("tail_pitch", 0.0))))

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=in_glb)

meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if not meshes:
    raise RuntimeError(f"No mesh objects found in {in_glb}")

for o in list(bpy.context.scene.objects):
    if o.type == "ARMATURE":
        bpy.data.objects.remove(o, do_unlink=True)

bpy.ops.object.select_all(action="DESELECT")
for m in meshes:
    m.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
obj = bpy.context.view_layer.objects.active
obj.name = "RiggedMesh"

closest_materials = set()
for mat in obj.data.materials:
    if not mat or not mat.use_nodes or not mat.node_tree:
        continue
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and getattr(node, "interpolation", "") == "Closest":
            img = getattr(node, "image", None)
            if not img or img.colorspace_settings.name != "Non-Color":
                closest_materials.add(mat.name)

obj.vertex_groups.clear()
for mod in list(obj.modifiers):
    if mod.type == "ARMATURE":
        obj.modifiers.remove(mod)

bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
if do_normalize:
    yaw_map = {"-y": 0.0, "+y": math.pi, "+x": -math.pi * 0.5, "-x": math.pi * 0.5}
    yaw = yaw_map.get(front_axis, 0.0)
    if abs(yaw) > 1e-5:
        obj.rotation_euler.z += yaw
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)

    coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
    if coords:
        cx = 0.5 * (min(c.x for c in coords) + max(c.x for c in coords))
        cy = 0.5 * (min(c.y for c in coords) + max(c.y for c in coords))
        min_z = min(c.z for c in coords)
        obj.location.x -= cx
        obj.location.y -= cy
        obj.location.z -= min_z
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

bm = bmesh.new()
bm.from_mesh(obj.data)
verts_before = len(bm.verts)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()

non_manifold_edges = sum(1 for e in bm.edges if not e.is_manifold)
visited = set()
islands = 0
for v in bm.verts:
    if v.index in visited:
        continue
    islands += 1
    q = deque([v])
    visited.add(v.index)
    while q:
        curr = q.popleft()
        for e in curr.link_edges:
            other = e.other_vert(curr)
            if other.index not in visited:
                visited.add(other.index)
                q.append(other)

bm.to_mesh(obj.data)
bm.free()
obj.data.update()
obj.data.validate(clean_customdata=False)

verts_after = len(obj.data.vertices)
tris_count = sum(max(1, len(p.vertices) - 2) for p in obj.data.polygons)
print(
    f"[RIG] Mesh ready: verts={verts_after} (welded {verts_before - verts_after}), "
    f"tris={tris_count}, islands={islands}, non_manifold={non_manifold_edges}",
    flush=True,
)

pts = [obj.matrix_world @ v.co for v in obj.data.vertices]
if not pts:
    raise RuntimeError("Mesh has zero vertices after cleanup.")

min_x = min(p.x for p in pts)
max_x = max(p.x for p in pts)
min_y = min(p.y for p in pts)
max_y = max(p.y for p in pts)
min_z = min(p.z for p in pts)
max_z = max(p.z for p in pts)

span_x = max(1e-4, max_x - min_x)
span_y = max(1e-4, max_y - min_y)
H = max(1e-4, max_z - min_z)
cx = 0.5 * (min_x + max_x)
cy = 0.5 * (min_y + max_y)


def slice_pts(z0_frac, z1_frac):
    z0 = min_z + z0_frac * H
    z1 = min_z + z1_frac * H
    return [p for p in pts if z0 <= p.z <= z1]


def median(vals, default=0.0):
    if not vals:
        return default
    s = sorted(vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 == 1 else 0.5 * (s[m - 1] + s[m])


def percentile(vals, pct, default=0.0):
    if not vals:
        return default
    s = sorted(vals)
    idx = max(0, min(len(s) - 1, int(round((len(s) - 1) * pct))))
    return s[idx]


def avg_y(ps, default=0.0):
    return median([p.y for p in ps], default) if ps else default


arm_data = bpy.data.armatures.new("Armature")
arm_obj = bpy.data.objects.new("Armature", arm_data)
bpy.context.scene.collection.objects.link(arm_obj)
arm_obj.show_in_front = True

bpy.ops.object.select_all(action="DESELECT")
arm_obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")
eb = arm_data.edit_bones


def add_bone(name, head, tail, parent=None, connect=False):
    b = eb.new(name)
    b.head = Vector(head)
    t_vec = Vector(tail)
    if (t_vec - b.head).length < 1e-3:
        t_vec = b.head + Vector((0.0, 0.0, 0.04 * H))
    b.tail = t_vec
    b.use_deform = True
    if parent is not None:
        b.parent = parent
        b.use_connect = connect
    return b


has_hat_or_tall_head = False
tail_start_y = 999.0
z_hinge = min_z + (0.55 + hip_offset) * H
wing_min_y = cy
wing_min_z = min_z + 0.40 * H


def fit_tail_chain(start_pt, count=4):
    global tail_start_y
    tail_start_y = start_pt.y
    torso_back_y = start_pt.y
    tail_cands = [
        p for p in pts
        if (p.y > torso_back_y + 0.03 * H)
        and (min_z + 0.04 * H <= p.z <= min_z + 0.65 * H)
        and abs(p.x - cx) <= 0.24 * span_x
    ]
    pts_out = [start_pt.copy()]
    if len(tail_cands) >= 10 and (max(p.y for p in tail_cands) - torso_back_y) >= 0.14 * H:
        t_span = max(p.y for p in tail_cands) - torso_back_y
        for seg_i in range(1, count + 1):
            y_lo = torso_back_y + t_span * ((seg_i - 1) / float(count))
            y_hi = torso_back_y + t_span * (seg_i / float(count))
            seg_pts = [p for p in tail_cands if y_lo <= p.y <= y_hi]
            dz = tail_pitch * H * (seg_i / float(count))
            if seg_pts:
                pts_out.append(Vector((
                    median([p.x for p in seg_pts], cx),
                    median([p.y for p in seg_pts], y_hi),
                    max(min_z + 0.02 * H, min(max_z - 0.02 * H, median([p.z for p in seg_pts], start_pt.z) + dz)),
                )))
            else:
                pts_out.append(Vector((cx, y_hi, max(min_z + 0.03 * H, start_pt.z - 0.05 * seg_i * H + dz))))
    else:
        tail_len = max(0.32 * H, max_y - torso_back_y)
        for seg_i in range(1, count + 1):
            frac = seg_i / float(count)
            z_val = start_pt.z - 0.18 * H * frac + tail_pitch * H * frac
            pts_out.append(Vector((cx, torso_back_y + tail_len * frac, max(min_z + 0.04 * H, min(max_z - 0.04 * H, z_val)))))
    return pts_out


def build_wing_pair(parent_bone, chest_y_pos, z_attach, span_scale=1.0):
    global wing_min_y, wing_min_z
    wing_min_y = chest_y_pos
    wing_min_z = z_attach - 0.22 * H
    for side_sign, prefix in ((+1.0, "Left"), (-1.0, "Right")):
        w_pts = [
            p for p in pts
            if (p.x - cx) * side_sign > 0.14 * span_x
            and p.y >= chest_y_pos - 0.02 * span_y
            and p.z >= min_z + 0.42 * H
        ]
        root = Vector((cx + side_sign * 0.07 * H, chest_y_pos + 0.05 * span_y, z_attach))
        if len(w_pts) >= 12 and max(abs(p.x - cx) for p in w_pts) > 0.30 * span_x:
            max_r = max(abs(p.x - cx) for p in w_pts)
            mid_pts = [p for p in w_pts if 0.30 * max_r <= abs(p.x - cx) <= 0.65 * max_r] or w_pts
            tip_pts = [p for p in w_pts if abs(p.x - cx) >= 0.72 * max_r] or w_pts
            p1 = Vector((cx + side_sign * (0.28 * max_r), median([p.y for p in mid_pts], root.y + 0.06 * span_y), median([p.z for p in mid_pts], z_attach + 0.08 * H)))
            p2 = Vector((cx + side_sign * (0.64 * max_r), median([p.y for p in mid_pts], root.y + 0.12 * span_y), median([p.z for p in mid_pts], z_attach + 0.16 * H)))
            p3 = Vector((cx + side_sign * (0.95 * max_r), median([p.y for p in tip_pts], root.y + 0.16 * span_y), median([p.z for p in tip_pts], z_attach + 0.04 * H)))
        else:
            reach = max(0.32 * H, 0.46 * span_x) * span_scale
            p1 = root + Vector((side_sign * reach * 0.35, 0.08 * span_y, 0.08 * H))
            p2 = root + Vector((side_sign * reach * 0.72, 0.14 * span_y, 0.16 * H))
            p3 = root + Vector((side_sign * reach * 1.05, 0.18 * span_y, 0.02 * H))
        b1 = add_bone(f"{prefix}Wing1", root, p1, parent_bone, False)
        b2 = add_bone(f"{prefix}Wing2", p1, p2, b1, True)
        add_bone(f"{prefix}Wing3", p2, p3, b2, True)


def build_biped_core(with_tail=False, with_wings=False):
    global has_hat_or_tall_head

    # Silhouette width-curve detection: W(z) in 0.02 steps across z_frac in [0.04, 0.96]
    def band_width(zf, half=0.02):
        bps = slice_pts(max(0.0, zf - half), min(1.0, zf + half))
        if len(bps) < 4:
            return None
        xs = [p.x for p in bps]
        return percentile(xs, 0.97, 0.0) - percentile(xs, 0.03, 0.0)

    width_curve = {}
    i_step = 4
    while i_step <= 96:
        zf = i_step / 100.0
        width_curve[i_step] = band_width(zf)
        i_step += 2

    head_ws = [width_curve[k] for k in range(86, 95, 2) if width_curve.get(k) is not None]
    if not head_ws:
        head_ws = [width_curve[k] for k in range(78, 86, 2) if width_curve.get(k) is not None]
    head_w = median(head_ws, 0.14 * H) if head_ws else 0.14 * H

    sh_thresh = max(0.27 * H, 1.35 * head_w)
    z_shoulder_frac = 0.785
    for k in range(84, 55, -2):
        w_cur = width_curve.get(k)
        w_below = width_curve.get(k - 4)
        if w_cur is not None and w_below is not None and w_cur >= sh_thresh and w_below >= 0.27 * H:
            z_shoulder_frac = k / 100.0
            break

    body_h_frac = min(1.0, max(0.74, z_shoulder_frac / 0.785))
    has_hat_or_tall_head = body_h_frac < 0.90

    z_hips = min_z + (0.51 * body_h_frac + hip_offset) * H
    z_spine = min_z + (0.60 * body_h_frac + hip_offset * 0.65 + shoulder_offset * 0.35) * H
    z_chest = min_z + (0.70 * body_h_frac + hip_offset * 0.25 + shoulder_offset * 0.75) * H
    z_shoulder = min_z + (0.785 * body_h_frac + shoulder_offset) * H
    z_neck = min_z + (0.83 * body_h_frac + shoulder_offset * 0.85) * H
    z_head_base = min_z + (0.865 * body_h_frac + shoulder_offset * 0.75) * H
    z_head_top = min_z + 0.98 * H

    # Enforce strict monotonic vertical ordering
    z_head_top = max(min_z + 0.50 * H, z_head_top)
    z_head_base = max(min_z + 0.42 * H, min(z_head_top - 0.04 * H, z_head_base))
    z_neck = max(min_z + 0.36 * H, min(z_head_base - 0.015 * H, z_neck))
    z_chest = max(min_z + 0.28 * H, min(z_neck - 0.03 * H, z_chest))
    z_shoulder = max(z_chest + 0.02 * H, min(z_neck - 0.005 * H, z_shoulder))
    z_spine = max(min_z + 0.23 * H, min(z_chest - 0.025 * H, z_spine))
    z_hips = max(min_z + 0.18 * H, min(z_spine - 0.025 * H, z_hips))

    zf_hips = (z_hips - min_z) / H
    zf_spine = (z_spine - min_z) / H
    zf_chest = (z_chest - min_z) / H
    zf_sh = (z_shoulder - min_z) / H
    zf_neck = (z_neck - min_z) / H
    zf_head_base = (z_head_base - min_z) / H

    hips_y = avg_y([p for p in slice_pts(max(0.05, zf_hips - 0.05), min(0.95, zf_hips + 0.05)) if abs(p.x - cx) <= 0.25 * span_x], 0.0)
    spine_y = avg_y([p for p in slice_pts(max(0.05, zf_spine - 0.04), min(0.95, zf_spine + 0.04)) if abs(p.x - cx) <= 0.25 * span_x], hips_y)
    chest_y = avg_y([p for p in slice_pts(max(0.05, zf_chest - 0.04), min(0.95, zf_sh + 0.03)) if abs(p.x - cx) <= 0.22 * span_x], spine_y)
    neck_y = avg_y([p for p in slice_pts(max(0.10, zf_neck - 0.03), min(0.98, zf_neck + 0.03)) if abs(p.x - cx) <= 0.20 * span_x], chest_y)
    head_y = avg_y([p for p in slice_pts(max(0.15, zf_head_base), 0.96) if abs(p.x - cx) <= 0.25 * span_x], neck_y)

    sh_core = [p for p in slice_pts(max(0.05, zf_chest), min(0.98, zf_sh + 0.02)) if abs(p.x - cx) <= 0.26 * span_x]
    core_torso_w = max(0.08 * H, (percentile([p.x for p in sh_core], 0.90, cx + 0.1) - percentile([p.x for p in sh_core], 0.10, cx - 0.1)))
    sh_l_x = percentile([p.x for p in sh_core if p.x > cx], 0.78, cx + 0.14 * H)
    sh_r_x = percentile([p.x for p in sh_core if p.x < cx], 0.22, cx - 0.14 * H)
    sh_half_w = max(0.075 * H, min(0.28 * H, 0.5 * (sh_l_x - sh_r_x) * shoulder_scale))

    arm_z_lo = max(0.08, zf_sh - 0.38 * body_h_frac)
    arm_z_hi = min(0.98, zf_sh + 0.08)
    arm_band_pts = slice_pts(arm_z_lo, arm_z_hi)
    left_arm_pts = [p for p in arm_band_pts if p.x > cx + max(sh_half_w * 0.85, 0.16 * span_x)]
    right_arm_pts = [p for p in arm_band_pts if p.x < cx - max(sh_half_w * 0.85, 0.16 * span_x)]

    def fit_arm(side_sign, side_pts):
        sh_x = cx + side_sign * (sh_half_w * 0.42)
        ua_x = cx + side_sign * (sh_half_w * 1.00)
        ua_pos = Vector((ua_x, chest_y, z_shoulder))
        if len(side_pts) >= 6:
            ranked = sorted(side_pts, key=lambda p: abs(p.x - cx), reverse=True)
            tip_chunk = ranked[:max(4, len(ranked) // 6)]
            hand_x = median([p.x for p in tip_chunk], ua_x + side_sign * 0.20 * H)
            hand_y = median([p.y for p in tip_chunk], chest_y)
            hand_z = median([p.z for p in tip_chunk], z_shoulder - 0.22 * H)
            hand_x = cx + side_sign * max(sh_half_w + 0.08 * H, min(0.47 * span_x, abs(hand_x - cx) * 0.94))
            hand_z = max(min_z + 0.24 * H, min(z_shoulder + 0.06 * H, hand_z))
            hand_pos = Vector((hand_x, hand_y, hand_z))
        else:
            hand_pos = Vector((cx + side_sign * min(0.42 * span_x, sh_half_w + 0.22 * H), chest_y, z_shoulder - 0.23 * H))
        elbow_pos = ua_pos.lerp(hand_pos, 0.50)
        elbow_near = [p for p in side_pts if abs(p.x - elbow_pos.x) <= 0.08 * span_x and abs(p.z - elbow_pos.z) <= 0.10 * H]
        if elbow_near:
            elbow_pos.y = median([p.y for p in elbow_near], elbow_pos.y)
            elbow_pos.z = max(min_z + 0.20 * H, min(z_shoulder + 0.08 * H, median([p.z for p in elbow_near], elbow_pos.z)))
        elbow_pos.y += 0.012 * H  # slight anatomical backward elbow hint
        dir_arm = hand_pos - elbow_pos
        if dir_arm.length < 1e-4:
            dir_arm = Vector((side_sign * 0.06 * H, 0.0, -0.06 * H))
        hand_tip = hand_pos + dir_arm.normalized() * (0.06 * H)
        sh_pos = Vector((sh_x, chest_y, z_shoulder + 0.01 * H))
        return sh_pos, ua_pos, elbow_pos, hand_pos, hand_tip

    l_sh, l_ua, l_el, l_ha, l_ht = fit_arm(+1.0, left_arm_pts)
    r_sh, r_ua, r_el, r_ha, r_ht = fit_arm(-1.0, right_arm_pts)

    leg_pts = slice_pts(0.04, max(0.18, zf_hips - 0.03))
    left_leg_pts = [p for p in leg_pts if p.x > cx + 0.01 * span_x]
    right_leg_pts = [p for p in leg_pts if p.x < cx - 0.01 * span_x]
    ankle_pts = slice_pts(0.02, 0.14)
    foot_l_pts = [p for p in ankle_pts if p.x > cx + 0.01 * span_x]
    foot_r_pts = [p for p in ankle_pts if p.x < cx - 0.01 * span_x]
    z_knee = max(min_z + 0.12 * H, min(z_hips - 0.08 * H, min_z + (0.265 * body_h_frac + hip_offset * 0.45) * H))
    zf_knee = (z_knee - min_z) / H

    def fit_leg(side_sign, lpts, fpts):
        base_hip_dx = max(0.05 * H, min(0.11 * H, 0.24 * core_torso_w))
        hip_x = cx + side_sign * max(0.025 * H, min(0.18 * H, base_hip_dx * leg_scale))
        if len(lpts) >= 6:
            knee_band = [p for p in lpts if min_z + max(0.08, zf_knee - 0.055) * H <= p.z <= min_z + min(0.60, zf_knee + 0.055) * H]
            raw_kx = median([p.x for p in knee_band], hip_x) if knee_band else hip_x
            knee_x = cx + side_sign * max(0.025 * H, min(0.22 * H, max(0.045 * H, abs(raw_kx - cx) * 0.72) * leg_scale))
            knee_y = avg_y(knee_band, hips_y)
        else:
            knee_x, knee_y = hip_x, hips_y
        knee_y -= 0.012 * H  # slight anatomical forward knee hint
        if len(fpts) >= 4:
            raw_fx = median([p.x for p in fpts], knee_x)
            foot_x = cx + side_sign * max(0.025 * H, min(0.24 * H, max(0.05 * H, abs(raw_fx - cx) * 0.80) * leg_scale))
            foot_y = avg_y(fpts, knee_y)
            toe_y = min(percentile([p.y for p in fpts], 0.08, foot_y - 0.08 * H), foot_y - 0.05 * H)
        else:
            foot_x, foot_y = knee_x, knee_y
            toe_y = foot_y - 0.08 * H
        return (
            Vector((hip_x, hips_y, z_hips - 0.02 * H)),
            Vector((knee_x, knee_y, z_knee)),
            Vector((foot_x, foot_y, min_z + 0.06 * H)),
            Vector((foot_x, toe_y, min_z + 0.02 * H)),
            Vector((foot_x, toe_y - 0.04 * H, min_z + 0.015 * H)),
        )

    l_hip, l_knee, l_ank, l_toe, l_ttip = fit_leg(+1.0, left_leg_pts, foot_l_pts)
    r_hip, r_knee, r_ank, r_toe, r_ttip = fit_leg(-1.0, right_leg_pts, foot_r_pts)

    hips = add_bone("Hips", (cx, hips_y, z_hips), (cx, spine_y, z_spine), None, False)
    spine = add_bone("Spine", (cx, spine_y, z_spine), (cx, chest_y, z_chest), hips, True)
    chest = add_bone("Chest", (cx, chest_y, z_chest), (cx, neck_y, z_neck), spine, True)
    neck = add_bone("Neck", (cx, neck_y, z_neck), (cx, head_y, z_head_base), chest, True)
    add_bone("Head", (cx, head_y, z_head_base), (cx, head_y, z_head_top), neck, True)

    b_l_sh = add_bone("LeftShoulder", l_sh, l_ua, chest, False)
    b_l_ua = add_bone("LeftUpperArm", l_ua, l_el, b_l_sh, True)
    b_l_la = add_bone("LeftLowerArm", l_el, l_ha, b_l_ua, True)
    add_bone("LeftHand", l_ha, l_ht, b_l_la, True)

    b_r_sh = add_bone("RightShoulder", r_sh, r_ua, chest, False)
    b_r_ua = add_bone("RightUpperArm", r_ua, r_el, b_r_sh, True)
    b_r_la = add_bone("RightLowerArm", r_el, r_ha, b_r_ua, True)
    add_bone("RightHand", r_ha, r_ht, b_r_la, True)

    b_l_ul = add_bone("LeftUpperLeg", l_hip, l_knee, hips, False)
    b_l_ll = add_bone("LeftLowerLeg", l_knee, l_ank, b_l_ul, True)
    b_l_ft = add_bone("LeftFoot", l_ank, l_toe, b_l_ll, True)
    add_bone("LeftToes", l_toe, l_ttip, b_l_ft, True)

    b_r_ul = add_bone("RightUpperLeg", r_hip, r_knee, hips, False)
    b_r_ll = add_bone("RightLowerLeg", r_knee, r_ank, b_r_ul, True)
    b_r_ft = add_bone("RightFoot", r_ank, r_toe, b_r_ll, True)
    add_bone("RightToes", r_toe, r_ttip, b_r_ft, True)

    if with_tail:
        torso_mid = [p for p in slice_pts(0.35, 0.58) if abs(p.x - cx) <= 0.22 * span_x]
        tb_y = percentile([p.y for p in torso_mid], 0.88, max_y * 0.5) if torso_mid else max_y * 0.5
        t_pts = fit_tail_chain(Vector((cx, tb_y, z_hips - 0.01 * H)), count=4)
        tp = hips
        for i in range(4):
            tp = add_bone(f"Tail{i + 1}", t_pts[i], t_pts[i + 1], tp, connect=(i > 0))

    if with_wings:
        build_wing_pair(chest, chest_y, z_chest + 0.04 * H)


def build_quadruped():
    global tail_start_y
    z_torso = max(min_z + 0.30 * H, min(min_z + 0.78 * H, min_z + (0.56 + hip_offset) * H))
    y_rear = min_y + 0.70 * span_y
    y_mid = min_y + 0.50 * span_y
    y_front = min_y + 0.30 * span_y
    y_neck = min_y + 0.16 * span_y
    y_head = min_y + 0.06 * span_y
    z_head = min(max_z - 0.05 * H, z_torso + 0.22 * H)

    hips = add_bone("Hips", (cx, y_rear, z_torso), (cx, y_mid, z_torso + 0.02 * H), None, False)
    spine = add_bone("Spine", (cx, y_mid, z_torso + 0.02 * H), (cx, y_front, z_torso + 0.03 * H), hips, True)
    chest = add_bone("Chest", (cx, y_front, z_torso + 0.03 * H), (cx, y_neck, z_torso + 0.12 * H), spine, True)
    neck = add_bone("Neck", (cx, y_neck, z_torso + 0.12 * H), (cx, y_head, z_head), chest, True)
    add_bone("Head", (cx, y_head, z_head), (cx, min_y + 0.01 * span_y, z_head - 0.02 * H), neck, True)

    def fit_q_leg(name_prefix, side_sign, is_front, parent_b):
        leg_band = [
            p for p in pts
            if (p.x - cx) * side_sign > 0.01 * span_x
            and (p.y < cy if is_front else p.y >= cy)
            and p.z <= z_torso + 0.02 * H
        ]
        default_x = cx + side_sign * min(0.32 * span_x, 0.14 * H * leg_scale)
        default_y = y_front if is_front else y_rear
        if len(leg_band) >= 6:
            lx = median([p.x for p in leg_band], default_x)
            lx = cx + side_sign * max(0.04 * span_x, min(0.45 * span_x, abs(lx - cx) * leg_scale))
            ly = median([p.y for p in leg_band], default_y)
        else:
            lx, ly = default_x, default_y
        p0 = Vector((lx, ly, z_torso - 0.03 * H))
        p1 = Vector((lx, ly + (0.02 if is_front else -0.02) * span_y, min_z + 0.30 * H))
        p2 = Vector((lx, ly, min_z + 0.06 * H))
        p3 = Vector((lx, ly - 0.06 * span_y, min_z + 0.015 * H))
        b1 = add_bone(f"{name_prefix}1", p0, p1, parent_b, False)
        b2 = add_bone(f"{name_prefix}2", p1, p2, b1, True)
        add_bone(f"{name_prefix}3", p2, p3, b2, True)

    fit_q_leg("FrontLeftLeg", +1.0, True, chest)
    fit_q_leg("FrontRightLeg", -1.0, True, chest)
    fit_q_leg("BackLeftLeg", +1.0, False, hips)
    fit_q_leg("BackRightLeg", -1.0, False, hips)

    t_pts = fit_tail_chain(Vector((cx, y_rear, z_torso)), count=4)
    tp = hips
    for i in range(4):
        tp = add_bone(f"Tail{i + 1}", t_pts[i], t_pts[i + 1], tp, connect=(i > 0))


def build_avian():
    z_hips = max(min_z + 0.25 * H, min(min_z + 0.65 * H, min_z + (0.42 + hip_offset) * H))
    hips = add_bone("Hips", (cx, cy + 0.06 * span_y, z_hips), (cx, cy, z_hips + 0.14 * H), None, False)
    spine = add_bone("Spine", (cx, cy, z_hips + 0.14 * H), (cx, cy - 0.08 * span_y, min_z + 0.66 * H), hips, True)
    chest = add_bone("Chest", (cx, cy - 0.08 * span_y, min_z + 0.66 * H), (cx, cy - 0.14 * span_y, min_z + 0.80 * H), spine, True)
    neck = add_bone("Neck", (cx, cy - 0.14 * span_y, min_z + 0.80 * H), (cx, cy - 0.20 * span_y, min_z + 0.90 * H), chest, True)
    add_bone("Head", (cx, cy - 0.20 * span_y, min_z + 0.90 * H), (cx, cy - 0.28 * span_y, min_z + 0.96 * H), neck, True)

    for side_sign, prefix in ((+1.0, "Left"), (-1.0, "Right")):
        hx = cx + side_sign * min(0.24 * span_x, 0.09 * H * leg_scale)
        p0 = Vector((hx, cy + 0.04 * span_y, z_hips))
        p1 = Vector((hx, cy + 0.02 * span_y, min_z + 0.20 * H))
        p2 = Vector((hx, cy - 0.02 * span_y, min_z + 0.03 * H))
        p3 = Vector((hx, cy - 0.10 * span_y, min_z + 0.015 * H))
        b1 = add_bone(f"{prefix}UpperLeg", p0, p1, hips, False)
        b2 = add_bone(f"{prefix}LowerLeg", p1, p2, b1, True)
        add_bone(f"{prefix}Foot", p2, p3, b2, True)

    build_wing_pair(chest, cy, min_z + 0.68 * H, span_scale=1.15)
    t_pts = fit_tail_chain(Vector((cx, cy + 0.08 * span_y, z_hips)), count=2)
    t1 = add_bone("Tail1", t_pts[0], t_pts[1], hips, False)
    add_bone("Tail2", t_pts[1], t_pts[2], t1, True)


def build_arachnid():
    global tail_start_y
    z_body = max(min_z + 0.22 * H, min(min_z + 0.72 * H, min_z + (0.45 + hip_offset) * H))
    tail_start_y = cy + 0.08 * span_y
    hips = add_bone("Hips", (cx, cy + 0.04 * span_y, z_body), (cx, cy - 0.12 * span_y, z_body), None, False)
    chest = add_bone("Chest", (cx, cy - 0.12 * span_y, z_body), (cx, cy - 0.26 * span_y, z_body), hips, True)
    add_bone("Head", (cx, cy - 0.26 * span_y, z_body), (cx, min_y + 0.04 * span_y, z_body - 0.03 * H), chest, True)

    ab1 = add_bone("Abdomen1", (cx, cy + 0.06 * span_y, z_body), (cx, cy + 0.28 * span_y, z_body + 0.06 * H + tail_pitch * 0.2 * H), hips, False)
    add_bone("Abdomen2", (cx, cy + 0.28 * span_y, z_body + 0.06 * H + tail_pitch * 0.2 * H), (cx, max_y - 0.04 * span_y, z_body + 0.04 * H + tail_pitch * 0.35 * H), ab1, True)

    y_fracs = (0.24, 0.40, 0.56, 0.72)
    for side_sign, prefix in ((+1.0, "Left"), (-1.0, "Right")):
        for idx, yf in enumerate(y_fracs, start=1):
            y_base = min_y + yf * span_y
            y_tip = min_y + (yf + (yf - 0.48) * 0.55) * span_y
            root = Vector((cx + side_sign * 0.10 * span_x, y_base, z_body - 0.02 * H))
            knee = Vector((cx + side_sign * 0.32 * span_x * leg_scale, 0.5 * (y_base + y_tip), min(max_z - 0.02 * H, z_body + 0.22 * H)))
            mid = Vector((cx + side_sign * 0.46 * span_x, y_tip, min_z + 0.16 * H))
            tip = Vector((cx + side_sign * 0.50 * span_x, y_tip, min_z + 0.015 * H))
            b1 = add_bone(f"{prefix}Leg{idx}A", root, knee, chest if idx <= 2 else hips, False)
            b2 = add_bone(f"{prefix}Leg{idx}B", knee, mid, b1, True)
            add_bone(f"{prefix}Leg{idx}C", mid, tip, b2, True)


def build_serpent():
    # Follow the mesh's longest bounding-box axis with 10 centroid-fitted bones
    spans = [(span_x, 0, min_x, max_x), (span_y, 1, min_y, max_y), (H, 2, min_z, max_z)]
    spans.sort(key=lambda t: t[0], reverse=True)
    longest_span, axis, a_min, a_max = spans[0]
    n_bones = 10
    knots = []
    for i in range(n_bones + 1):
        val = a_min + (longest_span * i) / float(n_bones)
        half_w = (longest_span / float(n_bones)) * 0.65
        band = [p for p in pts if abs(p[axis] - val) <= half_w]
        if band:
            knots.append(Vector((
                median([p.x for p in band], cx),
                median([p.y for p in band], cy),
                median([p.z for p in band], min_z + 0.5 * H),
            )))
        else:
            v = Vector((cx, cy, min_z + 0.5 * H))
            v[axis] = val
            knots.append(v)
    parent = None
    for i in range(n_bones):
        parent = add_bone(f"Spine{i + 1}", knots[i], knots[i + 1], parent, connect=(i > 0))


def build_prop_hinge():
    add_bone("Base", (cx, cy, min_z), (cx, cy, max(min_z + 0.08 * H, z_hinge - 0.04 * H)), None, False)
    hinge_y = min_y + 0.80 * span_y
    add_bone("Lid", (cx, hinge_y, z_hinge), (cx, min_y + 0.25 * span_y, min(max_z, z_hinge + 0.30 * H)), eb["Base"], False)


def build_prop_root():
    add_bone("Root", (cx, cy, min_z), (cx, cy, min_z + max(0.25, 0.35 * H)), None, False)


def build_prop_sockets():
    # Root (100% mesh weight) + GripSocket & TipSocket (zero-weight attachment joints exported in glTF)
    L_spans = [(span_x, 0, min_x, max_x), (span_y, 1, min_y, max_y), (H, 2, min_z, max_z)]
    L_spans.sort(key=lambda t: t[0], reverse=True)
    l_span, l_ax, l_min, l_max = L_spans[0]
    root = add_bone("Root", (cx, cy, min_z if l_ax == 2 else 0.5 * (min_z + max_z)), (cx, cy, (min_z if l_ax == 2 else 0.5 * (min_z + max_z)) + 0.16 * l_span), None, False)
    grip_p = Vector((cx, cy, min_z + 0.15 * H)) if l_ax == 2 else Vector((0.0, cy, 0.5 * (min_z + max_z)))
    grip_t = grip_p + (Vector((0.0, 0.0, 0.08 * l_span)) if l_ax == 2 else Vector((0.08 * l_span, 0.0, 0.0)))
    add_bone("GripSocket", grip_p, grip_t, root, False)
    tip_p = Vector((cx, cy, max_z))
    if l_ax == 0:
        tip_p = Vector((max_x, cy, 0.5 * (min_z + max_z)))
    elif l_ax == 1:
        tip_p = Vector((cx, min_y, 0.5 * (min_z + max_z)))
    tip_t = tip_p + (Vector((0.0, 0.0, 0.06 * l_span)) if l_ax == 2 else Vector((0.06 * l_span, 0.0, 0.0)))
    add_bone("TipSocket", tip_p, tip_t, root, False)


def build_head_bust():
    z_neck_0 = min_z
    z_neck_1 = max(min_z + 0.12 * H, min(min_z + 0.48 * H, min_z + (0.28 + hip_offset * 0.5) * H))
    z_head_top = min_z + 0.96 * H
    neck = add_bone("Neck", (cx, cy, z_neck_0), (cx, cy, z_neck_1), None, False)
    head = add_bone("Head", (cx, cy, z_neck_1), (cx, cy, z_head_top), neck, True)
    z_jaw = max(min_z + 0.18 * H, min(min_z + 0.62 * H, min_z + (0.43 + hip_offset) * H))
    jaw_y = percentile([p.y for p in slice_pts(0.32, 0.55) if abs(p.x - cx) <= 0.25 * span_x], 0.20, min_y + 0.22 * span_y)
    add_bone("Jaw", (cx, cy + 0.04 * span_y, z_jaw), (cx, jaw_y, max(min_z + 0.10 * H, z_jaw - 0.14 * H)), head, False)
    z_eye = max(z_jaw + 0.10 * H, min(z_head_top - 0.10 * H, min_z + 0.64 * H))
    eye_dx = max(0.06 * H, min(0.28 * span_x, 0.16 * span_x * shoulder_scale))
    eye_y_band = slice_pts(0.58, 0.72)
    eye_front_y = percentile([p.y for p in eye_y_band if abs(p.x - cx) <= 0.30 * span_x], 0.14, min_y + 0.16 * span_y)
    add_bone("LeftEye", (cx + eye_dx, eye_front_y + 0.08 * span_y, z_eye), (cx + eye_dx, eye_front_y - 0.05 * span_y, z_eye), head, False)
    add_bone("RightEye", (cx - eye_dx, eye_front_y + 0.08 * span_y, z_eye), (cx - eye_dx, eye_front_y - 0.05 * span_y, z_eye), head, False)


hand_meta = None


def build_hand(handedness="right"):
    global hand_meta
    # Orientation-agnostic 19-bone hand rig (Forearm -> Wrist -> Palm + GripSocket + 5x3 finger chains)
    if span_x >= H:
        l_ax, w_ax = 0, 2
        l_min, l_max, l_span = min_x, max_x, span_x
        w_min, w_max, w_span = min_z, max_z, H
    else:
        l_ax, w_ax = 2, 0
        l_min, l_max, l_span = min_z, max_z, H
        w_min, w_max, w_span = min_x, max_x, span_x
    wc = 0.5 * (w_min + w_max)

    def make_pt(lv, wv, yv):
        v = Vector((0.0, yv, 0.0))
        v[l_ax] = lv
        v[w_ax] = wv
        return v

    def count_gaps(f0, f1):
        lo = l_min + f0 * l_span
        hi = l_min + f1 * l_span
        bps = [p for p in pts if lo <= p[l_ax] <= hi]
        if len(bps) < 8:
            return 0
        bins = [0] * 24
        for p in bps:
            bi = max(0, min(23, int(((p[w_ax] - w_min) / max(1e-5, w_span)) * 24)))
            bins[bi] += 1
        active = [b > 0 for b in bins]
        first = next((i for i, a in enumerate(active) if a), 0)
        last = len(active) - 1 - next((i for i, a in enumerate(reversed(active)) if a), 0)
        if last <= first:
            return 0
        gaps = 0
        in_gap = False
        for i in range(first, last + 1):
            if not active[i] and not in_gap:
                gaps += 1
                in_gap = True
            elif active[i]:
                in_gap = False
        return gaps

    g_lo = count_gaps(0.12, 0.24)
    g_hi = count_gaps(0.76, 0.88)
    if g_lo > g_hi + 0:
        dir_sign = -1.0  # wrist at l_max, fingertips at l_min
    else:
        dir_sign = 1.0   # wrist at l_min, fingertips at l_max (standard L->R horizontal layout)

    def lf_to_l(lf):
        return (l_min + lf * l_span) if dir_sign > 0 else (l_max - lf * l_span)

    def l_band(f0, f1):
        a = lf_to_l(f0)
        b = lf_to_l(f1)
        lo, hi = (a, b) if a <= b else (b, a)
        return [p for p in pts if lo <= p[l_ax] <= hi]

    def pt_lf(p):
        return ((p[l_ax] - l_min) / max(1e-5, l_span)) if dir_sign > 0 else ((l_max - p[l_ax]) / max(1e-5, l_span))

    # Determine palm thickness center along Y
    palm_band = l_band(0.42, 0.66)
    palm_y = avg_y(palm_band, cy)
    fore_band = l_band(0.05, 0.34)
    fore_y = avg_y(fore_band, palm_y)
    fore_wc = median([p[w_ax] for p in fore_band], wc) if fore_band else wc

    # Detect thumb side via distal 4-finger centerline (immune to wide forearm cuffs)
    distal_85 = l_band(0.84, 0.99)
    distal_wc = median([p[w_ax] for p in distal_85], fore_wc) if len(distal_85) >= 6 else fore_wc
    hi_ext = w_max - distal_wc
    lo_ext = distal_wc - w_min
    if abs(hi_ext - lo_ext) > 0.04 * w_span:
        thumb_sign = 1.0 if hi_ext > lo_ext else -1.0
    else:
        thumb_sign = -1.0 if (l_ax == 0 and handedness == "right") else (1.0 if l_ax == 0 else (-1.0 if handedness == "right" else 1.0))

    # Measure pure 4-finger span from distal finger band (lf in [0.82..0.98])
    f4_band = l_band(0.82, 0.98)
    if len(f4_band) >= 12:
        f4_w_lo = percentile([p[w_ax] for p in f4_band], 0.02, wc - 0.25 * w_span)
        f4_w_hi = percentile([p[w_ax] for p in f4_band], 0.98, wc + 0.25 * w_span)
    else:
        f4_w_lo, f4_w_hi = wc - 0.25 * w_span, wc + 0.25 * w_span
    f4_wc = 0.5 * (f4_w_lo + f4_w_hi)
    f4_span = max(0.18 * w_span, f4_w_hi - f4_w_lo)
    f4_w_edge = f4_w_lo if thumb_sign < 0 else f4_w_hi

    # Isolate thumb protrusion & auto-place knuckle line from thumb tip
    t_cands = [
        p for p in l_band(0.32, 0.88)
        if (p[w_ax] - f4_w_edge) * thumb_sign > 0.04 * w_span
    ]
    if len(t_cands) >= 6:
        thumb_end_lf = percentile([pt_lf(p) for p in t_cands], 0.95, 0.72)
        auto_knuckle = max(0.56, min(0.80, thumb_end_lf - 0.04))
    else:
        thumb_end_lf = 0.72
        auto_knuckle = 0.65
    knuckle_lf = max(0.52, min(0.83, auto_knuckle + hip_offset * 0.65))
    wrist_lf = max(0.22, knuckle_lf - 0.29)
    palm_start_lf = max(0.32, knuckle_lf - 0.20)

    forearm = add_bone("Forearm", make_pt(lf_to_l(0.02), fore_wc, fore_y), make_pt(lf_to_l(wrist_lf), fore_wc, palm_y), None, False)
    wrist = add_bone("Wrist", make_pt(lf_to_l(wrist_lf), fore_wc, palm_y), make_pt(lf_to_l(palm_start_lf), f4_wc, palm_y), forearm, True)
    palm = add_bone("Palm", make_pt(lf_to_l(palm_start_lf), f4_wc, palm_y), make_pt(lf_to_l(knuckle_lf), f4_wc, palm_y), wrist, True)
    # GripSocket attachment joint sitting on palm side (+Y), local +Y pointing upright toward thumb
    grip_pos = make_pt(lf_to_l(0.5 * (palm_start_lf + knuckle_lf)), f4_wc, palm_y + 0.045 * l_span)
    grip_tail = make_pt(
        lf_to_l(0.5 * (palm_start_lf + knuckle_lf)),
        f4_wc + thumb_sign * 0.045 * l_span,
        palm_y + 0.045 * l_span,
    )
    add_bone("GripSocket", grip_pos, grip_tail, palm, False)

    # Locate 4 finger lanes (Index closest to thumb_sign -> Pinky farthest)
    finger_names = ("Index", "Middle", "Ring", "Pinky")
    distal_pts = l_band(min(0.90, knuckle_lf + 0.04), 0.99)
    half_f4 = 0.5 * f4_span * shoulder_scale
    lane_fracs = (0.37, 0.12, -0.13, -0.37)  # relative to thumb_sign
    finger_chains = {}
    for fi, fname in enumerate(finger_names):
        base_w = f4_wc + thumb_sign * (lane_fracs[fi] * 2.0 * half_f4)
        lane_hw = max(0.02 * w_span, 0.092 * f4_span)
        lane_pts = [p for p in distal_pts if abs(p[w_ax] - base_w) <= lane_hw]
        default_reach = (0.91, 0.96, 0.91, 0.83)[fi]
        if len(lane_pts) >= 4:
            tip_w_raw = median([p[w_ax] for p in lane_pts], base_w)
            tip_w = 0.65 * tip_w_raw + 0.35 * base_w
            tip_y = median([p.y for p in lane_pts], palm_y)
            tip_lf = max(knuckle_lf + 0.12, min(0.98, percentile([pt_lf(p) for p in lane_pts], 0.94, default_reach)))
        else:
            tip_w = base_w
            tip_y = palm_y
            tip_lf = max(knuckle_lf + 0.12, default_reach)
        p0 = make_pt(lf_to_l(knuckle_lf), base_w, palm_y)
        p1 = make_pt(lf_to_l(knuckle_lf + (tip_lf - knuckle_lf) * 0.40), base_w + (tip_w - base_w) * 0.40, palm_y + (tip_y - palm_y) * 0.40)
        p2 = make_pt(lf_to_l(knuckle_lf + (tip_lf - knuckle_lf) * 0.72), base_w + (tip_w - base_w) * 0.72, palm_y + (tip_y - palm_y) * 0.72)
        p3 = make_pt(lf_to_l(tip_lf), tip_w, tip_y)
        b1 = add_bone(f"{fname}1", p0, p1, palm, False)
        b2 = add_bone(f"{fname}2", p1, p2, b1, True)
        b3 = add_bone(f"{fname}3", p2, p3, b2, True)
        finger_chains[fname] = (b1.name, b2.name, b3.name)

    # Fit Thumb1..3 branching from palm edge toward thumb protrusion
    t0 = make_pt(lf_to_l(max(0.35, palm_start_lf)), f4_w_edge + thumb_sign * 0.02 * w_span, palm_y + 0.012 * l_span)
    if len(t_cands) >= 6:
        t_tip_p = max(t_cands, key=lambda p: (p[w_ax] - f4_w_edge) * thumb_sign + pt_lf(p) * 0.45 * w_span)
        t_tip_lf = max(palm_start_lf + 0.12, min(0.86, pt_lf(t_tip_p)))
        t_tip_w = t_tip_p[w_ax] + thumb_sign * 0.03 * w_span * tail_pitch
        t_tip_y = median([p.y for p in t_cands], palm_y + 0.015 * l_span)
    else:
        t_tip_lf = max(palm_start_lf + 0.12, min(0.84, 0.72 + tail_pitch * 0.20))
        t_tip_w = f4_w_edge + thumb_sign * (0.28 + tail_pitch * 0.20) * w_span
        t_tip_y = palm_y + 0.02 * l_span
    t3 = make_pt(lf_to_l(t_tip_lf), t_tip_w, t_tip_y)
    t1 = t0.lerp(t3, 0.36)
    t2 = t0.lerp(t3, 0.70)
    tb1 = add_bone("Thumb1", t0, t1, palm, False)
    tb2 = add_bone("Thumb2", t1, t2, tb1, True)
    tb3 = add_bone("Thumb3", t2, t3, tb2, True)
    finger_chains["Thumb"] = (tb1.name, tb2.name, tb3.name)

    hand_meta = {
        "l_ax": l_ax,
        "w_ax": w_ax,
        "l_min": l_min,
        "l_max": l_max,
        "l_span": l_span,
        "w_span": w_span,
        "dir_sign": dir_sign,
        "knuckle_lf": knuckle_lf,
        "thumb_sign": thumb_sign,
        "f4_wc": f4_wc,
        "f4_w_edge": f4_w_edge,
        "palm_start_lf": palm_start_lf,
        "thumb_end_lf": thumb_end_lf,
        "finger_chains": finger_chains,
    }


if preset == "biped":
    build_biped_core(with_tail=False, with_wings=False)
elif preset == "creature_tail":
    build_biped_core(with_tail=True, with_wings=False)
elif preset == "humanoid_wings":
    build_biped_core(with_tail=False, with_wings=True)
elif preset == "quadruped":
    build_quadruped()
elif preset == "avian":
    build_avian()
elif preset == "arachnid":
    build_arachnid()
elif preset == "serpent":
    build_serpent()
elif preset == "hand_right":
    build_hand("right")
elif preset == "hand_left":
    build_hand("left")
elif preset == "head_bust":
    build_head_bust()
elif preset == "prop_sockets":
    build_prop_sockets()
elif preset == "prop_hinge":
    build_prop_hinge()
elif preset == "prop_root":
    build_prop_root()
else:
    build_biped_core(with_tail=False, with_wings=False)

joint_overrides = cfg.get("joint_overrides") or {}
if isinstance(joint_overrides, dict) and joint_overrides:
    applied_ov = 0
    for k, coords in joint_overrides.items():
        if not isinstance(coords, (list, tuple)) or len(coords) != 3 or "." not in str(k):
            continue
        bname, end = str(k).rsplit(".", 1)
        b = eb.get(bname)
        if b is None:
            continue
        u, v_c, w_c = float(coords[0]), float(coords[1]), float(coords[2])
        pos_v = Vector((min_x + u * span_x, min_y + v_c * span_y, min_z + w_c * H))
        if end == "head":
            b.head = pos_v
            if b.use_connect and b.parent:
                b.parent.tail = pos_v
            applied_ov += 1
        elif end == "tail":
            b.tail = pos_v
            for ch in b.children:
                if ch.use_connect:
                    ch.head = pos_v
            applied_ov += 1
    for b in eb:
        if (b.tail - b.head).length < 1e-4:
            b.tail = b.head + Vector((0.0, 0.0, 0.01))
    print(f"[RIG] Applied {applied_ov} custom joint overrides.", flush=True)

bone_segments = [(b.name, b.head.copy(), b.tail.copy()) for b in eb]
bpy.ops.object.mode_set(mode="OBJECT")
print(f"[RIG] Created {len(bone_segments)} bones (preset={preset}, hat_mode={has_hat_or_tall_head})", flush=True)

bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
arm_obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj

use_heat = preset not in ("prop_hinge", "prop_root", "prop_sockets", "serpent", "hand_right", "hand_left")
heat_ok = False
if use_heat:
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
        heat_ok = True
    except Exception as e:
        print(f"[RIG] ARMATURE_AUTO failed ({e}); using deterministic distance skinning.", flush=True)
        obj.parent = arm_obj
        mod = obj.modifiers.new("Armature", type="ARMATURE")
        mod.object = arm_obj
else:
    obj.parent = arm_obj
    mod = obj.modifiers.new("Armature", type="ARMATURE")
    mod.object = arm_obj

deform_names = [name for name, _, _ in bone_segments]
vg_map = {}
for bn in deform_names:
    vg = obj.vertex_groups.get(bn)
    if vg is None:
        vg = obj.vertex_groups.new(name=bn)
    vg_map[bn] = vg


def point_seg_dist(p, a, b):
    ab = b - a
    denom = ab.dot(ab)
    if denom < 1e-8:
        return (p - a).length
    t = max(0.0, min(1.0, (p - a).dot(ab) / denom))
    return (p - (a + ab * t)).length


mw = obj.matrix_world
heat_fallback_verts = 0

if preset in ("prop_root", "prop_sockets"):
    all_idx = [v.index for v in obj.data.vertices]
    vg_map["Root"].add(all_idx, 1.0, "REPLACE")
    heat_fallback_verts = len(all_idx)
elif preset in ("hand_right", "hand_left") and hand_meta is not None:
    # Deterministic per-finger branch-isolated skinning (prevents adjacent fingers sticking together!)
    l_ax_h = hand_meta["l_ax"]
    w_ax_h = hand_meta["w_ax"]
    l_min_h = hand_meta["l_min"]
    l_max_h = hand_meta["l_max"]
    l_span_h = max(1e-5, hand_meta["l_span"])
    w_span_h = max(1e-5, hand_meta["w_span"])
    ds_h = hand_meta["dir_sign"]
    k_lf = hand_meta["knuckle_lf"]
    t_sign = hand_meta["thumb_sign"]
    f4_edge_h = hand_meta["f4_w_edge"]
    p_start_lf = hand_meta["palm_start_lf"]
    t_end_lf = hand_meta["thumb_end_lf"]
    chains = hand_meta["finger_chains"]
    seg_by_name = {bn: (a, b) for bn, a, b in bone_segments}
    four_fingers = ("Index", "Middle", "Ring", "Pinky")

    for v in obj.data.vertices:
        p = mw @ v.co
        lf = ((p[l_ax_h] - l_min_h) / l_span_h) if ds_h > 0 else ((l_max_h - p[l_ax_h]) / l_span_h)
        thumb_out = (p[w_ax_h] - f4_edge_h) * t_sign
        is_thumb_zone = (lf >= p_start_lf - 0.02 and lf <= t_end_lf + 0.04 and thumb_out > 0.025 * w_span_h)
        if is_thumb_zone:
            # Assign strictly to Thumb phalanges (plus Palm blend at web base)
            dists = [(bn, point_seg_dist(p, *seg_by_name[bn])) for bn in chains["Thumb"]]
            if thumb_out < 0.09 * w_span_h:
                dists.append(("Palm", point_seg_dist(p, *seg_by_name["Palm"])))
            weights = [(bn, 1.0 / max(1e-4, d + 0.022 * l_span_h) ** 3) for bn, d in dists]
            w_sum = sum(w for _, w in weights)
            for bn, w in weights:
                vg_map[bn].add([v.index], w / w_sum, "REPLACE")
        elif lf >= k_lf - 0.015:
            # Assign strictly to nearest of the 4 fingers (never Thumb!)
            best_f = None
            best_d = 1e9
            for fn in four_fingers:
                fd = min(point_seg_dist(p, *seg_by_name[bn]) for bn in chains[fn])
                if fd < best_d:
                    best_d = fd
                    best_f = fn
            dists = [(bn, point_seg_dist(p, *seg_by_name[bn])) for bn in chains[best_f]]
            if lf < k_lf + 0.02:
                dists.append(("Palm", point_seg_dist(p, *seg_by_name["Palm"])))
            weights = [(bn, 1.0 / max(1e-4, d + 0.022 * l_span_h) ** 3) for bn, d in dists]
            w_sum = sum(w for _, w in weights)
            for bn, w in weights:
                vg_map[bn].add([v.index], w / w_sum, "REPLACE")
        else:
            # Forearm / Wrist / Palm smooth blend (excluding GripSocket)
            p_bones = ("Forearm", "Wrist", "Palm")
            dists = [(bn, point_seg_dist(p, *seg_by_name[bn])) for bn in p_bones]
            dists.sort(key=lambda it: it[1])
            top = dists[:2]
            weights = [(bn, 1.0 / max(1e-4, d + 0.02 * l_span_h) ** 3) for bn, d in top]
            w_sum = sum(w for _, w in weights)
            for bn, w in weights:
                vg_map[bn].add([v.index], w / w_sum, "REPLACE")
        heat_fallback_verts += 1
elif preset == "prop_hinge":
    base_idx = []
    lid_idx = []
    for v in obj.data.vertices:
        if (mw @ v.co).z >= z_hinge:
            lid_idx.append(v.index)
        else:
            base_idx.append(v.index)
    if base_idx:
        vg_map["Base"].add(base_idx, 1.0, "REPLACE")
    if lid_idx:
        vg_map["Lid"].add(lid_idx, 1.0, "REPLACE")
    heat_fallback_verts = len(base_idx) + len(lid_idx)
else:
    for v in obj.data.vertices:
        total_w = 0.0
        for g in v.groups:
            if obj.vertex_groups[g.group].name in vg_map:
                total_w += g.weight
        if total_w > 1e-4:
            continue
        heat_fallback_verts += 1
        p = mw @ v.co
        scored = []
        for bn, a, b in bone_segments:
            if "Left" in bn and p.x < cx - 0.02 * H:
                continue
            if "Right" in bn and p.x > cx + 0.02 * H:
                continue
            if bn.startswith("Front") and p.y > cy + 0.05 * span_y:
                continue
            if bn.startswith("Back") and p.y < cy - 0.05 * span_y:
                continue
            if (bn.startswith("Tail") or bn.startswith("Abdomen")) and p.y < tail_start_y - 0.03 * H:
                continue
            if "Wing" in bn and (p.y < wing_min_y - 0.06 * span_y or p.z < wing_min_z):
                continue
            scored.append((point_seg_dist(p, a, b), bn))
        if not scored:
            scored = [(point_seg_dist(p, a, b), bn) for bn, a, b in bone_segments]
        scored.sort(key=lambda item: item[0])
        top = scored[:3]
        weights = [(bn, 1.0 / max(1e-4, d + 0.02 * H) ** 3) for d, bn in top]
        w_sum = sum(w for _, w in weights)
        for bn, w in weights:
            vg_map[bn].add([v.index], w / w_sum, "REPLACE")

if preset not in ("prop_root", "prop_sockets", "prop_hinge"):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    try:
        bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
        bpy.ops.object.vertex_group_smooth(group_select_mode="ALL", factor=0.2, repeat=1)
        bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
        bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)
    except Exception:
        pass
    finally:
        if bpy.context.object and bpy.context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

unreferenced_verts = 0
region_counts = {"head": 0, "torso": 0, "arms": 0, "legs": 0, "wings": 0, "tail": 0, "prop": 0}
for v in obj.data.vertices:
    best_w = -1.0
    best_name = None
    tot = 0.0
    for g in v.groups:
        gn = obj.vertex_groups[g.group].name
        if gn in vg_map and g.weight > 1e-4:
            tot += g.weight
            if g.weight > best_w:
                best_w = g.weight
                best_name = gn
    if tot <= 1e-4 or best_name is None:
        unreferenced_verts += 1
        continue
    if best_name in ("Head", "Neck", "Jaw") or "Eye" in best_name:
        region_counts["head"] += 1
    elif best_name in ("Hips", "Spine", "Chest", "Forearm", "Wrist", "Palm") or best_name.startswith("Spine"):
        region_counts["torso"] += 1
    elif "Wing" in best_name:
        region_counts["wings"] += 1
    elif "Arm" in best_name or "Hand" in best_name or "Shoulder" in best_name or any(best_name.startswith(fp) for fp in ("Thumb", "Index", "Middle", "Ring", "Pinky")):
        region_counts["arms"] += 1
    elif "Leg" in best_name or "Foot" in best_name or "Toes" in best_name:
        region_counts["legs"] += 1
    elif best_name.startswith("Tail") or best_name.startswith("Abdomen"):
        region_counts["tail"] += 1
    else:
        region_counts["prop"] += 1

for mat in obj.data.materials:
    if mat and mat.name in closest_materials and mat.use_nodes and mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE":
                img = getattr(node, "image", None)
                if img and img.colorspace_settings.name == "Non-Color":
                    node.interpolation = "Linear"
                else:
                    node.interpolation = "Closest"

os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.object.select_all(action="DESELECT")
arm_obj.select_set(True)
obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj

bpy.ops.export_scene.gltf(
    filepath=out_glb,
    export_format="GLB",
    export_yup=True,
    export_apply=False,
    export_texcoords=True,
    export_normals=True,
    export_materials="EXPORT",
    export_skins=True,
    export_all_influences=False,
    export_def_bones=True,
    use_selection=True,
)

result = {
    "rigged": True,
    "skipped": False,
    "preset": preset,
    "rig_mode": "blender_auto",
    "output_glb": out_glb,
    "bytes": os.path.getsize(out_glb) if os.path.isfile(out_glb) else 0,
    "bones": len(deform_names),
    "bone_names": deform_names,
    "vertices": verts_after,
    "triangles": tris_count,
    "height_m": round(H, 4),
    "islands": islands,
    "non_manifold_edges": non_manifold_edges,
    "heat_auto_ok": heat_ok,
    "heat_fallback_vertices": heat_fallback_verts,
    "unreferenced_vertices": unreferenced_verts,
    "hat_adjusted": has_hat_or_tall_head,
    "offsets": {
        "hip_offset": round(hip_offset, 3),
        "shoulder_offset": round(shoulder_offset, 3),
        "shoulder_scale": round(shoulder_scale, 3),
        "leg_scale": round(leg_scale, 3),
        "tail_pitch": round(tail_pitch, 3),
    },
    "joint_overrides": joint_overrides if isinstance(joint_overrides, dict) else {},
    "region_weighted_verts": region_counts,
}
print("RIG_RESULT_JSON=" + json.dumps(result, ensure_ascii=False), flush=True)
"""


def rig_mesh(
    input_glb: Path | str,
    output_glb: Path | str,
    preset: str = "biped",
    rig_mode: str = "blender_auto",
    normalize: bool = True,
    front_axis: str = "-y",
    hip_offset: float = 0.0,
    shoulder_offset: float = 0.0,
    shoulder_scale: float = 1.0,
    leg_scale: float = 1.0,
    tail_pitch: float = 0.0,
    joint_overrides: Optional[Dict[str, List[float]]] = None,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    """Run the decoupled auto-rigging adapter without modifying input_glb."""
    preset = str(preset or "biped").lower()
    rig_mode = str(rig_mode or "blender_auto").lower()
    if preset not in VALID_PRESETS:
        raise ValueError(f"Unsupported rig preset '{preset}'. Expected one of {VALID_PRESETS}.")
    if rig_mode not in VALID_RIG_MODES:
        raise ValueError(f"Unsupported rig_mode '{rig_mode}'. Expected one of {VALID_RIG_MODES}.")

    hip_offset = max(-0.15, min(0.15, float(hip_offset)))
    shoulder_offset = max(-0.15, min(0.15, float(shoulder_offset)))
    shoulder_scale = max(0.65, min(1.40, float(shoulder_scale)))
    leg_scale = max(0.65, min(1.50, float(leg_scale)))
    tail_pitch = max(-0.45, min(0.45, float(tail_pitch)))

    if rig_mode == "none" or preset == "prop":
        msg = f"[RIG] Skipping auto-rig (rig_mode={rig_mode}, preset={preset})."
        if on_line:
            on_line(msg + "\n")
        return {
            "rigged": False,
            "skipped": True,
            "preset": preset,
            "rig_mode": rig_mode,
        }

    in_path = Path(input_glb).resolve()
    out_path = Path(output_glb).resolve()
    if not in_path.is_file():
        raise FileNotFoundError(f"Input GLB not found: {in_path}")
    if in_path == out_path:
        raise ValueError("output_glb must differ from input_glb so the original mesh stays intact.")

    t0 = time.time()

    if rig_mode == "unirig_worker":
        hook = os.environ.get("TRIPOSG_UNIRIG_CMD", "").strip()
        if not hook:
            raise RuntimeError(
                "rig_mode='unirig_worker' is an optional CUDA contributor adapter, "
                "and TRIPOSG_UNIRIG_CMD is not configured. Use 'blender_auto' on Intel Arc / CPU / macOS."
            )
        cmd = shlex.split(hook) + ["--input", str(in_path), "--output", str(out_path), "--preset", preset]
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
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if on_proc:
                on_proc(None)
        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"unirig_worker failed (exit={rc}).")
        return {
            "rigged": True,
            "skipped": False,
            "preset": preset,
            "rig_mode": "unirig_worker",
            "output_glb": str(out_path),
            "bytes": out_path.stat().st_size,
            "elapsed_s": round(time.time() - t0, 2),
        }

    blender = locate_blender()
    if not blender:
        raise RuntimeError("Blender not found for blender_auto rigging (set BLENDER_BIN or install Blender 4+/5+).")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="triposg_rig_") as td:
        td_p = Path(td)
        cfg_file = td_p / "rig_cfg.json"
        scr_file = td_p / "rig_run.py"
        cfg_file.write_text(
            json.dumps(
                {
                    "input_glb": str(in_path),
                    "output_glb": str(out_path),
                    "preset": preset,
                    "normalize": bool(normalize),
                    "front_axis": front_axis,
                    "hip_offset": hip_offset,
                    "shoulder_offset": shoulder_offset,
                    "shoulder_scale": shoulder_scale,
                    "leg_scale": leg_scale,
                    "tail_pitch": tail_pitch,
                    "joint_overrides": joint_overrides or {},
                }
            ),
            encoding="utf-8",
        )
        scr_file.write_text(_BLENDER_RIG_SCRIPT, encoding="utf-8")

        cmd = [
            blender, "-b", "-t", "4", "--factory-startup",
            "--python", str(scr_file), "--", str(cfg_file),
        ]
        if on_line:
            on_line("$ " + " ".join(cmd) + "\n")
        kwargs = {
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
        result_json: Optional[Dict[str, Any]] = None
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if line.startswith("RIG_RESULT_JSON="):
                    try:
                        result_json = json.loads(line[len("RIG_RESULT_JSON="):].strip())
                    except json.JSONDecodeError:
                        pass
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if on_proc:
                on_proc(None)

        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"Blender auto-rig failed (exit={rc}). Check logs for details.")

    if result_json is None:
        result_json = {
            "rigged": True,
            "skipped": False,
            "preset": preset,
            "rig_mode": "blender_auto",
            "output_glb": str(out_path),
            "bytes": out_path.stat().st_size,
        }
    result_json["elapsed_s"] = round(time.time() - t0, 2)
    return result_json


def main() -> None:
    parser = argparse.ArgumentParser(description="Decoupled multi-archetype auto-rigging adapter for TripoSG Studio")
    parser.add_argument("--input", required=True, help="Input GLB path (kept untouched)")
    parser.add_argument("--output", required=True, help="Output rigged GLB path")
    parser.add_argument("--preset", choices=VALID_PRESETS, default="biped")
    parser.add_argument("--rig-mode", choices=VALID_RIG_MODES, default="blender_auto")
    parser.add_argument("--front-axis", choices=["-y", "+y", "-x", "+x"], default="-y")
    parser.add_argument("--hip-offset", type=float, default=0.0)
    parser.add_argument("--shoulder-offset", type=float, default=0.0)
    parser.add_argument("--shoulder-scale", type=float, default=1.0)
    parser.add_argument("--leg-scale", type=float, default=1.0)
    parser.add_argument("--tail-pitch", type=float, default=0.0)
    parser.add_argument("--joint-overrides", default=None, help="Optional JSON dict of normalized Bone.head/tail [u,v,w] overrides")
    parser.add_argument("--no-normalize", action="store_true")
    args = parser.parse_args()

    ov_dict = json.loads(args.joint_overrides) if args.joint_overrides else None
    res = rig_mesh(
        input_glb=args.input,
        output_glb=args.output,
        preset=args.preset,
        rig_mode=args.rig_mode,
        normalize=not args.no_normalize,
        front_axis=args.front_axis,
        hip_offset=args.hip_offset,
        shoulder_offset=args.shoulder_offset,
        shoulder_scale=args.shoulder_scale,
        leg_scale=args.leg_scale,
        tail_pitch=args.tail_pitch,
        joint_overrides=ov_dict,
        on_line=lambda ln: sys.stdout.write(ln),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
