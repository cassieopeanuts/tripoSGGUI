// Declarative (?) hover help tooltips & Beginner's Guide modal content for TripoSG Studio.

export const HELP_TIPS = {
  'model-name': {
    title: 'Model Name',
    text: 'Name of the asset. When an existing model is selected, press Enter (or click outside) to rename it immediately on disk.',
  },
  'btn-mv-views': {
    title: 'AI Views (Optional MV-Adapter)',
    text: 'Synthesizes consistent Back / Left / Right images from your Front image using optional Apache-2.0 MV-Adapter (works on CUDA, Intel Arc XPU, ROCm, MPS & CPU). Adding real side views eliminates blurred side seams.',
  },
  'btn-mask-preview': {
    title: 'Mask Preview',
    text: 'Inspect the exact foreground cutout before baking. Red = outer background, Magenta = interior flat hole removed (wheel spokes, arches, chain gaps). Adjust Defringe and Remove Interior Holes live.',
  },
  'asset-type': {
    title: 'Asset Type Preset',
    text: 'Configures smart defaults for triangles, scale mode, pivot origin, and Auto-Rig. Prop & Modular default to NO humanoid skeleton (Auto-Rig OFF).',
  },
  'visual-style': {
    title: 'Visual Style',
    text: 'Controls shading (Smooth vs Flat), texture filtering (Linear vs Nearest), roughness, and optional PS1 RGB555 color quantization.',
  },
  'target-faces': {
    title: 'Target Triangles',
    text: 'Exact triangle budget for the baked mesh. Our 2-stage collapse hits this exact number with 0 non-manifold edges and 0 holes.',
  },
  'tex-size': {
    title: 'Atlas Size',
    text: 'Resolution of the baked albedo / PBR texture atlas. Use 256 for retro PS1/pixel, 512 for balanced game assets, 1024 for hero models.',
  },
  'scale-mode': {
    title: 'Scale By',
    text: 'How the mesh is sized in meters: Vertical Height (characters/buildings), Longest Axis (weapons/hands), or Modular Grid Snap (tiles/walls).',
  },
  'uv-mode': {
    title: 'UV Projection',
    text: 'Seamless Blend (Smart UV) smoothly blends all loaded views with Z-buffer occlusion checks (recommended default). Front/Back & 4-View are fast planar splits; Box/Tri-Planar suits blocky props.',
  },
  'pivot-mode': {
    title: 'Pivot Origin',
    text: 'Where (0,0,0) sits on the exported GLB. Floor (Bottom) grounds characters & buildings at Y=0. Wrist / Cuff fits FPS hands. Grip / Handle suits weapons.',
  },
  'front-axis': {
    title: 'Front Axis',
    text: 'Rotates the raw TripoSG mesh so its front faces forward in your game engine. Use -Y (default) for Blender/Godot unless a mesh imported sideways.',
  },
  'bg-remove': {
    title: 'BG Remove',
    text: 'Auto (smart) skips rembg for transparent PNGs or clean solid backgrounds. Choose rembg (AI) for busy/photo backgrounds, or None (RGBA) if already cleanly cut out.',
  },
  'mesh-repair': {
    title: 'Mesh Repair (Watertight)',
    text: 'Auto measures raw shell thickness & non-manifold edges: thickens hollow buildings/walls (Solidify) and thin canopies/carts, or cleanly voxel-remeshes solid characters/hands so every model is hole-free.',
  },
  'hole-fill': {
    title: 'Hole / Edge Fill',
    text: 'How empty background pixels around the cutout are padded to prevent white/black texture bleeding. Voronoi Bleed is crisp & fast; Inpaint (Telea) produces smoother organic transitions.',
  },
  'mask-erode-px': {
    title: 'Edge Defringe (0–3 px)',
    text: 'Color-aware halo cleaner that peels ONLY bright/chroma-key fringe pixels along the silhouette edge — keeping dark ink outlines, brackets, arrows, and thin chains intact.',
  },
  'opt-remove-holes': {
    title: 'Remove Interior Holes',
    text: 'Removes flat enclosed background gaps (between wheel spokes, canopy arches, cages, chain links) while preserving shaded bright materials like ivory or bone.',
  },
  'opt-optimize': {
    title: 'gltfpack Optimize',
    text: 'Optional lossless/meshopt GLB compression (4–8× smaller files). Automatically skipped if gltfpack is not installed on PATH.',
  },
  'rig-preset': {
    title: 'Skeleton Preset & Custom Presets',
    text: 'Built-in multi-archetype rigs (Humanoid, +Tail, +Wings, Quadruped, Bird, Arachnid, Serpent, Hands, Head, Prop Sockets/Hinge). Save your tuned sliders + dragged Rig Guide dots as reusable custom presets!',
  },
  'rig-mode': {
    title: 'Rig Engine',
    text: 'Blender Auto (CPU) is the default cross-OS/cross-GPU engine (works on Intel Arc, AMD, Apple Silicon, NVIDIA & CPU). UniRig Worker (CUDA) is only an optional external hook via TRIPOSG_UNIRIG_CMD.',
  },
  'opt-rig-normalize': {
    title: 'Normalize before rigging',
    text: 'Grounds the mesh to Y=0 and welds duplicate verts before skinning so heat-map vertex weights bind cleanly with 0 unreferenced vertices.',
  },
  'btn-rebake': {
    title: 'Re-Bake (~4s)',
    text: 'Re-runs watertight Mesh Repair, UV projection & texture baking on the saved raw_triposg.glb without regenerating 3D geometry on the GPU.',
  },
  'btn-ai-repair-seams': {
    title: 'AI Repair Seams (1-Click)',
    text: 'Generates missing Back/Left/Right side views via optional MV-Adapter (Apache-2.0) and automatically Re-Bakes your model with Seamless Blend (Smart UV) for crisp 360° textures.',
  },
  'btn-mirror': {
    title: 'Mirror L ↔ R',
    text: 'Creates a mirrored opposite-hand/asset copy on disk, swapping Left/Right bone names and preserving rigs & animations.',
  },
  'btn-rig': {
    title: 'Apply Auto-Rig',
    text: 'Builds rigged.glb alongside model.glb using the active Skeleton Preset, Joint Offsets, and any dragged Rig Guide points.',
  },
  'btn-animate': {
    title: 'Bake Animations',
    text: 'Bakes selected procedural glTF clips (or retargeted external .glb/.fbx animations) into animated.glb.',
  },
  'btn-anim-lib': {
    title: 'CC0 Animation Library (1-Click Drop)',
    text: 'Drop downloaded Quaternius, KayKit, or Mesh2Motion .zip packs (or single .glb/.gltf/.fbx files) once into anim_library/. Click any clip to instantly attach it for retargeting onto your character!',
  },
  'gen-octree': {
    title: 'Octree Resolution (7–10)',
    text: 'Controls 3D SDF extraction detail. 8 (256³) is fast & light on RAM. 9 (512³, auto-selected on ≥10 GB VRAM / ≥24 GB unified Macs) uses dense_depth=8 like upstream TripoSG for crisper thin gaps & hands. 10 (1024³ experimental) creates huge meshes & heavy RAM spikes — rarely un-fuses full-body hands because the 512×512 input image is the limit.',
  },
  'btn-storage-dir': {
    title: 'Saved Assets Folder',
    text: 'Choose where generated models, rigs, animations, and custom bone presets are stored. Persists across restarts (unless overridden by TRIPOSG_OUTPUT_DIR).',
  },
  'btn-unload-gpu': {
    title: 'VRAM / Unload GPU',
    text: 'Shows whether TripoSG weights are warm in VRAM. Click to immediately free GPU memory before launching other GPU apps or AI Views.',
  },
  'btn-stage': {
    title: 'Stage / Assembly Mode',
    text: 'Assemble multiple saved models, attach weapons/items to sockets (GripSocket, RightHand, Head), preview FPS Dual Hands, save/load *.stage.json scenes, and export a combined GLB.',
  },
  'btn-batch': {
    title: 'Batch Queue',
    text: 'Drop up to 40 concept images and generate them sequentially using your current sidebar settings.',
  },
  'btn-export-pack': {
    title: 'Export Game Pack (.zip)',
    text: 'Exports LOD0 / LOD1 / LOD2 meshes + convex hull collider (-convcolonly) + textures + manifest.json ready for Godot / Unity / Unreal.',
  },
  'btn-rig-guide': {
    title: 'Interactive 3D Rig Guide',
    text: 'Preview and drag skeleton joint dots directly in 3D before rigging. Hover or drag any dot with Weights ON to inspect vertex influence heatmap. Right-click a dot to reset; Ctrl+Z/Y to undo/redo.',
  },
  'btn-rig-preset-save': {
    title: 'Save Custom Bone Preset',
    text: 'Saves the current Skeleton Preset, all 5 Joint Offset sliders, and every dragged Rig Guide dot position (normalized 0–1) into the Skeleton Preset dropdown for reuse on future characters.',
  },
  'btn-settings': {
    title: 'Settings, Defaults & Cache',
    text: 'Configure Weights & Saved Assets folders, Compute Device, Blender path, default style/tris/AI Views quality, and safely clean redundant fp32 SDXL, unused bria-rmbg, or .tmp caches.',
  },
  'ai-repair-prompt': {
    title: 'AI Repair Prompt',
    text: 'Short subject description passed to MV-Adapter when generating side/back views (avoids leaking model filenames like "cat 8k" into diffusion).',
  },
  'btn-ref-sheet': {
    title: '4-View Sheet (Nano Banana / Photoshop)',
    text: 'Exports a pixel-locked 2×2 orthographic sheet (FRONT/BACK/LEFT/RIGHT) straight from your 3D mesh. Repaint it in Nano Banana or Photoshop, drop it back in, and auto Re-Bake with zero silhouette mismatch!',
  },
  'btn-paint3d': {
    title: 'Direct 3D Seam Paint (Substance-style)',
    text: 'Orbit straight under arms or between legs and paint/soften/Alt-pick colors directly onto the 3D mesh in real time (zero UV jigsaw hunting!). Left-drag paints, Right-drag orbits, Middle-drag pans, Save 3D updates all GLBs in ~0.05s.',
  },
  'atlas-uv-wire-link': {
    title: 'Download UV Wireframe',
    text: 'Exports your Smart UV wireframe overlaid on the current baked atlas.png so you can upscale, polish, or soften seams in Nano Banana or Photoshop.',
  },
};

export const GUIDE_TABS = [
  {
    id: 'start',
    label: 'Quick Start',
    html: `
      <h3>1. Generate a Clean 3D Asset</h3>
      <ol>
        <li>Click <strong>+ New</strong> (or drag an image anywhere onto the window) to load a <strong>FRONT</strong> concept image.</li>
        <li>Pick an <strong>Asset Type</strong>: <em>Creature</em>, <em>Prop</em>, <em>Hand</em>, <em>Head</em>, <em>Modular</em>, or <em>Raw Mesh</em>. Props &amp; Modular automatically turn Auto-Rig <strong>OFF</strong>.</li>
        <li>Keep <strong>Mesh Repair = Auto (Watertight)</strong> and <strong>UV Projection = Seamless Blend (Smart UV)</strong> for hole-free meshes and smooth textures.</li>
        <li>Click <strong>Generate</strong>. Once built, iterate rapidly in ~4s with <strong>Re-Bake</strong>, <strong>Apply Auto-Rig</strong>, and <strong>Bake Animations</strong> without re-running the GPU!</li>
      </ol>
      <h3>2. Renaming &amp; Storage Folder</h3>
      <ul>
        <li>To rename the selected model: edit the <strong>Model Name</strong> box and press <strong>Enter</strong> (or click the <strong>✎</strong> pencil icon on any card in Saved Models).</li>
        <li>Click <strong>Folder</strong> in the Saved Models bar to store assets anywhere on an SSD. Your custom bone presets travel inside that same folder.</li>
      </ul>
    `,
  },
  {
    id: 'seams',
    label: 'Seams & Textures',
    html: `
      <h3>Eliminating Side Seams &amp; Stretching</h3>
      <ul>
        <li><strong>Best quality (30s):</strong> Add matching orthographic <strong>LEFT</strong> (and optionally <strong>RIGHT</strong>) images, then click <strong>Re-Bake</strong> with <strong>Seamless Blend (Smart UV)</strong>.</li>
        <li><strong>One-click AI fix:</strong> Click <strong>AI Repair Seams</strong> (next to <em>Re-Bake</em>). If optional <strong>MV-Adapter (Apache-2.0)</strong> is installed in <code>./mv_adapter</code>, it generates missing Back/Left/Right views on any GPU and automatically re-bakes.</li>
        <li><strong>Noisy cutouts or thin outlines?</strong> Open <strong>Mask Preview</strong>. Lower <strong>Edge Defringe</strong> to <code>0–1 px</code> to protect dark ink outlines, chains, and iron brackets. Use chroma-key (<code>#FF00FF</code> / <code>#00FF00</code>) for hollow props with bright white parts.</li>
        <li><strong>Flat roofs / crate tops:</strong> Drop an optional <strong>TOP</strong> view to switch to the <code>2×3</code> hex atlas.</li>
      </ul>
    `,
  },
  {
    id: 'rigging',
    label: 'Rigging & Presets',
    html: `
      <h3>Tuning &amp; Saving Custom Bone Configs</h3>
      <ol>
        <li>Open <strong>Rig Guide</strong> in the viewport toolbar to see live 3D joint dots (green tail, pink left, cyan right, yellow spine).</li>
        <li>Adjust <strong>Joint Offsets</strong> sliders for big proportions (e.g. chibi cats: lower Hip/Shoulder, widen Leg Span) and <strong>drag any dot</strong> directly on the mesh to fine-tune placement.</li>
        <li>Toggle <strong>Weights</strong> to preview the vertex influence heatmap while hovering or dragging any joint.</li>
        <li>Click <strong>Save</strong> next to <em>Skeleton Preset</em> (or inside the Rig Guide bar) to save your config as a reusable preset in the dropdown!</li>
        <li>Click <strong>Apply &amp; Re-Rig</strong> or <strong>Rig &amp; Re-Animate</strong> to bake it into <code>rigged.glb</code> / <code>animated.glb</code>.</li>
      </ol>
      <p><strong>Tip:</strong> For tailed characters (cats, lizards, demons), pick <strong>Humanoid + Tail (25b)</strong> instead of Biped (21b).</p>
    `,
  },
  {
    id: 'stage',
    label: 'Animations & Stage',
    html: `
      <h3>Stage / Assembly Mode</h3>
      <ul>
        <li>Switch between <strong>Create</strong> and <strong>Stage</strong> in the top bar anytime.</li>
        <li>In Stage Mode, click any card in Saved Models to <strong>ADD</strong> it to the scene.</li>
        <li>Use <strong>G / R / S</strong> to Move / Rotate / Scale, <strong>Ctrl+Z / Ctrl+Y</strong> for Undo / Redo, and <strong>Attach Parent + Socket</strong> to snap weapons or items to <code>GripSocket</code> / <code>RightHand</code> / <code>Head</code>.</li>
        <li>Save reloadable layouts with <strong>Save Scene (<code>*.stage.json</code>)</strong> or export a single combined <strong>Stage_Scene GLB</strong>.</li>
      </ul>
    `,
  },
  {
    id: 'hardware',
    label: 'Hardware & UniRig',
    html: `
      <h3>GPU Backends</h3>
      <ul>
        <li><strong>Intel Arc XPU (B580 / A770):</strong> Supported natively. Runs TripoSG + optional MV-Adapter via our zero-<code>nvdiffrast</code> cross-GPU shim.</li>
        <li><strong>NVIDIA CUDA:</strong> Recommended 8 GB+ VRAM (cards &lt;10 GB auto-use 512px for MV-Adapter).</li>
        <li><strong>Apple Silicon (M1–M4 MPS) / AMD ROCm / CPU:</strong> Supported natively with automatic fallbacks.</li>
      </ul>
      <h3>How UniRig Works</h3>
      <p><code>UniRig Worker (CUDA)</code> is <strong>not bundled</strong> — it is an optional external contributor hook controlled by the <code>TRIPOSG_UNIRIG_CMD</code> environment variable. On Intel Arc, macOS, AMD, CPU, or unconfigured PCs, always use <strong>Blender Auto (CPU)</strong> (fast, deterministic, ~4s, works with Rig Guide &amp; Saved Bone Presets).</p>
      <h3>VRAM Tip</h3>
      <p>The top bar shows live VRAM state (<code>VRAM Free</code> / <code>Unload GPU</code>). <strong>AI Repair Seams</strong> automatically unloads TripoSG before launching MV-Adapter so 12 GB GPUs never run out of memory.</p>
    `,
  },
];

let _tipEl = null;

function ensureTipEl() {
  if (_tipEl) return _tipEl;
  _tipEl = document.createElement('div');
  _tipEl.id = 'help-tooltip';
  _tipEl.className = 'help-tooltip hidden';
  document.body.appendChild(_tipEl);
  return _tipEl;
}

function showHelpTip(anchor, key) {
  const info = HELP_TIPS[key];
  if (!info) return;
  const el = ensureTipEl();
  el.innerHTML = `<div class="ht-title"></div><div class="ht-text"></div>`;
  el.querySelector('.ht-title').textContent = info.title;
  el.querySelector('.ht-text').textContent = info.text;
  el.classList.remove('hidden');

  const rect = anchor.getBoundingClientRect();
  const tw = Math.min(280, window.innerWidth - 20);
  el.style.maxWidth = `${tw}px`;
  // Measure after showing
  const er = el.getBoundingClientRect();
  let left = rect.right + 10;
  let top = rect.top - 6;
  if (left + er.width > window.innerWidth - 10) {
    left = Math.max(10, rect.left - er.width - 10);
  }
  if (top + er.height > window.innerHeight - 10) {
    top = Math.max(10, window.innerHeight - er.height - 10);
  }
  if (top < 10) top = 10;
  el.style.left = `${left}px`;
  el.style.top = `${top}px`;
}

function hideHelpTip() {
  if (_tipEl) _tipEl.classList.add('hidden');
}

export function attachHelpBadges() {
  document.querySelectorAll('[data-help-tip]').forEach((el) => {
    const key = el.dataset.helpTip;
    if (!HELP_TIPS[key]) return;
    if (el.dataset.helpBound) return;
    el.dataset.helpBound = '1';
    el.addEventListener('mouseenter', () => showHelpTip(el, key));
    el.addEventListener('mouseleave', hideHelpTip);
    el.addEventListener('focus', () => showHelpTip(el, key));
    el.addEventListener('blur', hideHelpTip);
  });
}

export function initGuideModal() {
  const modal = document.getElementById('guide-modal');
  const openBtn = document.getElementById('btn-guide');
  const closeBtn = document.getElementById('btn-close-guide');
  const tabsEl = document.getElementById('guide-tabs');
  const bodyEl = document.getElementById('guide-content');
  if (!modal || !tabsEl || !bodyEl) return;

  const renderTab = (id) => {
    const t = GUIDE_TABS.find((x) => x.id === id) || GUIDE_TABS[0];
    tabsEl.querySelectorAll('.seg-btn').forEach((b) => {
      b.classList.toggle('active', b.dataset.tab === t.id);
    });
    bodyEl.innerHTML = t.html;
  };

  tabsEl.innerHTML = GUIDE_TABS.map(
    (t, i) => `<button type="button" class="seg-btn${i === 0 ? ' active' : ''}" data-tab="${t.id}">${t.label}</button>`,
  ).join('');
  tabsEl.querySelectorAll('.seg-btn').forEach((b) => {
    b.addEventListener('click', () => renderTab(b.dataset.tab));
  });
  renderTab(GUIDE_TABS[0].id);

  openBtn?.addEventListener('click', () => modal.classList.remove('hidden'));
  closeBtn?.addEventListener('click', () => modal.classList.add('hidden'));
  modal.addEventListener('click', (e) => {
    if (e.target === modal) modal.classList.add('hidden');
  });
}
