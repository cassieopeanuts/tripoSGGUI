#!/usr/bin/env python3
"""
tools/triposg_studio/animator.py
Decoupled multi-clip auto-animation & retargeting stage for TripoSG Studio.

Provides:
  - Python API: animate_mesh(input_glb, output_glb, clips=..., external_anim_glb=..., ...)
  - Standalone CLI: python tools/triposg_studio/animator.py --input rigged.glb --output animated.glb --clips Idle,Walk,Run,Attack

Combines two 100% offline, commercially safe layers:
  1. Procedural headless Blender 5.2 NLA baker (12 clips auto-filtered to rig bones across all 8 archetypes)
  2. External .glb/.gltf/.fbx quaternion retargeter (works cleanly with CC0 Mesh2Motion / Quaternius / Mixamo clips)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from rigging import locate_blender

VALID_CLIPS = (
    "Idle",
    "Walk",
    "Run",
    "Attack",
    "Jump",
    "Hit",
    "Death",
    "Fly",
    "Tail_Wag",
    "Slither",
    "Open",
    "Float_Spin",
)
DEFAULT_CLIPS = ("Idle", "Walk", "Run", "Attack", "Hit", "Death", "Tail_Wag")


_BLENDER_ANIM_SCRIPT = r"""
import bpy
import json
import math
import os
import re
import sys
from mathutils import Euler, Matrix, Quaternion, Vector

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

in_glb = cfg["input_glb"]
out_glb = cfg["output_glb"]
req_clips = [str(c) for c in (cfg.get("clips") or []) if str(c).strip()]
ext_anim = cfg.get("external_anim_glb")
in_place = bool(cfg.get("in_place", True))
fps = max(8, min(60, int(cfg.get("fps", 24))))

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = fps
bpy.ops.import_scene.gltf(filepath=in_glb)

arms = [o for o in scene.objects if o.type == "ARMATURE"]
if not arms:
    raise RuntimeError(f"No armature found in {in_glb}. Run Auto-Rig first.")
tgt_arm = arms[0]
meshes = [o for o in scene.objects if o.type == "MESH"]

# Preserve PS1 Closest (Nearest) texture filtering on re-export
closest_materials = set()
for m_obj in meshes:
    for mat in m_obj.data.materials:
        if not mat or not mat.use_nodes or not mat.node_tree:
            continue
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and getattr(node, "interpolation", "") == "Closest":
                closest_materials.add(mat.name)

# Clear any pre-existing actions/NLA tracks on target so export contains the exact requested set
if not tgt_arm.animation_data:
    tgt_arm.animation_data_create()
while tgt_arm.animation_data.nla_tracks:
    tgt_arm.animation_data.nla_tracks.remove(tgt_arm.animation_data.nla_tracks[0])
tgt_arm.animation_data.action = None
for old_act in list(bpy.data.actions):
    bpy.data.actions.remove(old_act, do_unlink=True)


def topo_sort_bones(arm):
    ordered = []
    visited = set()

    def visit(b):
        if b.name in visited:
            return
        if b.parent is not None:
            visit(b.parent)
        visited.add(b.name)
        ordered.append(b)

    for b in arm.data.bones:
        visit(b)
    return ordered


def bind_action(arm, act):
    if not arm.animation_data:
        arm.animation_data_create()
    arm.animation_data.action = act
    if act is not None and hasattr(act, "slots") and len(act.slots) > 0 and hasattr(arm.animation_data, "action_slot"):
        arm.animation_data.action_slot = act.slots[0]


def make_slotted_action(name, arm):
    act = bpy.data.actions.new(name=name)
    if hasattr(act, "slots"):
        slot = act.slots.new(id_type="OBJECT", name=arm.name)
        arm.animation_data.action = act
        if hasattr(arm.animation_data, "action_slot"):
            arm.animation_data.action_slot = slot
    else:
        arm.animation_data.action = act
    return act


def push_nla(arm, name, act, start_frame):
    trk = arm.animation_data.nla_tracks.new()
    trk.name = name
    strip = trk.strips.new(name, int(start_frame), act)
    if hasattr(strip, "action_slot") and hasattr(act, "slots") and len(act.slots) > 0:
        strip.action_slot = act.slots[0]
    trk.mute = False


def get_action_frame_range(act):
    try:
        r0, r1 = act.frame_range
        return float(r0), float(r1)
    except Exception:
        return 1.0, 24.0


def reset_pose(arm):
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


bone_names = set(tgt_arm.data.bones.keys())
ordered_tgt = topo_sort_bones(tgt_arm)
tgt_rest_local = {b.name: b.matrix_local.copy() for b in tgt_arm.data.bones}
tgt_rest_world = {b.name: (tgt_arm.matrix_world @ b.matrix_local).to_3x3().normalized() for b in tgt_arm.data.bones}
tgt_arm_world_3x3 = tgt_arm.matrix_world.to_3x3().normalized()
tgt_arm_world_inv_3x3 = tgt_arm_world_3x3.inverted()

# Measure height from meshes for proportional root bob/jump offsets
if meshes:
    zs = [(m.matrix_world @ v.co).z for m in meshes for v in m.data.vertices]
    rig_h = max(0.25, max(zs) - min(zs)) if zs else 1.75
else:
    rig_h = 1.75

root_bone_name = "Hips" if "Hips" in bone_names else ("Spine1" if "Spine1" in bone_names else ("Root" if "Root" in bone_names else ordered_tgt[0].name))

has_biped = "LeftUpperLeg" in bone_names and "RightUpperLeg" in bone_names
has_arms = "LeftUpperArm" in bone_names and "RightUpperArm" in bone_names
has_quad = "FrontLeftLeg1" in bone_names and "BackRightLeg1" in bone_names
has_arachnid = "LeftLeg1A" in bone_names and "RightLeg1A" in bone_names
has_wings = "LeftWing1" in bone_names and "RightWing1" in bone_names
has_tail = "Tail1" in bone_names
has_serpent = "Spine6" in bone_names and not has_biped and not has_quad
has_lid = "Lid" in bone_names
has_root_only = "Root" in bone_names and len(bone_names) == 1

kept_actions = set()
baked_clips = []


def apply_procedural_frame(rots, root_off, frame):
    # Apply armature-space XYZ Euler deltas (Blender Z-up, front=-Y, left=+X) cleanly independent of bone roll.
    posed_arm_rot = {}
    for b in ordered_tgt:
        r_rest_b = tgt_rest_local[b.name].to_3x3().normalized()
        if b.parent is None:
            r_inherited = r_rest_b
        else:
            r_parent_posed = posed_arm_rot[b.parent.name]
            r_parent_rest = tgt_rest_local[b.parent.name].to_3x3().normalized()
            r_inherited = (r_parent_posed @ r_parent_rest.inverted() @ r_rest_b).normalized()

        euler_xyz = rots.get(b.name)
        pb = tgt_arm.pose.bones[b.name]
        if euler_xyz is not None:
            r_delta = Euler(euler_xyz, "XYZ").to_matrix().normalized()
            r_desired = (r_delta @ r_inherited).normalized()
            r_basis = r_inherited.inverted() @ r_desired
            pb.rotation_quaternion = r_basis.to_quaternion().normalized()
            posed_arm_rot[b.name] = r_desired
            pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        else:
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            posed_arm_rot[b.name] = r_inherited

        if b.name == root_bone_name and root_off is not None:
            pb.location = r_inherited.inverted() @ Vector(root_off)
            pb.keyframe_insert(data_path="location", frame=frame)


def clip_pose(name, u):
    # Return (rots_dict, root_offset_arm_xyz) for normalized phase u in [0, 1].
    w = u * 2.0 * math.pi
    s = math.sin(w)
    c = math.cos(w)
    rots = {}
    root = Vector((0.0, 0.0, 0.0))

    if name == "Idle":
        br = s
        if "Spine" in bone_names:
            rots["Spine"] = (br * 0.025, 0.0, 0.0)
        if "Chest" in bone_names:
            rots["Chest"] = (br * 0.035, 0.0, 0.0)
        if "Head" in bone_names:
            rots["Head"] = (-br * 0.025, 0.0, math.sin(w * 0.5) * 0.04)
        if has_arms:
            rots["LeftUpperArm"] = (0.02, -0.05 - br * 0.03, 0.0)
            rots["RightUpperArm"] = (0.02, 0.05 + br * 0.03, 0.0)
        if has_wings:
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, br * (0.08 - 0.015 * i), 0.0)
                rots[f"RightWing{i}"] = (0.0, -br * (0.08 - 0.015 * i), 0.0)
        if has_tail:
            for i in range(1, 5):
                if f"Tail{i}" in bone_names:
                    rots[f"Tail{i}"] = (math.sin(w - i * 0.6) * 0.06, 0.0, math.cos(w - i * 0.5) * (0.10 + 0.03 * i))
        if has_serpent:
            for i in range(1, 11):
                rots[f"Spine{i}"] = (0.0, math.sin(w - i * 0.45) * 0.06, 0.0)
        if has_root_only:
            root.z = br * 0.04 * rig_h
        else:
            root.z = br * 0.008 * rig_h

    elif name == "Walk":
        if has_quad:
            rots["Hips"] = (math.sin(w * 2) * 0.03, 0.0, s * 0.05)
            rots["Chest"] = (-math.sin(w * 2) * 0.02, 0.0, -s * 0.05)
            rots["FrontLeftLeg1"] = (s * 0.42, 0.0, 0.0)
            rots["FrontLeftLeg2"] = (-max(0.0, -c) * 0.48, 0.0, 0.0)
            rots["BackRightLeg1"] = (s * 0.42, 0.0, 0.0)
            rots["BackRightLeg2"] = (-max(0.0, -c) * 0.48, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-s * 0.42, 0.0, 0.0)
            rots["FrontRightLeg2"] = (-max(0.0, c) * 0.48, 0.0, 0.0)
            rots["BackLeftLeg1"] = (-s * 0.42, 0.0, 0.0)
            rots["BackLeftLeg2"] = (-max(0.0, c) * 0.48, 0.0, 0.0)
            for i in range(1, 5):
                if f"Tail{i}" in bone_names:
                    rots[f"Tail{i}"] = (math.sin(w - i * 0.5) * 0.08, 0.0, math.cos(w - i * 0.5) * 0.16)
            root.z = abs(s) * 0.02 * rig_h
        elif has_arachnid:
            for i in range(1, 5):
                ph = (0.0 if i % 2 == 0 else math.pi) + w
                rots[f"LeftLeg{i}A"] = (0.0, max(0.0, math.cos(ph)) * 0.25, math.sin(ph) * 0.22)
                rots[f"LeftLeg{i}B"] = (0.0, -max(0.0, math.cos(ph)) * 0.20, 0.0)
                rots[f"RightLeg{i}A"] = (0.0, -max(0.0, math.cos(ph + math.pi)) * 0.25, -math.sin(ph + math.pi) * 0.22)
                rots[f"RightLeg{i}B"] = (0.0, max(0.0, math.cos(ph + math.pi)) * 0.20, 0.0)
            if "Abdomen1" in bone_names:
                rots["Abdomen1"] = (math.sin(w * 2) * 0.05, 0.0, s * 0.08)
            root.z = abs(s) * 0.015 * rig_h
        elif has_serpent:
            for i in range(1, 11):
                rots[f"Spine{i}"] = (math.sin(w - i * 0.5) * 0.06, 0.0, math.sin(w - i * 0.55) * 0.24)
        elif has_biped:
            rots["Hips"] = (-0.04, c * 0.03, s * 0.08)
            if "Spine" in bone_names:
                rots["Spine"] = (-0.03, 0.0, -s * 0.06)
            if "Chest" in bone_names:
                rots["Chest"] = (-0.02, 0.0, -s * 0.08)
            if "Head" in bone_names:
                rots["Head"] = (0.05, 0.0, s * 0.08)
            rots["LeftUpperLeg"] = (s * 0.48, 0.0, 0.0)
            rots["LeftLowerLeg"] = (-max(0.0, -c) * 0.58, 0.0, 0.0)
            rots["RightUpperLeg"] = (-s * 0.48, 0.0, 0.0)
            rots["RightLowerLeg"] = (-max(0.0, c) * 0.58, 0.0, 0.0)
            if has_arms:
                rots["LeftUpperArm"] = (-s * 0.40, -0.06, 0.0)
                rots["LeftLowerArm"] = (max(0.0, -s) * 0.35, 0.0, 0.0)
                rots["RightUpperArm"] = (s * 0.40, 0.06, 0.0)
                rots["RightLowerArm"] = (max(0.0, s) * 0.35, 0.0, 0.0)
            if has_tail:
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (math.sin(w - i * 0.6) * 0.10, 0.0, math.cos(w - i * 0.5) * 0.20)
            root.z = abs(s) * 0.025 * rig_h

    elif name == "Run":
        if has_quad:
            rots["Hips"] = (s * 0.18, 0.0, 0.0)
            rots["Chest"] = (-s * 0.18, 0.0, 0.0)
            rots["FrontLeftLeg1"] = (s * 0.72, 0.0, 0.0)
            rots["FrontRightLeg1"] = (math.sin(w + 0.45) * 0.72, 0.0, 0.0)
            rots["BackLeftLeg1"] = (-s * 0.72, 0.0, 0.0)
            rots["BackRightLeg1"] = (-math.sin(w + 0.45) * 0.72, 0.0, 0.0)
            root.z = abs(c) * 0.05 * rig_h
        elif has_biped:
            rots["Hips"] = (-0.14, c * 0.05, s * 0.12)
            if "Spine" in bone_names:
                rots["Spine"] = (-0.08, 0.0, -s * 0.10)
            if "Chest" in bone_names:
                rots["Chest"] = (-0.06, 0.0, -s * 0.12)
            if "Head" in bone_names:
                rots["Head"] = (0.18, 0.0, s * 0.10)
            rots["LeftUpperLeg"] = (s * 0.85, 0.0, 0.0)
            rots["LeftLowerLeg"] = (-max(0.0, -c) * 0.95, 0.0, 0.0)
            rots["RightUpperLeg"] = (-s * 0.85, 0.0, 0.0)
            rots["RightLowerLeg"] = (-max(0.0, c) * 0.95, 0.0, 0.0)
            if has_arms:
                rots["LeftUpperArm"] = (-s * 0.78, -0.10, 0.0)
                rots["LeftLowerArm"] = (0.55 + max(0.0, -s) * 0.35, 0.0, 0.0)
                rots["RightUpperArm"] = (s * 0.78, 0.10, 0.0)
                rots["RightLowerArm"] = (0.55 + max(0.0, s) * 0.35, 0.0, 0.0)
            if has_tail:
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (0.15 + math.sin(w - i * 0.5) * 0.12, 0.0, math.cos(w - i * 0.45) * 0.22)
            root.z = abs(s) * 0.055 * rig_h
        elif has_serpent:
            for i in range(1, 11):
                rots[f"Spine{i}"] = (0.0, 0.0, math.sin(w - i * 0.55) * 0.38)

    elif name == "Attack":
        # 0..0.35 wind-up, 0.35..0.60 strike, 0.60..1.0 recover
        if u < 0.35:
            p = u / 0.35
            swing = -p
        elif u < 0.60:
            p = (u - 0.35) / 0.25
            swing = -1.0 + 2.2 * p
        else:
            p = (u - 0.60) / 0.40
            swing = 1.2 * (1.0 - p)
        if "Spine" in bone_names:
            rots["Spine"] = (-swing * 0.14, 0.0, -swing * 0.22)
        if "Chest" in bone_names:
            rots["Chest"] = (-swing * 0.18, 0.0, -swing * 0.28)
        if "Head" in bone_names:
            rots["Head"] = (swing * 0.15, 0.0, swing * 0.18)
        if has_arms:
            rots["RightUpperArm"] = (1.15 * swing + 0.35, 0.35, -0.35 * swing)
            rots["RightLowerArm"] = (0.45 * max(0.0, 1.0 - abs(swing)) + 0.15, 0.0, 0.0)
            rots["LeftUpperArm"] = (-0.28 * swing, -0.15, 0.0)
        elif has_wings:
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, -swing * 0.35, 0.0)
                rots[f"RightWing{i}"] = (0.0, swing * 0.35, 0.0)
        elif has_serpent:
            for i in range(1, 6):
                rots[f"Spine{i}"] = (-swing * 0.18, 0.0, 0.0)
        root.y = -max(0.0, swing) * 0.06 * rig_h

    elif name == "Jump":
        if u < 0.25:
            t = u / 0.25
            crouch = math.sin(t * math.pi * 0.5)
            root.z = -crouch * 0.09 * rig_h
            leg_b = crouch * 0.65
            arm_r = -crouch * 0.35
        elif u < 0.78:
            t = (u - 0.25) / 0.53
            arc = math.sin(t * math.pi)
            root.z = arc * 0.22 * rig_h
            leg_b = -0.20 * arc
            arm_r = 0.85 * arc
        else:
            t = (u - 0.78) / 0.22
            land = math.sin((1.0 - t) * math.pi * 0.5)
            root.z = -land * 0.07 * rig_h
            leg_b = land * 0.50
            arm_r = 0.15 * land
        if has_biped:
            rots["LeftUpperLeg"] = (leg_b, 0.0, 0.0)
            rots["RightUpperLeg"] = (leg_b, 0.0, 0.0)
            rots["LeftLowerLeg"] = (-max(0.0, leg_b) * 1.15, 0.0, 0.0)
            rots["RightLowerLeg"] = (-max(0.0, leg_b) * 1.15, 0.0, 0.0)
        if has_arms:
            rots["LeftUpperArm"] = (arm_r, -0.18 * max(0.0, arm_r), 0.0)
            rots["RightUpperArm"] = (arm_r, 0.18 * max(0.0, arm_r), 0.0)

    elif name == "Hit":
        k = math.sin(u * math.pi)
        if "Spine" in bone_names:
            rots["Spine"] = (k * 0.25, 0.0, k * 0.10)
        if "Chest" in bone_names:
            rots["Chest"] = (k * 0.28, 0.0, -k * 0.08)
        if "Head" in bone_names:
            rots["Head"] = (k * 0.35, 0.0, 0.0)
        if has_arms:
            rots["LeftUpperArm"] = (k * 0.35, -k * 0.25, 0.0)
            rots["RightUpperArm"] = (k * 0.35, k * 0.25, 0.0)
        root.y = k * 0.06 * rig_h

    elif name == "Death":
        t = min(1.0, u / 0.85)
        e = t * t * (3.0 - 2.0 * t)
        if root_bone_name in bone_names:
            rots[root_bone_name] = (e * 1.48, 0.0, e * 0.12)
        if "Spine" in bone_names:
            rots["Spine"] = (e * 0.12, 0.0, 0.0)
        if "Head" in bone_names:
            rots["Head"] = (-e * 0.25, 0.0, e * 0.25)
        if has_arms:
            rots["LeftUpperArm"] = (0.0, -e * 0.55, 0.0)
            rots["RightUpperArm"] = (0.0, e * 0.65, 0.0)
        root.z = -e * 0.42 * rig_h

    elif name == "Fly":
        for i in range(1, 4):
            if f"LeftWing{i}" in bone_names:
                ph = math.sin(w - (i - 1) * 0.45) * (0.58 - 0.10 * (i - 1))
                rots[f"LeftWing{i}"] = (0.0, ph, 0.0)
                rots[f"RightWing{i}"] = (0.0, -ph, 0.0)
        if "Chest" in bone_names:
            rots["Chest"] = (math.sin(w - 0.4) * 0.06, 0.0, 0.0)
        root.z = math.sin(w - 0.7) * 0.05 * rig_h

    elif name == "Tail_Wag":
        if "Hips" in bone_names:
            rots["Hips"] = (0.0, 0.0, s * 0.08)
        for i in range(1, 5):
            if f"Tail{i}" in bone_names:
                amp = 0.22 + i * 0.08
                rots[f"Tail{i}"] = (math.sin(w * 0.5 - i * 0.6) * 0.10, 0.0, math.sin(w - i * 0.65) * amp)

    elif name == "Slither":
        for i in range(1, 11):
            if f"Spine{i}" in bone_names:
                rots[f"Spine{i}"] = (math.sin(w * 0.5 - i * 0.5) * 0.06, 0.0, math.sin(w - i * 0.55) * 0.28)

    elif name == "Open":
        if has_lid:
            ang = (0.5 - 0.5 * math.cos(w)) * 1.32  # 0 -> ~75 deg open -> 0
            rots["Lid"] = (-ang, 0.0, 0.0)

    elif name == "Float_Spin":
        rots[root_bone_name] = (0.0, 0.0, w)
        root.z = math.sin(w) * 0.08 * rig_h

    return rots, root


CLIP_FRAMES = {
    "Idle": 36,
    "Walk": 24,
    "Run": 16,
    "Attack": 20,
    "Jump": 24,
    "Hit": 14,
    "Death": 24,
    "Fly": 20,
    "Tail_Wag": 24,
    "Slither": 24,
    "Open": 32,
    "Float_Spin": 48,
}


def clip_supported(name):
    if name == "Fly":
        return has_wings
    if name == "Tail_Wag":
        return has_tail
    if name == "Slither":
        return has_serpent
    if name == "Open":
        return has_lid
    if name == "Float_Spin":
        return True
    if name in ("Walk", "Run"):
        return has_biped or has_quad or has_arachnid or has_serpent
    if name == "Jump":
        return has_biped or has_quad
    return True


for cname in req_clips:
    if cname not in CLIP_FRAMES:
        continue
    if not clip_supported(cname):
        print(f"[ANIM] Skipping unsupported clip '{cname}' for this rig skeleton.", flush=True)
        continue
    n_frames = CLIP_FRAMES[cname]
    act = make_slotted_action(cname, tgt_arm)
    reset_pose(tgt_arm)
    for fi in range(n_frames + 1):
        u = float(fi) / float(n_frames)
        rots, root_off = clip_pose(cname, u)
        apply_procedural_frame(rots, root_off, fi + 1)
    push_nla(tgt_arm, cname, act, 1)
    bind_action(tgt_arm, None)
    kept_actions.add(act)
    baked_clips.append({
        "name": cname,
        "frames": n_frames,
        "duration_s": round(n_frames / float(fps), 2),
        "source": "procedural",
    })
    print(f"[ANIM] Baked procedural clip '{cname}' ({n_frames}f @ {fps}fps)", flush=True)


# Optional external .glb/.gltf/.fbx clip retargeting (CC0 Mesh2Motion / Quaternius / Mixamo)
if ext_anim and os.path.isfile(ext_anim):
    before_objs = set(scene.objects)
    before_acts = set(bpy.data.actions)
    ext_low = ext_anim.lower()
    if ext_low.endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=ext_anim)
    else:
        bpy.ops.import_scene.gltf(filepath=ext_anim)
    new_objs = [o for o in scene.objects if o not in before_objs]
    src_arms = [o for o in new_objs if o.type == "ARMATURE"]
    new_acts = [a for a in bpy.data.actions if a not in before_acts]

    def norm_bname(n):
        n = re.sub(r"^(mixamorig\d*[:_]|valvebiped\.|def_|rig_)", "", n, flags=re.I)
        return re.sub(r"[^a-z0-9]", "", n.lower())

    if src_arms and new_acts:
        src_arm = src_arms[0]
        src_by_norm = {norm_bname(b.name): b.name for b in src_arm.data.bones}
        bone_pairs = {}
        for tb in tgt_arm.data.bones:
            nb = norm_bname(tb.name)
            if nb in src_by_norm:
                bone_pairs[tb.name] = src_by_norm[nb]

        if len(bone_pairs) >= 1:
            src_arm.data.pose_position = "REST"
            tgt_arm.data.pose_position = "REST"
            bpy.context.view_layer.update()
            src_rest_w = {b.name: (src_arm.matrix_world @ b.matrix_local).to_3x3().normalized() for b in src_arm.data.bones}
            rest_offset = {tn: src_rest_w[sn].inverted() @ tgt_rest_world[tn] for tn, sn in bone_pairs.items()}

            src_hips = bone_pairs.get("Hips")
            tgt_hips = "Hips" if "Hips" in bone_pairs else None
            if src_hips and tgt_hips:
                src_hip_p = (src_arm.matrix_world @ src_arm.data.bones[src_hips].matrix_local).translation.copy()
                tgt_hip_p = (tgt_arm.matrix_world @ tgt_arm.data.bones[tgt_hips].matrix_local).translation.copy()
                hip_scale = max(0.1, tgt_hip_p.z / max(0.05, src_hip_p.z))
            else:
                src_hip_p = Vector((0.0, 0.0, 0.0))
                hip_scale = 1.0

            src_arm.data.pose_position = "POSE"
            tgt_arm.data.pose_position = "POSE"
            if src_arm.animation_data:
                for trk in src_arm.animation_data.nla_tracks:
                    trk.mute = True

            for src_act in new_acts:
                clip_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", src_act.name).strip("_") or "ExtClip"
                if any(c["name"] == clip_name for c in baked_clips):
                    clip_name = f"Ext_{clip_name}"
                bind_action(src_arm, src_act)
                f0, f1 = get_action_frame_range(src_act)
                f0_i = int(round(f0))
                f1_i = max(f0_i + 1, int(round(f1)))
                n_frames = f1_i - f0_i

                new_act = make_slotted_action(clip_name, tgt_arm)
                reset_pose(tgt_arm)
                for fr in range(f0_i, f1_i + 1):
                    scene.frame_set(fr)
                    bpy.context.view_layer.update()
                    posed_arm_rot = {}
                    for b in ordered_tgt:
                        r_rest_b = tgt_rest_local[b.name].to_3x3().normalized()
                        if b.parent is None:
                            r_inherited = r_rest_b
                        else:
                            r_parent_posed = posed_arm_rot[b.parent.name]
                            r_parent_rest = tgt_rest_local[b.parent.name].to_3x3().normalized()
                            r_inherited = (r_parent_posed @ r_parent_rest.inverted() @ r_rest_b).normalized()
                        if b.name in bone_pairs:
                            spb = src_arm.pose.bones[bone_pairs[b.name]]
                            m_src_w = (src_arm.matrix_world @ spb.matrix).to_3x3().normalized()
                            m_tgt_w = m_src_w @ rest_offset[b.name]
                            r_desired = (tgt_arm_world_inv_3x3 @ m_tgt_w).normalized()
                            pb = tgt_arm.pose.bones[b.name]
                            pb.rotation_quaternion = (r_inherited.inverted() @ r_desired).to_quaternion().normalized()
                            posed_arm_rot[b.name] = r_desired
                            pb.keyframe_insert(data_path="rotation_quaternion", frame=fr - f0_i + 1)
                            if b.name == tgt_hips and src_hips:
                                s_wpos = (src_arm.matrix_world @ spb.matrix).translation
                                d_w = (s_wpos - src_hip_p) * hip_scale
                                if in_place:
                                    d_w.x = 0.0
                                    d_w.y = 0.0
                                d_a = tgt_arm_world_inv_3x3 @ d_w
                                pb.location = r_inherited.inverted() @ d_a
                                pb.keyframe_insert(data_path="location", frame=fr - f0_i + 1)
                        else:
                            posed_arm_rot[b.name] = r_inherited

                push_nla(tgt_arm, clip_name, new_act, 1)
                bind_action(tgt_arm, None)
                kept_actions.add(new_act)
                baked_clips.append({
                    "name": clip_name,
                    "frames": n_frames,
                    "duration_s": round(n_frames / float(fps), 2),
                    "source": "external",
                    "matched_bones": len(bone_pairs),
                })
                print(f"[ANIM] Retargeted external clip '{clip_name}' ({n_frames}f, {len(bone_pairs)} matched bones)", flush=True)
        else:
            print("[ANIM] External clip had 0 matching bones — skipped.", flush=True)
    else:
        print("[ANIM] External file had no armature/actions to retarget.", flush=True)

    for obj in list(new_objs):
        bpy.data.objects.remove(obj, do_unlink=True)
    for act in list(bpy.data.actions):
        if act not in kept_actions:
            bpy.data.actions.remove(act, do_unlink=True)

if not baked_clips:
    raise RuntimeError("No clips could be baked onto this skeleton.")

# Restore Closest (Nearest) interpolation on PS1 materials before export
for m_obj in meshes:
    for mat in m_obj.data.materials:
        if mat and mat.name in closest_materials and mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE":
                    node.interpolation = "Closest"

os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.object.select_all(action="DESELECT")
tgt_arm.select_set(True)
for m_obj in meshes:
    m_obj.select_set(True)
bpy.context.view_layer.objects.active = tgt_arm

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
    export_animations=True,
    export_animation_mode="NLA_TRACKS",
    export_nla_strips=True,
    use_selection=True,
)

result = {
    "animated": True,
    "output_glb": out_glb,
    "bytes": os.path.getsize(out_glb) if os.path.isfile(out_glb) else 0,
    "bones": len(tgt_arm.data.bones),
    "fps": fps,
    "in_place": in_place,
    "clips": baked_clips,
}
print("ANIM_RESULT_JSON=" + json.dumps(result, ensure_ascii=False), flush=True)
"""


def animate_mesh(
    input_glb: Path | str,
    output_glb: Path | str,
    clips: Optional[List[str]] = None,
    external_anim_glb: Optional[Path | str] = None,
    in_place: bool = True,
    fps: int = 24,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    """Bake procedural and/or retargeted external clips into a multi-clip animated GLB."""
    in_path = Path(input_glb).resolve()
    out_path = Path(output_glb).resolve()
    if not in_path.is_file():
        raise FileNotFoundError(f"Input rigged GLB not found: {in_path}")
    if in_path == out_path:
        raise ValueError("output_glb must differ from input_glb so rigged.glb stays intact.")

    ext_path_str: Optional[str] = None
    if external_anim_glb:
        ep = Path(external_anim_glb).resolve()
        if not ep.is_file():
            raise FileNotFoundError(f"External animation file not found: {ep}")
        ext_path_str = str(ep)

    if clips is None:
        selected_clips = list(DEFAULT_CLIPS) if not ext_path_str else []
    else:
        selected_clips = [c.strip() for c in clips if c and c.strip() in VALID_CLIPS]

    if not selected_clips and not ext_path_str:
        raise ValueError("Select at least one animation clip or provide an external .glb/.fbx clip file.")

    blender = locate_blender()
    if not blender:
        raise RuntimeError("Blender not found for animation baking (set BLENDER_BIN or install Blender 4+/5+).")

    t0 = time.time()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="triposg_anim_") as td:
        td_p = Path(td)
        cfg_file = td_p / "anim_cfg.json"
        scr_file = td_p / "anim_run.py"
        cfg_file.write_text(
            json.dumps(
                {
                    "input_glb": str(in_path),
                    "output_glb": str(out_path),
                    "clips": selected_clips,
                    "external_anim_glb": ext_path_str,
                    "in_place": bool(in_place),
                    "fps": int(fps),
                }
            ),
            encoding="utf-8",
        )
        scr_file.write_text(_BLENDER_ANIM_SCRIPT, encoding="utf-8")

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
        result_json: Optional[Dict[str, Any]] = None
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if line.startswith("ANIM_RESULT_JSON="):
                    try:
                        result_json = json.loads(line[len("ANIM_RESULT_JSON="):].strip())
                    except json.JSONDecodeError:
                        pass
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if on_proc:
                on_proc(None)

        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"Blender animation bake failed (exit={rc}). Check logs for details.")

    if result_json is None:
        result_json = {
            "animated": True,
            "output_glb": str(out_path),
            "bytes": out_path.stat().st_size,
            "clips": [],
        }
    result_json["elapsed_s"] = round(time.time() - t0, 2)
    return result_json


def main() -> None:
    parser = argparse.ArgumentParser(description="Decoupled multi-clip auto-animation baker for TripoSG Studio")
    parser.add_argument("--input", required=True, help="Input rigged GLB path (kept untouched)")
    parser.add_argument("--output", required=True, help="Output animated GLB path")
    parser.add_argument("--clips", default=",".join(DEFAULT_CLIPS), help="Comma-separated procedural clips (empty for external only)")
    parser.add_argument("--external-anim", default=None, help="Optional external .glb/.gltf/.fbx animation clip file to retarget")
    parser.add_argument("--root-motion", action="store_true", help="Keep horizontal root motion instead of in-place lock")
    parser.add_argument("--fps", type=int, default=24)
    args = parser.parse_args()

    clip_list = [c.strip() for c in args.clips.split(",") if c.strip()] if args.clips else []
    res = animate_mesh(
        input_glb=args.input,
        output_glb=args.output,
        clips=clip_list,
        external_anim_glb=args.external_anim,
        in_place=not args.root_motion,
        fps=args.fps,
        on_line=lambda ln: sys.stdout.write(ln),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
