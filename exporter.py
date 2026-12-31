#!/usr/bin/env python3
"""
exporter.py
Game-engine export pack builder (LOD0/LOD1/LOD2 + convex collider + textures + manifest.json)
and Left<->Right mirroring helper for TripoSG Studio.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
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
from animator import animate_mesh


_BLENDER_LOD_SCRIPT = r"""
import bpy, bmesh, json, os, sys

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

src_glb = cfg["src_glb"]
out_lod1 = cfg["out_lod1"]
out_lod2 = cfg["out_lod2"]
out_col = cfg["out_col"]
col_name = cfg.get("col_name", "asset-convcolonly")

def load_joined():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=src_glb)
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("No mesh found in source GLB.")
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
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return obj

def export_mesh(obj, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=out_path,
        export_format="GLB",
        export_yup=True,
        export_apply=True,
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
        use_selection=True,
    )

stats = {}

# LOD1 (~40% tris)
obj1 = load_joined()
tris0 = len(obj1.data.polygons)
stats["lod0_tris"] = tris0
t1 = max(200, int(round(tris0 * 0.40)))
if tris0 > t1:
    d = obj1.modifiers.new("LOD1", type="DECIMATE")
    d.decimate_type = "COLLAPSE"
    d.ratio = max(0.01, float(t1) / float(tris0))
    d.use_collapse_triangulate = True
    bpy.ops.object.modifier_apply(modifier=d.name)
stats["lod1_tris"] = len(obj1.data.polygons)
export_mesh(obj1, out_lod1)

# LOD2 (~15% tris, min 300 if possible)
obj2 = load_joined()
t2 = max(120, min(tris0, max(300, int(round(tris0 * 0.15)))))
if tris0 > t2:
    d = obj2.modifiers.new("LOD2", type="DECIMATE")
    d.decimate_type = "COLLAPSE"
    d.ratio = max(0.01, float(t2) / float(tris0))
    d.use_collapse_triangulate = True
    bpy.ops.object.modifier_apply(modifier=d.name)
stats["lod2_tris"] = len(obj2.data.polygons)
export_mesh(obj2, out_lod2)

# Convex Hull Collider (named <slug>-convcolonly for Godot 4 + universal engines)
objc = load_joined()
bm = bmesh.new()
bm.from_mesh(objc.data)
res = bmesh.ops.convex_hull(bm, input=bm.verts)
keep = set(res.get("geom", []))
unused = [v for v in bm.verts if v not in keep]
if unused:
    bmesh.ops.delete(bm, geom=unused, context="VERTS")
bmesh.ops.triangulate(bm, faces=bm.faces)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
bm.to_mesh(objc.data)
bm.free()
objc.data.materials.clear()
objc.name = col_name
objc.data.name = col_name
stats["collider_tris"] = len(objc.data.polygons)
export_mesh(objc, out_col)

print("EXPORT_LOD_JSON=" + json.dumps(stats), flush=True)
"""


_BLENDER_MIRROR_SCRIPT = r"""
import bpy, bmesh, json, os, sys

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

in_glb = cfg["in_glb"]
out_glb = cfg["out_glb"]

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=in_glb)

scene = bpy.context.scene
meshes = [o for o in scene.objects if o.type == "MESH"]
arms = [o for o in scene.objects if o.type == "ARMATURE"]

def swap_lr(name):
    if name.startswith("Left"):
        return "Right" + name[4:]
    if name.startswith("Right"):
        return "Left" + name[5:]
    if name.startswith("FrontLeft"):
        return "FrontRight" + name[9:]
    if name.startswith("FrontRight"):
        return "FrontLeft" + name[10:]
    if name.startswith("BackLeft"):
        return "BackRight" + name[8:]
    if name.startswith("BackRight"):
        return "BackLeft" + name[9:]
    return name

# Preserve PS1 Closest filtering on sRGB albedo maps only
closest_mats = set()
for m in meshes:
    for mat in m.data.materials:
        if mat and mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE" and getattr(n, "interpolation", "") == "Closest":
                    img = getattr(n, "image", None)
                    if not img or img.colorspace_settings.name != "Non-Color":
                        closest_mats.add(mat.name)

# Mirror mesh geometry cleanly in X and reverse winding (keeps unit scale & outward normals)
for m in meshes:
    bm = bmesh.new()
    bm.from_mesh(m.data)
    for v in bm.verts:
        v.co.x = -v.co.x
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(m.data)
    bm.free()
    m.data.update()

    # Rename vertex groups safely via temp prefix so Left/Right don't collide
    if m.vertex_groups:
        pairs = [(vg, swap_lr(vg.name)) for vg in list(m.vertex_groups) if swap_lr(vg.name) != vg.name]
        for vg, _ in pairs:
            vg.name = "__TMP_MIR__" + vg.name
        for vg, target in pairs:
            vg.name = target

# Mirror Armature edit bones in X and swap Left/Right names safely
for arm in arms:
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.data.edit_bones
    for b in eb:
        b.head.x = -b.head.x
        b.tail.x = -b.tail.x
        b.roll = -b.roll
    pairs = [(b, swap_lr(b.name)) for b in list(eb) if swap_lr(b.name) != b.name]
    for b, _ in pairs:
        b.name = "__TMP_MIR__" + b.name
    for b, target in pairs:
        b.name = target
    bpy.ops.object.mode_set(mode="OBJECT")

for m in meshes:
    for mat in m.data.materials:
        if mat and mat.name in closest_mats and mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE":
                    img = getattr(n, "image", None)
                    n.interpolation = "Linear" if (img and img.colorspace_settings.name == "Non-Color") else "Closest"

os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.object.select_all(action="DESELECT")
for o in arms:
    o.select_set(True)
for m in meshes:
    m.select_set(True)
bpy.context.view_layer.objects.active = arms[0] if arms else meshes[0]

bpy.ops.export_scene.gltf(
    filepath=out_glb,
    export_format="GLB",
    export_yup=True,
    export_apply=False,
    export_texcoords=True,
    export_normals=True,
    export_materials="EXPORT",
    export_skins=bool(arms),
    export_def_bones=bool(arms),
    export_all_influences=False,
    use_selection=True,
)
print("MIRROR_OK=" + json.dumps({"out": out_glb, "rigged": bool(arms)}), flush=True)
"""


def _run_blender_script(
    script_text: str,
    cfg: Dict[str, Any],
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
    json_prefix: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    blender = locate_blender()
    if not blender:
        raise RuntimeError("Blender not found (set BLENDER_BIN or install Blender 4+/5+).")
    with tempfile.TemporaryDirectory(prefix="triposg_exp_") as td:
        td_p = Path(td)
        cfg_f = td_p / "cfg.json"
        scr_f = td_p / "run.py"
        cfg_f.write_text(json.dumps(cfg), encoding="utf-8")
        scr_f.write_text(script_text, encoding="utf-8")
        cmd = [blender, "-b", "-t", "4", "--factory-startup", "--python", str(scr_f), "--", str(cfg_f)]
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
        parsed = None
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if json_prefix and line.startswith(json_prefix):
                    try:
                        parsed = json.loads(line[len(json_prefix):].strip())
                    except json.JSONDecodeError:
                        pass
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if on_proc:
                on_proc(None)
        if rc != 0:
            raise RuntimeError(f"Blender export helper failed (exit={rc}).")
        return parsed


def replace_glb_albedo_png(glb_path: Path | str, png_bytes: bytes) -> bool:
    """Replace the embedded baseColor PNG inside a standard GLB in-place (~0.02s, no Blender needed).

    Returns True when updated cleanly, False if the GLB uses external/non-PNG textures.
    """
    import struct

    gp = Path(glb_path).resolve()
    if not gp.is_file() or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    raw = gp.read_bytes()
    if len(raw) < 20:
        return False
    magic, version, _total_len = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or version != 2:
        return False
    j_len, j_type = struct.unpack_from("<II", raw, 12)
    if j_type != 0x4E4F534A or 20 + j_len > len(raw):
        return False
    gltf = json.loads(raw[20 : 20 + j_len].decode("utf-8"))
    bin_hdr_off = 20 + j_len
    if bin_hdr_off + 8 > len(raw):
        return False
    b_len, b_type = struct.unpack_from("<II", raw, bin_hdr_off)
    if b_type != 0x004E4942:
        return False
    bin_data = bytearray(raw[bin_hdr_off + 8 : bin_hdr_off + 8 + b_len])

    # Locate baseColorTexture image index
    img_idx = None
    for mat in gltf.get("materials") or []:
        pbr = mat.get("pbrMetallicRoughness") or {}
        bct = pbr.get("baseColorTexture") or {}
        if "index" in bct:
            tex_i = int(bct["index"])
            textures = gltf.get("textures") or []
            if 0 <= tex_i < len(textures) and "source" in textures[tex_i]:
                img_idx = int(textures[tex_i]["source"])
                break
    if img_idx is None:
        return False
    images = gltf.get("images") or []
    if not (0 <= img_idx < len(images)):
        return False
    img_def = images[img_idx]
    if "bufferView" not in img_def or img_def.get("mimeType") not in (None, "image/png"):
        return False
    bv_idx = int(img_def["bufferView"])
    bvs = gltf.get("bufferViews") or []
    if not (0 <= bv_idx < len(bvs)):
        return False
    bv = bvs[bv_idx]
    old_off = int(bv.get("byteOffset", 0))
    old_len = int(bv.get("byteLength", 0))
    if old_off + old_len > len(bin_data):
        return False

    # Replace slice and pad to 4-byte boundary so all subsequent bufferViews stay aligned
    pad_old = (4 - (old_len % 4)) % 4
    old_span_end = min(len(bin_data), old_off + old_len + pad_old)
    pad_new = (4 - (len(png_bytes) % 4)) % 4
    new_chunk = png_bytes + (b"\x00" * pad_new)
    delta = len(new_chunk) - (old_span_end - old_off)

    new_bin = bytes(bin_data[:old_off]) + new_chunk + bytes(bin_data[old_span_end:])
    bv["byteLength"] = len(png_bytes)
    img_def["mimeType"] = "image/png"
    for i, other in enumerate(bvs):
        if i == bv_idx:
            continue
        o_off = int(other.get("byteOffset", 0))
        if o_off >= old_span_end:
            other["byteOffset"] = o_off + delta
    if gltf.get("buffers"):
        gltf["buffers"][0]["byteLength"] = len(new_bin)

    j_bytes = json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    j_pad = (4 - (len(j_bytes) % 4)) % 4
    j_bytes += b" " * j_pad
    b_pad = (4 - (len(new_bin) % 4)) % 4
    new_bin += b"\x00" * b_pad

    total = 12 + 8 + len(j_bytes) + 8 + len(new_bin)
    out_bytes = (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(j_bytes), 0x4E4F534A)
        + j_bytes
        + struct.pack("<II", len(new_bin), 0x004E4942)
        + new_bin
    )
    tmp_p = gp.with_suffix(".glb.tmp")
    tmp_p.write_bytes(out_bytes)
    tmp_p.replace(gp)
    return True


_GODOT_HUMANOID_MAP: Dict[str, str] = {
    "Root": "Root",
    "Hips": "Hips",
    "Spine": "Spine",
    "Chest": "Chest",
    "UpperChest": "UpperChest",
    "Neck": "Neck",
    "Head": "Head",
    "LeftShoulder": "LeftShoulder",
    "LeftUpperArm": "LeftUpperArm",
    "LeftLowerArm": "LeftLowerArm",
    "LeftHand": "LeftHand",
    "RightShoulder": "RightShoulder",
    "RightUpperArm": "RightUpperArm",
    "RightLowerArm": "RightLowerArm",
    "RightHand": "RightHand",
    "LeftUpperLeg": "LeftUpperLeg",
    "LeftLowerLeg": "LeftLowerLeg",
    "LeftFoot": "LeftFoot",
    "LeftToes": "LeftToes",
    "RightUpperLeg": "RightUpperLeg",
    "RightLowerLeg": "RightLowerLeg",
    "RightFoot": "RightFoot",
    "RightToes": "RightToes",
}


def _build_godot_bonemap_tres(bone_names: List[str]) -> str:
    lines = [
        '[gd_resource type="BoneMap" load_steps=2 format=3]',
        "",
        '[sub_resource type="SkeletonProfileHumanoid" id="SkeletonProfileHumanoid_1"]',
        "",
        "[resource]",
        'profile = SubResource("SkeletonProfileHumanoid_1")',
    ]
    present = {b.lower(): b for b in bone_names}
    for prof_name, target in _GODOT_HUMANOID_MAP.items():
        if target.lower() in present:
            lines.append(f'bone_map/{prof_name} = &"{present[target.lower()]}"')
    return "\n".join(lines) + "\n"


def export_game_pack(
    folder: Path | str,
    model_id: str,
    out_zip: Path | str,
    engine: str = "generic",
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    """Bundle LOD0, LOD1, LOD2, convex collider, textures, engine profile helpers, and manifest.json."""
    eng = str(engine or "generic").strip().lower()
    if eng not in ("generic", "godot4", "unity", "unreal"):
        eng = "generic"
    src_dir = Path(folder).resolve()
    zip_path = Path(out_zip).resolve()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", model_id).strip("_") or "asset"

    lod0_src = None
    for cand in ("animated.glb", "rigged.glb", "model.glb", "raw_triposg.glb"):
        p = src_dir / cand
        if p.is_file():
            lod0_src = p
            break
    if lod0_src is None:
        raise FileNotFoundError(f"No GLB found in {src_dir}")

    dec_src = (src_dir / "model.glb") if (src_dir / "model.glb").is_file() else lod0_src
    meta: Dict[str, Any] = {}
    meta_f = src_dir / "meta.json"
    if meta_f.is_file():
        try:
            meta = json.loads(meta_f.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    with tempfile.TemporaryDirectory(prefix="triposg_pack_") as td:
        td_p = Path(td)
        lod1 = td_p / "LOD1.glb"
        lod2 = td_p / "LOD2.glb"
        col = td_p / "collider_convex.glb"
        stats = _run_blender_script(
            _BLENDER_LOD_SCRIPT,
            {
                "src_glb": str(dec_src),
                "out_lod1": str(lod1),
                "out_lod2": str(lod2),
                "out_col": str(col),
                "col_name": f"{slug}-convcolonly",
            },
            on_line=on_line,
            on_proc=on_proc,
            json_prefix="EXPORT_LOD_JSON=",
        ) or {}

        manifest = {
            "model_id": model_id,
            "name": meta.get("name", model_id),
            "mode": meta.get("mode"),
            "engine_profile": eng,
            "params": meta.get("params"),
            "lod0_source": lod0_src.name,
            "lods": stats,
            "rig": {
                "preset": (meta.get("rig") or {}).get("preset"),
                "bones": (meta.get("rig") or {}).get("bones", 0),
                "bone_names": (meta.get("rig") or {}).get("bone_names", []),
            } if meta.get("rig") else None,
            "animations": [c.get("name") for c in ((meta.get("animations") or {}).get("clips") or [])],
            "collider": f"{slug}-convcolonly",
        }

        bone_names = list((meta.get("rig") or {}).get("bone_names") or [])
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(lod0_src, f"{slug}/LOD0.glb")
            if lod1.is_file():
                zf.write(lod1, f"{slug}/LOD1.glb")
            if lod2.is_file():
                zf.write(lod2, f"{slug}/LOD2.glb")
            if col.is_file():
                zf.write(col, f"{slug}/collider_convex.glb")
            for tex_name in ("atlas.png", "normal_atlas.png", "roughness_atlas.png", "metallic_atlas.png"):
                tp = src_dir / tex_name
                if tp.is_file():
                    zf.write(tp, f"{slug}/textures/{tex_name}")
            if eng == "godot4":
                if bone_names:
                    zf.writestr(f"{slug}/godot/BoneMap_Humanoid.tres", _build_godot_bonemap_tres(bone_names))
                zf.writestr(
                    f"{slug}/godot/IMPORT_README.txt",
                    "Godot 4 Import Guide\n"
                    "- Drop LOD0.glb (and collider_convex.glb if static) into res://assets/.\n"
                    "- Godot automatically recognizes the '-convcolonly' convex hull collider.\n"
                    "- For humanoid rigs, assign godot/BoneMap_Humanoid.tres in Advanced Import > Skeleton3D.\n",
                )
            elif eng == "unity":
                umap = {k: v for k, v in _GODOT_HUMANOID_MAP.items() if v in bone_names}
                zf.writestr(f"{slug}/unity/humanoid_map.json", json.dumps({"scale": 1.0, "bones": umap}, indent=2))
                zf.writestr(
                    f"{slug}/unity/IMPORT_README.txt",
                    "Unity Import Guide\n"
                    "- Use glTFast (or Unity GLTF Importer) to import LOD0.glb / LOD1.glb / LOD2.glb at scale 1.0.\n"
                    "- Wire collider_convex.glb as a MeshCollider (Convex=true).\n"
                    "- See unity/humanoid_map.json for Humanoid bone name mapping.\n",
                )
            elif eng == "unreal":
                zf.writestr(
                    f"{slug}/unreal/import_settings.json",
                    json.dumps({"scale_meters_to_cm": 100.0, "collider_prefix": f"UCX_{slug}_01", "bones": bone_names}, indent=2),
                )
                zf.writestr(
                    f"{slug}/unreal/IMPORT_README.txt",
                    "Unreal Engine 5 Import Guide\n"
                    "- Import LOD0.glb via Interchange glTF importer (scale 100x meters -> cm is applied automatically).\n"
                    "- Import LOD1.glb / LOD2.glb into the LOD slots of the Static/Skeletal Mesh.\n"
                    f"- Rename collider mesh to UCX_{slug}_01 for automatic convex collision.\n",
                )
            zf.writestr(f"{slug}/manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    return {
        "ok": True,
        "engine": eng,
        "zip_path": str(zip_path),
        "bytes": zip_path.stat().st_size,
        "lods": stats,
    }


def mirror_model_folder(
    src_folder: Path | str,
    dst_folder: Path | str,
    new_name: str,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    """Create a Left<->Right mirrored copy of a model (images, mesh, rig, and re-baked animations)."""
    from PIL import Image

    src = Path(src_folder).resolve()
    dst = Path(dst_folder).resolve()
    dst.mkdir(parents=True, exist_ok=True)

    # Mirror 2D reference images (flip front/back H, swap left<->right)
    for nm in ("front.png", "back.png"):
        sp = src / nm
        if sp.is_file():
            Image.open(sp).transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(dst / nm)
    if (src / "left.png").is_file():
        Image.open(src / "left.png").transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(dst / "right.png")
    if (src / "right.png").is_file():
        Image.open(src / "right.png").transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(dst / "left.png")
    for nm in ("normal.png", "normal_back.png"):
        sp = src / nm
        if sp.is_file():
            import numpy as np
            arr = np.asarray(Image.open(sp).convert("RGB")).copy()
            arr = arr[:, ::-1, :].copy()
            arr[..., 0] = 255 - arr[..., 0]
            Image.fromarray(arr, mode="RGB").save(dst / nm, format="PNG")
    for nm in ("atlas.png", "normal_atlas.png", "roughness_atlas.png"):
        sp = src / nm
        if sp.is_file():
            shutil.copy2(sp, dst / nm)

    for glb_nm in ("raw_triposg.glb", "model.glb", "rigged.glb"):
        sp = src / glb_nm
        if sp.is_file():
            if on_line:
                on_line(f"[MIRROR] Mirroring {glb_nm}...\n")
            _run_blender_script(
                _BLENDER_MIRROR_SCRIPT,
                {"in_glb": str(sp), "out_glb": str(dst / glb_nm)},
                on_line=on_line,
                on_proc=on_proc,
                json_prefix="MIRROR_OK=",
            )

    # Copy & update meta.json (swap hand_right <-> hand_left)
    meta: Dict[str, Any] = {}
    meta_f = src / "meta.json"
    if meta_f.is_file():
        try:
            meta = json.loads(meta_f.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    meta["name"] = new_name
    if isinstance(meta.get("rig"), dict):
        rp = meta["rig"].get("preset")
        if rp == "hand_right":
            meta["rig"]["preset"] = "hand_left"
        elif rp == "hand_left":
            meta["rig"]["preset"] = "hand_right"
        if isinstance(meta["rig"].get("joint_overrides"), dict) and meta["rig"]["joint_overrides"]:
            def _swap_bone_lr(nm: str) -> str:
                if nm.startswith("FrontLeft"):
                    return "FrontRight" + nm[9:]
                if nm.startswith("FrontRight"):
                    return "FrontLeft" + nm[10:]
                if nm.startswith("BackLeft"):
                    return "BackRight" + nm[8:]
                if nm.startswith("BackRight"):
                    return "BackLeft" + nm[9:]
                if nm.startswith("Left"):
                    return "Right" + nm[4:]
                if nm.startswith("Right"):
                    return "Left" + nm[5:]
                return nm
            new_ov = {}
            for k, coords in meta["rig"]["joint_overrides"].items():
                if isinstance(coords, (list, tuple)) and len(coords) == 3 and "." in str(k):
                    bn, end = str(k).rsplit(".", 1)
                    new_ov[f"{_swap_bone_lr(bn)}.{end}"] = [round(1.0 - float(coords[0]), 5), float(coords[1]), float(coords[2])]
            meta["rig"]["joint_overrides"] = new_ov
        if (dst / "rigged.glb").is_file():
            meta["rig"]["output_glb"] = str(dst / "rigged.glb")
            meta["rig"]["bytes"] = (dst / "rigged.glb").stat().st_size

    # Re-bake existing procedural clips on the mirrored rig so curl/axis directions are exact
    final_view = "rigged" if (dst / "rigged.glb").is_file() else ("baked" if (dst / "model.glb").is_file() else "raw")
    src_clips = [c.get("name") for c in ((meta.get("animations") or {}).get("clips") or []) if c.get("source") == "procedural" and c.get("name")]
    if src_clips and (dst / "rigged.glb").is_file():
        if on_line:
            on_line(f"[MIRROR] Re-baking {len(src_clips)} clip(s) on mirrored rig...\n")
        anim_info = animate_mesh(
            input_glb=dst / "rigged.glb",
            output_glb=dst / "animated.glb",
            clips=src_clips,
            in_place=bool((meta.get("animations") or {}).get("in_place", True)),
            on_line=on_line,
            on_proc=on_proc,
        )
        meta["animations"] = anim_info
        final_view = "animated"
    else:
        meta.pop("animations", None)

    (dst / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "final_view": final_view,
        "preset": (meta.get("rig") or {}).get("preset"),
        "clips": len(src_clips),
    }


_BLENDER_STAGE_EXPORT_SCRIPT = r"""
import bpy, json, os, re, sys
from mathutils import Matrix

cfg_path = sys.argv[sys.argv.index("--") + 1]
with open(cfg_path, "r", encoding="utf-8") as f:
    cfg = json.load(f)

items = cfg["items"]
out_glb = cfg["out_glb"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# Coordinate conversion: Blender Z-up -> glTF Y-up: C = ((1,0,0,0),(0,0,1,0),(0,-1,0,0),(0,0,0,1))
C = Matrix(((1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, -1.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)))
C_inv = C.inverted()

def col_major_to_blender_world(arr16):
    if not isinstance(arr16, (list, tuple)) or len(arr16) != 16:
        return Matrix.Identity(4)
    # Three.js Matrix4.toArray() is column-major
    rows = [
        [float(arr16[0]), float(arr16[4]), float(arr16[8]),  float(arr16[12])],
        [float(arr16[1]), float(arr16[5]), float(arr16[9]),  float(arr16[13])],
        [float(arr16[2]), float(arr16[6]), float(arr16[10]), float(arr16[14])],
        [float(arr16[3]), float(arr16[7]), float(arr16[11]), float(arr16[15])],
    ]
    m_gltf = Matrix(rows)
    return C_inv @ m_gltf @ C

def safe_obj_name(s, idx):
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(s or f"item_{idx}")).strip("_")
    return f"Stage_{idx}_{s[:32] or 'item'}"

def _bind_action(arm, act):
    if arm.animation_data is None:
        arm.animation_data_create()
    arm.animation_data.action = act
    if act is not None and hasattr(act, "slots") and len(act.slots) > 0 and hasattr(arm.animation_data, "action_slot"):
        try:
            arm.animation_data.action_slot = act.slots[0]
        except Exception:
            pass

def _push_nla_stage(arm, act, start_frame=1):
    trk = arm.animation_data.nla_tracks.new()
    trk.name = "Stage_Scene"
    strip = trk.strips.new("Stage_Scene", int(start_frame), act)
    if hasattr(strip, "action_slot") and hasattr(act, "slots") and len(act.slots) > 0:
        try:
            strip.action_slot = act.slots[0]
        except Exception:
            pass
    trk.mute = False
    return trk

closest_mats = set()
item_roots = {}
item_arms = {}
item_acts = {}
item_all_objs = []
total_tris = 0
total_bones = 0

for idx, it in enumerate(items):
    if not it.get("visible", True):
        continue
    glb_p = it.get("glb_path")
    if not glb_p or not os.path.isfile(glb_p):
        print(f"[STAGE] Skipping missing GLB for item {idx}: {glb_p}", flush=True)
        continue
    before_objs = set(scene.objects)
    before_acts = set(bpy.data.actions)
    bpy.ops.import_scene.gltf(filepath=glb_p)
    new_objs = [o for o in scene.objects if o not in before_objs]
    top_objs = [o for o in new_objs if o.parent is None]
    new_arms = [o for o in new_objs if o.type == "ARMATURE"]
    new_meshes = [o for o in new_objs if o.type == "MESH"]
    new_acts = [a for a in bpy.data.actions if a not in before_acts]

    for m in new_meshes:
        total_tris += sum(max(0, len(p.vertices) - 2) for p in m.data.polygons)
        for mat in m.data.materials:
            if mat and mat.use_nodes and mat.node_tree:
                for n in mat.node_tree.nodes:
                    if n.type == "TEX_IMAGE" and getattr(n, "interpolation", "") == "Closest":
                        img = getattr(n, "image", None)
                        if not img or img.colorspace_settings.name != "Non-Color":
                            closest_mats.add(mat.name)

    root_emp = bpy.data.objects.new(safe_obj_name(it.get("name"), idx), None)
    root_emp.empty_display_size = 0.05
    scene.collection.objects.link(root_emp)

    # Keep imported local transforms inside root_emp, then place root_emp at world REST matrix
    for o in top_objs:
        mw_local = o.matrix_world.copy()
        o.parent = root_emp
        o.matrix_parent_inverse = Matrix.Identity(4)
        o.matrix_basis = mw_local
    root_emp.matrix_world = col_major_to_blender_world(it.get("world_rest_matrix_gltf"))

    for arm in new_arms:
        arm.data.pose_position = "REST"
        total_bones += len(arm.data.bones)

    item_roots[idx] = root_emp
    item_arms[idx] = new_arms[0] if new_arms else None
    item_acts[idx] = new_acts
    item_all_objs.append(root_emp)
    item_all_objs.extend(new_objs)

bpy.context.view_layer.update()

# Apply Socket / Bone Parenting in exact REST pose
for idx, it in enumerate(items):
    if idx not in item_roots:
        continue
    pidx = it.get("parent_index")
    if pidx is None or pidx not in item_roots or pidx == idx:
        continue
    child_emp = item_roots[idx]
    parent_arm = item_arms.get(pidx)
    parent_root = item_roots[pidx]
    sock = str(it.get("socket_bone") or "").strip()

    if sock and parent_arm is not None and sock in parent_arm.data.bones:
        mw_child = child_emp.matrix_world.copy()
        p_bone = parent_arm.data.bones[sock]
        # Exact bone-tail frame in world space (matches Blender BONE parenting convention)
        m_bone_tail = parent_arm.matrix_world @ p_bone.matrix_local @ Matrix.Translation((0.0, p_bone.length, 0.0))
        child_emp.parent = parent_arm
        child_emp.parent_type = "BONE"
        child_emp.parent_bone = sock
        child_emp.matrix_parent_inverse = m_bone_tail.inverted()
        child_emp.matrix_basis = mw_child
        print(f"[STAGE] Parented item {idx} ({it.get('name')}) -> {parent_root.name} bone '{sock}'", flush=True)
    else:
        mw_child = child_emp.matrix_world.copy()
        child_emp.parent = parent_root
        child_emp.parent_type = "OBJECT"
        child_emp.matrix_parent_inverse = parent_root.matrix_world.inverted()
        child_emp.matrix_basis = mw_child
        print(f"[STAGE] Parented item {idx} ({it.get('name')}) -> {parent_root.name}", flush=True)

bpy.context.view_layer.update()

# Configure synchronized NLA tracks ("Stage_Scene") across animated armatures
has_any_anim = False
max_frame_end = 1
for idx, it in enumerate(items):
    arm = item_arms.get(idx)
    if arm is None:
        continue
    arm.data.pose_position = "POSE"
    req_clip = str(it.get("clip") or "").strip()

    matched_act = None
    if req_clip:
        # Match against this item's imported actions or NLA track strips
        cand_acts = list(item_acts.get(idx) or [])
        if arm.animation_data:
            for trk in arm.animation_data.nla_tracks:
                if trk.name == req_clip:
                    for st in trk.strips:
                        if st.action:
                            matched_act = st.action
                            break
                if matched_act is not None:
                    break
        if matched_act is None:
            for a in cand_acts:
                if a.name == req_clip or a.name.startswith(req_clip + "."):
                    matched_act = a
                    break
        if matched_act is None and cand_acts:
            # Loose substring fallback (handles Blender .001 deduplicated names)
            req_low = req_clip.lower()
            for a in cand_acts:
                if a.name.lower() == req_low or req_low in a.name.lower():
                    matched_act = a
                    break

    # Remove existing NLA tracks & clear active action cleanly
    if arm.animation_data is None:
        arm.animation_data_create()
    for trk in list(arm.animation_data.nla_tracks):
        arm.animation_data.nla_tracks.remove(trk)
    _bind_action(arm, None)
    for pb in arm.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)

    if matched_act is not None:
        _push_nla_stage(arm, matched_act, start_frame=1)
        has_any_anim = True
        try:
            r0, r1 = matched_act.frame_range
            max_frame_end = max(max_frame_end, int(round(r1)))
        except Exception:
            pass
        print(f"[STAGE] Bound clip '{req_clip}' (action='{matched_act.name}') on item {idx}", flush=True)

scene.frame_start = 1
scene.frame_end = max(2, max_frame_end) if has_any_anim else 1
scene.frame_set(1)

# Restore PS1 Closest interpolation on sRGB albedo maps only
for o in item_all_objs:
    if o.type != "MESH":
        continue
    for mat in o.data.materials:
        if mat and mat.name in closest_mats and mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.type == "TEX_IMAGE":
                    img = getattr(n, "image", None)
                    n.interpolation = "Linear" if (img and img.colorspace_settings.name == "Non-Color") else "Closest"

os.makedirs(os.path.dirname(os.path.abspath(out_glb)), exist_ok=True)
bpy.ops.object.select_all(action="DESELECT")
for o in item_all_objs:
    try:
        o.select_set(True)
    except Exception:
        pass
if item_all_objs:
    bpy.context.view_layer.objects.active = item_all_objs[0]

export_kw = dict(
    filepath=out_glb,
    export_format="GLB",
    export_yup=True,
    export_apply=False,
    export_texcoords=True,
    export_normals=True,
    export_materials="EXPORT",
    export_skins=(total_bones > 0),
    export_def_bones=(total_bones > 0),
    export_all_influences=False,
    export_animations=has_any_anim,
    use_selection=True,
)
if has_any_anim:
    export_kw["export_animation_mode"] = "NLA_TRACKS"
    export_kw["export_nla_strips"] = True
    export_kw["export_nla_strips_merged_animation_name"] = "Stage_Scene"
    export_kw["export_frame_range"] = False
    export_kw["export_force_sampling"] = True

try:
    bpy.ops.export_scene.gltf(**export_kw)
except TypeError:
    export_kw.pop("export_nla_strips_merged_animation_name", None)
    export_kw.pop("export_animation_mode", None)
    bpy.ops.export_scene.gltf(**export_kw)

print("STAGE_EXPORT_JSON=" + json.dumps({
    "out": out_glb,
    "bytes": os.path.getsize(out_glb) if os.path.isfile(out_glb) else 0,
    "items": len(item_roots),
    "bones": total_bones,
    "triangles": total_tris,
    "animations": ["Stage_Scene"] if has_any_anim else [],
}), flush=True)
"""


def export_stage_scene(
    items: List[Dict[str, Any]],
    out_glb: Path | str,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    """Merge staged GLB models with socket/bone parenting and synced NLA animation into one GLB."""
    out_p = Path(out_glb).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    res = _run_blender_script(
        _BLENDER_STAGE_EXPORT_SCRIPT,
        {"items": items, "out_glb": str(out_p)},
        on_line=on_line,
        on_proc=on_proc,
        json_prefix="STAGE_EXPORT_JSON=",
    )
    if not res or not out_p.is_file():
        raise RuntimeError("Stage export did not produce output GLB.")
    return res
