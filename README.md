# TripoSG Studio (`tripoSGGUI`) — v1.5.0

A **100% offline, MIT-licensed, cross-GPU / cross-OS** local web GUI for turning **concept images (Front + optional Back / Left / Right / Top + dual Normal maps)** into watertight, textured, rigged, animated, and stage-assembled **game-ready `.glb` assets** using **[TripoSG](https://github.com/VAST-AI-Research/TripoSG)** + **Blender 4.2+/5.x** + **Three.js**.

No subscriptions, no cloud credits, no CDN requests, no non-commercial weights.

![TripoSG Studio v1.5.0 — 3-column workspace with 4-view + dual normal PBR cat & Skeleton Blueprint](docs/screenshot_studio.png)

---

## What's New in v1.5.0

- **3-Column Studio Layout & Single-Window Launcher (`static/index.html`, `static/style.css`, `launcher.py`)**:
  - Dedicated **`Create`** (left), **`3D Viewport` + `Saved Models`** (center), and **`Repair • Rig • Animate`** (right) inspector columns so repair, rigging, and animation tools stay clean and reachable (automatically hides right inspector in `Stage` mode).
  - `launcher.py` now defaults to a single dedicated app window (`--app` at `1440×900`) — closing the window cleanly stops the server (`--control-bar` preserves the optional tkinter control bar).
  - Fixed drag-and-drop isolation inside modals (global drop overlay suppressed whenever a modal is open) and slowed viewport `Spin` from `0.45` → `0.18` rad/s.
- **Direct 3D Raycast Seam Painting (`Paint 3D`, `static/paint3d.js`) & 2D Seam Paint (`static/tex_paint.js`)**:
  - Orbit under arms or between legs and paint/soften/Alt-pick directly onto the live 3D `CanvasTexture` (**`Brush`**, **`Soften`**, **`Pick (Alt)`**, `Undo`/`Redo`, `Save 3D` in **~0.05s** via pure-Python `replace_glb_albedo_png()`).
  - Also accessible as a 2D canvas editor inside **`Atlas PNG` → `Paint / Fix Seams`** with **`Import PNG`** and **`UV Wireframe`** export.

![Direct 3D Raycast Seam Painting (`Paint 3D`)](docs/screenshot_paint3d.png)
- **4-View Sheet Round-Trip & Seamless Blend / Watertight Fixes (`baker.py`)**:
  - Export a pixel-locked 2×2 orthographic **`4-View Sheet (Nano Banana)`** (`Textured` or `Clay`), repaint it externally in Nano Banana or Photoshop, drop it back in to auto-slice `FRONT / BACK / LEFT / RIGHT`, and auto `Re-Bake`.
  - Added coarse-to-fine IoU silhouette alignment (`_fit_silhouette_shift()`), eroded occlusion mask (`zbuf_occ`) + `ztri` self-hit exemption, strict side-view visibility weighting (eliminates ghost paws/limbs on ribcage), adaptive Smart UV (`48°` / `margin=0.003` for `<=12k` 4-view models, `66°` for dense/`Front+Back` sculpts) with `10 px` bounded Voronoi gutter bleed, `_check_side_alignment()`, and `mirror_side=True`.
  - Watertight `mesh_repair="auto"` now uses **`direct`** collapse on already-watertight raw meshes (`raw_nm <= 16 and raw_fill >= 0.05`), preserving crisp fingers, claws, and fine silhouette detail.
- **MV-Adapter Low-Memory & Intel Arc XPU Fixes (`mv_views.py`, `server.py`)**:
  - Added streaming non-mmap `_load_custom_adapter_low_mem()` (loads `F32` tensors in `≤56 MB` chunks straight to `fp16` — fixes Windows `OSError: 1455` paging file errors).
  - Frees SDXL text encoders (~1.7 GB) before `init_custom_adapter()`, defaults `xpu < 14 GB` (Arc B580) to `512×512`, syncs per step for accurate elapsed/ETA logs, and fixes `left ↔ right` Blender handedness mapping.
  - Added `#mv-quality` (**`Fast 16 / Balanced 20 / Quality 28`**) and explicit **`#ai-repair-prompt`**.
- **Skeleton Blueprint Preview, Auto-3D Rig Guide & Pre-Rig Placement (`static/rig_preview.js`, `static/rig_guide.js`)**:
  - Live color-coded **2D SVG Blueprint Preview** card directly beneath **`Skeleton Preset`** for all 14 skeleton archetypes (visible even before generating a mesh!).
  - Selecting any preset automatically shows the interactive **3D Rig Guide** overlay, hides the old overlapping `SkeletonHelper`, pauses playback/spin, and lets you drag joints into place **before** running Auto-Rig (context-aware **`Apply Auto-Rig`** / **`Rig & Animate`** vs **`Apply & Re-Rig`** / **`Rig & Re-Animate`** + **`Done`**).
  - Added **6 built-in starter proportion presets** (`Chibi / Stylized`, `Chibi Cat / Tailed Mascot`, `Heroic Humanoid`, `Tall / Slim`, `Chunky / Dwarf`, `Wolf / Hound`).
- **14 New Procedural Animations & 1-Click CC0 Pack Browser (`animator.py`, `server.py`)**:
  - Added 14 zero-download built-in procedural clips: **`Zombie_Walk`**, **`Heavy_Attack`**, **`Block`**, **`Dodge_Roll`**, **`Crouch`**, **`Crouch_Walk`**, **`Sneak`**, **`Roar`**, **`Cast_Spell`**, **`Wave`**, **`Dance`**, **`Sit`**, **`Swim`**, **`Interact`** (plus `Core` / `All` quick-select buttons).
  - Added **`CC0 Library`** modal (`#anim-lib-modal`, `GET /api/anim-library`, `POST /api/anim-library/import`) backed by gitignored `anim_library/`: drag-and-drop Quaternius / KayKit / Mesh2Motion `.zip` packs (safe zip-slip extraction, keeps `.bin` sidecars) or single `.glb`/`.gltf`/`.fbx` clips (auto-selected on drop) for 1-click retargeting.
- **Unified `⚙ Settings, Defaults & Cache` Modal (`studio_config.py`), Engine Exports & Poly Budget**:
  - Manage `Weights` and `Saved Assets` folders, `Compute Device`, `Blender` path, defaults, disk-backed doctor cache (`.triposg_doctor_cache.json`), and safe cache cleanup (**`fp32 SDXL`**, **`bria-rmbg`**, **`.tmp`**).
  - **`Export Game Pack (.zip)`** engine profiles: **`Godot 4`** (`BoneMap_Humanoid.tres` + `-convcolonly`), **`Unity`** (`humanoid_map.json`), **`Unreal Engine 5`** (`import_settings.json` + `UCX_`), and **`Generic`** (now includes `metallic_atlas.png`).
  - Live **`Poly Budget`** badge in topbar (`Mobile` ≤4.5k / `PC` ≤12.5k / `Hero` >12.5k), standalone MIT [examples/comfyui_mv_hook.py](examples/comfyui_mv_hook.py), and **47** unit tests.

## What's New in v1.4.2

- **Halo-Free Voronoi Bleed & Clean Side Seams (`baker.py`)**:
  - Fixed `_prepare_ortho_bleed()` to seed outward Voronoi bleed from **3 px inside `fg_c`** (excluding bright desaturated halo pixels on white backdrops) and peel only the outer 3 px halo ring — completely eliminating silver-white side stripes down arms, legs, scarf, and boots on `Front + Back` models.
  - Added silhouette edge-distance masking (`out_mask_path` + `distanceTransform`) in `_build_seamless_blend_atlas()` so **side-facing 2D ink contour lines** (`raw_dot < 0.55`) get smoothly bridged via Telea (`inpaintRadius=12`) without blurring Front/Back facial details, scarf knit, or belt buckles.
  - Tightened Z-buffer occlusion bias (`0.065 → 0.038`) to prevent back-facing ear/limb tips from peeking onto the forehead or chest.
- **Commercial-Safe, Instant Offline Cutout in `worker.py`**:
  - When `bg_remove="auto"` receives an image without alpha, `worker.py` now runs our offline MIT `_extract_fg_mask()` first (`~0.03s`, zero download on white/neutral/chroma-key backdrops).
  - Explicitly pins `rembg.new_session("u2net")` when fallback is needed so newer `rembg` releases never silently download non-commercial `bria-rmbg-2.0.onnx` (`977 MB`).
- **Expanded Tests** — added `test_ortho_bleed_seeds_away_from_white_halo_and_writes_mask` and `test_worker_uses_offline_mask_before_mit_u2net` (**40** unit tests total).

## What's New in v1.4.1

- **MV-Adapter Quality, 12 GB VRAM & Speed Fixes (`mv_views.py`)**:
  - Removed `enable_attention_slicing()` — it overwrote MV-Adapter's custom cross-view attention processors and broke reference conditioning.
  - Added `variant="fp16"` (with fallback) and `low_cpu_mem_usage=True` (~6.5 GB SDXL base instead of ~13 GB `fp32`).
  - Pre-encodes prompts (`num_images_per_prompt=1`) and frees both SDXL text encoders (**`~1.7 GB` VRAM**) before moving the UNet to GPU.
  - Removed slow `enable_sequential_cpu_offload()` & `enable_tiling()` (which hung VAE decode on XPU); now frees the UNet (~8 GB VRAM) before decoding only the 3 needed views (`right`, `back`, `left`) 1 at a time from `output_type="latent"`.
  - Defaulted to `20` steps (`TRIPOSG_MV_STEPS` override) and `768×768` on `≥ 11 GB` GPUs (`TRIPOSG_MV_RES` override), reaching **`~2.4 steps/s`** on Intel Arc B580 during denoising, plus official `cross_attention_kwargs={"scale": 1.0}` and `pipe.vae.enable_slicing()`.
- **Server Stability & Cleanup (`server.py`)**:
  - Fixed `_get_doctor()` single-flight locking (`DOCTOR_LOCK` held across `subprocess.run`) to stop duplicate parallel `worker.py --mode doctor` processes from thrashing RAM/disk on startup.
  - Updated `_terminate_proc()` on Windows to run `taskkill /T /F /PID` so canceling or stopping never leaves orphaned `.venv` child processes consuming RAM.
- **Regression Guard** — added `test_low_ram_12gb_guardrails_present` (**38** unit tests total).

## What's New in v1.4.0

- **Guided Cross-Platform Setup Wizard (`setup_wizard.py`)** — pure-stdlib dark GUI (`tkinter`, with interactive `--cli` fallback for headless Linux) replacing raw batch/shell prompts. Auto-detects OS, RAM, free disk, **all GPUs** (`CUDA` + VRAM, `Intel Arc XPU`, `AMD ROCm`, `Apple Silicon MPS` + Rosetta check), Python 3.10–3.13, and Blender 4.2+/5.x (with `Locate…` & `Download`). Walks users through compute backend, SSD weights folder, saved assets folder, optional `MV-Adapter` (Apache-2.0), and shortcut creation, saving everything in `.triposg_studio_config.json`.
- **Seamless Windowless App Launcher (`launcher.py`)** — runs without a lingering terminal window (`pythonw.exe` Desktop `.lnk` on Windows, native **`~/Applications/TripoSG Studio.app`** on macOS, `.desktop` menu entry on Linux). Opens TripoSG Studio in a dedicated app-style browser window (`Chrome` / `Edge` / `Brave` `--app` mode) with a compact control bar (`Open Studio`, `Assets`, `Log`, `Stop & Quit`). Supports `--stop`, `--no-ui`, and `--console` on `start.bat`/`start.sh`.
- **Live Progress Bar, Streaming Logs & `Cancel` for `AI Repair Seams` / `AI Views`** — converted `/api/mv-views` to an async `JOB_STATE` job (`202 Accepted`) streaming SDXL download, MV-Adapter load, and per-step diffusion progress (`callback_on_step_end`) into `#job-drawer`, collapsing `tqdm` redraws cleanly, supporting **`Cancel`**, and chaining **`Re-Bake` (`Seamless Blend`)** smoothly (`start_progress=76`, never jumping backwards).
- **Real OS Folder & Download Filename Renaming** — renaming via top **`Model Name`** (`Enter`/blur) or card **`✎`** modal now updates `meta.json["name"]` **and** renames the folder on disk to a clean deduplicated slug (e.g., `first_cat_16k`, `_2` on collision), uses the slug for `Download GLB` / atlas filenames, guards active jobs & locked Explorer folders (`409`), and syncs URLs in-place without resetting the camera.
- **Expanded Tests** — added `test_setup_wizard_and_launcher_config_env` and `test_rename_model_folder_on_disk_and_collision` (**37** unit tests total).

## What's New in v1.3.1

- **Hotfix for `/api/mv-views` (`AI Repair Seams` / `AI Views`)** — fixed `BASE_DIR` → `HERE`, `_decode_data_url` → `_decode_data_url_to_png`, and ensured `mv_views.py` runs via `VENV_PY` with `cwd=HERE` and `_worker_env()` so it always uses the configured GPU/XPU/MPS virtualenv. Added AST regression test `test_server_no_undefined_mv_helpers` (**35** unit tests total).

## What's New in v1.3.0

- **One-Click `AI Repair Seams` (`#btn-ai-repair-seams`)** — added directly beside `Re-Bake` in the bottom `ITERATE SELECTED MODEL` section. Checks `/api/mv-status`: if optional `MV-Adapter` (Apache-2.0) is ready, it generates missing `Back`/`Left`/`Right` views, auto-switches **UV Projection** to `Seamless Blend (Smart UV)`, and immediately triggers `Re-Bake` when `raw_triposg.glb` exists (or opens the setup modal if unconfigured).
- **Saved Custom Bone Presets (`_rig_presets.json`)** — tune any skeleton's 5 **Joint Offset** sliders and dragged 3D **Rig Guide** dots (normalized 0–1), then click **`Save Preset`** (under `Skeleton Preset` or inside the live 3D `Rig Guide` bar). Saved configs appear in a **`Saved Custom Presets`** dropdown group, persist in `<STORAGE_DIR>/_rig_presets.json`, support deleting via `×`, and resolve cleanly across `Rig Guide`, `Generate`, `Re-Rig`, batch jobs, and clip syncing.
- **Saved Assets Folder Selector (`Folder`)** — click **`Folder`** in the `SAVED MODELS` header to choose any storage directory via the native OS folder picker (`Browse…`) or manual path input. Hot-switches live, reloads models and custom bone presets, and persists in gitignored `.triposg_studio_config.json` (overridden by `TRIPOSG_OUTPUT_DIR` when set).
- **Fixed Inline Model Renaming** — editing the top **`Model Name`** box and pressing `Enter` or clicking outside now saves immediately via `POST /api/rename`, updates the library card live, flushes pending edits before `Re-Bake`, and HTML-escapes model names in card markup.
- **Guided `?` Help System & Smart Inline Warnings** — added hover/focus **`?` tooltips** across controls, a topbar **`? Guide`** tabbed User Guide modal (`Quick Start`, `Seams & Textures`, `Rigging & Presets`, `Animations & Stage`, `Hardware & UniRig`), inline **`UniRig not configured`** warning + option label when `TRIPOSG_UNIRIG_CMD` is unset, and a **`Seamless Blend` side-view hint** when only Front/Back images are loaded.
- **Expanded Tests & Polish** — added `tests/test_studio_features.py` (**35** unit tests total covering config precedence, preset persistence/corrupt fallback, doctor capability flags, and undefined-helper regression), fixed `Edge Defringe ?` badge alignment, moved transient `.toast` notifications clear of toolbars and the Rig Guide HUD, and verified full Playwright E2E with `0` console/page errors.

## What's New in v1.2.3

- **Hardened Apple Silicon (M1–M4 / macOS `arm64` / PyTorch MPS) Support** — automatic `PYTORCH_ENABLE_MPS_FALLBACK=1` across `worker.py`, `mv_views.py`, `server.py`, and `start.sh`; chip brand & unified RAM reporting (`Apple M3 Max • 36 GB MPS`); `torch.mps` peak memory tracking; Rosetta `x86_64` warning & `CUR_BACKEND` MPS reinstall fix in `install.sh`; auto `512×512` resolution on `≤16 GB` Macs for optional `MV-Adapter`; `~/Applications/Blender*.app` discovery; and **5 new unit tests** (**31 total**).

## What's New in v1.2.2

- **Adaptive Watertight `Mesh Repair` (`baker.py`)** — automatically measures raw mesh `fill` ratio & `non_manifold` count in Blender and picks **`solid_full`** (`SOLIDIFY` + `VOXEL` + smooth, for hollow walls/buildings), **`solid_thin`** (for spoked carts/canopies), or **`vox_only`** (for solid characters/hands). Replaces the old `DISSOLVE` pass with **2-stage triangulated `COLLAPSE`**, hitting your exact `target_faces` with **`0` non-manifold edges**, **`0` boundary holes**, and up to **`3.8×` faster baking**.
- **`Seamless Blend (Smart UV)` Default (`uv_mode="blend"`)** — unwraps clean non-overlapping `Smart UV Project` islands, smoothly blends all available views (`Front`, `Back`, `Left`, `Right`, `Top`) using vertex normals + orthographic Z-buffer visibility checks, bridges narrow grazing side seams with Telea inpainting, and Voronoi-pads UV gutters. Also fixed quad-atlas roof/canopy UV projection without a `TOP` image.
- **Optional AI Multi-View Side Generator (`mv_views.py` — `AI Views`)** — click **`AI Views`** next to `Mask Preview` to synthesize missing `BACK` / `LEFT` / `RIGHT` views via optional **`MV-Adapter` (Apache-2.0)** (`TRIPOSG_MVADAPTER_DIR` or `git clone --depth 1 https://github.com/huanngzh/MV-Adapter.git mv_adapter` — **cross-GPU CUDA / Intel Arc XPU / AMD ROCm / MPS / CPU**, zero `nvdiffrast`, zero `cvcuda`, zero extra pip installs!) or a custom hook (`TRIPOSG_MV_CMD` for Era3D, ComfyUI, or user-supplied Zero123++ — note Zero123++ weights are `CC-BY-NC 4.0` and not bundled).
- **Smart Color-Aware `Edge Defringe`** — replaces blind `2 px` silhouette erosion with color-aware boundary defringing (default **`1 px`**) that keeps thin dark ink outlines, brackets, arrows, and chains intact while removing halo fringes and tiny enclosed pure-white gaps.
- **`Prop` Rig Safety & Live Status Badges** — opening unrigged props or clicking **`+ New`** now cleanly resets `Auto-Rig` / `Auto-Animate` to `OFF` (`Static / None`); live summary badges warn immediately (`! biped on prop`) on mismatches.
- **Fresh Install & Dual-GPU Fix** — added missing `omegaconf` & `tqdm` to `requirements.txt`; `install.bat` and `install.sh` now list all detected GPUs, prompt for backend (`CUDA` / `XPU` / `ROCm` / `CPU`), recommend **Intel Arc XPU** when paired with a `< 8 GB` NVIDIA GPU, and cleanly swap `torch` wheels when changing backends.
- **Expanded `tests/` Suite** — **31** stdlib `unittest` checks (masking, dark-outline defringe regression, watertight `Mesh Repair` & `Seamless Blend` contracts, `mv_views` strip slicing, gray-canvas prep & cross-GPU stub checks, Apple Silicon / MPS support checks, rig/anim & GLB axes) + Playwright E2E `smoke_ui.mjs`.

## What's New in v1.2.1

- **Explicit `[Create | Stage]` Mode Switcher** in the topbar so you can always jump cleanly between single-asset generation and multi-model assembly — no more morphing button or dead dimmed controls.
- **`+ New Model` & Global Drag-and-Drop:** start a fresh model anytime via `+ New` / `+ New Model` (exits Stage, resets all 7 concept slots, clears Rig Guide/heatmap, restores a valid `Asset Type`), or drop a Front image anywhere on the window.
- **`Stage Assembly` Asset Inspector:** clicking an exported combined `STAGE` GLB in the library shows a dedicated inspector banner (`Open in Stage` + `+ New Model`) instead of locking the single-model form. On boot/delete, the studio auto-selects the newest single model.
- **Always-Visible GPU VRAM Control** next to the hardware pill (`VRAM Free` / `Unload GPU` / `GPU Busy`).
- **Strict Stage Mode / Rig Guide Isolation:** prevents `Rig Guide` pointer/heatmap capture and `SkeletonHelper` (`Bones`) / `#rig-toolbar` from leaking into Stage Mode; clears Weight Heatmap cleanly on `pointerleave` / `pointerup`; keeps the entire Stage toolbar on one row at `1440px`.
- **In-App Styled Modals & Polish:** replaced blocking browser `prompt()`/`confirm()` with styled `Rename` and `Delete` modals (`Escape` closes any modal, popover, or Rig Guide); fixed `?b` / `1 clips` labels, `NORMAL F/B` badge spacing, `.card-sub` clipping in the library strip, and auto-hide for finished job drawers.
- **Expanded E2E Smoke Suite:** `tests/smoke_ui.mjs` now verifies topbar layout at `1920/1440/1280`, `VRAM Free`, `Mask Preview`, modals + `Escape`, `Stage Assembly` inspector, `+ New Model`, `Rig Guide` + heatmap, Stage isolation, Undo/Redo, and return to `Create`.

## What's New in v1.2.0

- **Live Cutout Mask Preview** modal (`Overlay` + `B&W Mask`) using the exact same `_extract_fg_mask()` pipeline as Blender baking, with live `Remove Interior Holes` toggle, `Edge Erosion (0–3 px)` slider, and per-slot tabs (`Front / Back / Left / Right / Top`).
- **Optional `TOP` View Slot (`2×3` Hex Atlas)** for roofs, crates, carts, and hollow props + selectable **Hole / Edge Fill** (`Voronoi Bleed` vs `Inpaint (Telea)`).
- **Upgraded Auto PBR (`Normal + Roughness + Metallic`)** separating dark neutral/cool metal hardware & rivets from warm matte wood/cloth/skin, plus internal atlas seam-fade and live **viewport channel switcher** (`PBR / Albedo / Normal / Roughness / Metallic`) and multi-tab **Atlas PNG** preview.
- **Rig Guide Weight Heatmap** — hover or drag any joint dot to inspect **exact baked vertex weights** on rigged meshes (or fast pre-rig capsule estimates on `Baked` / `Raw` meshes).
- **4 New FPS Hand Grip Clips** (`Grip_Pistol`, `Grip_Sword`, `Grip_Torch`, `Grip_TwoHanded`) + refined procedural `Attack` / `Hit` / `Death` arcs for quadrupeds, arachnids, winged humanoids, and serpents.
- **Stage / Assembly Mode Upgrades** — reloadable **`*.stage.json` Save / Load Scene**, **`GripSocket` Offset Presets** (`Sword Hilt`, `Torch`, `Pistol`, `Flask / Potion`), **`Ctrl+Z` / `Ctrl+Y` Undo / Redo** (for both Stage transforms and Rig Guide joint edits), automatic `Scene Name` reset after export, and inline library card **Rename (`✎`)**.
- **Automated `tests/` Suite** — 17 stdlib `unittest` checks covering white/chroma-key/neutral masking, white-bone regression, hole-fill, Auto PBR metal/wood separation, `2×3` hex atlas, rig presets, FPS grips, and optional local GLB bone/socket/axis verification.

---

## Core Features

### 1. Multi-View Input, Masking & 6 Visual Styles (`baker.py`)
- **4-View + Top Concept Slots** (`Front *`, `Back`, `Left`, `Right`, `Top`) with automatic back-view flip alignment, plus **Dual Tangent-Space Normal Maps** (`Normal Front`, `Normal Back`, watermark/corner-noise filtering, `Project` or `UV Tile` mode, `Strength 0–2×`).
- **Smart 4-Corner Backdrop Auto-Detection** — automatically handles transparent `RGBA`, clean `#FFFFFF`, neutral `#808080`, and chroma-key `#FF00FF` / `#00FF00` backgrounds, removing flat interior holes (spokes, arches, cages) while keeping shaded bright materials safe.
- **6 Visual Styles:**
  | Style | Shading & Filtering | Typical Defaults |
  |---|---|---|
  | `pbr_clean` | Smooth • Linear | 8,000 tris • 512 px |
  | `hd_sculpt` | Smooth • Linear | 16,000 tris • 1024 px |
  | `stylized` | Smooth • Matte boost | 6,000 tris • 512 px |
  | `lowpoly_flat` | Flat faceted • Linear | 3,500 tris • 512 px |
  | `ps1_retro` | Flat • RGB555 • Nearest | 2,500 tris • 256 px |
  | `pixel_3d` | Flat • 24-bit • Nearest | 4,000 tris • 256 px |
- **Asset Type Presets:** `Creature`, `Prop`, `Hand`, `Head`, `Modular`, `Raw Mesh` with **`Scale By`** (`Vertical Height`, `Longest Axis`, `Modular Grid Snap`), **`Pivot Origin`** (`Floor`, `Center`, `Grip / Handle`, `Wrist / Cuff`), **`UV Projection`** (**`Seamless Blend (Smart UV)`** default, `Front / Back`, `4-View`, `Box / Tri-Planar`), **`Mesh Repair`** (`Auto (Watertight)`, `Solidify`, `Voxel Remesh`, `Direct Collapse`), exact-count 2-stage triangulated decimation, and optional **`gltfpack`** compression.

![Live Cutout Mask Preview — hanging plant interior macramé holes](docs/screenshot_mask_preview.png)

### 2. Multi-Archetype Auto-Rigger & Draggable Rig Guide (`rigging.py`)
Writes `rigged.glb` alongside `model.glb` without modifying the original, preserves UVs & Nearest filtering, repairs unweighted verts, and records topology/weight stats in `meta.json`:

| Preset | Bones | Best For |
|---|---:|---|
| `biped` | 21 | Humans, mages, knights (Godot `SkeletonProfileHumanoid`) |
| `creature_tail` | 25 | Rat-men, lizardfolk, demons, catfolk |
| `humanoid_wings` | 27 | Angels, gargoyles, harpies, winged demons |
| `quadruped` | 21 | Wolves, horses, bears, boars, hounds |
| `avian` | 19 | Birds, wyverns, griffins |
| `arachnid` | 29 | Spiders, beetles, crabs |
| `serpent` | 10 | Snakes, worms, wyrms, tentacles |
| `hand_right` / `hand_left` | 19 | FPS rigged hands with vertical `GripSocket` & branch-isolated finger weights |
| `head_bust` | 5 | Talking heads / busts (`Neck`, `Head`, `Jaw`, `LeftEye`, `RightEye`) |
| `prop_sockets` | 3 | Weapons/items with `Root`, `GripSocket`, and `TipSocket` |
| `prop_hinge` | 2 | Chests, doors, hinged boxes (`Base` + `Lid`) |
| `prop_root` | 1 | Single-bone props & pickups |
| `prop` | 0 | Static skip |

- **Interactive 3D Rig Guide:** live-editable joint dots (drag to override `Bone.head`/`tail`, right-click dot to reset, **`Ctrl+Z` / `Ctrl+Y` Undo/Redo**), parametric offset sliders, **Save Preset** for reusable **`Saved Custom Presets`**, and **Weight Heatmap** toggle (`Weights`).
- **Optional CUDA Worker Hook (`TRIPOSG_UNIRIG_CMD`):** select `UniRig Worker (CUDA)` in `Rig Engine` to delegate rigging to an external script receiving `--input`, `--output`, `--preset` (shows an inline warning if unconfigured; use `Blender Auto (CPU)` on Intel Arc / Apple Silicon / CPU).

![Skeleton Blueprint Preview + 3D Rig Guide with Live Weight Heatmap](docs/screenshot_rig_heatmap.png)

### 3. Procedural Animation Baker & Retargeter (`animator.py`)
Exports multi-clip **`animated.glb`** (Blender slotted Actions + NLA tracks — **41 built-in procedural clips**):
- **Creatures & Combat:** `Idle`, `Walk`, `Run`, `Zombie_Walk`, `Attack`, `Heavy_Attack`, `Block`, `Dodge_Roll`, `Jump`, `Crouch`, `Crouch_Walk`, `Sneak`, `Roar`, `Cast_Spell`, `Wave`, `Dance`, `Sit`, `Swim`, `Interact`, `Hit`, `Death`, `Fly`, `Tail_Wag`, `Slither`, `Open`, `Float_Spin`
- **FPS Hands:** `Hand_Idle`, `Grip_Handle`, `Grip_Trigger`, `Grip_Pistol`, `Grip_Sword`, `Grip_Torch`, `Grip_TwoHanded`, `Fist`, `Open_Spread`, `Point`, `Pinch`
- **Head / Bust:** `Talk`, `Nod`, `Look_Around`, `Open_Wide`
- **1-Click CC0 Library (`anim_library/`) & External Retargeter** — open **`CC0 Library`** to drag-and-drop downloaded `.zip` packs (or single `.glb`/`.gltf`/`.fbx` clips) from **[Quaternius Vol. 1 & 2](https://quaternius.com/)**, **[KayKit Character Animations](https://kaylousberg.itch.io/kaykit-animations)**, or **[Mesh2Motion](https://github.com/Mesh2Motion/mesh2motion-assets)**, then click any clip to retarget onto your rig (strips `mixamorig:`/`ValveBiped.`/`def_` prefixes, supports in-place root lock).

![CC0 Animation Library (1-Click Drop)](docs/screenshot_anim_library.png)

### 4. Stage / Assembly Mode & Game-Engine Export (`exporter.py`)
- **Stage Mode:** spawn multiple library models, transform with Three.js **`TransformControls`** (`G`/`R`/`S` + snap), parent to bones/sockets (`GripSocket`, `TipSocket`, `RightHand`, `LeftHand`, `Head`, etc.), apply **`GripSocket` Offset Presets** (`Sword Hilt`, `Torch`, `Pistol`, `Flask / Potion`), arrange **FPS Dual Hands** with 70° viewmodel camera, scrub synchronized clips, **Save / Load `*.stage.json`**, **Undo / Redo (`Ctrl+Z`/`Ctrl+Y`)**, and export a combined **`Stage_Scene` GLB**.
- **Game Pack (`.zip`):** LOD0 / LOD1 / LOD2 + convex hull collider (`-convcolonly`) + PBR textures (`atlas`, `normal`, `roughness`, `metallic`) + engine profile helpers (**Godot 4** `BoneMap_Humanoid.tres`, **Unity** `humanoid_map.json`, **Unreal Engine 5** `import_settings.json` + `UCX_`, or **Generic**) + `manifest.json`.
- **Mirror `L ↔ R`:** creates a properly mirrored Left/Right copy (renaming bones & preserving rigs/animations).
- **Batch Queue:** sequential generation of up to 40 images with shared sidebar settings.
- **Library Management:** **`Folder`** assets directory selector, inline **`Model Name`** rename (`Enter` / blur) + card **Rename (`✎`)** and **Delete (`×`)** modals, `STAGE` / `ANIM` / `RIG` badges, `+ New Model` button, **`? Guide`** tabbed help modal, and `Atlas PNG` inspector (`Albedo / Normal / Roughness / Metallic`).

![Stage / Assembly Mode — multi-model animated cat bakery scene](docs/screenshot_stage.png)

### 5. Local Persistent Worker & Viewport
- **Warm GPU Worker** (`worker.py`) keeps TripoSG weights warm in `fp16` across runs with live progress, **`Cancel`**, and always-visible **`VRAM Free` / `Unload GPU` / `GPU Busy`** status.
- **5 Lighting Presets** (`Studio 3-Point`, `Outdoor Daylight`, `Flat Albedo`, `Dramatic Rim`, `Warm Key / Night`) + `Lights` popover (`Key Intensity`, `Light Orbit 0°–360°`, `Fill / Ambient`, `Backdrop`, `Grid`).
- **Single-Instance Server** with exclusive port binding on Windows and `--replace` graceful handoff.

---

## Hardware & OS Support

| Platform | GPU Backend | Status |
|---|---|---|
| Windows / Linux | **NVIDIA CUDA** (`cu124`, 8 GB+ VRAM) | Supported |
| Windows / Linux | **Intel Arc XPU** (e.g. B580 12 GB) | **Verified primary dev setup** |
| macOS (Apple Silicon M1–M4) | **MPS** (Metal + `PYTORCH_ENABLE_MPS_FALLBACK=1`) | Supported *(arm64 native, Rosetta detection, unified RAM reporting)* |
| Linux | **AMD ROCm** (`rocm6.2`) | Supported |
| Any OS | **CPU fallback** (`fp32`) | Supported (slow) |

**Prerequisites:**
1. **Python 3.10–3.13**
2. **Blender 4.2+ or 5.x** (headless baking, rigging, animation & LOD export — [blender.org](https://www.blender.org/download/))
3. ~**10 GB free disk** (prefer an SSD — override with `TRIPOSG_WEIGHTS_DIR`)

---

## Quick Start

### Windows
```bat
git clone https://github.com/cassieopeanuts/tripoSGGUI.git
cd tripoSGGUI
install.bat
```
This opens the **Setup Wizard** (auto-detects your GPU/RAM/Blender, lets you pick backend & SSD folders, and creates a **windowless Desktop shortcut** `TripoSG Studio`). Afterward, double-click the shortcut or run `start.bat` (`start.bat --console` for terminal logs).

### macOS / Linux
```bash
git clone https://github.com/cassieopeanuts/tripoSGGUI.git
cd tripoSGGUI
chmod +x install.sh start.sh
./install.sh
```
This opens the **Setup Wizard** (or run `./install.sh --cli` on headless machines). On macOS it creates **`~/Applications/TripoSG Studio.app`** (Spotlight/Launchpad/Finder), and on Linux a `.desktop` menu entry. Run `./start.sh` anytime (`./start.sh --console` for terminal logs, or `python launcher.py --stop` to stop). On Apple Silicon Macs, use a native `arm64` terminal (`arch -arm64 ./install.sh`) and install Blender via `brew install --cask blender`.

Open **`http://127.0.0.1:8765`** in your browser (launched automatically in app mode).

---

## Running Tests

```bash
python -m unittest discover -s tests -v
# Optional live UI E2E smoke check (Playwright):
node tests/smoke_ui.mjs http://127.0.0.1:8765
```
*(Set `TRIPOSG_OUTPUT_DIR` to additionally run the optional real-GLB bone/socket/axis integration checks.)*

---

## Prompting Best Results

See **[PROMPT_GUIDE.md](PROMPT_GUIDE.md)** for the **7 universal rules** and copy-paste templates for **Characters**, **FPS Hands (Left/Right)**, **Head / Bust**, **4-View + Top Hollow Props on chroma-key**, and **Tangent-Space Normal Maps**.

---

## Environment Variables (Optional)

| Variable | Default | Purpose |
|---|---|---|
| `TRIPOSG_WEIGHTS_DIR` | `./weights` *(or `.triposg_studio_config.json`)* | Store the ~8 GB TripoSG weights on an SSD |
| `TRIPOSG_OUTPUT_DIR` | `./output` *(or `.triposg_studio_config.json`)* | Override output directory for generated assets & `_rig_presets.json` |
| `TRIPOSG_DEVICE` | `auto` | Force `cuda`, `xpu`, `mps`, or `cpu` |
| `TRIPOSG_DTYPE` | `auto` | Force `fp16`, `bf16`, or `fp32` |
| `TRIPOSG_VENV_PYTHON` | `.venv` python | Use a custom Python virtualenv for server/inference |
| `BLENDER_BIN` | Auto-detected | Path to `blender` executable |
| `GLTFPACK_BIN` | `PATH` lookup | Optional path to `gltfpack` binary |
| `TRIPOSG_UNIRIG_CMD` | *(unset)* | Optional external CUDA neural auto-rigger command hook |
| `TRIPOSG_MVADAPTER_DIR` | `./mv_adapter` | Optional clone of Apache-2.0 `huanngzh/MV-Adapter` for **`AI Views`** |
| `TRIPOSG_MV_RES` | `768` *(512 <10 GB CUDA)* | Resolution for **`AI Views`** multi-view generation |
| `TRIPOSG_MV_CMD` | *(unset)* | Optional custom command hook for **`AI Views`** (Era3D, ComfyUI, etc.) |

---

## License

- **MIT License** — see [LICENSE](LICENSE) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
- Generated `.glb` meshes, rigs, and procedural animations are clean for commercial indie & studio games.
