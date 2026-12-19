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


def _prepare_ortho_bleed(img_path: Path, out_path: Path, flip_h: bool = False) -> None:
    import cv2
    import numpy as np
    from PIL import Image

    rgba = np.asarray(Image.open(img_path).convert("RGBA"))
    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]
    has_alpha = float((alpha < 250).mean()) >= 0.01

    if has_alpha:
        fg = alpha > 24
    else:
        max_c = rgb.max(axis=2)
        min_c = rgb.min(axis=2)
        sat = max_c.astype(np.int16) - min_c.astype(np.int16)
        cand_bg = ((min_c >= 232) & (sat <= 18)).astype(np.uint8)
        _, labels = cv2.connectedComponents(cand_bg, connectivity=4)
        border_labels = (
            set(np.unique(labels[0, :]).tolist())
            | set(np.unique(labels[-1, :]).tolist())
            | set(np.unique(labels[:, 0]).tolist())
            | set(np.unique(labels[:, -1]).tolist())
        )
        border_labels.discard(0)
        bg = np.isin(labels, list(border_labels))
        fg = ~bg
        kernel = np.ones((3, 3), np.uint8)
        fg_eroded = cv2.erode(fg.astype(np.uint8), kernel, iterations=1) > 0
        if fg_eroded.any():
            fg = fg_eroded

    ys, xs = np.nonzero(fg)
    if len(xs) == 0 or len(ys) == 0:
        raise ValueError(f"No foreground detected in {img_path}")
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    rgb_c = rgb[y0:y1, x0:x1]
    fg_c = fg[y0:y1, x0:x1]

    inv_mask = (~fg_c).astype(np.uint8)
    if inv_mask.any():
        _, labels = cv2.distanceTransformWithLabels(inv_mask, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        fg_rgb = rgb_c[fg_c]
        fg_lbls = labels[fg_c]
        lut = np.zeros((int(labels.max()) + 1, 3), dtype=np.uint8)
        lut[fg_lbls] = fg_rgb
        bled = lut[labels]
        bled[fg_c] = rgb_c[fg_c]
    else:
        bled = rgb_c

    out_img = Image.fromarray(bled, mode="RGB")
    if flip_h:
        out_img = out_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    out_img.save(out_path)


def _build_split_atlas(front_bleed: Path, back_bleed: Path, out_atlas: Path, tex_size: int, ps1: bool) -> None:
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

    if ps1:
        atlas = np.clip(((atlas >> 3) << 3) + 4, 0, 255).astype(np.uint8)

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
zs = [c.z for c in coords]
curr_h = max(zs) - min(zs)
target_h = float(cfg.get("target_height", 1.75))
if curr_h > 1e-5 and target_h > 0:
    s = target_h / curr_h
    obj.scale = (s, s, s)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
xs = [c.x for c in coords]
ys = [c.y for c in coords]
zs = [c.z for c in coords]
pivot_mode = str(cfg.get("pivot", "bottom"))
obj.location.x -= 0.5 * (min(xs) + max(xs))
obj.location.y -= 0.5 * (min(ys) + max(ys))
if pivot_mode == "center":
    obj.location.z -= 0.5 * (min(zs) + max(zs))
elif pivot_mode == "handle":
    obj.location.z -= (min(zs) + 0.15 * (max(zs) - min(zs)))
else:
    obj.location.z -= min(zs)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

# Clean duplicate verts & tiny floating dust islands before decimation
bm = bmesh.new()
bm.from_mesh(obj.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()
total_v = len(bm.verts)
if total_v > 0:
    visited = set()
    comps = []
    for v in bm.verts:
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
    if len(comps) > 1:
        comps.sort(key=len, reverse=True)
        min_keep = max(4, int(total_v * 0.005))
        to_del = []
        for comp in comps[1:]:
            if len(comp) < min_keep:
                to_del.extend(comp)
        if to_del:
            bmesh.ops.delete(bm, geom=to_del, context="VERTS")
            print(f"[BAKE] Removed {len(to_del)} dust vertices across small floating islands.", flush=True)
bm.to_mesh(obj.data)
bm.free()
obj.data.update()

bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.object.mode_set(mode="OBJECT")

target_faces = int(cfg.get("target_faces", 0) or 0)
if target_faces > 0 and len(obj.data.polygons) > target_faces:
    if len(obj.data.polygons) > int(target_faces * 2.2):
        try:
            pl = obj.modifiers.new("BakePlanar", type="DECIMATE")
            pl.decimate_type = "DISSOLVE"
            pl.angle_limit = math.radians(2.5)
            pl.delimit = set()
            bpy.ops.object.modifier_apply(modifier=pl.name)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="SELECT")
            bpy.ops.mesh.quads_convert_to_tris()
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception as e:
            print(f"[BAKE] Planar pre-pass skipped ({e}); continuing with collapse.", flush=True)
    if len(obj.data.polygons) > target_faces:
        ratio = max(0.0005, float(target_faces) / float(len(obj.data.polygons)))
        dec = obj.modifiers.new("BakeDecimate", type="DECIMATE")
        dec.decimate_type = "COLLAPSE"
        dec.ratio = ratio
        dec.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=dec.name)

bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.normals_make_consistent(inside=False)
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.object.mode_set(mode="OBJECT")
obj.data.validate(clean_customdata=False)

ps1_mode = bool(cfg.get("ps1", False))
if ps1_mode:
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

for poly in mesh.polygons:
    anx, any_, anz = abs(poly.normal.x), abs(poly.normal.y), abs(poly.normal.z)
    if uv_mode == "box":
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

mat = bpy.data.materials.new(name="RetroPS1Mat" if ps1_mode else "ProjectedAtlasMat")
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
tex_node.interpolation = "Closest" if ps1_mode else "Linear"
tex_node.extension = "EXTEND"
mnt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
bsdf.inputs["Roughness"].default_value = 0.88 if ps1_mode else 0.65
bsdf.inputs["Metallic"].default_value = 0.05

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
    out_atlas: Optional[Path | str] = None,
    target_faces: int = 8000,
    target_height: float = 1.75,
    tex_size: int = 512,
    uv_mode: str = "front_back",
    pivot: str = "bottom",
    front_axis: str = "-y",
    ps1: bool = False,
    optimize: bool = False,
    on_line: Optional[Callable[[str], None]] = None,
    on_proc: Optional[Callable[[Optional[subprocess.Popen[str]]], None]] = None,
) -> Dict[str, Any]:
    blender = locate_blender()
    if not blender:
        raise RuntimeError("Blender not found (set BLENDER_BIN or install Blender 4+/5+).")

    in_glb = Path(input_glb).resolve()
    front_p = Path(front_path).resolve()
    back_p = Path(back_path).resolve() if back_path else front_p
    out_glb = Path(output_glb).resolve()
    if not in_glb.is_file():
        raise FileNotFoundError(f"Input GLB not found: {in_glb}")
    if not front_p.is_file():
        raise FileNotFoundError(f"Front image not found: {front_p}")

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="triposg_bake_") as td:
        td_p = Path(td)
        front_bleed = td_p / "front_bleed.png"
        back_bleed = td_p / "back_bleed.png"
        _prepare_ortho_bleed(front_p, front_bleed, flip_h=False)
        _prepare_ortho_bleed(back_p, back_bleed, flip_h=bool(back_path))

        final_atlas = Path(out_atlas).resolve() if out_atlas else (td_p / "atlas.png")
        final_atlas.parent.mkdir(parents=True, exist_ok=True)
        _build_split_atlas(front_bleed, back_bleed, final_atlas, int(tex_size), bool(ps1))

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
                "tex_size": int(tex_size),
                "uv_mode": str(uv_mode),
                "pivot": str(pivot),
                "front_axis": str(front_axis),
                "ps1": bool(ps1),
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone Blender mesh baker & UV projector for TripoSG Studio")
    parser.add_argument("--input", required=True)
    parser.add_argument("--front", required=True)
    parser.add_argument("--back", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--out-atlas", default=None)
    parser.add_argument("--target-faces", type=int, default=8000)
    parser.add_argument("--target-height", type=float, default=1.75)
    parser.add_argument("--tex-size", type=int, default=512)
    parser.add_argument("--uv-mode", choices=["front_back", "box"], default="front_back")
    parser.add_argument("--pivot", choices=["bottom", "center", "handle"], default="bottom")
    parser.add_argument("--front-axis", choices=["-y", "+y", "-x", "+x"], default="-y")
    parser.add_argument("--ps1", action="store_true")
    parser.add_argument("--optimize", action="store_true")
    args = parser.parse_args()

    res = project_bake(
        input_glb=args.input,
        front_path=args.front,
        output_glb=args.out,
        back_path=args.back,
        out_atlas=args.out_atlas,
        target_faces=args.target_faces,
        target_height=args.target_height,
        tex_size=args.tex_size,
        uv_mode=args.uv_mode,
        pivot=args.pivot,
        front_axis=args.front_axis,
        ps1=args.ps1,
        optimize=args.optimize,
        on_line=lambda ln: sys.stdout.write(ln),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
