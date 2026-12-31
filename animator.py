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
    "Zombie_Walk",
    "Attack",
    "Heavy_Attack",
    "Block",
    "Dodge_Roll",
    "Jump",
    "Crouch",
    "Crouch_Walk",
    "Sneak",
    "Roar",
    "Cast_Spell",
    "Wave",
    "Dance",
    "Sit",
    "Swim",
    "Interact",
    "Hit",
    "Death",
    "Fly",
    "Tail_Wag",
    "Slither",
    "Open",
    "Float_Spin",
    "Hand_Idle",
    "Grip_Handle",
    "Grip_Trigger",
    "Grip_Pistol",
    "Grip_Sword",
    "Grip_Torch",
    "Grip_TwoHanded",
    "Fist",
    "Open_Spread",
    "Point",
    "Pinch",
    "Talk",
    "Nod",
    "Look_Around",
    "Open_Wide",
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
has_hand = "Palm" in bone_names and "Index1" in bone_names and "Thumb1" in bone_names
has_head_bust = "Jaw" in bone_names
has_root_only = "Root" in bone_names and len(bone_names) == 1

# Compute palm-plane axes so finger curls ALWAYS bend inward toward +Y palm regardless of L/R or H/V orientation
hand_axes = None
if has_hand:
    _pb = tgt_arm.data.bones["Palm"]
    _p_fwd = (_pb.tail_local - _pb.head_local)
    _p_fwd = _p_fwd.normalized() if _p_fwd.length > 1e-5 else Vector((1.0, 0.0, 0.0))
    _idx_b = tgt_arm.data.bones["Index1"]
    _pnk_b = tgt_arm.data.bones.get("Pinky1") or _idx_b
    _p_across = (_idx_b.head_local - _pnk_b.head_local)
    _p_across = _p_across.normalized() if _p_across.length > 1e-5 else Vector((0.0, 0.0, -1.0))
    _p_in = _p_fwd.cross(_p_across)
    if _p_in.length < 1e-5:
        _p_in = Vector((0.0, 1.0, 0.0))
    else:
        _p_in.normalize()
    if _p_in.y < 0.0:
        _p_in = -_p_in
    _curl_ax = _p_fwd.cross(_p_in)
    _curl_ax = _curl_ax.normalized() if _curl_ax.length > 1e-5 else Vector((0.0, 0.0, 1.0))
    _t1 = tgt_arm.data.bones["Thumb1"]
    _t3 = tgt_arm.data.bones.get("Thumb3") or _t1
    _t_dir = (_t3.tail_local - _t1.head_local)
    _t_dir = _t_dir.normalized() if _t_dir.length > 1e-5 else _p_across
    _t_curl = _t_dir.cross(_p_in)
    _t_curl = _t_curl.normalized() if _t_curl.length > 1e-5 else _curl_ax
    _mid_b = tgt_arm.data.bones.get("Middle1") or _idx_b
    _to_palm = (_mid_b.head_local - _t1.head_local)
    _t_opp = _t_dir.cross(_to_palm)
    _t_opp = _t_opp.normalized() if _t_opp.length > 1e-5 else _p_in
    hand_axes = {
        "fwd": _p_fwd,
        "inward": _p_in,
        "across": _p_across,
        "curl": _curl_ax,
        "thumb_curl": _t_curl,
        "thumb_oppose": _t_opp,
    }

# Auto-compute rest-pose arm tuck so A-pose/T-pose arms hang naturally beside the body
def _compute_arm_tuck(bname):
    b = tgt_arm.data.bones.get(bname)
    if b is None:
        return 0.0
    d = (b.tail_local - b.head_local)
    if d.length < 1e-4:
        return 0.0
    d.normalize()
    spread = math.atan2(abs(d.x), max(0.05, -d.z))
    return max(0.0, min(1.25, spread - 0.16))


arm_tuck_l = _compute_arm_tuck("LeftUpperArm")
arm_tuck_r = _compute_arm_tuck("RightUpperArm")

# Measure actual hip rest height so Death grounds hips accurately regardless of custom hip_offset
_root_bone_obj = tgt_arm.data.bones.get(root_bone_name)
hip_rest_z = float((tgt_arm.matrix_world @ _root_bone_obj.head_local).z) if _root_bone_obj else (0.50 * rig_h)

kept_actions = set()
baked_clips = []


def _smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3.0 - 2.0 * x)


def _lerp(a, b, t):
    return a + (b - a) * t


def _cr_scalar(p0, p1, p2, p3, t):
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )


def _mirror_pose_lr(rots, root_vec):
    # Mirror a biped pose across the sagittal X=0 plane (swap Left/Right bones, negate ry & rz).
    out = {}
    for bn, (rx, ry, rz) in rots.items():
        if bn.startswith("Left"):
            tgt = "Right" + bn[4:]
        elif bn.startswith("Right"):
            tgt = "Left" + bn[5:]
        else:
            tgt = bn
        out[tgt] = (rx, -ry, -rz)
    return out, Vector((-root_vec.x, root_vec.y, root_vec.z))


def _eval_pose_table(keyframes, u, cyclic=True):
    # Catmull-Rom spline over [(u_i, rots_dict, root_vec), ...] sorted by u_i in [0, 1].
    n = len(keyframes)
    if n == 0:
        return {}, Vector((0.0, 0.0, 0.0))
    if n == 1:
        return dict(keyframes[0][1]), keyframes[0][2].copy()

    if cyclic:
        u = u % 1.0
        # Find segment [i1, i2] wrapping around 1.0 -> 0.0
        i1 = n - 1
        for i in range(n):
            if keyframes[i][0] <= u:
                i1 = i
            else:
                break
        i2 = (i1 + 1) % n
        u1 = keyframes[i1][0]
        u2 = keyframes[i2][0]
        span = (u2 - u1) if i2 > i1 else (1.0 - u1 + u2)
        dist = (u - u1) if u >= u1 else (1.0 - u1 + u)
        t = 0.0 if span < 1e-6 else max(0.0, min(1.0, dist / span))
        i0 = (i1 - 1) % n
        i3 = (i2 + 1) % n
    else:
        u = max(keyframes[0][0], min(keyframes[-1][0], u))
        i1 = 0
        for i in range(n - 1):
            if keyframes[i][0] <= u:
                i1 = i
            else:
                break
        i2 = min(n - 1, i1 + 1)
        span = keyframes[i2][0] - keyframes[i1][0]
        t = 0.0 if span < 1e-6 else max(0.0, min(1.0, (u - keyframes[i1][0]) / span))
        i0 = max(0, i1 - 1)
        i3 = min(n - 1, i2 + 1)

    r0, v0 = keyframes[i0][1], keyframes[i0][2]
    r1, v1 = keyframes[i1][1], keyframes[i1][2]
    r2, v2 = keyframes[i2][1], keyframes[i2][2]
    r3, v3 = keyframes[i3][1], keyframes[i3][2]

    all_bones = set(r0) | set(r1) | set(r2) | set(r3)
    zero = (0.0, 0.0, 0.0)
    rots_out = {}
    for bn in all_bones:
        a0 = r0.get(bn, zero)
        a1 = r1.get(bn, zero)
        a2 = r2.get(bn, zero)
        a3 = r3.get(bn, zero)
        rots_out[bn] = (
            _cr_scalar(a0[0], a1[0], a2[0], a3[0], t),
            _cr_scalar(a0[1], a1[1], a2[1], a3[1], t),
            _cr_scalar(a0[2], a1[2], a2[2], a3[2], t),
        )
    root_out = Vector((
        _cr_scalar(v0.x, v1.x, v2.x, v3.x, t),
        _cr_scalar(v0.y, v1.y, v2.y, v3.y, t),
        _cr_scalar(v0.z, v1.z, v2.z, v3.z, t),
    ))
    return rots_out, root_out


def apply_procedural_frame(rots, root_off, frame, apply_arm_tuck=True, mat_rots=None):
    # Pre-tuck A-pose/T-pose arms down into neutral vertical posture FIRST, THEN apply sagittal swing
    # (prevents arm roll across the chest!). Parent-relative deltas stay roll-independent.
    posed_arm_rot = {}
    for b in ordered_tgt:
        r_rest_b = tgt_rest_local[b.name].to_3x3().normalized()
        if b.parent is None:
            parent_delta = Matrix.Identity(3)
        else:
            r_parent_posed = posed_arm_rot[b.parent.name]
            r_parent_rest = tgt_rest_local[b.parent.name].to_3x3().normalized()
            parent_delta = (r_parent_posed @ r_parent_rest.inverted()).normalized()

        mat_override = mat_rots.get(b.name) if mat_rots else None
        euler_xyz = rots.get(b.name)
        tuck_ry = 0.0
        if apply_arm_tuck:
            if b.name == "LeftUpperArm":
                tuck_ry = arm_tuck_l
            elif b.name == "RightUpperArm":
                tuck_ry = -arm_tuck_r

        pb = tgt_arm.pose.bones[b.name]
        if mat_override is not None:
            r_delta = mat_override.normalized()
            r_desired = (parent_delta @ r_delta @ r_rest_b).normalized()
            r_basis = (r_rest_b.inverted() @ r_delta @ r_rest_b).normalized()
            pb.rotation_quaternion = r_basis.to_quaternion().normalized()
            posed_arm_rot[b.name] = r_desired
            pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        elif euler_xyz is not None or abs(tuck_ry) > 1e-5:
            r_swing = Euler(euler_xyz if euler_xyz is not None else (0.0, 0.0, 0.0), "XYZ").to_matrix().normalized()
            if abs(tuck_ry) > 1e-5:
                r_tuck = Euler((0.0, tuck_ry, 0.0), "XYZ").to_matrix().normalized()
                r_delta = (r_swing @ r_tuck).normalized()
            else:
                r_delta = r_swing
            r_desired = (parent_delta @ r_delta @ r_rest_b).normalized()
            r_basis = (r_rest_b.inverted() @ r_delta @ r_rest_b).normalized()
            pb.rotation_quaternion = r_basis.to_quaternion().normalized()
            posed_arm_rot[b.name] = r_desired
            pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        else:
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            posed_arm_rot[b.name] = (parent_delta @ r_rest_b).normalized()

        if b.name == root_bone_name and root_off is not None:
            pb.location = r_rest_b.inverted() @ Vector(root_off)
            pb.keyframe_insert(data_path="location", frame=frame)


# ---- High-craft Catmull-Rom biped keyframe tables ----
# Verified Blender Z-up right-hand rule (Front=-Y, Back=+Y, Up=+Z, Left=+X):
#   UpperLeg: -rx swings FORWARD, +rx pushes BACKWARD
#   LowerLeg (knee): +rx >= 0 ALWAYS (bends shin backward toward +Y)
#   UpperArm (after pre-tuck): -rx swings FORWARD, +rx swings BACKWARD
#   LowerArm (elbow): -rx <= 0 ALWAYS (curls forearm forward/up toward -Y)
#   Spine/Chest/Hips: +rx leans FORWARD (-Y), -rx leans BACKWARD (+Y)
#   Foot: +rx points toes down (push-off), -rx lifts toes up (heel strike)

_IDLE_KF = [
    (0.00, {
        "Hips": (0.02, 0.00, 0.02), "Spine": (0.02, 0.0, 0.0), "Chest": (0.02, 0.0, 0.0), "Head": (-0.03, 0.0, 0.04),
        "LeftShoulder": (0.0, 0.02, 0.0), "RightShoulder": (0.0, -0.02, 0.0),
        "LeftUpperArm": (-0.04, 0.0, 0.02), "LeftLowerArm": (-0.32, 0.0, 0.0),
        "RightUpperArm": (-0.04, 0.0, -0.02), "RightLowerArm": (-0.32, 0.0, 0.0),
        "LeftUpperLeg": (-0.05, 0.0, 0.02), "LeftLowerLeg": (0.10, 0.0, 0.0), "LeftFoot": (-0.05, 0.0, 0.0),
        "RightUpperLeg": (-0.05, 0.0, -0.02), "RightLowerLeg": (0.10, 0.0, 0.0), "RightFoot": (-0.05, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.008 * rig_h))),
    (0.28, {
        "Hips": (0.03, 0.01, -0.02), "Spine": (0.04, 0.0, 0.01), "Chest": (0.055, 0.0, 0.02), "Head": (-0.06, 0.0, -0.03),
        "LeftShoulder": (0.0, -0.04, 0.0), "RightShoulder": (0.0, 0.04, 0.0),
        "LeftUpperArm": (-0.07, -0.02, 0.02), "LeftLowerArm": (-0.38, 0.0, 0.0),
        "RightUpperArm": (-0.07, 0.02, -0.02), "RightLowerArm": (-0.38, 0.0, 0.0),
        "LeftUpperLeg": (-0.06, 0.0, 0.02), "LeftLowerLeg": (0.12, 0.0, 0.0), "LeftFoot": (-0.06, 0.0, 0.0),
        "RightUpperLeg": (-0.06, 0.0, -0.02), "RightLowerLeg": (0.12, 0.0, 0.0), "RightFoot": (-0.06, 0.0, 0.0),
    }, Vector((0.006 * rig_h, 0.0, 0.004 * rig_h))),
    (0.55, {
        "Hips": (0.015, 0.0, -0.03), "Spine": (0.015, 0.0, -0.01), "Chest": (0.015, 0.0, -0.02), "Head": (-0.02, 0.0, -0.05),
        "LeftShoulder": (0.0, 0.03, 0.0), "RightShoulder": (0.0, -0.03, 0.0),
        "LeftUpperArm": (-0.03, 0.0, 0.02), "LeftLowerArm": (-0.28, 0.0, 0.0),
        "RightUpperArm": (-0.03, 0.0, -0.02), "RightLowerArm": (-0.28, 0.0, 0.0),
        "LeftUpperLeg": (-0.04, 0.0, 0.02), "LeftLowerLeg": (0.08, 0.0, 0.0), "LeftFoot": (-0.04, 0.0, 0.0),
        "RightUpperLeg": (-0.04, 0.0, -0.02), "RightLowerLeg": (0.08, 0.0, 0.0), "RightFoot": (-0.04, 0.0, 0.0),
    }, Vector((-0.005 * rig_h, 0.0, -0.011 * rig_h))),
    (0.80, {
        "Hips": (0.025, -0.01, 0.01), "Spine": (0.035, 0.0, 0.0), "Chest": (0.045, 0.0, 0.01), "Head": (-0.045, 0.0, 0.03),
        "LeftShoulder": (0.0, -0.03, 0.0), "RightShoulder": (0.0, 0.03, 0.0),
        "LeftUpperArm": (-0.06, -0.01, 0.02), "LeftLowerArm": (-0.35, 0.0, 0.0),
        "RightUpperArm": (-0.06, 0.01, -0.02), "RightLowerArm": (-0.35, 0.0, 0.0),
        "LeftUpperLeg": (-0.055, 0.0, 0.02), "LeftLowerLeg": (0.11, 0.0, 0.0), "LeftFoot": (-0.055, 0.0, 0.0),
        "RightUpperLeg": (-0.055, 0.0, -0.02), "RightLowerLeg": (0.11, 0.0, 0.0), "RightFoot": (-0.055, 0.0, 0.0),
    }, Vector((0.0, 0.0, 0.002 * rig_h))),
]

# Full 8-pose symmetric Walk cycle (Contact -> Down/Recoil -> Passing -> Up/Push + mirror)
_WALK_HALF = [
    (0.000, {  # Contact (L heel forward, R push-off behind)
        "Hips": (0.03, 0.02, 0.09), "Spine": (0.03, 0.0, -0.04), "Chest": (0.03, 0.0, -0.09), "Head": (-0.06, 0.0, 0.04),
        "LeftShoulder": (0.0, 0.0, -0.04), "RightShoulder": (0.0, 0.0, -0.04),
        "LeftUpperLeg": (-0.48, 0.0, 0.0), "LeftLowerLeg": (0.08, 0.0, 0.0), "LeftFoot": (-0.20, 0.0, 0.0),
        "RightUpperLeg": (0.34, 0.0, 0.0), "RightLowerLeg": (0.28, 0.0, 0.0), "RightFoot": (0.28, 0.0, 0.0),
        "LeftUpperArm": (0.38, 0.0, 0.0), "LeftLowerArm": (-0.26, 0.0, 0.0),
        "RightUpperArm": (-0.36, 0.0, 0.0), "RightLowerArm": (-0.48, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.018 * rig_h))),
    (0.125, {  # Down / Recoil (LOWEST hip bob, L knee absorbs)
        "Hips": (0.045, 0.04, 0.06), "Spine": (0.05, 0.0, -0.03), "Chest": (0.04, 0.0, -0.06), "Head": (-0.07, 0.0, 0.03),
        "LeftUpperLeg": (-0.32, 0.0, 0.0), "LeftLowerLeg": (0.28, 0.0, 0.0), "LeftFoot": (0.04, 0.0, 0.0),
        "RightUpperLeg": (0.30, 0.0, 0.0), "RightLowerLeg": (0.58, 0.0, 0.0), "RightFoot": (0.20, 0.0, 0.0),
        "LeftUpperArm": (0.26, 0.0, 0.0), "LeftLowerArm": (-0.22, 0.0, 0.0),
        "RightUpperArm": (-0.24, 0.0, 0.0), "RightLowerArm": (-0.42, 0.0, 0.0),
    }, Vector((0.008 * rig_h, 0.0, -0.036 * rig_h))),
    (0.250, {  # Passing (HIGHEST hip bob, R leg swings forward with high knee clearance)
        "Hips": (0.025, 0.02, 0.0), "Spine": (0.03, 0.0, 0.0), "Chest": (0.025, 0.0, 0.0), "Head": (-0.045, 0.0, 0.0),
        "LeftUpperLeg": (-0.04, 0.0, 0.0), "LeftLowerLeg": (0.10, 0.0, 0.0), "LeftFoot": (-0.04, 0.0, 0.0),
        "RightUpperLeg": (-0.36, 0.0, 0.0), "RightLowerLeg": (0.88, 0.0, 0.0), "RightFoot": (-0.12, 0.0, 0.0),
        "LeftUpperArm": (-0.04, 0.0, 0.0), "LeftLowerArm": (-0.32, 0.0, 0.0),
        "RightUpperArm": (0.04, 0.0, 0.0), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.010 * rig_h, 0.0, 0.012 * rig_h))),
    (0.375, {  # Up / Push-off (L pushes off, R extends forward)
        "Hips": (0.035, -0.01, -0.05), "Spine": (0.04, 0.0, 0.02), "Chest": (0.035, 0.0, 0.05), "Head": (-0.06, 0.0, -0.02),
        "LeftUpperLeg": (0.18, 0.0, 0.0), "LeftLowerLeg": (0.18, 0.0, 0.0), "LeftFoot": (0.24, 0.0, 0.0),
        "RightUpperLeg": (-0.52, 0.0, 0.0), "RightLowerLeg": (0.30, 0.0, 0.0), "RightFoot": (-0.18, 0.0, 0.0),
        "LeftUpperArm": (-0.28, 0.0, 0.0), "LeftLowerArm": (-0.44, 0.0, 0.0),
        "RightUpperArm": (0.28, 0.0, 0.0), "RightLowerArm": (-0.26, 0.0, 0.0),
    }, Vector((0.004 * rig_h, 0.0, 0.002 * rig_h))),
]
_WALK_KF = list(_WALK_HALF) + [
    (u + 0.5, *_mirror_pose_lr(r, v)) for (u, r, v) in _WALK_HALF
]

# Full 8-pose symmetric athletic Run cycle (Contact -> Absorption -> Drive -> Flight + mirror)
_RUN_HALF = [
    (0.000, {  # Contact (L foot strikes slightly forward, R kicks high behind)
        "Hips": (0.12, 0.03, 0.14), "Spine": (0.14, 0.0, -0.07), "Chest": (0.11, 0.0, -0.15), "Head": (-0.20, 0.0, 0.08),
        "LeftShoulder": (0.0, 0.0, -0.06), "RightShoulder": (0.0, 0.0, -0.06),
        "LeftUpperLeg": (-0.64, 0.0, 0.0), "LeftLowerLeg": (0.32, 0.0, 0.0), "LeftFoot": (-0.18, 0.0, 0.0),
        "RightUpperLeg": (0.58, 0.0, 0.0), "RightLowerLeg": (1.18, 0.0, 0.0), "RightFoot": (0.32, 0.0, 0.0),
        "LeftUpperArm": (0.64, 0.0, 0.0), "LeftLowerArm": (-1.08, 0.0, 0.0),
        "RightUpperArm": (-0.66, 0.0, 0.0), "RightLowerArm": (-1.34, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.024 * rig_h))),
    (0.125, {  # Absorption (LOWEST hip bob, L knee deeply bent absorbing impact)
        "Hips": (0.15, 0.05, 0.08), "Spine": (0.16, 0.0, -0.04), "Chest": (0.13, 0.0, -0.09), "Head": (-0.22, 0.0, 0.05),
        "LeftUpperLeg": (-0.42, 0.0, 0.0), "LeftLowerLeg": (0.68, 0.0, 0.0), "LeftFoot": (0.04, 0.0, 0.0),
        "RightUpperLeg": (0.12, 0.0, 0.0), "RightLowerLeg": (1.35, 0.0, 0.0), "RightFoot": (0.18, 0.0, 0.0),
        "LeftUpperArm": (0.42, 0.0, 0.0), "LeftLowerArm": (-1.05, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, 0.0), "RightLowerArm": (-1.28, 0.0, 0.0),
    }, Vector((0.010 * rig_h, 0.0, -0.058 * rig_h))),
    (0.250, {  # Drive (L explodes off ground, R drives knee high forward)
        "Hips": (0.13, 0.01, -0.03), "Spine": (0.14, 0.0, 0.02), "Chest": (0.11, 0.0, 0.04), "Head": (-0.19, 0.0, -0.02),
        "LeftUpperLeg": (0.28, 0.0, 0.0), "LeftLowerLeg": (0.30, 0.0, 0.0), "LeftFoot": (0.42, 0.0, 0.0),
        "RightUpperLeg": (-0.82, 0.0, 0.0), "RightLowerLeg": (1.15, 0.0, 0.0), "RightFoot": (-0.10, 0.0, 0.0),
        "LeftUpperArm": (-0.36, 0.0, 0.0), "LeftLowerArm": (-1.28, 0.0, 0.0),
        "RightUpperArm": (0.38, 0.0, 0.0), "RightLowerArm": (-1.08, 0.0, 0.0),
    }, Vector((0.008 * rig_h, 0.0, 0.018 * rig_h))),
    (0.375, {  # Flight (HIGHEST hip bob, both feet airborne in full stride split)
        "Hips": (0.11, -0.02, -0.12), "Spine": (0.12, 0.0, 0.06), "Chest": (0.10, 0.0, 0.12), "Head": (-0.18, 0.0, -0.06),
        "LeftUpperLeg": (0.62, 0.0, 0.0), "LeftLowerLeg": (0.96, 0.0, 0.0), "LeftFoot": (0.38, 0.0, 0.0),
        "RightUpperLeg": (-0.78, 0.0, 0.0), "RightLowerLeg": (0.58, 0.0, 0.0), "RightFoot": (-0.22, 0.0, 0.0),
        "LeftUpperArm": (-0.64, 0.0, 0.0), "LeftLowerArm": (-1.35, 0.0, 0.0),
        "RightUpperArm": (0.62, 0.0, 0.0), "RightLowerArm": (-1.08, 0.0, 0.0),
    }, Vector((0.0, 0.0, 0.055 * rig_h))),
]
_RUN_KF = list(_RUN_HALF) + [
    (u + 0.5, *_mirror_pose_lr(r, v)) for (u, r, v) in _RUN_HALF
]

# 6-pose Diagonal Overhead-to-Hip Melee Slash
_ATTACK_KF = [
    (0.00, {  # Ready stance
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "RightUpperArm": (-0.18, 0.0, -0.06), "RightLowerArm": (-0.42, 0.0, 0.0),
        "LeftUpperArm": (-0.20, 0.0, 0.08), "LeftLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.14, 0.0, 0.04), "LeftLowerLeg": (0.24, 0.0, 0.0), "LeftFoot": (-0.10, 0.0, 0.0),
        "RightUpperLeg": (0.08, 0.0, -0.04), "RightLowerLeg": (0.18, 0.0, 0.0), "RightFoot": (-0.14, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.015 * rig_h))),
    (0.26, {  # Coiled overhead wind-up
        "Hips": (-0.04, 0.0, -0.20), "Spine": (-0.10, 0.0, -0.22), "Chest": (-0.14, 0.0, -0.32), "Head": (0.14, 0.0, 0.56),
        "RightShoulder": (0.0, -0.18, -0.12), "LeftShoulder": (0.0, 0.06, 0.10),
        "RightUpperArm": (-2.35, -0.25, -0.45), "RightLowerArm": (-0.70, 0.0, 0.0),
        "LeftUpperArm": (-0.62, 0.0, 0.18), "LeftLowerArm": (-0.82, 0.0, 0.0),
        "LeftUpperLeg": (0.06, 0.0, 0.06), "LeftLowerLeg": (0.26, 0.0, 0.0), "LeftFoot": (-0.18, 0.0, 0.0),
        "RightUpperLeg": (-0.26, 0.0, -0.08), "RightLowerLeg": (0.50, 0.0, 0.0), "RightFoot": (-0.18, 0.0, 0.0),
    }, Vector((0.0, 0.04 * rig_h, -0.040 * rig_h))),
    (0.40, {  # Peak mid-slash whip & forward lunge
        "Hips": (0.10, 0.0, 0.18), "Spine": (0.14, 0.0, 0.20), "Chest": (0.16, 0.0, 0.34), "Head": (-0.22, 0.0, -0.52),
        "RightShoulder": (0.0, 0.12, 0.18), "LeftShoulder": (0.0, -0.08, -0.14),
        "RightUpperArm": (-0.85, 0.42, 0.55), "RightLowerArm": (-0.25, 0.0, 0.0),
        "LeftUpperArm": (0.48, 0.0, 0.22), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "LeftUpperLeg": (-0.58, 0.0, 0.06), "LeftLowerLeg": (0.62, 0.0, 0.0), "LeftFoot": (-0.08, 0.0, 0.0),
        "RightUpperLeg": (0.36, 0.0, -0.06), "RightLowerLeg": (0.22, 0.0, 0.0), "RightFoot": (-0.24, 0.0, 0.0),
    }, Vector((0.0, -0.09 * rig_h, -0.055 * rig_h))),
    (0.54, {  # Low follow-through across left hip
        "Hips": (0.12, 0.0, 0.26), "Spine": (0.20, 0.0, 0.24), "Chest": (0.22, 0.0, 0.42), "Head": (-0.26, 0.0, -0.62),
        "RightShoulder": (0.0, 0.16, 0.22), "LeftShoulder": (0.0, -0.06, -0.18),
        "RightUpperArm": (0.15, 0.55, 0.78), "RightLowerArm": (-0.34, 0.0, 0.0),
        "LeftUpperArm": (0.58, 0.0, 0.26), "LeftLowerArm": (-0.42, 0.0, 0.0),
        "LeftUpperLeg": (-0.54, 0.0, 0.06), "LeftLowerLeg": (0.60, 0.0, 0.0), "LeftFoot": (-0.08, 0.0, 0.0),
        "RightUpperLeg": (0.38, 0.0, -0.06), "RightLowerLeg": (0.20, 0.0, 0.0), "RightFoot": (-0.26, 0.0, 0.0),
    }, Vector((0.0, -0.10 * rig_h, -0.052 * rig_h))),
    (0.68, {  # Heavy follow-through settle
        "Hips": (0.09, 0.0, 0.20), "Spine": (0.14, 0.0, 0.18), "Chest": (0.16, 0.0, 0.30), "Head": (-0.20, 0.0, -0.46),
        "RightShoulder": (0.0, 0.10, 0.14),
        "RightUpperArm": (0.08, 0.42, 0.58), "RightLowerArm": (-0.40, 0.0, 0.0),
        "LeftUpperArm": (0.38, 0.0, 0.18), "LeftLowerArm": (-0.46, 0.0, 0.0),
        "LeftUpperLeg": (-0.42, 0.0, 0.05), "LeftLowerLeg": (0.48, 0.0, 0.0), "LeftFoot": (-0.08, 0.0, 0.0),
        "RightUpperLeg": (0.28, 0.0, -0.05), "RightLowerLeg": (0.20, 0.0, 0.0), "RightFoot": (-0.20, 0.0, 0.0),
    }, Vector((0.0, -0.07 * rig_h, -0.040 * rig_h))),
    (1.00, {  # Smooth return to ready stance
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "RightUpperArm": (-0.18, 0.0, -0.06), "RightLowerArm": (-0.42, 0.0, 0.0),
        "LeftUpperArm": (-0.20, 0.0, 0.08), "LeftLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.14, 0.0, 0.04), "LeftLowerLeg": (0.24, 0.0, 0.0), "LeftFoot": (-0.10, 0.0, 0.0),
        "RightUpperLeg": (0.08, 0.0, -0.04), "RightLowerLeg": (0.18, 0.0, 0.0), "RightFoot": (-0.14, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.015 * rig_h))),
]

# 6-pose Jump cycle
_JUMP_KF = [
    (0.00, {
        "LeftUpperLeg": (-0.06, 0.0, 0.02), "LeftLowerLeg": (0.12, 0.0, 0.0),
        "RightUpperLeg": (-0.06, 0.0, -0.02), "RightLowerLeg": (0.12, 0.0, 0.0),
        "LeftUpperArm": (-0.06, 0.0, 0.04), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.06, 0.0, -0.04), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.01 * rig_h))),
    (0.22, {  # Anticipation crouch
        "Hips": (0.12, 0.0, 0.0), "Spine": (0.22, 0.0, 0.0), "Chest": (0.16, 0.0, 0.0), "Head": (-0.28, 0.0, 0.0),
        "LeftShoulder": (0.0, 0.06, 0.0), "RightShoulder": (0.0, -0.06, 0.0),
        "LeftUpperLeg": (-0.72, 0.0, 0.04), "LeftLowerLeg": (1.20, 0.0, 0.0), "LeftFoot": (-0.42, 0.0, 0.0),
        "RightUpperLeg": (-0.72, 0.0, -0.04), "RightLowerLeg": (1.20, 0.0, 0.0), "RightFoot": (-0.42, 0.0, 0.0),
        "LeftUpperArm": (0.62, 0.0, 0.12), "LeftLowerArm": (-0.38, 0.0, 0.0),
        "RightUpperArm": (0.62, 0.0, -0.12), "RightLowerArm": (-0.38, 0.0, 0.0),
    }, Vector((0.0, 0.02 * rig_h, -0.11 * rig_h))),
    (0.36, {  # Explosive launch
        "Hips": (-0.06, 0.0, 0.0), "Spine": (-0.06, 0.0, 0.0), "Chest": (-0.04, 0.0, 0.0), "Head": (0.08, 0.0, 0.0),
        "LeftShoulder": (0.0, -0.14, 0.0), "RightShoulder": (0.0, 0.14, 0.0),
        "LeftUpperLeg": (-0.12, 0.0, 0.03), "LeftLowerLeg": (0.20, 0.0, 0.0), "LeftFoot": (0.48, 0.0, 0.0),
        "RightUpperLeg": (0.14, 0.0, -0.03), "RightLowerLeg": (0.36, 0.0, 0.0), "RightFoot": (0.48, 0.0, 0.0),
        "LeftUpperArm": (-1.55, 0.0, 0.18), "LeftLowerArm": (-0.35, 0.0, 0.0),
        "RightUpperArm": (-1.55, 0.0, -0.18), "RightLowerArm": (-0.35, 0.0, 0.0),
    }, Vector((0.0, -0.02 * rig_h, 0.13 * rig_h))),
    (0.54, {  # Apex mid-air tuck
        "Hips": (0.08, 0.0, 0.0), "Spine": (0.10, 0.0, 0.0), "Chest": (0.06, 0.0, 0.0), "Head": (-0.14, 0.0, 0.0),
        "LeftShoulder": (0.0, -0.16, 0.0), "RightShoulder": (0.0, 0.16, 0.0),
        "LeftUpperLeg": (-0.58, 0.0, 0.06), "LeftLowerLeg": (0.98, 0.0, 0.0), "LeftFoot": (0.34, 0.0, 0.0),
        "RightUpperLeg": (-0.42, 0.0, -0.06), "RightLowerLeg": (0.92, 0.0, 0.0), "RightFoot": (0.34, 0.0, 0.0),
        "LeftUpperArm": (-1.85, 0.0, 0.24), "LeftLowerArm": (-0.48, 0.0, 0.0),
        "RightUpperArm": (-1.85, 0.0, -0.24), "RightLowerArm": (-0.48, 0.0, 0.0),
    }, Vector((0.0, 0.0, 0.24 * rig_h))),
    (0.78, {  # Cushioned landing crouch
        "Hips": (0.14, 0.0, 0.0), "Spine": (0.20, 0.0, 0.0), "Chest": (0.14, 0.0, 0.0), "Head": (-0.24, 0.0, 0.0),
        "LeftUpperLeg": (-0.68, 0.0, 0.04), "LeftLowerLeg": (1.14, 0.0, 0.0), "LeftFoot": (-0.40, 0.0, 0.0),
        "RightUpperLeg": (-0.68, 0.0, -0.04), "RightLowerLeg": (1.14, 0.0, 0.0), "RightFoot": (-0.40, 0.0, 0.0),
        "LeftUpperArm": (0.32, 0.0, 0.14), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "RightUpperArm": (0.32, 0.0, -0.14), "RightLowerArm": (-0.52, 0.0, 0.0),
    }, Vector((0.0, 0.01 * rig_h, -0.10 * rig_h))),
    (1.00, {
        "LeftUpperLeg": (-0.06, 0.0, 0.02), "LeftLowerLeg": (0.12, 0.0, 0.0),
        "RightUpperLeg": (-0.06, 0.0, -0.02), "RightLowerLeg": (0.12, 0.0, 0.0),
        "LeftUpperArm": (-0.06, 0.0, 0.04), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.06, 0.0, -0.04), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.01 * rig_h))),
]

# 5-pose Sharp Hit Recoil
_HIT_KF = [
    (0.00, {
        "LeftUpperLeg": (-0.05, 0.0, 0.02), "LeftLowerLeg": (0.10, 0.0, 0.0),
        "RightUpperLeg": (-0.05, 0.0, -0.02), "RightLowerLeg": (0.10, 0.0, 0.0),
        "LeftUpperArm": (-0.05, 0.0, 0.02), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.05, 0.0, -0.02), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.008 * rig_h))),
    (0.18, {  # Impact whip back & twisted away
        "Hips": (-0.12, 0.0, -0.12), "Spine": (-0.26, 0.0, -0.14), "Chest": (-0.36, 0.0, -0.22), "Head": (-0.48, -0.12, 0.28),
        "RightShoulder": (0.0, 0.14, -0.08), "LeftShoulder": (0.0, -0.10, 0.08),
        "LeftUpperArm": (-0.72, 0.0, 0.34), "LeftLowerArm": (-0.92, 0.0, 0.0),
        "RightUpperArm": (-0.56, 0.0, -0.42), "RightLowerArm": (-0.86, 0.0, 0.0),
        "LeftUpperLeg": (-0.32, 0.0, 0.05), "LeftLowerLeg": (0.56, 0.0, 0.0), "LeftFoot": (-0.18, 0.0, 0.0),
        "RightUpperLeg": (-0.18, 0.0, -0.05), "RightLowerLeg": (0.38, 0.0, 0.0), "RightFoot": (-0.14, 0.0, 0.0),
    }, Vector((0.0, 0.08 * rig_h, -0.052 * rig_h))),
    (0.38, {  # Stagger hold
        "Hips": (-0.08, 0.0, -0.08), "Spine": (-0.18, 0.0, -0.10), "Chest": (-0.26, 0.0, -0.16), "Head": (-0.24, -0.08, 0.20),
        "RightShoulder": (0.0, 0.08, -0.04),
        "LeftUpperArm": (-0.52, 0.0, 0.22), "LeftLowerArm": (-0.76, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.28), "RightLowerArm": (-0.72, 0.0, 0.0),
        "LeftUpperLeg": (-0.24, 0.0, 0.04), "LeftLowerLeg": (0.44, 0.0, 0.0),
        "RightUpperLeg": (-0.14, 0.0, -0.04), "RightLowerLeg": (0.28, 0.0, 0.0),
    }, Vector((0.0, 0.065 * rig_h, -0.040 * rig_h))),
    (0.58, {  # Secondary head catch
        "Hips": (-0.02, 0.0, -0.03), "Spine": (-0.06, 0.0, -0.04), "Chest": (-0.08, 0.0, -0.06), "Head": (0.12, 0.0, 0.06),
        "LeftUpperArm": (-0.24, 0.0, 0.08), "LeftLowerArm": (-0.48, 0.0, 0.0),
        "RightUpperArm": (-0.20, 0.0, -0.10), "RightLowerArm": (-0.46, 0.0, 0.0),
        "LeftUpperLeg": (-0.12, 0.0, 0.03), "LeftLowerLeg": (0.22, 0.0, 0.0),
        "RightUpperLeg": (-0.08, 0.0, -0.03), "RightLowerLeg": (0.16, 0.0, 0.0),
    }, Vector((0.0, 0.025 * rig_h, -0.018 * rig_h))),
    (1.00, {
        "LeftUpperLeg": (-0.05, 0.0, 0.02), "LeftLowerLeg": (0.10, 0.0, 0.0),
        "RightUpperLeg": (-0.05, 0.0, -0.02), "RightLowerLeg": (0.10, 0.0, 0.0),
        "LeftUpperArm": (-0.05, 0.0, 0.02), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.05, 0.0, -0.02), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.008 * rig_h))),
]

# 6-pose Realistic Death Collapse (uses measured hip_rest_z for exact floor grounding!)
_death_floor_dz = -(max(0.18 * rig_h, hip_rest_z - 0.09 * rig_h))
_death_kneel_dz = _death_floor_dz * 0.42
_DEATH_KF = [
    (0.00, {  # Standing
        "LeftUpperArm": (-0.04, 0.0, 0.02), "LeftLowerArm": (-0.28, 0.0, 0.0),
        "RightUpperArm": (-0.04, 0.0, -0.02), "RightLowerArm": (-0.28, 0.0, 0.0),
    }, Vector((0.0, 0.0, 0.0))),
    (0.14, {  # Mortal impact recoil
        "Hips": (-0.14, 0.02, 0.06), "Spine": (-0.22, 0.0, -0.06), "Chest": (-0.28, 0.0, -0.10), "Head": (-0.42, -0.08, 0.14),
        "LeftShoulder": (0.0, -0.10, 0.0), "RightShoulder": (0.0, 0.10, 0.0),
        "LeftUpperArm": (-0.48, 0.0, 0.36), "LeftLowerArm": (-0.65, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.32), "RightLowerArm": (-0.60, 0.0, 0.0),
        "LeftUpperLeg": (-0.22, 0.0, 0.04), "LeftLowerLeg": (0.42, 0.0, 0.0),
        "RightUpperLeg": (-0.14, 0.0, -0.04), "RightLowerLeg": (0.28, 0.0, 0.0),
    }, Vector((0.0, 0.05 * rig_h, -0.04 * rig_h))),
    (0.32, {  # Knees buckle sharply into half-kneel
        "Hips": (-0.24, 0.08, 0.12), "Spine": (0.14, 0.0, 0.06), "Chest": (0.18, 0.0, 0.08), "Head": (-0.30, -0.12, 0.22),
        "LeftUpperArm": (-0.28, 0.0, 0.28), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "RightUpperArm": (-0.18, 0.0, -0.26), "RightLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.95, 0.0, 0.08), "LeftLowerLeg": (1.55, 0.0, 0.0), "LeftFoot": (0.18, 0.0, 0.0),
        "RightUpperLeg": (-0.60, 0.0, -0.10), "RightLowerLeg": (1.20, 0.0, 0.0), "RightFoot": (0.14, 0.0, 0.0),
    }, Vector((0.0, 0.09 * rig_h, _death_kneel_dz))),
    (0.56, {  # Tipping backward-and-sideways, head lags back
        "Hips": (-0.95, 0.20, 0.16), "Spine": (-0.06, 0.0, 0.04), "Chest": (-0.08, 0.0, 0.04), "Head": (-0.26, -0.18, 0.30),
        "LeftUpperArm": (-0.08, 0.0, 0.56), "LeftLowerArm": (-0.42, 0.0, 0.0),
        "RightUpperArm": (0.06, 0.0, -0.48), "RightLowerArm": (-0.38, 0.0, 0.0),
        "LeftUpperLeg": (-0.62, 0.0, 0.12), "LeftLowerLeg": (1.12, 0.0, 0.0),
        "RightUpperLeg": (-0.28, 0.0, -0.14), "RightLowerLeg": (0.58, 0.0, 0.0),
    }, Vector((0.0, 0.20 * rig_h, _death_floor_dz * 0.78))),
    (0.78, {  # Heavy floor impact onto back/shoulder
        "Hips": (-1.46, 0.24, 0.20), "Spine": (0.14, 0.0, 0.0), "Chest": (0.16, 0.0, 0.0), "Head": (0.10, -0.28, 0.38),
        "LeftShoulder": (0.0, 0.12, 0.0), "RightShoulder": (0.0, -0.10, 0.0),
        "LeftUpperArm": (0.18, -0.22, 0.72), "LeftLowerArm": (-0.38, 0.0, 0.0),
        "RightUpperArm": (0.24, 0.28, -0.62), "RightLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.34, 0.0, 0.14), "LeftLowerLeg": (0.75, 0.0, 0.0),
        "RightUpperLeg": (-0.06, 0.0, -0.18), "RightLowerLeg": (0.18, 0.0, 0.0),
    }, Vector((0.0, 0.26 * rig_h, _death_floor_dz))),
    (0.88, {  # Subtle impact bounce
        "Hips": (-1.38, 0.23, 0.20), "Spine": (0.10, 0.0, 0.0), "Chest": (0.12, 0.0, 0.0), "Head": (0.18, -0.26, 0.36),
        "LeftUpperArm": (0.12, -0.22, 0.68), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (0.18, 0.28, -0.58), "RightLowerArm": (-0.44, 0.0, 0.0),
        "LeftUpperLeg": (-0.30, 0.0, 0.14), "LeftLowerLeg": (0.82, 0.0, 0.0),
        "RightUpperLeg": (-0.05, 0.0, -0.18), "RightLowerLeg": (0.22, 0.0, 0.0),
    }, Vector((0.0, 0.26 * rig_h, _death_floor_dz + 0.022 * rig_h))),
    (1.00, {  # Settled stillness
        "Hips": (-1.46, 0.24, 0.20), "Spine": (0.14, 0.0, 0.0), "Chest": (0.16, 0.0, 0.0), "Head": (0.10, -0.28, 0.38),
        "LeftShoulder": (0.0, 0.12, 0.0), "RightShoulder": (0.0, -0.10, 0.0),
        "LeftUpperArm": (0.18, -0.22, 0.72), "LeftLowerArm": (-0.38, 0.0, 0.0),
        "RightUpperArm": (0.24, 0.28, -0.62), "RightLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.34, 0.0, 0.14), "LeftLowerLeg": (0.75, 0.0, 0.0),
        "RightUpperLeg": (-0.06, 0.0, -0.18), "RightLowerLeg": (0.18, 0.0, 0.0),
    }, Vector((0.0, 0.26 * rig_h, _death_floor_dz))),
]

# --- 14 additional procedural biped keyframe tables ---

_ZOMBIE_WALK_KF = [
    (0.00, {  # L foot forward stomp, R leg dragging behind, hunched arms out
        "Hips": (0.22, 0.08, 0.12), "Spine": (0.28, -0.05, -0.10), "Chest": (0.24, 0.04, -0.14), "Head": (-0.18, 0.14, 0.16),
        "LeftShoulder": (0.0, 0.0, -0.08), "RightShoulder": (0.0, 0.0, 0.08),
        "LeftUpperArm": (-1.38, 0.0, 0.12), "LeftLowerArm": (-0.28, 0.0, 0.0),
        "RightUpperArm": (-1.22, 0.0, -0.16), "RightLowerArm": (-0.48, 0.0, 0.0),
        "LeftUpperLeg": (-0.46, 0.0, 0.06), "LeftLowerLeg": (0.34, 0.0, 0.0), "LeftFoot": (-0.06, 0.0, 0.0),
        "RightUpperLeg": (0.24, 0.0, -0.08), "RightLowerLeg": (0.14, 0.0, 0.0), "RightFoot": (0.32, 0.0, 0.0),
    }, Vector((0.015 * rig_h, 0.0, -0.048 * rig_h))),
    (0.25, {  # Heavy lurch down on L leg
        "Hips": (0.28, 0.10, 0.04), "Spine": (0.32, -0.06, -0.06), "Chest": (0.28, 0.06, -0.08), "Head": (-0.12, 0.18, 0.08),
        "LeftUpperArm": (-1.48, 0.0, 0.16), "LeftLowerArm": (-0.36, 0.0, 0.0),
        "RightUpperArm": (-1.14, 0.0, -0.14), "RightLowerArm": (-0.54, 0.0, 0.0),
        "LeftUpperLeg": (-0.18, 0.0, 0.06), "LeftLowerLeg": (0.48, 0.0, 0.0), "LeftFoot": (-0.12, 0.0, 0.0),
        "RightUpperLeg": (-0.16, 0.0, -0.08), "RightLowerLeg": (0.68, 0.0, 0.0), "RightFoot": (0.38, 0.0, 0.0),
    }, Vector((0.022 * rig_h, 0.0, -0.072 * rig_h))),
    (0.55, {  # Weak R step drags forward, torso tilts hard opposite
        "Hips": (0.20, -0.11, -0.12), "Spine": (0.26, 0.08, 0.12), "Chest": (0.22, -0.06, 0.16), "Head": (-0.22, -0.18, -0.18),
        "LeftUpperArm": (-1.24, 0.0, 0.10), "LeftLowerArm": (-0.42, 0.0, 0.0),
        "RightUpperArm": (-1.46, 0.0, -0.12), "RightLowerArm": (-0.24, 0.0, 0.0),
        "LeftUpperLeg": (0.22, 0.0, 0.06), "LeftLowerLeg": (0.28, 0.0, 0.0), "LeftFoot": (0.22, 0.0, 0.0),
        "RightUpperLeg": (-0.34, 0.0, -0.08), "RightLowerLeg": (0.26, 0.0, 0.0), "RightFoot": (0.14, 0.0, 0.0),
    }, Vector((-0.020 * rig_h, 0.0, -0.038 * rig_h))),
    (0.80, {  # Awkward slump before next stomp
        "Hips": (0.26, -0.06, -0.02), "Spine": (0.30, 0.05, 0.04), "Chest": (0.26, -0.04, 0.06), "Head": (-0.16, -0.10, -0.08),
        "LeftUpperArm": (-1.30, 0.0, 0.12), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (-1.34, 0.0, -0.14), "RightLowerArm": (-0.36, 0.0, 0.0),
        "LeftUpperLeg": (-0.28, 0.0, 0.06), "LeftLowerLeg": (0.76, 0.0, 0.0), "LeftFoot": (-0.10, 0.0, 0.0),
        "RightUpperLeg": (-0.10, 0.0, -0.08), "RightLowerLeg": (0.36, 0.0, 0.0), "RightFoot": (-0.08, 0.0, 0.0),
    }, Vector((-0.008 * rig_h, 0.0, -0.064 * rig_h))),
]

_ROAR_KF = [
    (0.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.08, 0.0, 0.08), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (-0.08, 0.0, -0.08), "RightLowerArm": (-0.34, 0.0, 0.0),
        "LeftUpperLeg": (-0.10, 0.0, 0.04), "LeftLowerLeg": (0.20, 0.0, 0.0),
        "RightUpperLeg": (-0.10, 0.0, -0.04), "RightLowerLeg": (0.20, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.015 * rig_h))),
    (0.24, {  # Deep inhale coil crouch
        "Hips": (0.18, 0.0, 0.0), "Spine": (0.24, 0.0, 0.0), "Chest": (0.20, 0.0, 0.0), "Head": (0.22, 0.0, 0.0),
        "LeftUpperArm": (-0.52, 0.0, 0.24), "LeftLowerArm": (-1.10, 0.0, 0.0),
        "RightUpperArm": (-0.52, 0.0, -0.24), "RightLowerArm": (-1.10, 0.0, 0.0),
        "LeftUpperLeg": (-0.58, 0.0, 0.08), "LeftLowerLeg": (1.02, 0.0, 0.0), "LeftFoot": (-0.32, 0.0, 0.0),
        "RightUpperLeg": (-0.58, 0.0, -0.08), "RightLowerLeg": (1.02, 0.0, 0.0), "RightFoot": (-0.32, 0.0, 0.0),
    }, Vector((0.0, 0.03 * rig_h, -0.085 * rig_h))),
    (0.42, {  # Explosive chest-heave & arms flung wide
        "Hips": (-0.10, 0.0, 0.0), "Spine": (-0.24, 0.0, 0.0), "Chest": (-0.34, 0.0, 0.0), "Head": (-0.56, 0.0, 0.0),
        "LeftShoulder": (0.0, -0.18, 0.0), "RightShoulder": (0.0, 0.18, 0.0),
        "LeftUpperArm": (-0.35, 0.0, 1.02), "LeftLowerArm": (-0.72, 0.0, 0.0),
        "RightUpperArm": (-0.35, 0.0, -1.02), "RightLowerArm": (-0.72, 0.0, 0.0),
        "LeftUpperLeg": (-0.24, 0.0, 0.10), "LeftLowerLeg": (0.42, 0.0, 0.0),
        "RightUpperLeg": (-0.24, 0.0, -0.10), "RightLowerLeg": (0.42, 0.0, 0.0),
    }, Vector((0.0, -0.04 * rig_h, -0.015 * rig_h))),
    (0.68, {  # Sustained shaking bellow
        "Hips": (-0.08, 0.0, 0.05), "Spine": (-0.20, 0.0, -0.06), "Chest": (-0.28, 0.0, 0.05), "Head": (-0.48, 0.06, -0.08),
        "LeftUpperArm": (-0.28, 0.0, 0.94), "LeftLowerArm": (-0.64, 0.0, 0.0),
        "RightUpperArm": (-0.28, 0.0, -0.94), "RightLowerArm": (-0.64, 0.0, 0.0),
        "LeftUpperLeg": (-0.26, 0.0, 0.10), "LeftLowerLeg": (0.46, 0.0, 0.0),
        "RightUpperLeg": (-0.26, 0.0, -0.10), "RightLowerLeg": (0.46, 0.0, 0.0),
    }, Vector((0.0, -0.03 * rig_h, -0.022 * rig_h))),
    (1.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.08, 0.0, 0.08), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (-0.08, 0.0, -0.08), "RightLowerArm": (-0.34, 0.0, 0.0),
        "LeftUpperLeg": (-0.10, 0.0, 0.04), "LeftLowerLeg": (0.20, 0.0, 0.0),
        "RightUpperLeg": (-0.10, 0.0, -0.04), "RightLowerLeg": (0.20, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.015 * rig_h))),
]

_HEAVY_ATTACK_KF = [
    (0.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.24, 0.0, 0.14), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "RightUpperArm": (-0.24, 0.0, -0.14), "RightLowerArm": (-0.52, 0.0, 0.0),
        "LeftUpperLeg": (-0.16, 0.0, 0.05), "LeftLowerLeg": (0.28, 0.0, 0.0),
        "RightUpperLeg": (0.10, 0.0, -0.05), "RightLowerLeg": (0.20, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.018 * rig_h))),
    (0.36, {  # Huge two-handed overhead windup
        "Hips": (-0.14, 0.0, 0.0), "Spine": (-0.22, 0.0, 0.0), "Chest": (-0.26, 0.0, 0.0), "Head": (0.34, 0.0, 0.0),
        "LeftShoulder": (0.0, -0.18, 0.0), "RightShoulder": (0.0, 0.18, 0.0),
        "LeftUpperArm": (-2.55, 0.12, -0.22), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "RightUpperArm": (-2.55, -0.12, 0.22), "RightLowerArm": (-0.52, 0.0, 0.0),
        "LeftUpperLeg": (-0.28, 0.0, 0.08), "LeftLowerLeg": (0.50, 0.0, 0.0),
        "RightUpperLeg": (0.20, 0.0, -0.08), "RightLowerLeg": (0.32, 0.0, 0.0),
    }, Vector((0.0, 0.05 * rig_h, -0.032 * rig_h))),
    (0.50, {  # Crushing downward ground slam
        "Hips": (0.34, 0.0, 0.0), "Spine": (0.42, 0.0, 0.0), "Chest": (0.36, 0.0, 0.0), "Head": (-0.52, 0.0, 0.0),
        "LeftShoulder": (0.0, 0.16, 0.0), "RightShoulder": (0.0, -0.16, 0.0),
        "LeftUpperArm": (-0.78, 0.0, -0.28), "LeftLowerArm": (-0.22, 0.0, 0.0),
        "RightUpperArm": (-0.78, 0.0, 0.28), "RightLowerArm": (-0.22, 0.0, 0.0),
        "LeftUpperLeg": (-0.86, 0.0, 0.08), "LeftLowerLeg": (1.12, 0.0, 0.0), "LeftFoot": (-0.20, 0.0, 0.0),
        "RightUpperLeg": (0.34, 0.0, -0.08), "RightLowerLeg": (0.42, 0.0, 0.0), "RightFoot": (-0.22, 0.0, 0.0),
    }, Vector((0.0, -0.14 * rig_h, -0.125 * rig_h))),
    (0.68, {  # Heavy impact hold
        "Hips": (0.32, 0.0, 0.0), "Spine": (0.38, 0.0, 0.0), "Chest": (0.32, 0.0, 0.0), "Head": (-0.46, 0.0, 0.0),
        "LeftUpperArm": (-0.74, 0.0, -0.26), "LeftLowerArm": (-0.28, 0.0, 0.0),
        "RightUpperArm": (-0.74, 0.0, 0.26), "RightLowerArm": (-0.28, 0.0, 0.0),
        "LeftUpperLeg": (-0.82, 0.0, 0.08), "LeftLowerLeg": (1.06, 0.0, 0.0),
        "RightUpperLeg": (0.32, 0.0, -0.08), "RightLowerLeg": (0.40, 0.0, 0.0),
    }, Vector((0.0, -0.13 * rig_h, -0.118 * rig_h))),
    (1.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.24, 0.0, 0.14), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "RightUpperArm": (-0.24, 0.0, -0.14), "RightLowerArm": (-0.52, 0.0, 0.0),
        "LeftUpperLeg": (-0.16, 0.0, 0.05), "LeftLowerLeg": (0.28, 0.0, 0.0),
        "RightUpperLeg": (0.10, 0.0, -0.05), "RightLowerLeg": (0.20, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.018 * rig_h))),
]

_BLOCK_KF = [
    (0.00, {
        "Hips": (0.08, 0.0, 0.12), "Spine": (0.08, 0.0, 0.06), "Chest": (0.06, 0.0, 0.08), "Head": (-0.12, 0.0, -0.22),
        "LeftUpperArm": (-0.98, 0.24, -0.34), "LeftLowerArm": (-1.45, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.18), "RightLowerArm": (-1.02, 0.0, 0.0),
        "LeftUpperLeg": (-0.42, 0.0, 0.08), "LeftLowerLeg": (0.72, 0.0, 0.0), "LeftFoot": (-0.22, 0.0, 0.0),
        "RightUpperLeg": (0.14, 0.0, -0.08), "RightLowerLeg": (0.42, 0.0, 0.0), "RightFoot": (-0.28, 0.0, 0.0),
    }, Vector((0.0, 0.02 * rig_h, -0.068 * rig_h))),
    (0.45, {  # Absorb heavy blow against raised guard
        "Hips": (0.12, 0.0, 0.18), "Spine": (0.04, 0.0, 0.10), "Chest": (0.02, 0.0, 0.14), "Head": (-0.16, 0.0, -0.28),
        "LeftUpperArm": (-1.12, 0.28, -0.44), "LeftLowerArm": (-1.56, 0.0, 0.0),
        "RightUpperArm": (-0.52, 0.0, -0.22), "RightLowerArm": (-1.12, 0.0, 0.0),
        "LeftUpperLeg": (-0.50, 0.0, 0.08), "LeftLowerLeg": (0.86, 0.0, 0.0),
        "RightUpperLeg": (0.20, 0.0, -0.08), "RightLowerLeg": (0.50, 0.0, 0.0),
    }, Vector((0.0, 0.055 * rig_h, -0.088 * rig_h))),
    (1.00, {
        "Hips": (0.08, 0.0, 0.12), "Spine": (0.08, 0.0, 0.06), "Chest": (0.06, 0.0, 0.08), "Head": (-0.12, 0.0, -0.22),
        "LeftUpperArm": (-0.98, 0.24, -0.34), "LeftLowerArm": (-1.45, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.18), "RightLowerArm": (-1.02, 0.0, 0.0),
        "LeftUpperLeg": (-0.42, 0.0, 0.08), "LeftLowerLeg": (0.72, 0.0, 0.0), "LeftFoot": (-0.22, 0.0, 0.0),
        "RightUpperLeg": (0.14, 0.0, -0.08), "RightLowerLeg": (0.42, 0.0, 0.0), "RightFoot": (-0.28, 0.0, 0.0),
    }, Vector((0.0, 0.02 * rig_h, -0.068 * rig_h))),
]

_CROUCH_KF = [
    (0.00, {
        "Hips": (0.18, 0.0, 0.0), "Spine": (0.22, 0.0, 0.0), "Chest": (0.16, 0.0, 0.0), "Head": (-0.36, 0.0, 0.0),
        "LeftUpperArm": (-0.36, 0.0, 0.16), "LeftLowerArm": (-0.92, 0.0, 0.0),
        "RightUpperArm": (-0.36, 0.0, -0.16), "RightLowerArm": (-0.92, 0.0, 0.0),
        "LeftUpperLeg": (-0.98, 0.0, 0.08), "LeftLowerLeg": (1.68, 0.0, 0.0), "LeftFoot": (-0.62, 0.0, 0.0),
        "RightUpperLeg": (-0.84, 0.0, -0.08), "RightLowerLeg": (1.58, 0.0, 0.0), "RightFoot": (-0.52, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.185 * rig_h))),
    (0.50, {  # Low breathing rise
        "Hips": (0.16, 0.0, 0.0), "Spine": (0.20, 0.0, 0.0), "Chest": (0.20, 0.0, 0.0), "Head": (-0.40, 0.0, 0.04),
        "LeftUpperArm": (-0.42, 0.0, 0.18), "LeftLowerArm": (-0.98, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.18), "RightLowerArm": (-0.98, 0.0, 0.0),
        "LeftUpperLeg": (-0.94, 0.0, 0.08), "LeftLowerLeg": (1.62, 0.0, 0.0), "LeftFoot": (-0.60, 0.0, 0.0),
        "RightUpperLeg": (-0.80, 0.0, -0.08), "RightLowerLeg": (1.52, 0.0, 0.0), "RightFoot": (-0.50, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.168 * rig_h))),
]

_CROUCH_WALK_HALF = [
    (0.000, {
        "Hips": (0.22, 0.03, 0.10), "Spine": (0.24, 0.0, -0.05), "Chest": (0.18, 0.0, -0.08), "Head": (-0.42, 0.0, 0.06),
        "LeftUpperLeg": (-1.18, 0.0, 0.08), "LeftLowerLeg": (1.42, 0.0, 0.0), "LeftFoot": (-0.34, 0.0, 0.0),
        "RightUpperLeg": (-0.54, 0.0, -0.08), "RightLowerLeg": (1.62, 0.0, 0.0), "RightFoot": (-0.28, 0.0, 0.0),
        "LeftUpperArm": (0.08, 0.0, 0.18), "LeftLowerArm": (-0.96, 0.0, 0.0),
        "RightUpperArm": (-0.56, 0.0, -0.18), "RightLowerArm": (-1.08, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.195 * rig_h))),
    (0.250, {
        "Hips": (0.20, 0.0, 0.0), "Spine": (0.22, 0.0, 0.0), "Chest": (0.16, 0.0, 0.0), "Head": (-0.38, 0.0, 0.0),
        "LeftUpperLeg": (-0.86, 0.0, 0.08), "LeftLowerLeg": (1.56, 0.0, 0.0), "LeftFoot": (-0.54, 0.0, 0.0),
        "RightUpperLeg": (-1.08, 0.0, -0.08), "RightLowerLeg": (1.88, 0.0, 0.0), "RightFoot": (-0.42, 0.0, 0.0),
        "LeftUpperArm": (-0.26, 0.0, 0.18), "LeftLowerArm": (-1.00, 0.0, 0.0),
        "RightUpperArm": (-0.26, 0.0, -0.18), "RightLowerArm": (-1.00, 0.0, 0.0),
    }, Vector((0.008 * rig_h, 0.0, -0.172 * rig_h))),
]
_CROUCH_WALK_KF = list(_CROUCH_WALK_HALF) + [
    (u + 0.5, *_mirror_pose_lr(r, v)) for (u, r, v) in _CROUCH_WALK_HALF
]

_SNEAK_HALF = [
    (0.000, {  # Deliberate tiptoe reach forward, arms balanced out
        "Hips": (0.14, 0.03, 0.08), "Spine": (0.18, 0.0, -0.04), "Chest": (0.16, 0.0, -0.08), "Head": (-0.30, 0.0, 0.06),
        "LeftUpperLeg": (-0.78, 0.0, 0.05), "LeftLowerLeg": (0.64, 0.0, 0.0), "LeftFoot": (0.28, 0.0, 0.0),
        "RightUpperLeg": (0.12, 0.0, -0.05), "RightLowerLeg": (0.72, 0.0, 0.0), "RightFoot": (0.34, 0.0, 0.0),
        "LeftUpperArm": (0.14, 0.0, 0.36), "LeftLowerArm": (-0.82, 0.0, 0.0),
        "RightUpperArm": (-0.24, 0.0, -0.36), "RightLowerArm": (-0.96, 0.0, 0.0),
    }, Vector((0.006 * rig_h, 0.0, -0.115 * rig_h))),
    (0.250, {  # High quiet passing knee
        "Hips": (0.12, 0.0, 0.0), "Spine": (0.16, 0.0, 0.0), "Chest": (0.14, 0.0, 0.0), "Head": (-0.28, 0.0, 0.0),
        "LeftUpperLeg": (-0.34, 0.0, 0.05), "LeftLowerLeg": (0.72, 0.0, 0.0), "LeftFoot": (-0.18, 0.0, 0.0),
        "RightUpperLeg": (-0.86, 0.0, -0.05), "RightLowerLeg": (1.52, 0.0, 0.0), "RightFoot": (0.22, 0.0, 0.0),
        "LeftUpperArm": (-0.08, 0.0, 0.34), "LeftLowerArm": (-0.86, 0.0, 0.0),
        "RightUpperArm": (-0.04, 0.0, -0.34), "RightLowerArm": (-0.86, 0.0, 0.0),
    }, Vector((0.012 * rig_h, 0.0, -0.082 * rig_h))),
]
_SNEAK_KF = list(_SNEAK_HALF) + [
    (u + 0.5, *_mirror_pose_lr(r, v)) for (u, r, v) in _SNEAK_HALF
]

_CAST_SPELL_KF = [
    (0.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.10, 0.0, 0.08), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (-0.10, 0.0, -0.08), "RightLowerArm": (-0.34, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.012 * rig_h))),
    (0.28, {  # Gather glowing energy low near chest/waist
        "Hips": (0.10, 0.0, 0.0), "Spine": (0.16, 0.0, 0.0), "Chest": (0.14, 0.0, 0.0), "Head": (0.16, 0.0, 0.0),
        "LeftUpperArm": (-0.82, -0.18, -0.26), "LeftLowerArm": (-1.38, 0.0, 0.0),
        "RightUpperArm": (-0.82, 0.18, 0.26), "RightLowerArm": (-1.38, 0.0, 0.0),
        "LeftUpperLeg": (-0.28, 0.0, 0.06), "LeftLowerLeg": (0.52, 0.0, 0.0),
        "RightUpperLeg": (-0.28, 0.0, -0.06), "RightLowerLeg": (0.52, 0.0, 0.0),
    }, Vector((0.0, 0.02 * rig_h, -0.055 * rig_h))),
    (0.50, {  # Dramatic double-arm cast forward & upward
        "Hips": (-0.08, 0.0, 0.0), "Spine": (-0.14, 0.0, 0.0), "Chest": (-0.18, 0.0, 0.0), "Head": (-0.12, 0.0, 0.0),
        "LeftShoulder": (0.0, -0.14, 0.0), "RightShoulder": (0.0, 0.14, 0.0),
        "LeftUpperArm": (-1.82, 0.0, 0.28), "LeftLowerArm": (-0.16, 0.0, 0.0),
        "RightUpperArm": (-1.82, 0.0, -0.28), "RightLowerArm": (-0.16, 0.0, 0.0),
        "LeftUpperLeg": (-0.24, 0.0, 0.06), "LeftLowerLeg": (0.34, 0.0, 0.0),
        "RightUpperLeg": (0.16, 0.0, -0.06), "RightLowerLeg": (0.20, 0.0, 0.0),
    }, Vector((0.0, -0.05 * rig_h, 0.015 * rig_h))),
    (0.72, {  # Hold cast release
        "Hips": (-0.05, 0.0, 0.0), "Spine": (-0.10, 0.0, 0.0), "Chest": (-0.12, 0.0, 0.0), "Head": (-0.08, 0.0, 0.0),
        "LeftUpperArm": (-1.68, 0.0, 0.32), "LeftLowerArm": (-0.22, 0.0, 0.0),
        "RightUpperArm": (-1.68, 0.0, -0.32), "RightLowerArm": (-0.22, 0.0, 0.0),
        "LeftUpperLeg": (-0.18, 0.0, 0.06), "LeftLowerLeg": (0.26, 0.0, 0.0),
        "RightUpperLeg": (0.12, 0.0, -0.06), "RightLowerLeg": (0.18, 0.0, 0.0),
    }, Vector((0.0, -0.035 * rig_h, 0.004 * rig_h))),
    (1.00, {
        "Hips": (0.04, 0.0, 0.0), "Spine": (0.04, 0.0, 0.0), "Chest": (0.04, 0.0, 0.0), "Head": (-0.06, 0.0, 0.0),
        "LeftUpperArm": (-0.10, 0.0, 0.08), "LeftLowerArm": (-0.34, 0.0, 0.0),
        "RightUpperArm": (-0.10, 0.0, -0.08), "RightLowerArm": (-0.34, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.012 * rig_h))),
]

_SIT_KF = [
    (0.00, {
        "Hips": (-0.06, 0.0, 0.0), "Spine": (0.08, 0.0, 0.0), "Chest": (0.06, 0.0, 0.0), "Head": (-0.08, 0.0, 0.0),
        "LeftUpperArm": (-0.42, 0.0, 0.14), "LeftLowerArm": (-0.72, 0.0, 0.0),
        "RightUpperArm": (-0.42, 0.0, -0.14), "RightLowerArm": (-0.72, 0.0, 0.0),
        "LeftUpperLeg": (-1.45, 0.0, 0.08), "LeftLowerLeg": (1.42, 0.0, 0.0), "LeftFoot": (0.06, 0.0, 0.0),
        "RightUpperLeg": (-1.45, 0.0, -0.08), "RightLowerLeg": (1.42, 0.0, 0.0), "RightFoot": (0.06, 0.0, 0.0),
    }, Vector((0.0, 0.0, -(max(0.14 * rig_h, hip_rest_z * 0.44))))),
    (0.50, {  # Subtle relaxed breathing while seated
        "Hips": (-0.04, 0.0, 0.0), "Spine": (0.05, 0.0, 0.02), "Chest": (0.10, 0.0, 0.02), "Head": (-0.04, 0.0, -0.06),
        "LeftUpperArm": (-0.46, 0.0, 0.16), "LeftLowerArm": (-0.78, 0.0, 0.0),
        "RightUpperArm": (-0.46, 0.0, -0.16), "RightLowerArm": (-0.78, 0.0, 0.0),
        "LeftUpperLeg": (-1.45, 0.0, 0.08), "LeftLowerLeg": (1.42, 0.0, 0.0), "LeftFoot": (0.06, 0.0, 0.0),
        "RightUpperLeg": (-1.45, 0.0, -0.08), "RightLowerLeg": (1.42, 0.0, 0.0), "RightFoot": (0.06, 0.0, 0.0),
    }, Vector((0.0, 0.0, -(max(0.14 * rig_h, hip_rest_z * 0.44)) + 0.008 * rig_h))),
]

_INTERACT_KF = [
    (0.00, {
        "LeftUpperArm": (-0.06, 0.0, 0.06), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.06, 0.0, -0.06), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.008 * rig_h))),
    (0.32, {  # Reach forward with right hand
        "Hips": (0.14, 0.0, 0.10), "Spine": (0.20, 0.0, 0.08), "Chest": (0.18, 0.0, 0.12), "Head": (-0.28, 0.0, -0.18),
        "RightShoulder": (0.0, 0.0, 0.10),
        "RightUpperArm": (-1.28, 0.0, 0.10), "RightLowerArm": (-0.32, 0.0, 0.0),
        "LeftUpperArm": (0.12, 0.0, 0.14), "LeftLowerArm": (-0.52, 0.0, 0.0),
        "LeftUpperLeg": (-0.24, 0.0, 0.04), "LeftLowerLeg": (0.38, 0.0, 0.0),
        "RightUpperLeg": (0.08, 0.0, -0.04), "RightLowerLeg": (0.26, 0.0, 0.0),
    }, Vector((0.0, -0.06 * rig_h, -0.036 * rig_h))),
    (0.54, {  # Press / grab pause
        "Hips": (0.16, 0.0, 0.12), "Spine": (0.22, 0.0, 0.10), "Chest": (0.20, 0.0, 0.14), "Head": (-0.30, 0.0, -0.20),
        "RightShoulder": (0.0, 0.0, 0.12),
        "RightUpperArm": (-1.38, 0.0, 0.12), "RightLowerArm": (-0.18, 0.0, 0.0),
        "LeftUpperArm": (0.14, 0.0, 0.14), "LeftLowerArm": (-0.54, 0.0, 0.0),
        "LeftUpperLeg": (-0.26, 0.0, 0.04), "LeftLowerLeg": (0.42, 0.0, 0.0),
        "RightUpperLeg": (0.08, 0.0, -0.04), "RightLowerLeg": (0.28, 0.0, 0.0),
    }, Vector((0.0, -0.075 * rig_h, -0.042 * rig_h))),
    (1.00, {
        "LeftUpperArm": (-0.06, 0.0, 0.06), "LeftLowerArm": (-0.30, 0.0, 0.0),
        "RightUpperArm": (-0.06, 0.0, -0.06), "RightLowerArm": (-0.30, 0.0, 0.0),
    }, Vector((0.0, 0.0, -0.008 * rig_h))),
]


def _hand_pose_mats(curls, thumb_opp=0.0, spread=0.0, wrist_flex=0.0):
    # curls: { "Index": (c1, c2, c3), "Middle": ..., "Ring": ..., "Pinky": ..., "Thumb": (c1, c2, c3) }
    mats = {}
    if not hand_axes:
        return mats
    c_ax = hand_axes["curl"]
    in_ax = hand_axes["inward"]
    tc_ax = hand_axes["thumb_curl"]
    to_ax = hand_axes["thumb_oppose"]
    if abs(wrist_flex) > 1e-5:
        mats["Wrist"] = Matrix.Rotation(wrist_flex, 3, c_ax)
    splay_map = {"Index": 1.0, "Middle": 0.25, "Ring": -0.35, "Pinky": -1.0}
    for fname in ("Index", "Middle", "Ring", "Pinky"):
        vals = curls.get(fname, (0.0, 0.0, 0.0))
        for si in range(3):
            bn = f"{fname}{si + 1}"
            if bn in bone_names:
                r = Matrix.Rotation(vals[si], 3, c_ax)
                if si == 0 and abs(spread) > 1e-5:
                    r = Matrix.Rotation(spread * splay_map[fname], 3, in_ax) @ r
                mats[bn] = r
    tv = curls.get("Thumb", (0.0, 0.0, 0.0))
    if "Thumb1" in bone_names:
        mats["Thumb1"] = Matrix.Rotation(thumb_opp, 3, to_ax) @ Matrix.Rotation(tv[0], 3, tc_ax)
    if "Thumb2" in bone_names:
        mats["Thumb2"] = Matrix.Rotation(tv[1], 3, tc_ax)
    if "Thumb3" in bone_names:
        mats["Thumb3"] = Matrix.Rotation(tv[2], 3, tc_ax)
    return mats


def clip_pose(name, u):
    # Return (rots_dict, root_offset_arm_xyz, mat_rots_dict) for normalized phase u in [0, 1].
    w = u * 2.0 * math.pi
    s = math.sin(w)
    c = math.cos(w)
    rots = {}
    mat_rots = None
    root = Vector((0.0, 0.0, 0.0))

    if name == "Hand_Idle" and has_hand:
        br = 0.5 + 0.5 * s
        c_base = 0.16 + 0.10 * br
        mat_rots = _hand_pose_mats({
            "Index": (c_base * 0.85, c_base * 1.0, c_base * 0.7),
            "Middle": (c_base * 1.0, c_base * 1.1, c_base * 0.8),
            "Ring": (c_base * 1.15, c_base * 1.2, c_base * 0.85),
            "Pinky": (c_base * 1.25, c_base * 1.3, c_base * 0.9),
            "Thumb": (0.14 + 0.06 * br, 0.18 + 0.06 * br, 0.10),
        }, thumb_opp=0.18, wrist_flex=math.sin(w) * 0.05)
        root.z = math.sin(w) * 0.018 * rig_h

    elif name == "Grip_Handle" and has_hand:
        p = _smoothstep(min(1.0, u / 0.35)) if u < 0.75 else _smoothstep((1.0 - u) / 0.25)
        # Hold cylindrical handle grip solidly across middle of clip
        k = p if u < 0.35 else (1.0 if u < 0.75 else p)
        mat_rots = _hand_pose_mats({
            "Index": (0.90 * k, 0.96 * k, 0.64 * k),
            "Middle": (0.94 * k, 1.00 * k, 0.68 * k),
            "Ring": (0.98 * k, 1.02 * k, 0.70 * k),
            "Pinky": (1.00 * k, 1.04 * k, 0.72 * k),
            "Thumb": (0.30 * k, 0.40 * k, 0.26 * k),
        }, thumb_opp=0.48 * k, wrist_flex=-0.05 * k)

    elif name == "Grip_Trigger" and has_hand:
        trig = math.sin(u * math.pi)
        trig_pull = _smoothstep(max(0.0, (trig - 0.15) / 0.85))
        mat_rots = _hand_pose_mats({
            "Index": (0.30 + 0.44 * trig_pull, 0.40 + 0.50 * trig_pull, 0.20 + 0.32 * trig_pull),
            "Middle": (1.00, 1.05, 0.72),
            "Ring": (1.04, 1.08, 0.76),
            "Pinky": (1.08, 1.10, 0.78),
            "Thumb": (0.26, 0.32, 0.20),
        }, thumb_opp=0.44, wrist_flex=-0.04 * trig_pull)

    elif name == "Grip_Pistol" and has_hand:
        # Tight 3-finger pistol hold, index squeezes trigger with slight crisp wrist recoil kick
        trig = max(0.0, math.sin(u * math.pi))
        pull = _smoothstep(max(0.0, (trig - 0.12) / 0.65)) if u < 0.55 else _smoothstep(max(0.0, (1.0 - u) / 0.45))
        kick = math.exp(-((u - 0.46) ** 2) / 0.008)
        mat_rots = _hand_pose_mats({
            "Index": (0.24 + 0.48 * pull, 0.34 + 0.56 * pull, 0.18 + 0.34 * pull),
            "Middle": (1.08, 1.16, 0.78),
            "Ring": (1.12, 1.18, 0.82),
            "Pinky": (1.16, 1.20, 0.84),
            "Thumb": (0.18, 0.24, 0.14),
        }, thumb_opp=0.52, wrist_flex=0.14 * kick - 0.04 * pull)
        root.y = 0.025 * rig_h * kick
        root.z = 0.018 * rig_h * kick

    elif name == "Grip_Sword" and has_hand:
        # Sabre/longsword grip: index & middle anchored tight, pinky slightly looser, thumb braced high
        br = 0.5 + 0.5 * s
        k = _smoothstep(min(1.0, u / 0.25)) if u < 0.78 else _smoothstep((1.0 - u) / 0.22)
        mat_rots = _hand_pose_mats({
            "Index": (1.04 * k, 1.12 * k, 0.76 * k),
            "Middle": (1.08 * k, 1.16 * k, 0.80 * k),
            "Ring": (0.98 * k, 1.06 * k, 0.72 * k),
            "Pinky": (0.92 * k, 0.98 * k, 0.66 * k),
            "Thumb": (0.34 * k, 0.44 * k, 0.28 * k),
        }, thumb_opp=0.56 * k, wrist_flex=-0.08 * k + 0.04 * br)
        root.z = 0.012 * rig_h * math.sin(w)

    elif name == "Grip_Torch" and has_hand:
        # Upright torch shaft grip: thumb locks across index/middle, gentle flame-carry sway
        sway = math.sin(w)
        mat_rots = _hand_pose_mats({
            "Index": (0.96, 1.02, 0.68),
            "Middle": (1.00, 1.06, 0.72),
            "Ring": (1.02, 1.08, 0.74),
            "Pinky": (1.04, 1.08, 0.74),
            "Thumb": (0.42, 0.54, 0.36),
        }, thumb_opp=0.62, wrist_flex=0.10 + sway * 0.04)
        root.z = 0.016 * rig_h * math.sin(w)

    elif name == "Grip_TwoHanded" and has_hand:
        # Supportive forend / greatsword crossguard cradle: open curved palm shelf with thumb braced out
        br = 0.5 + 0.5 * s
        k = _smoothstep(min(1.0, u / 0.28)) if u < 0.76 else _smoothstep((1.0 - u) / 0.24)
        mat_rots = _hand_pose_mats({
            "Index": (0.58 * k, 0.66 * k, 0.42 * k),
            "Middle": (0.64 * k, 0.72 * k, 0.46 * k),
            "Ring": (0.68 * k, 0.76 * k, 0.48 * k),
            "Pinky": (0.72 * k, 0.78 * k, 0.50 * k),
            "Thumb": (0.20 * k, 0.26 * k, 0.16 * k),
        }, thumb_opp=0.28 * k, spread=0.06 * k, wrist_flex=0.12 * k + 0.025 * br)

    elif name == "Fist" and has_hand:
        k = _smoothstep(min(1.0, u / 0.32)) if u < 0.72 else _smoothstep((1.0 - u) / 0.28)
        mat_rots = _hand_pose_mats({
            "Index": (1.10 * k, 1.18 * k, 0.78 * k),
            "Middle": (1.14 * k, 1.22 * k, 0.82 * k),
            "Ring": (1.16 * k, 1.22 * k, 0.82 * k),
            "Pinky": (1.12 * k, 1.18 * k, 0.76 * k),
            "Thumb": (0.36 * k, 0.46 * k, 0.34 * k),
        }, thumb_opp=0.56 * k, wrist_flex=-0.06 * k)

    elif name == "Open_Spread" and has_hand:
        k = math.sin(u * math.pi)
        mat_rots = _hand_pose_mats({
            "Index": (-0.12 * k, -0.06 * k, 0.0),
            "Middle": (-0.10 * k, -0.05 * k, 0.0),
            "Ring": (-0.10 * k, -0.05 * k, 0.0),
            "Pinky": (-0.12 * k, -0.06 * k, 0.0),
            "Thumb": (-0.18 * k, -0.10 * k, 0.0),
        }, thumb_opp=-0.16 * k, spread=0.22 * k, wrist_flex=0.06 * k)

    elif name == "Point" and has_hand:
        k = _smoothstep(min(1.0, u / 0.30)) if u < 0.74 else _smoothstep((1.0 - u) / 0.26)
        mat_rots = _hand_pose_mats({
            "Index": (-0.04 * k, -0.02 * k, 0.0),
            "Middle": (1.10 * k, 1.18 * k, 0.78 * k),
            "Ring": (1.14 * k, 1.20 * k, 0.80 * k),
            "Pinky": (1.14 * k, 1.18 * k, 0.78 * k),
            "Thumb": (0.34 * k, 0.42 * k, 0.28 * k),
        }, thumb_opp=0.50 * k, wrist_flex=0.03 * k)

    elif name == "Pinch" and has_hand:
        k = _smoothstep(min(1.0, u / 0.32)) if u < 0.74 else _smoothstep((1.0 - u) / 0.26)
        mat_rots = _hand_pose_mats({
            "Index": (0.76 * k, 0.74 * k, 0.42 * k),
            "Middle": (0.38 * k, 0.40 * k, 0.24 * k),
            "Ring": (0.42 * k, 0.44 * k, 0.26 * k),
            "Pinky": (0.46 * k, 0.46 * k, 0.28 * k),
            "Thumb": (0.40 * k, 0.46 * k, 0.30 * k),
        }, thumb_opp=0.68 * k)

    elif name == "Talk" and has_head_bust:
        syl = max(0.0, math.sin(u * 2.0 * math.pi * 3.0) * 0.65 + math.sin(u * 2.0 * math.pi * 5.0) * 0.35)
        rots["Jaw"] = (0.04 + syl * 0.30, 0.0, 0.0)
        rots["Head"] = (math.sin(w * 2.0) * 0.05, math.sin(w) * 0.04, math.sin(w) * 0.08)
        for en in ("LeftEye", "RightEye"):
            if en in bone_names:
                rots[en] = (0.0, 0.0, math.sin(w) * 0.08)

    elif name == "Nod" and has_head_bust:
        nd = math.sin(u * 2.0 * math.pi * 2.0)
        rots["Neck"] = (nd * 0.08, 0.0, 0.0)
        rots["Head"] = (nd * 0.20, 0.0, 0.0)

    elif name == "Look_Around" and has_head_bust:
        sc = math.sin(w)
        rots["Head"] = (math.sin(w * 2.0) * 0.08, 0.0, sc * 0.42)
        for en in ("LeftEye", "RightEye"):
            if en in bone_names:
                rots[en] = (0.0, 0.0, sc * 0.18)

    elif name == "Open_Wide" and has_head_bust:
        k = math.sin(u * math.pi)
        rots["Jaw"] = (k * 0.58, 0.0, 0.0)
        rots["Head"] = (-k * 0.18, 0.0, 0.0)

    elif name == "Idle":
        if has_biped:
            rots, root = _eval_pose_table(_IDLE_KF, u, cyclic=True)
        else:
            if "Spine" in bone_names:
                rots["Spine"] = (0.025 * s, 0.0, 0.0)
            if "Chest" in bone_names:
                rots["Chest"] = (0.035 * s, 0.0, 0.0)
            if "Head" in bone_names:
                rots["Head"] = (-0.025 * s, 0.0, math.sin(w * 0.5) * 0.04)
            root.z = (s * 0.04 if has_root_only else s * 0.008) * rig_h
        if has_wings:
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, s * (0.08 - 0.015 * i), 0.0)
                rots[f"RightWing{i}"] = (0.0, -s * (0.08 - 0.015 * i), 0.0)
        if has_tail:
            for i in range(1, 5):
                if f"Tail{i}" in bone_names:
                    rots[f"Tail{i}"] = (math.sin(w - i * 0.6) * 0.06, 0.0, math.cos(w - i * 0.5) * (0.10 + 0.03 * i))
        if has_serpent:
            for i in range(1, 11):
                rots[f"Spine{i}"] = (0.0, math.sin(w - i * 0.45) * 0.06, 0.0)

    elif name == "Walk":
        if has_quad:
            rots["Hips"] = (math.sin(w * 2) * 0.03, 0.0, s * 0.05)
            rots["Chest"] = (-math.sin(w * 2) * 0.02, 0.0, -s * 0.05)
            rots["FrontLeftLeg1"] = (-s * 0.42, 0.0, 0.0)
            rots["FrontLeftLeg2"] = (max(0.0, c) * 0.48, 0.0, 0.0)
            rots["BackRightLeg1"] = (-s * 0.42, 0.0, 0.0)
            rots["BackRightLeg2"] = (max(0.0, c) * 0.48, 0.0, 0.0)
            rots["FrontRightLeg1"] = (s * 0.42, 0.0, 0.0)
            rots["FrontRightLeg2"] = (max(0.0, -c) * 0.48, 0.0, 0.0)
            rots["BackLeftLeg1"] = (s * 0.42, 0.0, 0.0)
            rots["BackLeftLeg2"] = (max(0.0, -c) * 0.48, 0.0, 0.0)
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
            rots, root = _eval_pose_table(_WALK_KF, u, cyclic=True)
            if has_tail:
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (math.sin(w - i * 0.6) * 0.10, 0.0, math.cos(w - i * 0.5) * 0.20)

    elif name == "Run":
        if has_quad:
            rots["Hips"] = (s * 0.18, 0.0, 0.0)
            rots["Chest"] = (-s * 0.18, 0.0, 0.0)
            rots["FrontLeftLeg1"] = (-s * 0.72, 0.0, 0.0)
            rots["FrontLeftLeg2"] = (max(0.0, c) * 0.75 + 0.10, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-math.sin(w + 0.45) * 0.72, 0.0, 0.0)
            rots["FrontRightLeg2"] = (max(0.0, math.cos(w + 0.45)) * 0.75 + 0.10, 0.0, 0.0)
            rots["BackLeftLeg1"] = (s * 0.72, 0.0, 0.0)
            rots["BackLeftLeg2"] = (max(0.0, -c) * 0.75 + 0.10, 0.0, 0.0)
            rots["BackRightLeg1"] = (math.sin(w + 0.45) * 0.72, 0.0, 0.0)
            rots["BackRightLeg2"] = (max(0.0, -math.cos(w + 0.45)) * 0.75 + 0.10, 0.0, 0.0)
            root.z = abs(c) * 0.05 * rig_h
        elif has_biped:
            rots, root = _eval_pose_table(_RUN_KF, u, cyclic=True)
            if has_tail:
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (0.15 + math.sin(w - i * 0.5) * 0.12, 0.0, math.cos(w - i * 0.45) * 0.22)
        elif has_serpent:
            for i in range(1, 11):
                rots[f"Spine{i}"] = (0.0, 0.0, math.sin(w - i * 0.55) * 0.38)

    elif name == "Attack":
        if has_quad:
            # Coil back -> pounce bite forward -> settle
            if u < 0.30:
                k = _smoothstep(u / 0.30)
                rots["Hips"] = (-0.22 * k, 0.0, 0.0)
                rots["Chest"] = (-0.18 * k, 0.0, 0.0)
                rots["Neck"] = (-0.16 * k, 0.0, 0.0)
                rots["Head"] = (0.14 * k, 0.0, 0.0)
                rots["FrontLeftLeg1"] = (-0.45 * k, 0.0, 0.0)
                rots["FrontRightLeg1"] = (-0.45 * k, 0.0, 0.0)
                rots["BackLeftLeg1"] = (0.32 * k, 0.0, 0.0)
                rots["BackRightLeg1"] = (0.32 * k, 0.0, 0.0)
                root.y = 0.05 * rig_h * k
                root.z = -0.04 * rig_h * k
            elif u < 0.58:
                k = _smoothstep((u - 0.30) / 0.28)
                rots["Hips"] = (_lerp(-0.22, 0.24, k), 0.0, 0.0)
                rots["Chest"] = (_lerp(-0.18, 0.22, k), 0.0, 0.0)
                rots["Neck"] = (_lerp(-0.16, 0.28, k), 0.0, 0.0)
                rots["Head"] = (_lerp(0.14, -0.18, k), 0.0, 0.0)
                rots["FrontLeftLeg1"] = (_lerp(-0.45, -0.92, k), 0.0, 0.0)
                rots["FrontLeftLeg2"] = (0.55 * k, 0.0, 0.0)
                rots["FrontRightLeg1"] = (_lerp(-0.45, -0.78, k), 0.0, 0.0)
                rots["FrontRightLeg2"] = (0.42 * k, 0.0, 0.0)
                rots["BackLeftLeg1"] = (_lerp(0.32, 0.62, k), 0.0, 0.0)
                rots["BackRightLeg1"] = (_lerp(0.32, 0.62, k), 0.0, 0.0)
                root.y = _lerp(0.05, -0.10, k) * rig_h
                root.z = _lerp(-0.04, 0.08, k) * rig_h
            else:
                k = _smoothstep((u - 0.58) / 0.42)
                rots["Hips"] = (0.24 * (1.0 - k), 0.0, 0.0)
                rots["Chest"] = (0.22 * (1.0 - k), 0.0, 0.0)
                rots["Neck"] = (0.28 * (1.0 - k), 0.0, 0.0)
                rots["Head"] = (-0.18 * (1.0 - k), 0.0, 0.0)
                rots["FrontLeftLeg1"] = (-0.92 * (1.0 - k), 0.0, 0.0)
                rots["FrontRightLeg1"] = (-0.78 * (1.0 - k), 0.0, 0.0)
                rots["BackLeftLeg1"] = (0.62 * (1.0 - k), 0.0, 0.0)
                rots["BackRightLeg1"] = (0.62 * (1.0 - k), 0.0, 0.0)
                root.y = -0.10 * rig_h * (1.0 - k)
                root.z = 0.08 * rig_h * (1.0 - k)
            if has_tail:
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (math.sin(u * math.pi * 2.0 - i * 0.5) * 0.16, 0.0, math.sin(u * math.pi * 2.0) * 0.24)
        elif has_arachnid:
            # Rear front legs high defensively -> downward fang lunge
            rear = _smoothstep(min(1.0, u / 0.35)) if u < 0.45 else _smoothstep(max(0.0, (1.0 - u) / 0.55))
            strike = math.exp(-((u - 0.56) ** 2) / 0.012)
            rots["Hips"] = (-0.18 * rear + 0.24 * strike, 0.0, 0.0)
            rots["Abdomen1"] = (0.20 * rear - 0.15 * strike, 0.0, 0.0)
            for pfx, sgn in (("Left", 1.0), ("Right", -1.0)):
                rots[f"{pfx}Leg1A"] = (-0.52 * strike, sgn * 0.65 * rear, -sgn * 0.28 * rear)
                rots[f"{pfx}Leg1B"] = (0.0, -sgn * 0.35 * rear + sgn * 0.22 * strike, 0.0)
                rots[f"{pfx}Leg2A"] = (-0.30 * strike, sgn * 0.42 * rear, -sgn * 0.16 * rear)
            root.y = (0.04 * rear - 0.09 * strike) * rig_h
            root.z = (0.04 * rear - 0.02 * strike) * rig_h
        elif has_biped or has_arms:
            rots, root = _eval_pose_table(_ATTACK_KF, u, cyclic=False)
            if has_wings:
                flare = math.sin(u * math.pi)
                for i in range(1, 4):
                    rots[f"LeftWing{i}"] = (0.0, flare * (0.34 - 0.06 * (i - 1)), flare * 0.16)
                    rots[f"RightWing{i}"] = (0.0, -flare * (0.34 - 0.06 * (i - 1)), -flare * 0.16)
            if has_tail:
                whip = math.sin(u * math.pi * 2.0)
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (0.08 * whip, 0.0, -whip * (0.18 + 0.06 * i))
        elif has_wings:
            swing_z = -math.sin(u * math.pi * 2.0)
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, -swing_z * 0.38, 0.0)
                rots[f"RightWing{i}"] = (0.0, swing_z * 0.38, 0.0)
        elif has_serpent:
            swing_z = math.sin(u * math.pi)
            for i in range(1, 6):
                rots[f"Spine{i}"] = (swing_z * 0.28, 0.0, math.sin(u * math.pi * 2.0 - i * 0.4) * 0.14)
            root.y = -swing_z * 0.10 * rig_h

    elif name == "Jump":
        if has_biped:
            rots, root = _eval_pose_table(_JUMP_KF, u, cyclic=False)
            if has_wings:
                arc = math.sin(u * math.pi)
                for i in range(1, 4):
                    rots[f"LeftWing{i}"] = (0.0, arc * 0.44, 0.0)
                    rots[f"RightWing{i}"] = (0.0, -arc * 0.44, 0.0)
        elif has_quad:
            arc = math.sin(u * math.pi)
            root.z = arc * 0.20 * rig_h
            rots["Hips"] = (-arc * 0.18, 0.0, 0.0)
            rots["FrontLeftLeg1"] = (-0.55 * arc, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-0.55 * arc, 0.0, 0.0)
            rots["BackLeftLeg1"] = (0.55 * arc, 0.0, 0.0)
            rots["BackRightLeg1"] = (0.55 * arc, 0.0, 0.0)

    elif name == "Hit":
        if has_quad:
            k = math.sin(u * math.pi)
            rots["Hips"] = (-0.16 * k, 0.0, 0.14 * k)
            rots["Chest"] = (-0.22 * k, 0.0, -0.18 * k)
            rots["Head"] = (-0.28 * k, 0.0, 0.34 * k)
            rots["FrontLeftLeg1"] = (-0.26 * k, 0.0, 0.0)
            rots["FrontRightLeg1"] = (0.20 * k, 0.0, 0.0)
            root.y = 0.07 * rig_h * k
            root.z = -0.04 * rig_h * k
        elif has_arachnid:
            k = math.sin(u * math.pi)
            rots["Hips"] = (-0.20 * k, 0.0, 0.16 * k)
            rots["Abdomen1"] = (-0.22 * k, 0.0, -0.18 * k)
            root.y = 0.06 * rig_h * k
            root.z = -0.03 * rig_h * k
        elif has_biped or has_arms:
            rots, root = _eval_pose_table(_HIT_KF, u, cyclic=False)
            if has_wings:
                k = math.sin(u * math.pi)
                for i in range(1, 4):
                    rots[f"LeftWing{i}"] = (0.0, -0.26 * k, 0.0)
                    rots[f"RightWing{i}"] = (0.0, 0.26 * k, 0.0)
            if has_tail:
                k = math.sin(u * math.pi)
                for i in range(1, 5):
                    if f"Tail{i}" in bone_names:
                        rots[f"Tail{i}"] = (-0.14 * k, 0.0, 0.18 * k)
        elif has_serpent:
            k = math.sin(u * math.pi)
            for i in range(1, 6):
                rots[f"Spine{i}"] = (-0.20 * k, 0.0, (0.24 if i % 2 == 0 else -0.14) * k)
            root.y = 0.06 * rig_h * k
        else:
            k = math.sin(u * math.pi)
            if "Spine" in bone_names:
                rots["Spine"] = (-k * 0.24, 0.0, k * 0.10)
            if "Head" in bone_names:
                rots["Head"] = (-k * 0.32, 0.0, -k * 0.14)
            root.y = k * 0.06 * rig_h

    elif name == "Death":
        if has_quad:
            t = _smoothstep(min(1.0, u / 0.80))
            rots["Hips"] = (-0.18 * t, t * 1.42, 0.18 * t)
            rots["Head"] = (0.22 * t, 0.0, -0.26 * t)
            rots["FrontLeftLeg1"] = (-0.52 * t, 0.0, 0.0)
            rots["FrontRightLeg1"] = (0.25 * t, 0.0, 0.0)
            rots["BackLeftLeg1"] = (-0.42 * t, 0.0, 0.0)
            rots["BackRightLeg1"] = (0.28 * t, 0.0, 0.0)
            root.z = t * _death_floor_dz
        elif has_arachnid:
            # Classic spider death curl: roll slightly upside-down & tuck all 8 legs inward
            t = _smoothstep(min(1.0, u / 0.82))
            rots["Hips"] = (0.0, t * 2.95, 0.0)
            for i in range(1, 5):
                rots[f"LeftLeg{i}A"] = (0.0, -0.68 * t, 0.0)
                rots[f"LeftLeg{i}B"] = (0.0, -0.82 * t, 0.0)
                rots[f"RightLeg{i}A"] = (0.0, 0.68 * t, 0.0)
                rots[f"RightLeg{i}B"] = (0.0, 0.82 * t, 0.0)
            root.z = t * _death_floor_dz
        elif has_biped:
            rots, root = _eval_pose_table(_DEATH_KF, u, cyclic=False)
        else:
            t = _smoothstep(min(1.0, u / 0.85))
            rots[root_bone_name] = (-t * 1.46, t * 0.22, t * 0.18)
            root.z = t * _death_floor_dz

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

    elif name == "Zombie_Walk" and has_biped:
        rots, root = _eval_pose_table(_ZOMBIE_WALK_KF, u, cyclic=True)
        if has_tail:
            for i in range(1, 5):
                if f"Tail{i}" in bone_names:
                    rots[f"Tail{i}"] = (-0.18 + math.sin(w - i * 0.5) * 0.08, 0.0, math.cos(w - i * 0.5) * 0.16)

    elif name == "Heavy_Attack" and (has_biped or has_arms):
        rots, root = _eval_pose_table(_HEAVY_ATTACK_KF, u, cyclic=False)
        if has_wings:
            flare = math.sin(u * math.pi)
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, flare * (0.42 - 0.06 * (i - 1)), flare * 0.20)
                rots[f"RightWing{i}"] = (0.0, -flare * (0.42 - 0.06 * (i - 1)), -flare * 0.20)

    elif name == "Block" and (has_biped or has_arms):
        rots, root = _eval_pose_table(_BLOCK_KF, u, cyclic=False)

    elif name == "Dodge_Roll":
        if has_biped:
            # Crouch anticipation -> tucked 360 deg forward somersault -> crouch recover
            if u < 0.16:
                k = _smoothstep(u / 0.16)
                rots["Hips"] = (0.38 * k, 0.0, 0.0)
                rots["Spine"] = (0.34 * k, 0.0, 0.0)
                rots["Head"] = (0.28 * k, 0.0, 0.0)
                rots["LeftUpperLeg"] = (-0.92 * k, 0.0, 0.06)
                rots["LeftLowerLeg"] = (1.58 * k, 0.0, 0.0)
                rots["RightUpperLeg"] = (-0.92 * k, 0.0, -0.06)
                rots["RightLowerLeg"] = (1.58 * k, 0.0, 0.0)
                rots["LeftUpperArm"] = (-1.15 * k, 0.0, 0.18)
                rots["LeftLowerArm"] = (-1.10 * k, 0.0, 0.0)
                rots["RightUpperArm"] = (-1.15 * k, 0.0, -0.18)
                rots["RightLowerArm"] = (-1.10 * k, 0.0, 0.0)
                root.z = -0.18 * rig_h * k
            elif u < 0.80:
                t = (u - 0.16) / 0.64
                e = _smoothstep(t)
                rots["Hips"] = (0.38 + e * (2.0 * math.pi - 0.12), 0.0, 0.0)
                rots["Spine"] = (0.48, 0.0, 0.0)
                rots["Chest"] = (0.36, 0.0, 0.0)
                rots["Head"] = (0.45, 0.0, 0.0)
                rots["LeftUpperLeg"] = (-1.55, 0.0, 0.12)
                rots["LeftLowerLeg"] = (2.15, 0.0, 0.0)
                rots["RightUpperLeg"] = (-1.55, 0.0, -0.12)
                rots["RightLowerLeg"] = (2.15, 0.0, 0.0)
                rots["LeftUpperArm"] = (-1.35, 0.0, -0.25)
                rots["LeftLowerArm"] = (-1.45, 0.0, 0.0)
                rots["RightUpperArm"] = (-1.35, 0.0, 0.25)
                rots["RightLowerArm"] = (-1.45, 0.0, 0.0)
                root.z = (-0.18 - math.sin(t * math.pi) * 0.14) * rig_h
            else:
                k = _smoothstep((1.0 - u) / 0.20)
                rots["Hips"] = (0.26 * k, 0.0, 0.0)
                rots["Spine"] = (0.32 * k, 0.0, 0.0)
                rots["Head"] = (-0.20 * k, 0.0, 0.0)
                rots["LeftUpperLeg"] = (-0.82 * k, 0.0, 0.06)
                rots["LeftLowerLeg"] = (1.38 * k, 0.0, 0.0)
                rots["RightUpperLeg"] = (-0.82 * k, 0.0, -0.06)
                rots["RightLowerLeg"] = (1.38 * k, 0.0, 0.0)
                rots["LeftUpperArm"] = (-0.42 * k, 0.0, 0.16)
                rots["LeftLowerArm"] = (-0.65 * k, 0.0, 0.0)
                rots["RightUpperArm"] = (-0.42 * k, 0.0, -0.16)
                rots["RightLowerArm"] = (-0.65 * k, 0.0, 0.0)
                root.z = -0.15 * rig_h * k
        elif has_quad:
            t = _smoothstep(u)
            arc = math.sin(u * math.pi)
            rots["Hips"] = (0.0, t * 2.0 * math.pi, 0.0)
            rots["FrontLeftLeg1"] = (-0.85 * arc, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-0.85 * arc, 0.0, 0.0)
            rots["BackLeftLeg1"] = (0.85 * arc, 0.0, 0.0)
            rots["BackRightLeg1"] = (0.85 * arc, 0.0, 0.0)
            root.z = arc * 0.14 * rig_h

    elif name == "Crouch":
        if has_biped:
            rots, root = _eval_pose_table(_CROUCH_KF, u, cyclic=True)
        elif has_quad:
            br = 0.5 + 0.5 * s
            rots["Hips"] = (0.08, 0.0, 0.0)
            rots["Chest"] = (0.06 + 0.03 * br, 0.0, 0.0)
            rots["Head"] = (-0.14, 0.0, 0.0)
            rots["FrontLeftLeg1"] = (-0.68, 0.0, 0.0)
            rots["FrontLeftLeg2"] = (1.02, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-0.68, 0.0, 0.0)
            rots["FrontRightLeg2"] = (1.02, 0.0, 0.0)
            rots["BackLeftLeg1"] = (-0.64, 0.0, 0.0)
            rots["BackLeftLeg2"] = (0.98, 0.0, 0.0)
            rots["BackRightLeg1"] = (-0.64, 0.0, 0.0)
            rots["BackRightLeg2"] = (0.98, 0.0, 0.0)
            root.z = (-0.12 + 0.01 * br) * rig_h

    elif name == "Crouch_Walk" and has_biped:
        rots, root = _eval_pose_table(_CROUCH_WALK_KF, u, cyclic=True)

    elif name == "Sneak":
        if has_biped:
            rots, root = _eval_pose_table(_SNEAK_KF, u, cyclic=True)
        elif has_quad:
            rots["Hips"] = (0.06 + math.sin(w * 2) * 0.02, 0.0, s * 0.06)
            rots["Chest"] = (0.05, 0.0, -s * 0.06)
            rots["Head"] = (-0.16, 0.0, 0.0)
            rots["FrontLeftLeg1"] = (-0.52 - s * 0.28, 0.0, 0.0)
            rots["FrontLeftLeg2"] = (0.85 + max(0.0, c) * 0.35, 0.0, 0.0)
            rots["BackRightLeg1"] = (-0.52 - s * 0.28, 0.0, 0.0)
            rots["BackRightLeg2"] = (0.85 + max(0.0, c) * 0.35, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-0.52 + s * 0.28, 0.0, 0.0)
            rots["FrontRightLeg2"] = (0.85 + max(0.0, -c) * 0.35, 0.0, 0.0)
            rots["BackLeftLeg1"] = (-0.52 + s * 0.28, 0.0, 0.0)
            rots["BackLeftLeg2"] = (0.85 + max(0.0, -c) * 0.35, 0.0, 0.0)
            root.z = (-0.10 + abs(s) * 0.015) * rig_h

    elif name == "Roar":
        if has_biped or has_arms:
            rots, root = _eval_pose_table(_ROAR_KF, u, cyclic=False)
        elif has_quad:
            arc = math.sin(u * math.pi)
            rots["Hips"] = (-0.24 * arc, 0.0, 0.0)
            rots["Chest"] = (-0.22 * arc, 0.0, 0.0)
            rots["Neck"] = (-0.34 * arc, 0.0, 0.0)
            rots["Head"] = (-0.42 * arc, 0.0, math.sin(w * 2.0) * 0.08 * arc)
            rots["FrontLeftLeg1"] = (-0.36 * arc, 0.0, 0.0)
            rots["FrontRightLeg1"] = (-0.36 * arc, 0.0, 0.0)
            root.z = 0.04 * rig_h * arc
        if has_wings:
            flare = math.sin(u * math.pi)
            for i in range(1, 4):
                rots[f"LeftWing{i}"] = (0.0, flare * (0.55 - 0.08 * (i - 1)), flare * 0.24)
                rots[f"RightWing{i}"] = (0.0, -flare * (0.55 - 0.08 * (i - 1)), -flare * 0.24)
        if has_tail:
            for i in range(1, 5):
                if f"Tail{i}" in bone_names:
                    rots[f"Tail{i}"] = (math.sin(u * math.pi) * 0.22, 0.0, math.sin(w * 2.0 - i * 0.4) * 0.22)

    elif name == "Cast_Spell" and (has_biped or has_arms):
        rots, root = _eval_pose_table(_CAST_SPELL_KF, u, cyclic=False)

    elif name == "Wave" and (has_biped or has_arms):
        wv = math.sin(u * 2.0 * math.pi * 2.0)
        rots["Hips"] = (0.02, -0.04, 0.04 * s)
        rots["Spine"] = (0.02, -0.04, -0.04 * s)
        rots["Chest"] = (-0.02, -0.05, 0.06 * wv * 0.35)
        rots["Head"] = (-0.06, -0.08, -0.08 + 0.06 * s)
        rots["RightShoulder"] = (0.0, 0.14, 0.0)
        rots["RightUpperArm"] = (-0.28, 0.0, -2.18 + 0.12 * wv)
        rots["RightLowerArm"] = (-0.68 - 0.36 * wv, 0.0, 0.28 * wv)
        rots["LeftUpperArm"] = (-0.06, 0.0, 0.12)
        rots["LeftLowerArm"] = (-0.36, 0.0, 0.0)
        root.z = math.sin(w) * 0.008 * rig_h

    elif name == "Dance" and has_biped:
        dip = abs(s)
        rots["Hips"] = (0.05, 0.12 * s, 0.24 * c)
        rots["Spine"] = (0.04, -0.10 * s, -0.18 * c)
        rots["Chest"] = (-0.04, -0.08 * s, -0.22 * c)
        rots["Head"] = (0.06 * math.cos(w * 2.0), 0.10 * s, 0.16 * c)
        rots["LeftUpperArm"] = (-0.95 - 0.85 * max(0.0, s), 0.0, 0.42 + 0.35 * c)
        rots["LeftLowerArm"] = (-0.85 + 0.35 * s, 0.0, 0.0)
        rots["RightUpperArm"] = (-0.95 - 0.85 * max(0.0, -s), 0.0, -0.42 + 0.35 * c)
        rots["RightLowerArm"] = (-0.85 - 0.35 * s, 0.0, 0.0)
        rots["LeftUpperLeg"] = (-0.36 * dip - 0.14 * max(0.0, s), 0.0, 0.08)
        rots["LeftLowerLeg"] = (0.68 * dip + 0.20 * max(0.0, s), 0.0, 0.0)
        rots["RightUpperLeg"] = (-0.36 * dip - 0.14 * max(0.0, -s), 0.0, -0.08)
        rots["RightLowerLeg"] = (0.68 * dip + 0.20 * max(0.0, -s), 0.0, 0.0)
        root.x = 0.045 * rig_h * s
        root.z = -0.068 * rig_h * dip

    elif name == "Sit" and has_biped:
        rots, root = _eval_pose_table(_SIT_KF, u, cyclic=True)

    elif name == "Swim":
        if has_biped:
            rots["Hips"] = (1.35 + 0.06 * s, 0.0, 0.10 * c)
            rots["Spine"] = (0.06, 0.0, -0.10 * c)
            rots["Chest"] = (-0.10, 0.0, -0.14 * c)
            rots["Head"] = (-0.85 + 0.08 * s, 0.0, 0.08 * c)
            # Sweeping breaststroke / freestyle hybrid arm cycle
            arm_sweep = math.sin(w)
            rots["LeftUpperArm"] = (-2.35 + 0.85 * max(0.0, arm_sweep), 0.0, 0.28 + 0.72 * max(0.0, -arm_sweep))
            rots["LeftLowerArm"] = (-0.28 - 0.72 * max(0.0, -arm_sweep), 0.0, 0.0)
            rots["RightUpperArm"] = (-2.35 + 0.85 * max(0.0, -arm_sweep), 0.0, -0.28 - 0.72 * max(0.0, arm_sweep))
            rots["RightLowerArm"] = (-0.28 - 0.72 * max(0.0, arm_sweep), 0.0, 0.0)
            # Alternating flutter kicks
            fk = math.sin(w * 2.0)
            rots["LeftUpperLeg"] = (0.18 + 0.34 * fk, 0.0, 0.04)
            rots["LeftLowerLeg"] = (0.28 + 0.38 * max(0.0, -fk), 0.0, 0.0)
            rots["LeftFoot"] = (0.55, 0.0, 0.0)
            rots["RightUpperLeg"] = (0.18 - 0.34 * fk, 0.0, -0.04)
            rots["RightLowerLeg"] = (0.28 + 0.38 * max(0.0, fk), 0.0, 0.0)
            rots["RightFoot"] = (0.55, 0.0, 0.0)
            root.z = 0.04 * rig_h * s
        elif has_quad:
            rots["Hips"] = (0.08 * s, 0.0, 0.0)
            rots["Head"] = (-0.22, 0.0, 0.0)
            for bn, ph in (("FrontLeftLeg", 0.0), ("FrontRightLeg", math.pi), ("BackLeftLeg", math.pi), ("BackRightLeg", 0.0)):
                rots[f"{bn}1"] = (-0.28 + math.sin(w + ph) * 0.45, 0.0, 0.0)
                rots[f"{bn}2"] = (0.55 + max(0.0, math.cos(w + ph)) * 0.55, 0.0, 0.0)
            root.z = math.sin(w * 2.0) * 0.025 * rig_h

    elif name == "Interact" and (has_biped or has_arms):
        rots, root = _eval_pose_table(_INTERACT_KF, u, cyclic=False)

    return rots, root, mat_rots


CLIP_FRAMES = {
    "Idle": 40,
    "Walk": 28,
    "Run": 18,
    "Zombie_Walk": 36,
    "Attack": 28,
    "Heavy_Attack": 42,
    "Block": 28,
    "Dodge_Roll": 28,
    "Jump": 28,
    "Crouch": 36,
    "Crouch_Walk": 30,
    "Sneak": 38,
    "Roar": 40,
    "Cast_Spell": 38,
    "Wave": 32,
    "Dance": 32,
    "Sit": 36,
    "Swim": 32,
    "Interact": 30,
    "Hit": 18,
    "Death": 36,
    "Fly": 24,
    "Tail_Wag": 24,
    "Slither": 24,
    "Open": 32,
    "Float_Spin": 48,
    "Hand_Idle": 36,
    "Grip_Handle": 24,
    "Grip_Trigger": 24,
    "Grip_Pistol": 24,
    "Grip_Sword": 28,
    "Grip_Torch": 36,
    "Grip_TwoHanded": 28,
    "Fist": 24,
    "Open_Spread": 24,
    "Point": 24,
    "Pinch": 24,
    "Talk": 32,
    "Nod": 24,
    "Look_Around": 48,
    "Open_Wide": 24,
}


def clip_supported(name):
    if name in ("Hand_Idle", "Grip_Handle", "Grip_Trigger", "Grip_Pistol", "Grip_Sword", "Grip_Torch", "Grip_TwoHanded", "Fist", "Open_Spread", "Point", "Pinch"):
        return has_hand
    if name in ("Talk", "Nod", "Look_Around", "Open_Wide"):
        return has_head_bust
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
    if name in ("Jump", "Dodge_Roll", "Crouch", "Sneak", "Swim"):
        return has_biped or has_quad
    if name == "Roar":
        return has_biped or has_arms or has_quad
    if name in ("Heavy_Attack", "Block", "Cast_Spell", "Wave", "Interact"):
        return has_biped or has_arms
    if name in ("Zombie_Walk", "Crouch_Walk", "Dance", "Sit"):
        return has_biped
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
        rots, root_off, mat_rots = clip_pose(cname, u)
        apply_procedural_frame(rots, root_off, fi + 1, mat_rots=mat_rots)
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

# Restore Closest (Nearest) interpolation on PS1 color maps only (never Non-Color normal maps)
for m_obj in meshes:
    for mat in m_obj.data.materials:
        if mat and mat.name in closest_materials and mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE":
                    img = getattr(node, "image", None)
                    cs = img.colorspace_settings.name if img else ""
                    if cs == "Non-Color":
                        node.interpolation = "Linear"
                    else:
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
