# TripoSG Studio (`tripoSGGUI`)

A **100% offline, MIT-licensed, cross-GPU / cross-OS** local web GUI for turning **front (+ optional back) concept images** into textured, rigged, and animated **game-ready `.glb` assets** using **[TripoSG](https://github.com/VAST-AI-Research/TripoSG)** + **Blender 4+/5+** + **Three.js**.

No subscriptions, no cloud credits, no CDN requests, no non-commercial weights.

![TripoSG Studio Screenshot](docs/screenshot_studio.png)

---

## Features

- **Drag-and-Drop Front / Back Concept Windows** — automatic border flood-fill alpha cutout for clean `#FFFFFF` backgrounds (preserving interior white/ivory highlights and skipping `rembg`), plus `rembg` fallback for arbitrary photos.
- **Persistent Warm GPU Worker** — loads TripoSG weights in `fp16` with `low_cpu_mem_usage=True` once and keeps them warm across generations (`~30–45s` per mesh on mid-range GPUs), with live progress, **`Cancel`**, and **`Unload GPU`** VRAM release.
- **Creature / Prop Asset Switcher & Quality-Safe Baking (`baker.py`)**:
  - **`Creature`** default (`8,000` tris, `512×512` atlas, `1.75 m`, smooth shading, `Front / Back` split UV)
  - **`Prop`** default (`6,000` tris, `512×512` atlas, `1.0 m`, `Box / Tri-Planar` UV to eliminate side smear on crates/swords/vehicles)
  - **Pivot Origin** control (`Floor / Bottom`, `Center / BBox`, `Grip / Handle`)
  - **2-stage decimation cleanup** (welds duplicate verts, removes dust islands, light `2.5°` planar dissolve before collapse)
  - Optional **`Retro / PS1 Look`** (flat shading + RGB555 5-bit palette quantization + Nearest texture filtering) & optional **`gltfpack`** compression
- **Multi-Archetype Decoupled Auto-Rigger (`rigging.py`)** — writes `rigged.glb` alongside `model.glb` without modifying the original, preserves UVs & PS1 filtering, repairs unweighted verts via side/limb-gated distance weights, and saves topology/weight QA stats to `meta.json`:
  | Archetype | Bones | Best For |
  |---|---:|---|
  | `biped` | 21 | Humans, mages, knights, skeletons (Godot `SkeletonProfileHumanoid`) |
  | `creature_tail` | 25 | Rat-men, lizardfolk, demons, catfolk |
  | `humanoid_wings` | 27 | Angels, gargoyles, harpies, winged demons |
  | `quadruped` | 21 | Wolves, horses, bears, boars, hounds |
  | `avian` | 19 | Birds, wyverns, griffins |
  | `arachnid` | 29 | Spiders, beetles, crabs |
  | `serpent` | 10 | Snakes, worms, wyrms, tentacles |
  | `prop_hinge` | 2 | Chests, doors, hinged boxes (clean split-weight `Base`/`Lid`) |
  | `prop_root` | 1 | Weapons, staffs, pickups |
  | `prop` | 0 | Static skip |
  - Plus **Joint Offset sliders** (`Hip / Hinge Height`, `Shoulder / Leg Span`, `Tail / Abdomen Pitch`) and optional **`unirig_worker`** CUDA contributor hook (`TRIPOSG_UNIRIG_CMD`).
- **Auto-Animation Baker & Retargeter (`animator.py`)** — exports multi-clip **`animated.glb`** (Blender slotted Actions + NLA tracks):
  - **12 built-in offline procedural clips** (auto-filtered to bones present on your rig): `Idle`, `Walk`, `Run`, `Attack`, `Jump`, `Hit`, `Death`, `Fly`, `Tail_Wag`, `Slither`, `Open`, `Float_Spin`
  - **External `.glb` / `.gltf` / `.fbx` quaternion retargeter** — drop in CC0 clips from **[Mesh2Motion](https://github.com/Mesh2Motion/mesh2motion-assets)**, **[Quaternius](https://quaternius.com/)**, or Mixamo (strips `mixamorig:`/`ValveBiped.`/`def_` prefixes, supports in-place root lock)
- **Live Three.js WebGL2 Viewport**:
  - **5 universal lighting presets** (`Studio 3-Point`, `Outdoor Daylight`, `Flat Albedo`, `Dramatic Rim`, `Warm Key / Night`) + **`Lights`** popover (`Key Intensity`, `Light Orbit 0°–360°`, `Fill / Ambient`, `Backdrop Dark|Gray|Light`, `Show Ground Grid`)
  - Real **`AnimationMixer`** playback bar (clip selector, `Play`/`Pause`, scrubber, `0.25×–2×` speed), **`Bones`** (`SkeletonHelper`) overlay, `Wireframe`, `Spin`, `Snapshot`, and `Atlas PNG` inspector.
- **Single-Instance Server** — enforces exclusive port binding on Windows (`SO_EXCLUSIVEADDRUSE`) and `--replace` graceful handoff so relaunching never stacks stale background processes.

---

## Hardware & OS Support

| Platform | GPU Backend | Status |
|---|---|---|
| Windows / Linux | **NVIDIA CUDA** (`cu124`, 8 GB+ VRAM) | Supported |
| Windows / Linux | **Intel Arc XPU** (e.g. B580 12 GB) | **Verified primary dev setup** |
| macOS (Apple Silicon) | **MPS** (Metal) | Supported |
| Linux | **AMD ROCm** (`rocm6.2`) | Supported |
| Any OS | **CPU fallback** (`fp32`) | Supported (slow) |

**Prerequisites:**
1. **Python 3.10–3.13**
2. **Blender 4.2+ or 5.x** (used headlessly for baking, rigging & animation — [blender.org](https://www.blender.org/download/))
3. ~**10 GB free disk** (prefer an SSD for fast cold imports — override with `TRIPOSG_WEIGHTS_DIR`)

---

## Quick Start

### Windows
```bat
git clone https://github.com/cassieopeanuts/tripoSGGUI.git
cd tripoSGGUI
install.bat
start.bat
```
*(Or force a backend: `install.bat cuda`, `install.bat xpu`, or `install.bat cpu`.)*

### macOS / Linux
```bash
git clone https://github.com/cassieopeanuts/tripoSGGUI.git
cd tripoSGGUI
chmod +x install.sh start.sh
./install.sh
./start.sh
```
*(Or force a backend: `./install.sh mps`, `./install.sh cuda`, `./install.sh rocm`, `./install.sh xpu`, or `./install.sh cpu`.)*

Open **`http://127.0.0.1:8765`** in your browser.

---

## Prompting Best Results

See **[PROMPT_GUIDE.md](PROMPT_GUIDE.md)** for the **7 universal rules** and copy-paste **Front / Back / Prop** templates tailored for image generators (Gemini / Nano Banana, etc.) feeding directly into TripoSG Studio.

---

## Environment Variables (Optional)

| Variable | Default | Purpose |
|---|---|---|
| `TRIPOSG_WEIGHTS_DIR` | `./weights` | Store the ~8 GB TripoSG weights on an SSD |
| `TRIPOSG_OUTPUT_DIR` | `./output` | Custom output directory for generated assets |
| `TRIPOSG_DEVICE` | `auto` | Force `cuda`, `xpu`, `mps`, or `cpu` |
| `TRIPOSG_DTYPE` | `auto` | Force `fp16`, `bf16`, or `fp32` |
| `TRIPOSG_VENV_PYTHON` | `.venv` python | Use a custom Python virtualenv for inference |
| `BLENDER_BIN` | Auto-detected | Path to `blender` executable |
| `GLTFPACK_BIN` | `PATH` lookup | Optional path to `gltfpack` binary |
| `TRIPOSG_UNIRIG_CMD` | *(unset)* | Optional external CUDA neural auto-rigger command hook |

---

## License

- **MIT License** — see [LICENSE](LICENSE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
- Generated `.glb` meshes, rigs, and procedural animations are clean for commercial indie & studio games.
