# Third-Party Licenses & Notices

TripoSG Studio is MIT-licensed and strictly avoids non-commercial runtime weights/code (e.g., `briaai/RMBG-1.4` is **not** included).

| Component | License | Notes |
|---|---|---|
| **TripoSG Studio** (`server.py`, `baker.py`, `rigging.py`, `animator.py`, `worker.py`, `static/`) | MIT | Original GUI & pipeline code |
| **[VAST-AI-Research/TripoSG](https://github.com/VAST-AI-Research/TripoSG)** (`triposg/` & downloaded weights) | MIT | Vendored inference code (`triposg/LICENSE`); non-commercial `briarmbg.py` omitted |
| **[Three.js](https://threejs.org/)** (`static/vendor/three/`) | MIT | Bundled offline ESM viewport (`OrbitControls`, `GLTFLoader`, `SkeletonHelper`, `AnimationMixer`) |
| **[rembg](https://github.com/danielgatis/rembg)** | MIT | Optional AI background cutout fallback (clean `#FFFFFF` backgrounds skip `rembg` automatically) |
| **[Blender](https://www.blender.org/)** | GPLv3 (external subprocess) | User-installed external CLI invoked via `blender --background`; not bundled |
| **[Mesh2Motion Assets](https://github.com/Mesh2Motion/mesh2motion-assets)** *(optional)* | CC0 / MIT | Recommended external retargetable animation clips (not bundled) |
| **[Quaternius Universal Animation Library](https://quaternius.com/)** *(optional)* | CC0 | Recommended external humanoid animation packs Vol. 1 & 2 (not bundled; drop into `anim_library/`) |
| **[KayKit Character Animations](https://kaylousberg.itch.io/kaykit-animations)** *(optional)* | CC0 | Recommended external stylized character animation pack (not bundled; drop into `anim_library/`) |
| **[gltfpack](https://github.com/zeux/meshoptimizer)** *(optional)* | MIT | Optional meshopt GLB compression if available on `PATH` or `GLTFPACK_BIN` |
| **[huanngzh/MV-Adapter](https://github.com/huanngzh/MV-Adapter)** *(optional)* | Apache-2.0 | Optional user-cloned side-view generator (`./mv_adapter`, gitignored; not bundled) |
| **[SDXL Base 1.0](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0)** / **[sdxl-vae-fp16-fix](https://huggingface.co/madebyollin/sdxl-vae-fp16-fix)** *(optional)* | Open RAIL++-M / MIT | Downloaded into `.hf_cache` only if user runs optional **`AI Views`** (`mv_views.py`) |
