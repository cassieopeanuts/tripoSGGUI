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
        mac_cands = sorted(glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender"), reverse=True)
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
shoulder_scale = max(0.70, min(1.35, float(cfg.get("shoulder_scale", 1.0))))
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
    chest_ps = slice_pts(0.62, 0.78)
    core_chest_ps = [p for p in chest_ps if abs(p.x - cx) <= 0.22 * span_x] or chest_ps
    top_ps = slice_pts(0.85, 1.00)
    core_torso_w = max(0.08 * H, (percentile([p.x for p in core_chest_ps], 0.90, cx + 0.1) - percentile([p.x for p in core_chest_ps], 0.10, cx - 0.1)))
    top_w = (percentile([p.x for p in top_ps], 0.95, 0.0) - percentile([p.x for p in top_ps], 0.05, 0.0)) if top_ps else 0.0
    has_tall_hat = bool(top_ps and top_w < 0.85 * core_torso_w and max(p.x for p in top_ps) - min(p.x for p in top_ps) < 0.45 * span_x)
    brim_ps = slice_pts(0.77, 0.89)
    brim_w = (percentile([p.x for p in brim_ps], 0.95, 0.0) - percentile([p.x for p in brim_ps], 0.05, 0.0)) if brim_ps else 0.0
    has_hat_or_tall_head = has_tall_hat or (brim_w > 1.35 * core_torso_w and top_w < 0.9 * core_torso_w)

    if has_hat_or_tall_head:
        z_hips = min_z + (0.44 + hip_offset) * H
        z_spine = min_z + (0.51 + hip_offset * 0.6) * H
        z_chest = min_z + 0.59 * H
        z_neck = min_z + 0.68 * H
        z_head_base = min_z + 0.72 * H
        z_head_top = min_z + 0.97 * H
        z_shoulder_band = (0.60, 0.71)
        z_arm_band = (0.34, 0.71)
    else:
        z_hips = min_z + (0.50 + hip_offset) * H
        z_spine = min_z + (0.58 + hip_offset * 0.6) * H
        z_chest = min_z + 0.68 * H
        z_neck = min_z + 0.79 * H
        z_head_base = min_z + 0.83 * H
        z_head_top = min_z + 0.98 * H
        z_shoulder_band = (0.64, 0.79)
        z_arm_band = (0.35, 0.79)

    z_hips = max(min_z + 0.18 * H, min(z_chest - 0.08 * H, z_hips))
    z_spine = max(z_hips + 0.03 * H, min(z_chest - 0.03 * H, z_spine))

    hips_y = avg_y([p for p in slice_pts(0.42, 0.52) if abs(p.x - cx) <= 0.25 * span_x], 0.0)
    spine_y = avg_y([p for p in slice_pts(0.50, 0.60) if abs(p.x - cx) <= 0.25 * span_x], hips_y)
    chest_y = avg_y([p for p in slice_pts(z_shoulder_band[0], z_shoulder_band[1]) if abs(p.x - cx) <= 0.22 * span_x], spine_y)
    neck_y = avg_y([p for p in slice_pts(max(0.55, (z_neck - min_z) / H - 0.04), min(0.95, (z_neck - min_z) / H + 0.04)) if abs(p.x - cx) <= 0.20 * span_x], chest_y)
    head_y = avg_y([p for p in slice_pts(max(0.65, (z_head_base - min_z) / H), 0.93) if abs(p.x - cx) <= 0.25 * span_x], neck_y)

    sh_core = [p for p in slice_pts(z_shoulder_band[0], z_shoulder_band[1]) if abs(p.x - cx) <= 0.26 * span_x]
    sh_l_x = percentile([p.x for p in sh_core if p.x > cx], 0.72, cx + 0.14 * H)
    sh_r_x = percentile([p.x for p in sh_core if p.x < cx], 0.28, cx - 0.14 * H)
    sh_half_w = max(0.07 * H, min(0.28 * H, 0.5 * (sh_l_x - sh_r_x) * shoulder_scale))
    z_shoulder = 0.5 * (z_chest + z_neck) - 0.015 * H

    arm_band_pts = slice_pts(z_arm_band[0], z_arm_band[1])
    left_arm_pts = [p for p in arm_band_pts if p.x > cx + max(sh_half_w * 0.95, 0.20 * span_x)]
    right_arm_pts = [p for p in arm_band_pts if p.x < cx - max(sh_half_w * 0.95, 0.20 * span_x)]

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
            hand_x = cx + side_sign * max(sh_half_w + 0.08 * H, min(0.46 * span_x, abs(hand_x - cx) * 0.94))
            hand_z = max(min_z + 0.28 * H, min(z_shoulder - 0.05 * H, hand_z))
            hand_pos = Vector((hand_x, hand_y, hand_z))
        else:
            hand_pos = Vector((cx + side_sign * min(0.42 * span_x, sh_half_w + 0.22 * H), chest_y, z_shoulder - 0.23 * H))
        elbow_pos = ua_pos.lerp(hand_pos, 0.50)
        elbow_near = [p for p in side_pts if abs(p.x - elbow_pos.x) <= 0.08 * span_x and abs(p.z - elbow_pos.z) <= 0.10 * H]
        if elbow_near:
            elbow_pos.y = median([p.y for p in elbow_near], elbow_pos.y)
            elbow_pos.z = max(hand_pos.z + 0.03 * H, min(ua_pos.z - 0.03 * H, median([p.z for p in elbow_near], elbow_pos.z)))
        dir_arm = hand_pos - elbow_pos
        if dir_arm.length < 1e-4:
            dir_arm = Vector((side_sign * 0.06 * H, 0.0, -0.06 * H))
        hand_tip = hand_pos + dir_arm.normalized() * (0.06 * H)
        sh_pos = Vector((sh_x, chest_y, z_shoulder + 0.01 * H))
        return sh_pos, ua_pos, elbow_pos, hand_pos, hand_tip

    l_sh, l_ua, l_el, l_ha, l_ht = fit_arm(+1.0, left_arm_pts)
    r_sh, r_ua, r_el, r_ha, r_ht = fit_arm(-1.0, right_arm_pts)

    leg_pts = slice_pts(0.04, 0.44)
    left_leg_pts = [p for p in leg_pts if p.x > cx + 0.01 * span_x]
    right_leg_pts = [p for p in leg_pts if p.x < cx - 0.01 * span_x]
    ankle_pts = slice_pts(0.02, 0.14)
    foot_l_pts = [p for p in ankle_pts if p.x > cx + 0.01 * span_x]
    foot_r_pts = [p for p in ankle_pts if p.x < cx - 0.01 * span_x]

    def fit_leg(side_sign, lpts, fpts):
        hip_x = cx + side_sign * max(0.05 * H, min(0.11 * H, 0.24 * core_torso_w))
        if len(lpts) >= 6:
            knee_band = [p for p in lpts if min_z + 0.20 * H <= p.z <= min_z + 0.31 * H]
            knee_x = median([p.x for p in knee_band], hip_x) if knee_band else hip_x
            knee_x = cx + side_sign * max(0.045 * H, min(0.14 * H, abs(knee_x - cx) * 0.72))
            knee_y = avg_y(knee_band, hips_y)
        else:
            knee_x, knee_y = hip_x, hips_y
        if len(fpts) >= 4:
            foot_x = cx + side_sign * max(0.05 * H, min(0.16 * H, abs(median([p.x for p in fpts], knee_x) - cx) * 0.80))
            foot_y = avg_y(fpts, knee_y)
            toe_y = min(percentile([p.y for p in fpts], 0.08, foot_y - 0.08 * H), foot_y - 0.05 * H)
        else:
            foot_x, foot_y = knee_x, knee_y
            toe_y = foot_y - 0.08 * H
        return (
            Vector((hip_x, hips_y, z_hips - 0.02 * H)),
            Vector((knee_x, knee_y, min_z + 0.25 * H)),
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
        default_x = cx + side_sign * min(0.32 * span_x, 0.14 * H * shoulder_scale)
        default_y = y_front if is_front else y_rear
        if len(leg_band) >= 6:
            lx = median([p.x for p in leg_band], default_x)
            lx = cx + side_sign * max(0.04 * span_x, min(0.42 * span_x, abs(lx - cx) * shoulder_scale))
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
        hx = cx + side_sign * min(0.18 * span_x, 0.09 * H * shoulder_scale)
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
            knee = Vector((cx + side_sign * 0.32 * span_x * shoulder_scale, 0.5 * (y_base + y_tip), min(max_z - 0.02 * H, z_body + 0.22 * H)))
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
elif preset == "prop_hinge":
    build_prop_hinge()
elif preset == "prop_root":
    build_prop_root()
else:
    build_biped_core(with_tail=False, with_wings=False)

bone_segments = [(b.name, b.head.copy(), b.tail.copy()) for b in eb]
bpy.ops.object.mode_set(mode="OBJECT")
print(f"[RIG] Created {len(bone_segments)} bones (preset={preset}, hat_mode={has_hat_or_tall_head})", flush=True)

bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
arm_obj.select_set(True)
bpy.context.view_layer.objects.active = arm_obj

use_heat = preset not in ("prop_hinge", "prop_root", "serpent")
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

if preset == "prop_root":
    all_idx = [v.index for v in obj.data.vertices]
    vg_map["Root"].add(all_idx, 1.0, "REPLACE")
    heat_fallback_verts = len(all_idx)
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

if preset not in ("prop_root", "prop_hinge"):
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
    if best_name in ("Head", "Neck"):
        region_counts["head"] += 1
    elif best_name in ("Hips", "Spine", "Chest") or best_name.startswith("Spine"):
        region_counts["torso"] += 1
    elif "Wing" in best_name:
        region_counts["wings"] += 1
    elif "Arm" in best_name or "Hand" in best_name or "Shoulder" in best_name:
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
        "shoulder_scale": round(shoulder_scale, 3),
        "tail_pitch": round(tail_pitch, 3),
    },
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
    shoulder_scale: float = 1.0,
    tail_pitch: float = 0.0,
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
    shoulder_scale = max(0.70, min(1.35, float(shoulder_scale)))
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
                    "shoulder_scale": shoulder_scale,
                    "tail_pitch": tail_pitch,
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
    parser.add_argument("--shoulder-scale", type=float, default=1.0)
    parser.add_argument("--tail-pitch", type=float, default=0.0)
    parser.add_argument("--no-normalize", action="store_true")
    args = parser.parse_args()

    res = rig_mesh(
        input_glb=args.input,
        output_glb=args.output,
        preset=args.preset,
        rig_mode=args.rig_mode,
        normalize=not args.no_normalize,
        front_axis=args.front_axis,
        hip_offset=args.hip_offset,
        shoulder_scale=args.shoulder_scale,
        tail_pitch=args.tail_pitch,
        on_line=lambda ln: sys.stdout.write(ln),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
