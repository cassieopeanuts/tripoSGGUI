import * as THREE from 'three';
import { OrbitControls } from '/vendor/three/controls/OrbitControls.js';
import { TransformControls } from '/vendor/three/controls/TransformControls.js';
import { GLTFLoader } from '/vendor/three/loaders/GLTFLoader.js';

const $ = (id) => document.getElementById(id);

const state = {
  models: [],
  selectedModel: null,
  frontDataUrl: null,
  backDataUrl: null,
  leftDataUrl: null,
  rightDataUrl: null,
  normalDataUrl: null,
  normal_backDataUrl: null,
  backCleared: false,
  leftCleared: false,
  rightCleared: false,
  normalCleared: false,
  normal_backCleared: false,
  meshView: 'baked', // 'baked' | 'rigged' | 'raw'
  lightMode: 'studio', // 'studio' | 'daylight' | 'albedo' | 'rim' | 'warm_night'
  keyScale: 1.0,
  fillScale: 1.0,
  lightAngle: 0,
  backdrop: 'dark', // 'dark' | 'gray' | 'light'
  showGrid: true,
  wireframe: false,
  autoSpin: true,
  preset: 'creature',
  pollTimer: null,
  currentRoot: null,
  jobRunning: false,
  workerWarm: false,
  gpuBaseLabel: '',
  poseMode: 'rest', // 'rest' | 'walk' | 'wave' | 'tail' | 'wings' | 'slither' | 'open'
  showSkeleton: false,
  skeletonHelper: null,
  showRigGuide: false,
  meshVerts: null, // array of {x, y, z} in Blender Z-up coords (Front=-Y, Left=+X, Up=+Z)
  jointOverrides: {}, // "Bone.head" | "Bone.tail" -> [u, v, w] normalized bbox coords
  rigBones: {}, // name -> { bone, restQuat, restPos, parentWorldInv, parentWorld }
  mixer: null,
  activeAction: null,
  gltfClips: [],
  animPlaying: true,
  animSpeed: 1.0,
  extAnimDataUrl: null,
  extAnimName: '',
  batchItems: [],
  batchTimer: null,
  stageMode: false,
  stageItems: [],
  selectedStageUid: null,
  stagePlaying: true,
  stageSpeed: 1.0,
  stageFpsCam: false,
  stageGizmoMode: 'translate',
  stageSnap: false,
  stageSeq: 1,
};

// ---------------- Three.js Viewport ----------------
const canvas = $('gl-canvas');
const wrap = $('viewport-wrap');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.08;

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(38, 1, 0.05, 100);
camera.position.set(1.8, 1.45, 2.8);

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.target.set(0, 0.85, 0);

const grid = new THREE.GridHelper(6, 12, 0x334155, 0x1a2233);
grid.position.y = 0;
scene.add(grid);

// Universal multi-source lighting rig
const lightRig = new THREE.Group();
const hemi = new THREE.HemisphereLight(0xcfe0ff, 0x26232b, 1.05);
const ambientLight = new THREE.AmbientLight(0xffffff, 0.1);
const key = new THREE.DirectionalLight(0xfff1dc, 1.65);
const fill = new THREE.DirectionalLight(0x88b4ff, 0.72);
const rim = new THREE.DirectionalLight(0xdbeafe, 0.95);
const pointLight = new THREE.PointLight(0xffa43b, 0.0, 10.0, 1.6);
lightRig.add(hemi, ambientLight, key, fill, rim, pointLight);
scene.add(lightRig);

const LIGHT_PRESETS = {
  studio: {
    hemiSky: 0xcfe0ff, hemiGnd: 0x26232b, hemiI: 1.05,
    ambColor: 0xffffff, ambI: 0.08,
    keyColor: 0xfff1dc, keyI: 1.65, keyPos: [2.8, 4.5, 3.6],
    fillColor: 0x88b4ff, fillI: 0.72, fillPos: [-3.2, 2.2, 1.8],
    rimColor: 0xdbeafe, rimI: 0.95, rimPos: [-0.6, 3.0, -3.5],
    ptColor: 0xffa43b, ptI: 0.0, ptPos: [1.1, 1.6, 1.4],
  },
  daylight: {
    hemiSky: 0xb7dcff, hemiGnd: 0x5c5346, hemiI: 1.25,
    ambColor: 0xe6f0ff, ambI: 0.15,
    keyColor: 0xfff6e0, keyI: 2.3, keyPos: [3.6, 5.2, 2.6],
    fillColor: 0x9ac4ff, fillI: 0.65, fillPos: [-3.0, 2.5, -1.5],
    rimColor: 0xffe8c2, rimI: 0.55, rimPos: [-1.2, 3.2, -3.2],
    ptColor: 0xffa43b, ptI: 0.0, ptPos: [1.1, 1.6, 1.4],
  },
  albedo: {
    hemiSky: 0xffffff, hemiGnd: 0xffffff, hemiI: 1.0,
    ambColor: 0xffffff, ambI: 1.55,
    keyColor: 0xffffff, keyI: 0.25, keyPos: [2.0, 3.5, 3.0],
    fillColor: 0xffffff, fillI: 0.2, fillPos: [-2.0, 2.0, -2.0],
    rimColor: 0xffffff, rimI: 0.0, rimPos: [0, 3, -3],
    ptColor: 0xffa43b, ptI: 0.0, ptPos: [1.1, 1.6, 1.4],
  },
  rim: {
    hemiSky: 0x5b6b88, hemiGnd: 0x10131c, hemiI: 0.45,
    ambColor: 0x181f30, ambI: 0.15,
    keyColor: 0xfff4e6, keyI: 0.85, keyPos: [2.5, 3.0, 2.8],
    fillColor: 0x4b74b8, fillI: 0.45, fillPos: [-3.0, 1.5, 1.5],
    rimColor: 0xe0f2fe, rimI: 2.6, rimPos: [-0.8, 3.4, -3.2],
    ptColor: 0xffa43b, ptI: 0.0, ptPos: [1.1, 1.6, 1.4],
  },
  warm_night: {
    hemiSky: 0x3b4d7a, hemiGnd: 0x12101a, hemiI: 0.42,
    ambColor: 0x161b2e, ambI: 0.35,
    keyColor: 0x5e7fc9, keyI: 0.65, keyPos: [-2.4, 3.5, -2.8],
    fillColor: 0x364f8a, fillI: 0.25, fillPos: [2.6, 1.8, -1.8],
    rimColor: 0x7aa2f7, rimI: 0.75, rimPos: [-1.8, 2.8, -2.6],
    ptColor: 0xffa033, ptI: 11.0, ptPos: [1.05, 1.55, 1.45],
  },
};

const modelGroup = new THREE.Group();
scene.add(modelGroup);

const rigGuideGroup = new THREE.Group();
rigGuideGroup.renderOrder = 1001;
rigGuideGroup.visible = false;
modelGroup.add(rigGuideGroup);

// Stage / Assembly Scene Group + Three.js r170 TransformControls
const stageGroup = new THREE.Group();
stageGroup.visible = false;
scene.add(stageGroup);

const transformControls = new TransformControls(camera, renderer.domElement);
transformControls.setSize(0.85);
const tcHelper = transformControls.getHelper();
tcHelper.visible = false;
scene.add(tcHelper);
let tcDragging = false;
transformControls.addEventListener('dragging-changed', (event) => {
  tcDragging = !!event.value;
  controls.enabled = !event.value;
});
transformControls.addEventListener('objectChange', () => {
  if (state.stageMode && state.selectedStageUid) {
    syncStageInspectorTransformOnly();
  }
});

const loader = new GLTFLoader();

function resizeViewport() {
  const w = Math.max(1, wrap.clientWidth);
  const h = Math.max(1, wrap.clientHeight);
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resizeViewport).observe(wrap);
resizeViewport();

function applyLighting() {
  const p = LIGHT_PRESETS[state.lightMode] || LIGHT_PRESETS.studio;
  const k = state.keyScale;
  const fl = state.fillScale;
  hemi.color.setHex(p.hemiSky);
  hemi.groundColor.setHex(p.hemiGnd);
  hemi.intensity = p.hemiI * fl;
  ambientLight.color.setHex(p.ambColor);
  ambientLight.intensity = p.ambI * fl;
  key.color.setHex(p.keyColor);
  key.intensity = p.keyI * k;
  key.position.set(...p.keyPos);
  fill.color.setHex(p.fillColor);
  fill.intensity = p.fillI * fl;
  fill.position.set(...p.fillPos);
  rim.color.setHex(p.rimColor);
  rim.intensity = p.rimI * k;
  rim.position.set(...p.rimPos);
  pointLight.color.setHex(p.ptColor);
  pointLight.intensity = p.ptI * k;
  pointLight.position.set(...p.ptPos);
  lightRig.rotation.y = (state.lightAngle * Math.PI) / 180;
  grid.visible = state.showGrid;

  if (state.backdrop === 'gray') {
    wrap.style.background = 'radial-gradient(circle at 50% 42%, #4b5563 0%, #272c36 78%)';
  } else if (state.backdrop === 'light') {
    wrap.style.background = 'radial-gradient(circle at 50% 42%, #e5e9f0 0%, #cbd5e1 80%)';
  } else if (state.lightMode === 'warm_night') {
    wrap.style.background = 'radial-gradient(circle at 55% 42%, #241913 0%, #070910 76%)';
  } else if (state.lightMode === 'daylight') {
    wrap.style.background = 'radial-gradient(circle at 50% 35%, #2b3f5e 0%, #101827 78%)';
  } else {
    wrap.style.background = 'radial-gradient(circle at 50% 42%, #181e2d 0%, #090b11 72%)';
  }

  const sel = $('light-preset');
  if (sel && sel.value !== state.lightMode) sel.value = state.lightMode;
  document.querySelectorAll('#backdrop-group .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.bg === state.backdrop);
  });
}
applyLighting();

function frameObject(obj) {
  const box = new THREE.Box3().setFromObject(obj);
  if (box.isEmpty()) return;
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const maxDim = Math.max(size.x, size.y, size.z, 0.2);
  const dist = maxDim * 1.95;
  controls.target.copy(center);
  camera.position.set(center.x + dist * 0.55, center.y + dist * 0.24, center.z + dist * 0.85);
  camera.near = Math.max(0.01, maxDim * 0.01);
  camera.far = Math.max(50, maxDim * 30);
  camera.updateProjectionMatrix();
  controls.update();
}

function setWireframe(on) {
  state.wireframe = on;
  $('btn-wireframe').classList.toggle('active', on);
  if (!state.currentRoot) return;
  state.currentRoot.traverse((child) => {
    if (child.isMesh && child.material) {
      const mats = Array.isArray(child.material) ? child.material : [child.material];
      mats.forEach((m) => { m.wireframe = on; });
    }
  });
}

function clearRigGuide() {
  guideHandles.length = 0;
  guideBones.length = 0;
  guideConnectors.length = 0;
  guideHitMeshes.length = 0;
  guideLineObjs.length = 0;
  guideDragHandle = null;
  guideHoverHandle = null;
  while (rigGuideGroup.children.length) {
    const ch = rigGuideGroup.children.pop();
    if (ch.geometry) ch.geometry.dispose();
    if (ch.material) {
      const mats = Array.isArray(ch.material) ? ch.material : [ch.material];
      mats.forEach((m) => m.dispose());
    }
  }
}

function clearViewportModel() {
  if (state.mixer) {
    state.mixer.stopAllAction();
    state.mixer = null;
  }
  state.activeAction = null;
  state.gltfClips = [];
  state.meshVerts = null;
  clearRigGuide();
  rigGuideGroup.visible = false;
  const animBar = $('anim-player');
  if (animBar) animBar.classList.add('hidden');
  const poseGrp = $('pose-mode-group');
  if (poseGrp) poseGrp.classList.remove('hidden');

  if (state.skeletonHelper) {
    scene.remove(state.skeletonHelper);
    if (state.skeletonHelper.geometry) state.skeletonHelper.geometry.dispose();
    if (state.skeletonHelper.material) {
      const hm = Array.isArray(state.skeletonHelper.material) ? state.skeletonHelper.material : [state.skeletonHelper.material];
      hm.forEach((m) => m.dispose());
    }
    state.skeletonHelper = null;
  }
  state.rigBones = {};
  const rigBar = $('rig-toolbar');
  if (rigBar) rigBar.classList.add('hidden');
  for (let i = modelGroup.children.length - 1; i >= 0; i--) {
    const child = modelGroup.children[i];
    if (child === rigGuideGroup) continue;
    modelGroup.remove(child);
    child.traverse((n) => {
      if (n.geometry) n.geometry.dispose();
      if (n.material) {
        const mats = Array.isArray(n.material) ? n.material : [n.material];
        mats.forEach((m) => {
          if (m.map) m.map.dispose();
          m.dispose();
        });
      }
    });
  }
  state.currentRoot = null;
}

function loadGlbUrl(url, isPs1 = false) {
  if (!url) {
    clearViewportModel();
    $('vp-empty').classList.remove('hidden');
    return;
  }
  $('vp-empty').classList.add('hidden');
  loader.load(
    url,
    (gltf) => {
      clearViewportModel();
      const root = gltf.scene;
      root.traverse((n) => {
        if (n.isMesh && n.material) {
          const mats = Array.isArray(n.material) ? n.material : [n.material];
          mats.forEach((m) => {
            m.wireframe = state.wireframe;
            if (isPs1 && m.map) {
              m.map.magFilter = THREE.NearestFilter;
              m.map.minFilter = THREE.NearestFilter;
              m.map.generateMipmaps = false;
              m.map.needsUpdate = true;
            }
          });
        }
      });
      // Center horizontally and seat min Y on grid
      const pre = new THREE.Box3().setFromObject(root);
      if (!pre.isEmpty()) {
        const c = pre.getCenter(new THREE.Vector3());
        root.position.x -= c.x;
        root.position.z -= c.z;
        root.position.y -= pre.min.y;
      }
      modelGroup.rotation.set(0, 0, 0);
      modelGroup.add(root);
      state.currentRoot = root;

      // Capture normalized mesh vertices (subsampled <= ~6000) in Blender Z-up coords for live Rig Guide
      modelGroup.updateMatrixWorld(true);
      state.meshVerts = extractMeshVerts(root);
      if (state.showRigGuide) updateRigGuide();

      // Capture rest pose for procedural rig preview & optional SkeletonHelper
      const bones = {};
      root.traverse((n) => {
        if (n.isBone) {
          const pWorld = new THREE.Quaternion();
          if (n.parent) n.parent.getWorldQuaternion(pWorld);
          bones[n.name] = {
            bone: n,
            restQuat: n.quaternion.clone(),
            restPos: n.position.clone(),
            parentWorld: pWorld,
            parentWorldInv: pWorld.clone().invert(),
          };
        }
      });
      state.rigBones = bones;
      const boneNames = Object.keys(bones);
      const rigBar = $('rig-toolbar');
      const poseGrp = $('pose-mode-group');
      const animBar = $('anim-player');
      const gltfClips = Array.isArray(gltf.animations) ? gltf.animations : [];

      if (boneNames.length > 0 || gltfClips.length > 0) {
        if (boneNames.length > 0) {
          const helper = new THREE.SkeletonHelper(root);
          helper.visible = state.showSkeleton;
          if (helper.material) {
            helper.material.depthTest = false;
            helper.material.transparent = true;
            helper.material.opacity = 0.9;
          }
          helper.renderOrder = 999;
          // SkeletonHelper binds matrix = root.matrixWorld directly, so attach it to scene (NOT modelGroup) to prevent double-transform drift!
          scene.add(helper);
          state.skeletonHelper = helper;
        }
        if (rigBar) rigBar.classList.remove('hidden');
        if (gltfClips.length > 0) {
          state.gltfClips = gltfClips;
          state.mixer = new THREE.AnimationMixer(root);
          const sel = $('anim-clip-select');
          if (sel) {
            sel.innerHTML = '';
            gltfClips.forEach((clip, idx) => {
              const opt = document.createElement('option');
              opt.value = String(idx);
              opt.textContent = clip.name || `Clip ${idx + 1}`;
              sel.appendChild(opt);
            });
          }
          playGltfClip(0);
          if (animBar) animBar.classList.remove('hidden');
          if (poseGrp) poseGrp.classList.add('hidden');
        } else {
          if (animBar) animBar.classList.add('hidden');
          if (poseGrp) poseGrp.classList.remove('hidden');
          const showPoseBtn = (pose, visible) => {
            const btn = document.querySelector(`#pose-mode-group [data-pose="${pose}"]`);
            if (btn) btn.classList.toggle('hidden', !visible);
            if (!visible && state.poseMode === pose) state.poseMode = 'rest';
          };
          showPoseBtn('walk', !!(bones.LeftUpperLeg || bones.FrontLeftLeg1 || bones.LeftLeg1A));
          showPoseBtn('wave', !!bones.RightUpperArm);
          showPoseBtn('tail', !!bones.Tail1);
          showPoseBtn('wings', !!bones.LeftWing1);
          showPoseBtn('slither', !!bones.Spine6);
          showPoseBtn('open', !!bones.Lid);
          document.querySelectorAll('#pose-mode-group .seg-btn').forEach((b) => {
            b.classList.toggle('active', b.dataset.pose === state.poseMode);
          });
        }
      } else {
        state.poseMode = 'rest';
        if (rigBar) rigBar.classList.add('hidden');
      }

      frameObject(modelGroup);
    },
    undefined,
    (err) => {
      console.error('GLTFLoader error:', err);
      toast('Failed to load GLB in 3D viewer', 'err');
    }
  );
}

// ---------------- Live 3D Rig Guide (matches rigging.py) ----------------
function extractMeshVerts(root, maxSamples = 6000) {
  let total = 0;
  root.traverse((n) => {
    if (n.isMesh && n.geometry?.attributes?.position) {
      total += n.geometry.attributes.position.count;
    }
  });
  if (!total) return [];
  const stride = Math.max(1, Math.floor(total / maxSamples));
  const out = [];
  const v = new THREE.Vector3();
  const invGrp = new THREE.Matrix4().copy(modelGroup.matrixWorld).invert();
  const m = new THREE.Matrix4();
  let seen = 0;
  root.traverse((n) => {
    if (!n.isMesh || !n.geometry?.attributes?.position) return;
    const pos = n.geometry.attributes.position;
    m.multiplyMatrices(invGrp, n.matrixWorld);
    for (let i = 0; i < pos.count; i++) {
      if (seen++ % stride !== 0) continue;
      v.fromBufferAttribute(pos, i).applyMatrix4(m);
      // Three.js Y-up, +Z front -> Blender Z-up, -Y front
      out.push({ x: v.x, y: -v.z, z: v.y });
    }
  });
  return out;
}

function getRigOffsets() {
  return {
    hip_offset: parseFloat($('rig-hip-offset')?.value) || 0,
    shoulder_offset: parseFloat($('rig-shoulder-offset')?.value) || 0,
    shoulder_scale: parseFloat($('rig-shoulder-scale')?.value) || 1,
    leg_scale: parseFloat($('rig-leg-scale')?.value) || 1,
    tail_pitch: parseFloat($('rig-tail-pitch')?.value) || 0,
  };
}

function computeSkeletonGuide(pts, preset, off) {
  if (!pts || !pts.length || preset === 'prop') return { segments: [], joints: [] };
  const hipOffset = Math.max(-0.15, Math.min(0.15, off.hip_offset || 0));
  const shOffset = Math.max(-0.15, Math.min(0.15, off.shoulder_offset || 0));
  const shScale = Math.max(0.65, Math.min(1.4, off.shoulder_scale || 1));
  const legScale = Math.max(0.65, Math.min(1.5, off.leg_scale || 1));
  const tailPitch = Math.max(-0.45, Math.min(0.45, off.tail_pitch || 0));

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, minZ = Infinity, maxZ = -Infinity;
  for (const p of pts) {
    if (p.x < minX) minX = p.x;
    if (p.x > maxX) maxX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.y > maxY) maxY = p.y;
    if (p.z < minZ) minZ = p.z;
    if (p.z > maxZ) maxZ = p.z;
  }
  const spanX = Math.max(1e-4, maxX - minX);
  const spanY = Math.max(1e-4, maxY - minY);
  const H = Math.max(1e-4, maxZ - minZ);
  const cx = 0.5 * (minX + maxX);
  const cy = 0.5 * (minY + maxY);

  const slicePts = (z0f, z1f) => {
    const z0 = minZ + z0f * H;
    const z1 = minZ + z1f * H;
    return pts.filter((p) => p.z >= z0 && p.z <= z1);
  };
  const median = (vals, def = 0) => {
    if (!vals.length) return def;
    const s = vals.slice().sort((a, b) => a - b);
    const mid = s.length >> 1;
    return s.length & 1 ? s[mid] : 0.5 * (s[mid - 1] + s[mid]);
  };
  const pct = (vals, p, def = 0) => {
    if (!vals.length) return def;
    const s = vals.slice().sort((a, b) => a - b);
    const idx = Math.max(0, Math.min(s.length - 1, Math.round((s.length - 1) * p)));
    return s[idx];
  };
  const avgY = (ps, def = 0) => (ps.length ? median(ps.map((p) => p.y), def) : def);
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const lerp = (a, b, t) => ({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t, z: a.z + (b.z - a.z) * t });

  const bones = [];
  const connectors = [];
  const bone = (name, a, b, grp) => {
    const head = { x: a.x, y: a.y, z: a.z };
    const tail = { x: b.x, y: b.y, z: b.z };
    bones.push({ name, head, tail, grp });
    return { head, tail };
  };
  const conn = (a, b, grp) => {
    connectors.push({ a, b, grp });
  };
  // Legacy alias used for visual-only connector lines
  const seg = (a, b, grp) => conn(a, b, grp);

  const fitTail = (start, count = 4) => {
    const tbY = start.y;
    const cands = pts.filter((p) => p.y > tbY + 0.03 * H && p.z >= minZ + 0.04 * H && p.z <= minZ + 0.65 * H && Math.abs(p.x - cx) <= 0.24 * spanX);
    const out = [start];
    if (cands.length >= 10 && Math.max(...cands.map((p) => p.y)) - tbY >= 0.14 * H) {
      const tSpan = Math.max(...cands.map((p) => p.y)) - tbY;
      for (let i = 1; i <= count; i++) {
        const y0 = tbY + tSpan * ((i - 1) / count);
        const y1 = tbY + tSpan * (i / count);
        const sp = cands.filter((p) => p.y >= y0 && p.y <= y1);
        const dz = tailPitch * H * (i / count);
        if (sp.length) {
          out.push({
            x: median(sp.map((p) => p.x), cx),
            y: median(sp.map((p) => p.y), y1),
            z: clamp(median(sp.map((p) => p.z), start.z) + dz, minZ + 0.02 * H, maxZ - 0.02 * H),
          });
        } else {
          out.push({ x: cx, y: y1, z: Math.max(minZ + 0.03 * H, start.z - 0.05 * i * H + dz) });
        }
      }
    } else {
      const tLen = Math.max(0.32 * H, maxY - tbY);
      for (let i = 1; i <= count; i++) {
        const f = i / count;
        out.push({ x: cx, y: tbY + tLen * f, z: clamp(start.z - 0.18 * H * f + tailPitch * H * f, minZ + 0.04 * H, maxZ - 0.04 * H) });
      }
    }
    return out;
  };

  const addWings = (parentPos, chestY, zAttach, spanScale = 1.0) => {
    for (const [side, pfx] of [[1, 'Left'], [-1, 'Right']]) {
      const wPts = pts.filter((p) => (p.x - cx) * side > 0.14 * spanX && p.y >= chestY - 0.02 * spanY && p.z >= minZ + 0.42 * H);
      const root = { x: cx + side * 0.07 * H, y: chestY + 0.05 * spanY, z: zAttach };
      let p1, p2, p3;
      if (wPts.length >= 12 && Math.max(...wPts.map((p) => Math.abs(p.x - cx))) > 0.30 * spanX) {
        const maxR = Math.max(...wPts.map((p) => Math.abs(p.x - cx)));
        const midP = wPts.filter((p) => { const r = Math.abs(p.x - cx); return r >= 0.30 * maxR && r <= 0.65 * maxR; });
        const tipP = wPts.filter((p) => Math.abs(p.x - cx) >= 0.72 * maxR);
        const mp = midP.length ? midP : wPts;
        const tp = tipP.length ? tipP : wPts;
        p1 = { x: cx + side * (0.28 * maxR), y: median(mp.map((p) => p.y), root.y + 0.06 * spanY), z: median(mp.map((p) => p.z), zAttach + 0.08 * H) };
        p2 = { x: cx + side * (0.64 * maxR), y: median(mp.map((p) => p.y), root.y + 0.12 * spanY), z: median(mp.map((p) => p.z), zAttach + 0.16 * H) };
        p3 = { x: cx + side * (0.95 * maxR), y: median(tp.map((p) => p.y), root.y + 0.16 * spanY), z: median(tp.map((p) => p.z), zAttach + 0.04 * H) };
      } else {
        const reach = Math.max(0.32 * H, 0.46 * spanX) * spanScale;
        p1 = { x: root.x + side * reach * 0.35, y: root.y + 0.08 * spanY, z: root.z + 0.08 * H };
        p2 = { x: root.x + side * reach * 0.72, y: root.y + 0.14 * spanY, z: root.z + 0.16 * H };
        p3 = { x: root.x + side * reach * 1.05, y: root.y + 0.18 * spanY, z: root.z + 0.02 * H };
      }
      conn(parentPos, root, 'extra');
      bone(`${pfx}Wing1`, root, p1, 'extra');
      bone(`${pfx}Wing2`, p1, p2, 'extra');
      bone(`${pfx}Wing3`, p2, p3, 'extra');
    }
  };

  if (preset === 'biped' || preset === 'creature_tail' || preset === 'humanoid_wings') {
    const bandW = (zf, half = 0.02) => {
      const bps = slicePts(Math.max(0, zf - half), Math.min(1, zf + half));
      if (bps.length < 4) return null;
      const xs = bps.map((p) => p.x);
      return pct(xs, 0.97, 0) - pct(xs, 0.03, 0);
    };
    const wCurve = {};
    for (let k = 4; k <= 96; k += 2) wCurve[k] = bandW(k / 100);
    let headWs = [];
    for (let k = 86; k <= 94; k += 2) if (wCurve[k] !== null) headWs.push(wCurve[k]);
    if (!headWs.length) for (let k = 78; k <= 84; k += 2) if (wCurve[k] !== null) headWs.push(wCurve[k]);
    const headW = headWs.length ? median(headWs, 0.14 * H) : 0.14 * H;
    const shThresh = Math.max(0.27 * H, 1.35 * headW);
    let zShFrac = 0.785;
    for (let k = 84; k >= 56; k -= 2) {
      if (wCurve[k] !== null && wCurve[k - 4] !== null && wCurve[k] >= shThresh && wCurve[k - 4] >= 0.27 * H) {
        zShFrac = k / 100;
        break;
      }
    }
    const bodyFrac = clamp(zShFrac / 0.785, 0.74, 1.0);
    let zHips = minZ + (0.51 * bodyFrac + hipOffset) * H;
    let zSpine = minZ + (0.60 * bodyFrac + hipOffset * 0.65 + shOffset * 0.35) * H;
    let zChest = minZ + (0.70 * bodyFrac + hipOffset * 0.25 + shOffset * 0.75) * H;
    let zSh = minZ + (0.785 * bodyFrac + shOffset) * H;
    let zNeck = minZ + (0.83 * bodyFrac + shOffset * 0.85) * H;
    let zHeadBase = minZ + (0.865 * bodyFrac + shOffset * 0.75) * H;
    const zHeadTop = Math.max(minZ + 0.50 * H, minZ + 0.98 * H);
    zHeadBase = clamp(zHeadBase, minZ + 0.42 * H, zHeadTop - 0.04 * H);
    zNeck = clamp(zNeck, minZ + 0.36 * H, zHeadBase - 0.015 * H);
    zChest = clamp(zChest, minZ + 0.28 * H, zNeck - 0.03 * H);
    zSh = clamp(zSh, zChest + 0.02 * H, zNeck - 0.005 * H);
    zSpine = clamp(zSpine, minZ + 0.23 * H, zChest - 0.025 * H);
    zHips = clamp(zHips, minZ + 0.18 * H, zSpine - 0.025 * H);

    const zfHips = (zHips - minZ) / H;
    const zfSpine = (zSpine - minZ) / H;
    const zfChest = (zChest - minZ) / H;
    const zfSh = (zSh - minZ) / H;
    const zfNeck = (zNeck - minZ) / H;
    const zfHB = (zHeadBase - minZ) / H;

    const hipsY = avgY(slicePts(Math.max(0.05, zfHips - 0.05), Math.min(0.95, zfHips + 0.05)).filter((p) => Math.abs(p.x - cx) <= 0.25 * spanX), 0);
    const spineY = avgY(slicePts(Math.max(0.05, zfSpine - 0.04), Math.min(0.95, zfSpine + 0.04)).filter((p) => Math.abs(p.x - cx) <= 0.25 * spanX), hipsY);
    const chestY = avgY(slicePts(Math.max(0.05, zfChest - 0.04), Math.min(0.95, zfSh + 0.03)).filter((p) => Math.abs(p.x - cx) <= 0.22 * spanX), spineY);
    const neckY = avgY(slicePts(Math.max(0.10, zfNeck - 0.03), Math.min(0.98, zfNeck + 0.03)).filter((p) => Math.abs(p.x - cx) <= 0.20 * spanX), chestY);
    const headY = avgY(slicePts(Math.max(0.15, zfHB), 0.96).filter((p) => Math.abs(p.x - cx) <= 0.25 * spanX), neckY);

    const pHips = { x: cx, y: hipsY, z: zHips };
    const pSpine = { x: cx, y: spineY, z: zSpine };
    const pChest = { x: cx, y: chestY, z: zChest };
    const pNeck = { x: cx, y: neckY, z: zNeck };
    const pHB = { x: cx, y: headY, z: zHeadBase };
    const pHT = { x: cx, y: headY, z: zHeadTop };
    bone('Hips', pHips, pSpine, 'spine');
    bone('Spine', pSpine, pChest, 'spine');
    bone('Chest', pChest, pNeck, 'spine');
    bone('Neck', pNeck, pHB, 'spine');
    bone('Head', pHB, pHT, 'spine');

    const shCore = slicePts(Math.max(0.05, zfChest), Math.min(0.98, zfSh + 0.02)).filter((p) => Math.abs(p.x - cx) <= 0.26 * spanX);
    const coreW = Math.max(0.08 * H, pct(shCore.map((p) => p.x), 0.90, cx + 0.1) - pct(shCore.map((p) => p.x), 0.10, cx - 0.1));
    const shLX = pct(shCore.filter((p) => p.x > cx).map((p) => p.x), 0.78, cx + 0.14 * H);
    const shRX = pct(shCore.filter((p) => p.x < cx).map((p) => p.x), 0.22, cx - 0.14 * H);
    const shHalfW = clamp(0.5 * (shLX - shRX) * shScale, 0.075 * H, 0.28 * H);

    const armBand = slicePts(Math.max(0.08, zfSh - 0.38 * bodyFrac), Math.min(0.98, zfSh + 0.08));
    for (const [side, grp, pfx] of [[1, 'left', 'Left'], [-1, 'right', 'Right']]) {
      const sPts = armBand.filter((p) => (p.x - cx) * side > Math.max(shHalfW * 0.85, 0.16 * spanX));
      const pSh = { x: cx + side * shHalfW * 0.42, y: chestY, z: zSh + 0.01 * H };
      const pUa = { x: cx + side * shHalfW, y: chestY, z: zSh };
      let pHa;
      if (sPts.length >= 6) {
        const ranked = sPts.slice().sort((a, b) => Math.abs(b.x - cx) - Math.abs(a.x - cx));
        const tip = ranked.slice(0, Math.max(4, Math.floor(ranked.length / 6)));
        const hx = cx + side * clamp(Math.abs(median(tip.map((p) => p.x), pUa.x + side * 0.20 * H) - cx) * 0.94, shHalfW + 0.08 * H, 0.47 * spanX);
        const hy = median(tip.map((p) => p.y), chestY);
        const hz = clamp(median(tip.map((p) => p.z), zSh - 0.22 * H), minZ + 0.24 * H, zSh + 0.06 * H);
        pHa = { x: hx, y: hy, z: hz };
      } else {
        pHa = { x: cx + side * Math.min(0.42 * spanX, shHalfW + 0.22 * H), y: chestY, z: zSh - 0.23 * H };
      }
      const pEl = lerp(pUa, pHa, 0.5);
      const en = sPts.filter((p) => Math.abs(p.x - pEl.x) <= 0.08 * spanX && Math.abs(p.z - pEl.z) <= 0.10 * H);
      if (en.length) {
        pEl.y = median(en.map((p) => p.y), pEl.y);
        pEl.z = clamp(median(en.map((p) => p.z), pEl.z), minZ + 0.20 * H, zSh + 0.08 * H);
      }
      pEl.y += 0.012 * H;
      const dx = pHa.x - pEl.x, dy = pHa.y - pEl.y, dz = pHa.z - pEl.z;
      const dl = Math.hypot(dx, dy, dz) || 1;
      const pHt = { x: pHa.x + (dx / dl) * 0.06 * H, y: pHa.y + (dy / dl) * 0.06 * H, z: pHa.z + (dz / dl) * 0.06 * H };
      conn(pChest, pSh, grp);
      bone(`${pfx}Shoulder`, pSh, pUa, grp);
      bone(`${pfx}UpperArm`, pUa, pEl, grp);
      bone(`${pfx}LowerArm`, pEl, pHa, grp);
      bone(`${pfx}Hand`, pHa, pHt, grp);
    }

    const legBand = slicePts(0.04, Math.max(0.18, zfHips - 0.03));
    const ankBand = slicePts(0.02, 0.14);
    const zKnee = clamp(minZ + (0.265 * bodyFrac + hipOffset * 0.45) * H, minZ + 0.12 * H, zHips - 0.08 * H);
    const zfKnee = (zKnee - minZ) / H;
    for (const [side, grp, pfx] of [[1, 'left', 'Left'], [-1, 'right', 'Right']]) {
      const lPts = legBand.filter((p) => (p.x - cx) * side > 0.01 * spanX);
      const fPts = ankBand.filter((p) => (p.x - cx) * side > 0.01 * spanX);
      const baseDx = clamp(0.24 * coreW, 0.05 * H, 0.11 * H);
      const hipX = cx + side * clamp(baseDx * legScale, 0.025 * H, 0.18 * H);
      let kneeX = hipX, kneeY = hipsY;
      if (lPts.length >= 6) {
        const kb = lPts.filter((p) => p.z >= minZ + Math.max(0.08, zfKnee - 0.055) * H && p.z <= minZ + Math.min(0.60, zfKnee + 0.055) * H);
        const rk = kb.length ? median(kb.map((p) => p.x), hipX) : hipX;
        kneeX = cx + side * clamp(Math.max(0.045 * H, Math.abs(rk - cx) * 0.72) * legScale, 0.025 * H, 0.22 * H);
        kneeY = avgY(kb, hipsY);
      }
      kneeY -= 0.012 * H;
      let footX = kneeX, footY = kneeY, toeY = kneeY - 0.08 * H;
      if (fPts.length >= 4) {
        const rf = median(fPts.map((p) => p.x), kneeX);
        footX = cx + side * clamp(Math.max(0.05 * H, Math.abs(rf - cx) * 0.80) * legScale, 0.025 * H, 0.24 * H);
        footY = avgY(fPts, kneeY);
        toeY = Math.min(pct(fPts.map((p) => p.y), 0.08, footY - 0.08 * H), footY - 0.05 * H);
      }
      const pHp = { x: hipX, y: hipsY, z: zHips - 0.02 * H };
      const pKn = { x: kneeX, y: kneeY, z: zKnee };
      const pAk = { x: footX, y: footY, z: minZ + 0.06 * H };
      const pTo = { x: footX, y: toeY, z: minZ + 0.02 * H };
      const pTt = { x: footX, y: toeY - 0.04 * H, z: minZ + 0.015 * H };
      conn(pHips, pHp, grp);
      bone(`${pfx}UpperLeg`, pHp, pKn, grp);
      bone(`${pfx}LowerLeg`, pKn, pAk, grp);
      bone(`${pfx}Foot`, pAk, pTo, grp);
      bone(`${pfx}Toes`, pTo, pTt, grp);
    }

    if (preset === 'creature_tail') {
      const tm = slicePts(0.35, 0.58).filter((p) => Math.abs(p.x - cx) <= 0.22 * spanX);
      const tbY = tm.length ? pct(tm.map((p) => p.y), 0.88, maxY * 0.5) : maxY * 0.5;
      const tp = fitTail({ x: cx, y: tbY, z: zHips - 0.01 * H }, 4);
      conn(pHips, tp[0], 'extra');
      for (let i = 0; i < 4; i++) bone(`Tail${i + 1}`, tp[i], tp[i + 1], 'extra');
    }
    if (preset === 'humanoid_wings') {
      addWings(pChest, chestY, zChest + 0.04 * H, 1.0);
    }
  } else if (preset === 'quadruped') {
    const zT = clamp(minZ + (0.56 + hipOffset) * H, minZ + 0.30 * H, minZ + 0.78 * H);
    const yR = minY + 0.70 * spanY, yM = minY + 0.50 * spanY, yF = minY + 0.30 * spanY;
    const yN = minY + 0.16 * spanY, yH = minY + 0.06 * spanY;
    const zH = Math.min(maxZ - 0.05 * H, zT + 0.22 * H);
    const pHp = { x: cx, y: yR, z: zT };
    const pSp = { x: cx, y: yM, z: zT + 0.02 * H };
    const pCh = { x: cx, y: yF, z: zT + 0.03 * H };
    const pNk = { x: cx, y: yN, z: zT + 0.12 * H };
    const pHd = { x: cx, y: yH, z: zH };
    const pHt = { x: cx, y: minY + 0.01 * spanY, z: zH - 0.02 * H };
    bone('Hips', pHp, pSp, 'spine'); bone('Spine', pSp, pCh, 'spine'); bone('Chest', pCh, pNk, 'spine'); bone('Neck', pNk, pHd, 'spine'); bone('Head', pHd, pHt, 'spine');
    for (const [side, grp, pfx] of [[1, 'left', 'Left'], [-1, 'right', 'Right']]) {
      for (const isFront of [true, false]) {
        const lb = pts.filter((p) => (p.x - cx) * side > 0.01 * spanX && (isFront ? p.y < cy : p.y >= cy) && p.z <= zT + 0.02 * H);
        const defX = cx + side * Math.min(0.32 * spanX, 0.14 * H * legScale);
        const defY = isFront ? yF : yR;
        const lx = lb.length >= 6 ? cx + side * clamp(Math.abs(median(lb.map((p) => p.x), defX) - cx) * legScale, 0.04 * spanX, 0.45 * spanX) : defX;
        const ly = lb.length >= 6 ? median(lb.map((p) => p.y), defY) : defY;
        const l0 = { x: lx, y: ly, z: zT - 0.03 * H };
        const l1 = { x: lx, y: ly + (isFront ? 0.02 : -0.02) * spanY, z: minZ + 0.30 * H };
        const l2 = { x: lx, y: ly, z: minZ + 0.06 * H };
        const l3 = { x: lx, y: ly - 0.06 * spanY, z: minZ + 0.015 * H };
        const lpfx = `${isFront ? 'Front' : 'Back'}${pfx}Leg`;
        conn(isFront ? pCh : pHp, l0, grp); bone(`${lpfx}1`, l0, l1, grp); bone(`${lpfx}2`, l1, l2, grp); bone(`${lpfx}3`, l2, l3, grp);
      }
    }
    const tp = fitTail(pHp, 4);
    for (let i = 0; i < 4; i++) bone(`Tail${i + 1}`, tp[i], tp[i + 1], 'extra');
  } else if (preset === 'avian') {
    const zH = clamp(minZ + (0.42 + hipOffset) * H, minZ + 0.25 * H, minZ + 0.65 * H);
    const pHp = { x: cx, y: cy + 0.06 * spanY, z: zH };
    const pSp = { x: cx, y: cy, z: zH + 0.14 * H };
    const pCh = { x: cx, y: cy - 0.08 * spanY, z: minZ + 0.66 * H };
    const pNk = { x: cx, y: cy - 0.14 * spanY, z: minZ + 0.80 * H };
    const pHd = { x: cx, y: cy - 0.20 * spanY, z: minZ + 0.90 * H };
    const pHt = { x: cx, y: cy - 0.28 * spanY, z: minZ + 0.96 * H };
    bone('Hips', pHp, pSp, 'spine'); bone('Spine', pSp, pCh, 'spine'); bone('Chest', pCh, pNk, 'spine'); bone('Neck', pNk, pHd, 'spine'); bone('Head', pHd, pHt, 'spine');
    for (const [side, grp, pfx] of [[1, 'left', 'Left'], [-1, 'right', 'Right']]) {
      const hx = cx + side * Math.min(0.24 * spanX, 0.09 * H * legScale);
      const l0 = { x: hx, y: cy + 0.04 * spanY, z: zH };
      const l1 = { x: hx, y: cy + 0.02 * spanY, z: minZ + 0.20 * H };
      const l2 = { x: hx, y: cy - 0.02 * spanY, z: minZ + 0.03 * H };
      const l3 = { x: hx, y: cy - 0.10 * spanY, z: minZ + 0.015 * H };
      conn(pHp, l0, grp); bone(`${pfx}UpperLeg`, l0, l1, grp); bone(`${pfx}LowerLeg`, l1, l2, grp); bone(`${pfx}Foot`, l2, l3, grp);
    }
    addWings(pCh, cy, minZ + 0.68 * H, 1.15);
    const tp = fitTail({ x: cx, y: cy + 0.08 * spanY, z: zH }, 2);
    conn(pHp, tp[0], 'extra'); bone('Tail1', tp[0], tp[1], 'extra'); bone('Tail2', tp[1], tp[2], 'extra');
  } else if (preset === 'arachnid') {
    const zB = clamp(minZ + (0.45 + hipOffset) * H, minZ + 0.22 * H, minZ + 0.72 * H);
    const pHp = { x: cx, y: cy + 0.04 * spanY, z: zB };
    const pCh = { x: cx, y: cy - 0.12 * spanY, z: zB };
    const pHd = { x: cx, y: cy - 0.26 * spanY, z: zB };
    const pHt = { x: cx, y: minY + 0.04 * spanY, z: zB - 0.03 * H };
    bone('Hips', pHp, pCh, 'spine'); bone('Chest', pCh, pHd, 'spine'); bone('Head', pHd, pHt, 'spine');
    const a1 = { x: cx, y: cy + 0.06 * spanY, z: zB };
    const a2 = { x: cx, y: cy + 0.28 * spanY, z: zB + 0.06 * H + tailPitch * 0.2 * H };
    const a3 = { x: cx, y: maxY - 0.04 * spanY, z: zB + 0.04 * H + tailPitch * 0.35 * H };
    conn(pHp, a1, 'extra'); bone('Abdomen1', a1, a2, 'extra'); bone('Abdomen2', a2, a3, 'extra');
    for (const [side, grp, pfx] of [[1, 'left', 'Left'], [-1, 'right', 'Right']]) {
      [0.24, 0.40, 0.56, 0.72].forEach((yf, idx) => {
        const yB = minY + yf * spanY;
        const yT = minY + (yf + (yf - 0.48) * 0.55) * spanY;
        const r0 = { x: cx + side * 0.10 * spanX, y: yB, z: zB - 0.02 * H };
        const r1 = { x: cx + side * 0.32 * spanX * legScale, y: 0.5 * (yB + yT), z: Math.min(maxZ - 0.02 * H, zB + 0.22 * H) };
        const r2 = { x: cx + side * 0.46 * spanX, y: yT, z: minZ + 0.16 * H };
        const r3 = { x: cx + side * 0.50 * spanX, y: yT, z: minZ + 0.015 * H };
        conn(idx < 2 ? pCh : pHp, r0, grp); bone(`${pfx}Leg${idx + 1}A`, r0, r1, grp); bone(`${pfx}Leg${idx + 1}B`, r1, r2, grp); bone(`${pfx}Leg${idx + 1}C`, r2, r3, grp);
      });
    }
  } else if (preset === 'serpent') {
    const spans = [[spanX, 'x', minX], [spanY, 'y', minY], [H, 'z', minZ]].sort((a, b) => b[0] - a[0]);
    const [lSpan, ax, aMin] = spans[0];
    const knots = [];
    for (let i = 0; i <= 10; i++) {
      const val = aMin + (lSpan * i) / 10;
      const hw = (lSpan / 10) * 0.65;
      const b = pts.filter((p) => Math.abs(p[ax] - val) <= hw);
      if (b.length) knots.push({ x: median(b.map((p) => p.x), cx), y: median(b.map((p) => p.y), cy), z: median(b.map((p) => p.z), minZ + 0.5 * H) });
      else { const v = { x: cx, y: cy, z: minZ + 0.5 * H }; v[ax] = val; knots.push(v); }
    }
    for (let i = 0; i < 10; i++) bone(`Spine${i + 1}`, knots[i], knots[i + 1], 'spine');
  } else if (preset === 'hand_right' || preset === 'hand_left') {
    const handed = preset === 'hand_left' ? 'left' : 'right';
    const lAx = spanX >= H ? 'x' : 'z';
    const wAx = lAx === 'x' ? 'z' : 'x';
    const lMin = lAx === 'x' ? minX : minZ, lMax = lAx === 'x' ? maxX : maxZ, lSpan = lAx === 'x' ? spanX : H;
    const wMin = wAx === 'x' ? minX : minZ, wMax = wAx === 'x' ? maxX : maxZ, wSpan = wAx === 'x' ? spanX : H;
    const wc = 0.5 * (wMin + wMax);
    const mk = (lv, wv, yv) => lAx === 'x' ? { x: lv, y: yv, z: wv } : { x: wv, y: yv, z: lv };
    const countGaps = (f0, f1) => {
      const lo = lMin + f0 * lSpan, hi = lMin + f1 * lSpan;
      const bps = pts.filter((p) => p[lAx] >= lo && p[lAx] <= hi);
      if (bps.length < 8) return 0;
      const bins = new Array(24).fill(0);
      for (const p of bps) bins[clamp(Math.floor(((p[wAx] - wMin) / Math.max(1e-5, wSpan)) * 24), 0, 23)]++;
      const f = bins.findIndex((b) => b > 0);
      let l = -1;
      for (let i = 23; i >= 0; i--) if (bins[i] > 0) { l = i; break; }
      if (f < 0 || l <= f) return 0;
      let g = 0, inG = false;
      for (let i = f; i <= l; i++) {
        if (!bins[i] && !inG) { g++; inG = true; }
        else if (bins[i]) inG = false;
      }
      return g;
    };
    const ds = countGaps(0.12, 0.24) > countGaps(0.76, 0.88) ? -1 : 1;
    const lf2l = (lf) => ds > 0 ? lMin + lf * lSpan : lMax - lf * lSpan;
    const lBand = (f0, f1) => {
      const a = lf2l(f0), b = lf2l(f1);
      const lo = Math.min(a, b), hi = Math.max(a, b);
      return pts.filter((p) => p[lAx] >= lo && p[lAx] <= hi);
    };
    const ptLf = (p) => ds > 0 ? (p[lAx] - lMin) / Math.max(1e-5, lSpan) : (lMax - p[lAx]) / Math.max(1e-5, lSpan);
    const palmBand = lBand(0.42, 0.66);
    const palmY = avgY(palmBand, cy);
    const foreBand = lBand(0.05, 0.34);
    const foreY = avgY(foreBand, palmY);
    const foreW = foreBand.length ? median(foreBand.map((p) => p[wAx]), wc) : wc;
    const dist85 = lBand(0.84, 0.99);
    const distWc = dist85.length >= 6 ? median(dist85.map((p) => p[wAx]), foreW) : foreW;
    const hiE = wMax - distWc;
    const loE = distWc - wMin;
    const tSign = Math.abs(hiE - loE) > 0.04 * wSpan ? (hiE > loE ? 1 : -1) : (handed === 'right' ? -1 : 1);
    const f4Band = lBand(0.82, 0.98);
    const f4Lo = f4Band.length >= 12 ? pct(f4Band.map((p) => p[wAx]), 0.02, wc - 0.25 * wSpan) : wc - 0.25 * wSpan;
    const f4Hi = f4Band.length >= 12 ? pct(f4Band.map((p) => p[wAx]), 0.98, wc + 0.25 * wSpan) : wc + 0.25 * wSpan;
    const f4Wc = 0.5 * (f4Lo + f4Hi);
    const f4Span = Math.max(0.18 * wSpan, f4Hi - f4Lo);
    const f4Edge = tSign < 0 ? f4Lo : f4Hi;
    const tCands = lBand(0.32, 0.88).filter((p) => (p[wAx] - f4Edge) * tSign > 0.04 * wSpan);
    const thumbEndLf = tCands.length >= 6 ? pct(tCands.map(ptLf), 0.95, 0.72) : 0.72;
    const autoKnuckle = tCands.length >= 6 ? clamp(thumbEndLf - 0.04, 0.56, 0.80) : 0.65;
    const kLf = clamp(autoKnuckle + hipOffset * 0.65, 0.52, 0.83);
    const wristLf = Math.max(0.22, kLf - 0.29);
    const palmStartLf = Math.max(0.32, kLf - 0.20);
    const pF = mk(lf2l(0.02), foreW, foreY);
    const pW = mk(lf2l(wristLf), foreW, palmY);
    const pPa = mk(lf2l(palmStartLf), f4Wc, palmY);
    const pKn = mk(lf2l(kLf), f4Wc, palmY);
    bone('Forearm', pF, pW, 'spine'); bone('Wrist', pW, pPa, 'spine'); bone('Palm', pPa, pKn, 'spine');
    const distPts = lBand(Math.min(0.90, kLf + 0.04), 0.99);
    const halfF4 = 0.5 * f4Span * shScale;
    const fNames = ['Index', 'Middle', 'Ring', 'Pinky'];
    const grps = ['left', 'left', 'right', 'right'];
    [0.37, 0.12, -0.13, -0.37].forEach((lf, fi) => {
      const bw = f4Wc + tSign * (lf * 2 * halfF4);
      const hw = Math.max(0.02 * wSpan, 0.092 * f4Span);
      const lp = distPts.filter((p) => Math.abs(p[wAx] - bw) <= hw);
      const defReach = [0.91, 0.96, 0.91, 0.83][fi];
      let tw = bw, ty = palmY, tLf = Math.max(kLf + 0.12, defReach);
      if (lp.length >= 4) {
        const twRaw = median(lp.map((p) => p[wAx]), bw);
        tw = 0.65 * twRaw + 0.35 * bw;
        ty = median(lp.map((p) => p.y), palmY);
        tLf = clamp(pct(lp.map(ptLf), 0.94, defReach), kLf + 0.12, 0.98);
      }
      const q0 = mk(lf2l(kLf), bw, palmY);
      const q1 = mk(lf2l(kLf + (tLf - kLf) * 0.40), bw + (tw - bw) * 0.40, palmY + (ty - palmY) * 0.40);
      const q2 = mk(lf2l(kLf + (tLf - kLf) * 0.72), bw + (tw - bw) * 0.72, palmY + (ty - palmY) * 0.72);
      const q3 = mk(lf2l(tLf), tw, ty);
      conn(pKn, q0, grps[fi]);
      bone(`${fNames[fi]}1`, q0, q1, grps[fi]);
      bone(`${fNames[fi]}2`, q1, q2, grps[fi]);
      bone(`${fNames[fi]}3`, q2, q3, grps[fi]);
    });
    const t0 = mk(lf2l(Math.max(0.35, palmStartLf)), f4Edge + tSign * 0.02 * wSpan, palmY + 0.012 * lSpan);
    let t3;
    if (tCands.length >= 6) {
      let best = tCands[0], bs = -1e9;
      for (const p of tCands) { const sc = (p[wAx] - f4Edge) * tSign + ptLf(p) * 0.45 * wSpan; if (sc > bs) { bs = sc; best = p; } }
      t3 = mk(lf2l(clamp(ptLf(best), palmStartLf + 0.12, 0.86)), best[wAx] + tSign * 0.03 * wSpan * tailPitch, median(tCands.map((p) => p.y), palmY));
    } else {
      t3 = mk(lf2l(clamp(0.72 + tailPitch * 0.2, palmStartLf + 0.12, 0.84)), f4Edge + tSign * (0.28 + tailPitch * 0.2) * wSpan, palmY + 0.02 * lSpan);
    }
    const t1 = lerp(t0, t3, 0.36), t2 = lerp(t0, t3, 0.70);
    conn(pPa, t0, 'extra'); bone('Thumb1', t0, t1, 'extra'); bone('Thumb2', t1, t2, 'extra'); bone('Thumb3', t2, t3, 'extra');
  } else if (preset === 'head_bust') {
    const zN1 = clamp(minZ + (0.28 + hipOffset * 0.5) * H, minZ + 0.12 * H, minZ + 0.48 * H);
    const pN0 = { x: cx, y: cy, z: minZ }, pN1 = { x: cx, y: cy, z: zN1 }, pHT = { x: cx, y: cy, z: minZ + 0.96 * H };
    bone('Neck', pN0, pN1, 'spine'); bone('Head', pN1, pHT, 'spine');
    const zJaw = clamp(minZ + (0.43 + hipOffset) * H, minZ + 0.18 * H, minZ + 0.62 * H);
    const jY = pct(slicePts(0.32, 0.55).filter((p) => Math.abs(p.x - cx) <= 0.25 * spanX).map((p) => p.y), 0.20, minY + 0.22 * spanY);
    const jH = { x: cx, y: cy + 0.04 * spanY, z: zJaw };
    const jT = { x: cx, y: jY, z: Math.max(minZ + 0.10 * H, zJaw - 0.14 * H) };
    conn(pN1, jH, 'extra'); bone('Jaw', jH, jT, 'extra');
    const zEye = clamp(minZ + 0.64 * H, zJaw + 0.10 * H, pHT.z - 0.10 * H);
    const eDx = clamp(0.16 * spanX * shScale, 0.06 * H, 0.28 * spanX);
    const eY = pct(slicePts(0.58, 0.72).filter((p) => Math.abs(p.x - cx) <= 0.30 * spanX).map((p) => p.y), 0.14, minY + 0.16 * spanY);
    bone('LeftEye', { x: cx + eDx, y: eY + 0.08 * spanY, z: zEye }, { x: cx + eDx, y: eY - 0.05 * spanY, z: zEye }, 'left');
    bone('RightEye', { x: cx - eDx, y: eY + 0.08 * spanY, z: zEye }, { x: cx - eDx, y: eY - 0.05 * spanY, z: zEye }, 'right');
  } else if (preset === 'prop_sockets') {
    const spans = [[spanX, 'x', minX, maxX], [spanY, 'y', minY, maxY], [H, 'z', minZ, maxZ]].sort((a, b) => b[0] - a[0]);
    const [ls, lax] = spans[0];
    const pR = { x: cx, y: cy, z: lax === 'z' ? minZ : 0.5 * (minZ + maxZ) };
    const pG = lax === 'z' ? { x: cx, y: cy, z: minZ + 0.15 * H } : { x: 0, y: cy, z: 0.5 * (minZ + maxZ) };
    const pT = lax === 'x' ? { x: maxX, y: cy, z: 0.5 * (minZ + maxZ) } : (lax === 'y' ? { x: cx, y: minY, z: 0.5 * (minZ + maxZ) } : { x: cx, y: cy, z: maxZ });
    bone('Root', pR, pG, 'spine'); bone('GripSocket', pG, pT, 'extra');
  } else if (preset === 'prop_hinge') {
    const zHinge = minZ + (0.55 + hipOffset) * H;
    bone('Base', { x: cx, y: cy, z: minZ }, { x: cx, y: cy, z: Math.max(minZ + 0.08 * H, zHinge - 0.04 * H) }, 'spine');
    bone('Lid', { x: cx, y: minY + 0.80 * spanY, z: zHinge }, { x: cx, y: minY + 0.25 * spanY, z: Math.min(maxZ, zHinge + 0.30 * H) }, 'extra');
  } else if (preset === 'prop_root') {
    bone('Root', { x: cx, y: cy, z: minZ }, { x: cx, y: cy, z: minZ + Math.max(0.25, 0.35 * H) }, 'spine');
  }

  // Apply user-dragged single-joint overrides (normalized [u, v, w] bbox coords)
  const ov = state.jointOverrides || {};
  const byName = {};
  for (const b of bones) byName[b.name] = b;
  for (const [k, coords] of Object.entries(ov)) {
    if (!Array.isArray(coords) || coords.length !== 3) continue;
    const dotIdx = k.lastIndexOf('.');
    if (dotIdx <= 0) continue;
    const bn = k.slice(0, dotIdx);
    const end = k.slice(dotIdx + 1);
    const b = byName[bn];
    if (!b || (end !== 'head' && end !== 'tail')) continue;
    b[end].x = minX + coords[0] * spanX;
    b[end].y = minY + coords[1] * spanY;
    b[end].z = minZ + coords[2] * H;
  }

  return { bones, connectors, bbox: { minX, maxX, minY, maxY, minZ, maxZ, spanX, spanY, H } };
}

const GUIDE_COLORS = {
  spine: 0xfbbf24, // gold
  left: 0x38bdf8,  // cyan
  right: 0xfb7185, // coral
  extra: 0xa3e635, // lime
};

const guideHandles = [];
const guideBones = [];
const guideConnectors = [];
const guideHitMeshes = [];
const guideLineObjs = [];
let guideBBox = null;
let guideDragHandle = null;
let guideHoverHandle = null;
const guideRaycaster = new THREE.Raycaster();
const guidePointerNdc = new THREE.Vector2();
const guideDragPlane = new THREE.Plane();
const guideHitPt = new THREE.Vector3();

function updateRigGuideHud() {
  const hud = $('rig-guide-hud');
  if (!hud) return;
  const visible = state.showRigGuide && guideHandles.length > 0;
  hud.classList.toggle('hidden', !visible);
  const cnt = Object.keys(state.jointOverrides || {}).length;
  const badge = $('rgh-count');
  if (badge) {
    badge.textContent = `${cnt} edited`;
    badge.classList.toggle('hidden', cnt === 0);
  }
  const lbl = $('rgh-label');
  if (lbl && !guideHoverHandle && !guideDragHandle) {
    lbl.textContent = 'Drag any joint dot to move • Right-click dot to reset';
  }
}

function refreshGuideLinesOnly() {
  for (const lo of guideLineObjs) {
    const arr = lo.line.geometry.attributes.position.array;
    let idx = 0;
    for (const [a, b] of lo.pairs) {
      arr[idx++] = a.x; arr[idx++] = a.z; arr[idx++] = -a.y;
      arr[idx++] = b.x; arr[idx++] = b.z; arr[idx++] = -b.y;
    }
    lo.line.geometry.attributes.position.needsUpdate = true;
  }
}

function _formatHandleLabel(refs) {
  if (!refs.length) return 'Joint';
  if (refs.length === 1) {
    const r = refs[0];
    return `${r.bone} ${r.end === 'tail' ? 'tip' : 'base'}`;
  }
  const tails = refs.filter((r) => r.end === 'tail').map((r) => r.bone);
  const heads = refs.filter((r) => r.end === 'head').map((r) => r.bone);
  if (tails.length && heads.length) return `${tails[0]} → ${heads[0]}`;
  return refs[0].bone;
}

function updateRigGuide() {
  clearRigGuide();
  const btn = $('btn-rig-guide');
  if (btn) btn.classList.toggle('active', state.showRigGuide);
  if (!state.showRigGuide || !state.meshVerts?.length) {
    rigGuideGroup.visible = false;
    updateRigGuideHud();
    return;
  }
  const preset = $('rig-preset')?.value || 'biped';
  if (preset === 'prop') {
    rigGuideGroup.visible = false;
    updateRigGuideHud();
    return;
  }
  const { bones, connectors, bbox } = computeSkeletonGuide(state.meshVerts, preset, getRigOffsets());
  if (!bones.length) {
    rigGuideGroup.visible = false;
    updateRigGuideHud();
    return;
  }
  guideBBox = bbox;
  guideBones.push(...bones);
  guideConnectors.push(...connectors);

  // Build live-updatable LineSegments grouped by color
  const byGrp = { spine: [], left: [], right: [], extra: [] };
  for (const b of bones) (byGrp[b.grp] || byGrp.spine).push([b.head, b.tail]);
  for (const c of connectors) (byGrp[c.grp] || byGrp.spine).push([c.a, c.b]);
  for (const grp of Object.keys(byGrp)) {
    const pairs = byGrp[grp];
    if (!pairs.length) continue;
    const arr = new Float32Array(pairs.length * 6);
    const geom = new THREE.BufferGeometry();
    geom.setAttribute('position', new THREE.BufferAttribute(arr, 3));
    const mat = new THREE.LineBasicMaterial({ color: GUIDE_COLORS[grp], depthTest: false, transparent: true, opacity: 0.96 });
    const line = new THREE.LineSegments(geom, mat);
    line.renderOrder = 1001;
    rigGuideGroup.add(line);
    guideLineObjs.push({ line, pairs });
  }
  refreshGuideLinesOnly();

  const guideSpan = Math.max(0.05, bbox.spanX, bbox.spanY, bbox.H);
  const dotR = Math.max(0.004, Math.min(0.024, guideSpan * 0.013));
  const sphGeo = new THREE.SphereGeometry(dotR, 10, 8);
  const hitGeo = new THREE.SphereGeometry(dotR * 2.2, 8, 6);
  const hitMat = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, depthTest: false });
  const ringGeo = new THREE.RingGeometry(dotR * 1.15, dotR * 1.55, 16);
  const ringMat = new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide, depthTest: false, transparent: true, opacity: 0.92 });

  // Group coincident bone endpoints into single draggable handles
  const clusters = [];
  const eps2 = Math.pow(Math.max(0.001, guideSpan * 0.008), 2);
  const addRef = (boneName, end, pt, grp) => {
    for (const cl of clusters) {
      const dx = cl.pos.x - pt.x, dy = cl.pos.y - pt.y, dz = cl.pos.z - pt.z;
      if (dx * dx + dy * dy + dz * dz <= eps2) {
        cl.refs.push({ bone: boneName, end, pt });
        return;
      }
    }
    clusters.push({ pos: pt, grp, refs: [{ bone: boneName, end, pt }] });
  };
  for (const b of bones) {
    addRef(b.name, 'head', b.head, b.grp);
    addRef(b.name, 'tail', b.tail, b.grp);
  }

  for (const cl of clusters) {
    const isOv = cl.refs.some((r) => !!state.jointOverrides?.[`${r.bone}.${r.end}`]);
    const mat = new THREE.MeshBasicMaterial({
      color: isOv ? 0xffffff : GUIDE_COLORS[cl.grp],
      depthTest: false,
      transparent: true,
      opacity: 0.96,
    });
    const dot = new THREE.Mesh(sphGeo, mat);
    dot.position.set(cl.pos.x, cl.pos.z, -cl.pos.y);
    dot.renderOrder = 1002;
    rigGuideGroup.add(dot);

    if (isOv) {
      const ring = new THREE.Mesh(ringGeo, ringMat);
      ring.position.copy(dot.position);
      ring.lookAt(camera.position);
      ring.renderOrder = 1003;
      rigGuideGroup.add(ring);
    }

    const hit = new THREE.Mesh(hitGeo, hitMat);
    hit.position.copy(dot.position);
    hit.renderOrder = 1004;
    const handle = {
      label: _formatHandleLabel(cl.refs),
      grp: cl.grp,
      pos: cl.pos,
      refs: cl.refs,
      overridden: isOv,
      dotMesh: dot,
      hitMesh: hit,
    };
    hit.userData.guideHandle = handle;
    rigGuideGroup.add(hit);
    guideHandles.push(handle);
    guideHitMeshes.push(hit);
  }

  rigGuideGroup.visible = true;
  updateRigGuideHud();
}

// Read-only projection helper for automated testing / debugging
window.__triposgGuideHandles = () => {
  const rect = canvas.getBoundingClientRect();
  return guideHandles.map((h) => {
    const v = new THREE.Vector3();
    h.dotMesh.getWorldPosition(v).project(camera);
    return {
      label: h.label,
      refs: h.refs.map((r) => `${r.bone}.${r.end}`),
      overridden: h.overridden,
      sx: rect.left + (v.x * 0.5 + 0.5) * rect.width,
      sy: rect.top + (-v.y * 0.5 + 0.5) * rect.height,
    };
  });
};

function _pickGuideHandle(evt) {
  if (!state.showRigGuide || !guideHitMeshes.length) return null;
  const rect = canvas.getBoundingClientRect();
  guidePointerNdc.x = ((evt.clientX - rect.left) / rect.width) * 2 - 1;
  guidePointerNdc.y = -((evt.clientY - rect.top) / rect.height) * 2 + 1;
  guideRaycaster.setFromCamera(guidePointerNdc, camera);
  const hits = guideRaycaster.intersectObjects(guideHitMeshes, false);
  return hits.length ? (hits[0].object.userData.guideHandle || null) : null;
}

canvas.addEventListener('pointermove', (evt) => {
  if (guideDragHandle && guideBBox) {
    const rect = canvas.getBoundingClientRect();
    guidePointerNdc.x = ((evt.clientX - rect.left) / rect.width) * 2 - 1;
    guidePointerNdc.y = -((evt.clientY - rect.top) / rect.height) * 2 + 1;
    guideRaycaster.setFromCamera(guidePointerNdc, camera);
    if (guideRaycaster.ray.intersectPlane(guideDragPlane, guideHitPt)) {
      const localPt = modelGroup.worldToLocal(guideHitPt.clone());
      const bx = localPt.x, by = -localPt.z, bz = localPt.y;
      const u = Math.max(-0.5, Math.min(1.5, (bx - guideBBox.minX) / guideBBox.spanX));
      const v = Math.max(-0.5, Math.min(1.5, (by - guideBBox.minY) / guideBBox.spanY));
      const w = Math.max(-0.5, Math.min(1.5, (bz - guideBBox.minZ) / guideBBox.H));
      for (const ref of guideDragHandle.refs) {
        ref.pt.x = bx; ref.pt.y = by; ref.pt.z = bz;
        state.jointOverrides[`${ref.bone}.${ref.end}`] = [Number(u.toFixed(5)), Number(v.toFixed(5)), Number(w.toFixed(5))];
      }
      guideDragHandle.dotMesh.position.set(bx, bz, -by);
      guideDragHandle.hitMesh.position.copy(guideDragHandle.dotMesh.position);
      guideDragHandle.dotMesh.material.color.setHex(0xffffff);
      refreshGuideLinesOnly();
      updateRigGuideHud();
    }
    return;
  }
  const h = _pickGuideHandle(evt);
  if (h !== guideHoverHandle) {
    if (guideHoverHandle) guideHoverHandle.dotMesh.scale.setScalar(1.0);
    guideHoverHandle = h;
    if (guideHoverHandle) {
      guideHoverHandle.dotMesh.scale.setScalar(1.45);
      canvas.style.cursor = 'grab';
      const lbl = $('rgh-label');
      if (lbl) lbl.textContent = `Drag: ${guideHoverHandle.label} • Right-click to reset`;
    } else {
      canvas.style.cursor = '';
      updateRigGuideHud();
    }
  }
});

canvas.addEventListener('pointerdown', (evt) => {
  if (evt.button !== 0 || !state.showRigGuide || !guideHitMeshes.length) return;
  const h = _pickGuideHandle(evt);
  if (!h) return;
  evt.stopPropagation();
  evt.preventDefault();
  controls.enabled = false;
  guideDragHandle = h;
  const wp = new THREE.Vector3();
  h.dotMesh.getWorldPosition(wp);
  const camDir = new THREE.Vector3();
  camera.getWorldDirection(camDir);
  guideDragPlane.setFromNormalAndCoplanarPoint(camDir.negate(), wp);
  canvas.style.cursor = 'grabbing';
  canvas.setPointerCapture?.(evt.pointerId);
}, { capture: true });

window.addEventListener('pointerup', (evt) => {
  if (!guideDragHandle) return;
  canvas.releasePointerCapture?.(evt.pointerId);
  guideDragHandle = null;
  controls.enabled = true;
  canvas.style.cursor = '';
  updateRigGuide();
});

canvas.addEventListener('contextmenu', (evt) => {
  const h = _pickGuideHandle(evt);
  if (!h) return;
  evt.preventDefault();
  let removed = 0;
  for (const r of h.refs) {
    const k = `${r.bone}.${r.end}`;
    if (state.jointOverrides?.[k]) {
      delete state.jointOverrides[k];
      removed++;
    }
  }
  if (removed > 0) {
    updateRigGuide();
    toast(`Reset ${h.label}`, 'ok');
  }
});

function setRigGuideVisible(on) {
  state.showRigGuide = !!on;
  const btn = $('btn-rig-guide');
  if (btn) btn.classList.toggle('active', state.showRigGuide);
  if (state.showRigGuide) updateRigGuide();
  else {
    rigGuideGroup.visible = false;
    updateRigGuideHud();
  }
}

const _tmpQ = new THREE.Quaternion();
const _tmpQ2 = new THREE.Quaternion();
const _tmpE = new THREE.Euler();

function resetRigPose() {
  for (const key in state.rigBones) {
    const entry = state.rigBones[key];
    entry.bone.quaternion.copy(entry.restQuat);
    entry.bone.position.copy(entry.restPos);
  }
}

function rotateBoneWorld(name, rx, ry, rz) {
  const entry = state.rigBones[name];
  if (!entry) return;
  _tmpE.set(rx, ry, rz, 'XYZ');
  _tmpQ.setFromEuler(_tmpE);
  // Convert world-space delta rotation into the bone's local parent space
  _tmpQ2.copy(entry.parentWorldInv).multiply(_tmpQ).multiply(entry.parentWorld).multiply(entry.restQuat);
  entry.bone.quaternion.copy(_tmpQ2);
}

function computeArmTuckThree(boneName, childName) {
  const entry = state.rigBones[boneName];
  const child = state.rigBones[childName];
  if (!entry || !child) return 0;
  const a = new THREE.Vector3();
  const b = new THREE.Vector3();
  entry.bone.getWorldPosition(a);
  child.bone.getWorldPosition(b);
  const d = b.sub(a);
  if (d.lengthSq() < 1e-6) return 0;
  d.normalize();
  const spread = Math.atan2(Math.abs(d.x), Math.max(0.05, -d.y));
  return Math.max(0, Math.min(1.25, spread - 0.16));
}

function applyProceduralPose(t) {
  if (!Object.keys(state.rigBones).length) return;
  resetRigPose();
  const mode = state.poseMode;
  if (mode === 'rest') return;

  const tuckL = computeArmTuckThree('LeftUpperArm', 'LeftLowerArm');
  const tuckR = computeArmTuckThree('RightUpperArm', 'RightLowerArm');

  if (mode === 'walk') {
    const w = t * 4.2;
    const s = Math.sin(w);
    const c = Math.cos(w);
    if (state.rigBones.FrontLeftLeg1) {
      // Quadruped alternating diagonal gait
      rotateBoneWorld('Hips', Math.sin(w * 2) * 0.03, s * 0.05, 0);
      rotateBoneWorld('Chest', -Math.sin(w * 2) * 0.02, -s * 0.05, 0);
      rotateBoneWorld('FrontLeftLeg1', -s * 0.42, 0, 0);
      rotateBoneWorld('FrontLeftLeg2', Math.max(0, c) * 0.45, 0, 0);
      rotateBoneWorld('BackRightLeg1', -s * 0.42, 0, 0);
      rotateBoneWorld('BackRightLeg2', Math.max(0, c) * 0.45, 0, 0);
      rotateBoneWorld('FrontRightLeg1', s * 0.42, 0, 0);
      rotateBoneWorld('FrontRightLeg2', Math.max(0, -c) * 0.45, 0, 0);
      rotateBoneWorld('BackLeftLeg1', s * 0.42, 0, 0);
      rotateBoneWorld('BackLeftLeg2', Math.max(0, -c) * 0.45, 0, 0);
      for (let i = 1; i <= 4; i++) {
        rotateBoneWorld(`Tail${i}`, Math.sin(w - i * 0.5) * 0.1, Math.cos(w - i * 0.5) * 0.2, 0);
      }
    } else if (state.rigBones.LeftLeg1A) {
      // Arachnid alternating tetrapod gait
      for (let i = 1; i <= 4; i++) {
        const ph = (i % 2 === 0 ? 0 : Math.PI) + w * 1.4;
        rotateBoneWorld(`LeftLeg${i}A`, 0, Math.sin(ph) * 0.22, Math.max(0, Math.cos(ph)) * 0.24);
        rotateBoneWorld(`LeftLeg${i}B`, 0, 0, -Math.max(0, Math.cos(ph)) * 0.2);
        rotateBoneWorld(`RightLeg${i}A`, 0, -Math.sin(ph + Math.PI) * 0.22, -Math.max(0, Math.cos(ph + Math.PI)) * 0.24);
        rotateBoneWorld(`RightLeg${i}B`, 0, 0, Math.max(0, Math.cos(ph + Math.PI)) * 0.2);
      }
      rotateBoneWorld('Abdomen1', Math.sin(w * 2) * 0.05, Math.sin(w) * 0.08, 0);
    } else {
      // Biped / avian gait (Three.js Y-up, +Z front: -rx thigh forward, +rx knee bend back, -rx elbow forward)
      const hips = state.rigBones.Hips;
      if (hips) {
        hips.bone.position.y = hips.restPos.y + Math.abs(s) * 0.035;
      }
      rotateBoneWorld('Hips', 0.03, s * 0.08, c * 0.025);
      rotateBoneWorld('Spine', 0.04, -s * 0.05, 0);
      rotateBoneWorld('Chest', 0.03, -s * 0.09, 0);
      rotateBoneWorld('Head', -0.05, s * 0.06, 0);

      rotateBoneWorld('LeftUpperLeg', -s * 0.45 - 0.05, 0, 0);
      rotateBoneWorld('LeftLowerLeg', Math.max(0, c * 0.62 + 0.14), 0, 0);
      rotateBoneWorld('RightUpperLeg', s * 0.45 - 0.05, 0, 0);
      rotateBoneWorld('RightLowerLeg', Math.max(0, -c * 0.62 + 0.14), 0, 0);

      rotateBoneWorld('LeftUpperArm', s * 0.36, 0, -tuckL);
      rotateBoneWorld('LeftLowerArm', -0.25 - Math.max(0, -s) * 0.32, 0, 0);
      rotateBoneWorld('RightUpperArm', -s * 0.36, 0, tuckR);
      rotateBoneWorld('RightLowerArm', -0.25 - Math.max(0, s) * 0.32, 0, 0);

      for (let i = 1; i <= 4; i++) {
        rotateBoneWorld(`Tail${i}`, Math.sin(w - i * 0.6) * 0.12, Math.cos(w - i * 0.5) * 0.22, 0);
      }
    }
  } else if (mode === 'wave') {
    const w = t * 5.2;
    const breathe = Math.sin(t * 2.1);
    rotateBoneWorld('Chest', breathe * 0.03, 0.08, 0);
    rotateBoneWorld('Head', breathe * 0.02, -0.08, 0.08);
    rotateBoneWorld('RightUpperArm', -0.18, 0, -1.35);
    rotateBoneWorld('RightLowerArm', -0.25, 0, -0.45 + Math.sin(w) * 0.38);
    rotateBoneWorld('RightHand', 0, 0, Math.sin(w + 0.4) * 0.25);
    rotateBoneWorld('LeftUpperArm', -0.04, 0, -tuckL + breathe * 0.03);
    rotateBoneWorld('LeftLowerArm', -0.25, 0, 0);
  } else if (mode === 'tail') {
    const w = t * 3.8;
    rotateBoneWorld('Hips', 0, Math.sin(w) * 0.1, 0);
    rotateBoneWorld('Spine', 0, -Math.sin(w) * 0.08, 0);
    for (let i = 1; i <= 4; i++) {
      const amp = 0.24 + i * 0.08;
      rotateBoneWorld(`Tail${i}`, Math.sin(w * 0.8 - i * 0.7) * 0.14, Math.sin(w - i * 0.65) * amp, 0);
    }
  } else if (mode === 'wings') {
    const w = t * 4.5;
    const f = Math.sin(w);
    rotateBoneWorld('Chest', Math.sin(w - 0.5) * 0.05, 0, 0);
    for (let i = 1; i <= 3; i++) {
      const amp = 0.42 - (i - 1) * 0.08;
      const ph = Math.sin(w - (i - 1) * 0.45) * amp;
      rotateBoneWorld(`LeftWing${i}`, 0, 0, ph);
      rotateBoneWorld(`RightWing${i}`, 0, 0, -ph);
    }
    if (f) rotateBoneWorld('Head', -f * 0.04, 0, 0);
  } else if (mode === 'slither') {
    const w = t * 4.0;
    for (let i = 1; i <= 10; i++) {
      rotateBoneWorld(`Spine${i}`, Math.sin(w * 0.5 - i * 0.5) * 0.06, Math.sin(w - i * 0.55) * 0.22, 0);
    }
  } else if (mode === 'open') {
    const ang = (0.5 - 0.5 * Math.cos(t * 2.2)) * 1.25; // 0 -> ~72 deg hinge open
    rotateBoneWorld('Lid', -ang, 0, 0);
  }
}

function playGltfClip(index) {
  if (!state.mixer || !state.gltfClips.length) return;
  const clip = state.gltfClips[Math.max(0, Math.min(state.gltfClips.length - 1, index))];
  state.mixer.stopAllAction();
  const act = state.mixer.clipAction(clip);
  act.reset();
  if (/^death$/i.test(clip.name)) {
    act.setLoop(THREE.LoopOnce, 1);
    act.clampWhenFinished = true;
  } else {
    act.setLoop(THREE.LoopRepeat, Infinity);
    act.clampWhenFinished = false;
  }
  act.play();
  state.activeAction = act;
  state.animPlaying = true;
  const playBtn = $('btn-anim-play');
  if (playBtn) {
    playBtn.textContent = 'Pause';
    playBtn.classList.add('active');
  }
}

const clock = new THREE.Clock();
function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(clock.getDelta(), 0.1);
  const t = clock.elapsedTime;
  if (state.stageMode) {
    if (state.stagePlaying) {
      for (const it of state.stageItems) {
        if (it.mixer && it.activeAction) it.mixer.update(dt * state.stageSpeed);
      }
    }
    let maxDur = 0, curT = 0;
    for (const it of state.stageItems) {
      if (it.activeAction) {
        const d = it.activeAction.getClip().duration || 0;
        if (d > maxDur) {
          maxDur = d;
          curT = Math.min(d, Math.max(0, (it.activeAction.time % d) || (it.activeAction.time >= d ? d : 0)));
        }
      }
    }
    const sc = $('stage-scrub');
    const stEl = $('stage-time');
    if (sc && document.activeElement !== sc && maxDur > 0) sc.value = String(curT / maxDur);
    if (stEl) stEl.textContent = `${curT.toFixed(1)}s`;
  } else {
    if (state.autoSpin && state.currentRoot) {
      modelGroup.rotation.y += dt * 0.45;
    }
    if (state.mixer && state.activeAction) {
      if (state.animPlaying) {
        state.mixer.update(dt * state.animSpeed);
      }
      const dur = state.activeAction.getClip().duration || 1;
      const cur = Math.min(dur, Math.max(0, state.activeAction.time % dur || (state.activeAction.time >= dur ? dur : 0)));
      const scrub = $('anim-scrub');
      const timeEl = $('anim-time');
      if (scrub && document.activeElement !== scrub) scrub.value = String(cur / dur);
      if (timeEl) timeEl.textContent = `${cur.toFixed(1)}s`;
    } else {
      applyProceduralPose(t);
    }
  }
  if (state.lightMode === 'warm_night') {
    const basePt = LIGHT_PRESETS.warm_night.ptI * state.keyScale;
    pointLight.intensity = basePt + Math.sin(t * 6.3) * (0.12 * basePt);
    pointLight.position.x = 1.05 + Math.sin(t * 2.8) * 0.05;
    pointLight.position.y = 1.55 + Math.cos(t * 3.9) * 0.04;
  }
  controls.update();
  renderer.render(scene, camera);
}
animate();

// ---------------- UI Helpers ----------------
let toastTimer = null;
function toast(msg, kind = '') {
  const el = $('toast');
  el.textContent = msg;
  el.className = `toast ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
}

function fmtBytes(b) {
  if (!b) return '0 B';
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${Math.round(b / 1024)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

function setSlotPreview(slot, dataOrUrl, metaText = '') {
  const img = $(`preview-${slot}`);
  const empty = $(`empty-${slot}`);
  const clr = $(`clear-${slot}`);
  const meta = $(`meta-${slot}`);
  if (!dataOrUrl) {
    img.src = '';
    img.classList.add('hidden');
    empty.classList.remove('hidden');
    clr.classList.add('hidden');
    meta.classList.add('hidden');
    return;
  }
  img.src = dataOrUrl;
  img.classList.remove('hidden');
  empty.classList.add('hidden');
  clr.classList.remove('hidden');
  if (metaText) {
    meta.textContent = metaText;
    meta.classList.remove('hidden');
  } else {
    meta.classList.add('hidden');
  }
}

function readImageFile(file, slot) {
  if (!file || !file.type.startsWith('image/')) {
    toast('Please drop an image file (PNG, JPG, WebP)', 'err');
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const dataUrl = reader.result;
    const probe = new Image();
    probe.onload = () => {
      const meta = `${probe.naturalWidth}×${probe.naturalHeight}`;
      if (slot === 'front') {
        state.frontDataUrl = dataUrl;
        if (!$('model-name').value.trim()) {
          $('model-name').value = file.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
        }
      } else {
        state[`${slot}DataUrl`] = dataUrl;
        state[`${slot}Cleared`] = false;
        if ((slot === 'left' || slot === 'right') && $('uv-mode')?.value === 'front_back') {
          $('uv-mode').value = 'quad';
          toast('Switched UV projection to 4-View (F/B/L/R)', 'ok');
        }
      }
      setSlotPreview(slot, dataUrl, meta);
    };
    probe.src = dataUrl;
  };
  reader.readAsDataURL(file);
}

function wireDropzone(slot) {
  const dz = $(`drop-${slot}`);
  const inp = $(`file-${slot}`);
  const clr = $(`clear-${slot}`);

  dz.addEventListener('click', (e) => {
    if (e.target === clr) return;
    inp.click();
  });
  inp.addEventListener('change', () => {
    if (inp.files && inp.files[0]) readImageFile(inp.files[0], slot);
    inp.value = '';
  });
  dz.addEventListener('dragover', (e) => {
    e.preventDefault();
    dz.classList.add('dragover');
  });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
    if (e.dataTransfer?.files?.[0]) readImageFile(e.dataTransfer.files[0], slot);
  });
  clr.addEventListener('click', (e) => {
    e.stopPropagation();
    if (slot === 'front') {
      state.frontDataUrl = null;
    } else {
      state[`${slot}DataUrl`] = null;
      state[`${slot}Cleared`] = true;
    }
    setSlotPreview(slot, null);
  });
}

function syncClipsForPreset(preset, updateChecks = false) {
  const isHand = preset === 'hand_right' || preset === 'hand_left';
  const isHead = preset === 'head_bust';
  const isProp = preset === 'prop' || preset === 'prop_root' || preset === 'prop_sockets' || preset === 'prop_hinge';

  // Relabel Joint Offsets dynamically for Hand vs Body rigs
  if ($('lbl-rig-hip')) $('lbl-rig-hip').textContent = isHand ? 'Knuckle Line' : (isHead ? 'Jaw Height' : 'Hip / Pelvis Height');
  if ($('lbl-rig-shoulder')) $('lbl-rig-shoulder').textContent = isHand ? 'Finger Spread' : (isHead ? 'Eye Spacing' : 'Shoulder / Arm Width');
  if ($('lbl-rig-tail')) $('lbl-rig-tail').textContent = isHand ? 'Thumb Angle' : 'Tail / Abdomen Pitch';

  const support = {
    Idle: !isHand,
    Attack: !isHand && !isHead && !isProp,
    Hit: !isHand && !isProp,
    Death: !isHand && !isHead && !isProp,
    Float_Spin: !isHand,
    Walk: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped', 'arachnid', 'serpent'].includes(preset),
    Run: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped', 'arachnid', 'serpent'].includes(preset),
    Jump: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
    Fly: ['humanoid_wings', 'avian'].includes(preset),
    Tail_Wag: ['creature_tail', 'quadruped', 'avian'].includes(preset),
    Slither: preset === 'serpent',
    Open: preset === 'prop_hinge',
    Hand_Idle: isHand,
    Grip_Handle: isHand,
    Grip_Trigger: isHand,
    Fist: isHand,
    Open_Spread: isHand,
    Point: isHand,
    Pinch: isHand,
    Talk: isHead,
    Nod: isHead,
    Look_Around: isHead,
    Open_Wide: isHead,
  };
  const autoDefaults = isHand
    ? new Set(['Hand_Idle', 'Grip_Handle', 'Grip_Trigger', 'Fist', 'Open_Spread', 'Point', 'Pinch'])
    : isHead
      ? new Set(['Idle', 'Talk', 'Nod', 'Look_Around', 'Open_Wide'])
      : preset === 'prop_hinge'
        ? new Set(['Open'])
        : new Set(['Idle', 'Walk', 'Run', 'Attack', 'Hit', 'Death']);

  document.querySelectorAll('#anim-clips-grid label').forEach((lbl) => {
    const inp = lbl.querySelector('input');
    if (!inp) return;
    const ok = !!support[inp.value];
    lbl.classList.toggle('clip-unsupported', !ok);
    if (updateChecks) {
      inp.checked = ok && autoDefaults.has(inp.value);
    }
  });
}

function updateScaleModeUI() {
  const sm = $('scale-mode')?.value || 'height';
  const wrapG = $('snap-grid-wrap');
  const lblH = $('lbl-target-height');
  if (wrapG) wrapG.classList.toggle('hidden', sm !== 'grid');
  if (lblH) lblH.textContent = sm === 'longest' ? 'Length (m)' : (sm === 'grid' ? 'Ref Height (m)' : 'Height (m)');
}

function applyVisualStylePreset(styleVal) {
  if (styleVal === 'hd_sculpt') {
    setTargetFaces(16000);
    $('tex-size').value = '1024';
  } else if (styleVal === 'ps1_retro') {
    setTargetFaces(2500);
    $('tex-size').value = '256';
  } else if (styleVal === 'pixel_3d') {
    setTargetFaces(4000);
    $('tex-size').value = '256';
  } else if (styleVal === 'lowpoly_flat') {
    setTargetFaces(3500);
    $('tex-size').value = '512';
  } else if (styleVal === 'stylized') {
    setTargetFaces(6000);
    $('tex-size').value = '512';
  } else {
    setTargetFaces(8000);
    $('tex-size').value = '512';
  }
}

function applyPreset(name, overwriteControls = true) {
  const known = ['creature', 'prop', 'hand', 'head', 'modular', 'raw'];
  const uiMode = name === 'ps1' ? 'creature' : (known.includes(name) ? name : 'creature');
  state.preset = name === 'ps1' ? 'creature' : uiMode;
  document.querySelectorAll('.preset-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.preset === uiMode);
  });
  if (overwriteControls) {
    if (uiMode === 'creature') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '1.75';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'front_back';
      $('pivot-mode').value = 'bottom';
      if ($('visual-style')) $('visual-style').value = name === 'ps1' ? 'ps1_retro' : ($('visual-style').value || 'pbr_clean');
      if ($('rig-preset').value === 'prop' || $('rig-preset').value.startsWith('hand_') || $('rig-preset').value === 'head_bust') $('rig-preset').value = 'biped';
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = true;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = true;
    } else if (uiMode === 'prop') {
      setTargetFaces(6000);
      $('tex-size').value = '512';
      $('target-height').value = '1.0';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'box';
      $('pivot-mode').value = 'bottom';
      $('rig-preset').value = 'prop';
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = false;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = false;
    } else if (uiMode === 'hand') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '0.42';
      if ($('scale-mode')) $('scale-mode').value = 'longest';
      $('uv-mode').value = 'front_back';
      $('pivot-mode').value = 'wrist';
      if ($('opt-auto-pbr')) $('opt-auto-pbr').checked = true;
      $('rig-preset').value = 'hand_right';
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = true;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = true;
    } else if (uiMode === 'head') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '0.38';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'front_back';
      $('pivot-mode').value = 'bottom';
      $('rig-preset').value = 'head_bust';
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = true;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = true;
    } else if (uiMode === 'modular') {
      setTargetFaces(6000);
      $('tex-size').value = '512';
      $('target-height').value = '2.0';
      if ($('scale-mode')) $('scale-mode').value = 'grid';
      if ($('snap-grid')) $('snap-grid').value = '2.0';
      $('uv-mode').value = 'box';
      $('pivot-mode').value = 'bottom';
      $('rig-preset').value = 'prop';
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = false;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = false;
    } else {
      if ($('opt-chain-rig')) $('opt-chain-rig').checked = false;
      if ($('opt-chain-anim')) $('opt-chain-anim').checked = false;
    }
    syncClipsForPreset($('rig-preset').value, true);
  }
  updateScaleModeUI();
  $('bake-controls').style.opacity = uiMode === 'raw' ? '0.45' : '1';
  updatePipelineCta();
  if (state.showRigGuide) updateRigGuide();
}

function setTargetFaces(v) {
  const clamped = Math.max(400, Math.min(25000, parseInt(v, 10) || 8000));
  $('target-faces').value = String(Math.max(600, clamped));
  $('target-faces-num').value = String(clamped);
}

function updatePipelineCta() {
  const rigChk = $('opt-chain-rig');
  const animChk = $('opt-chain-anim');
  const rigPreset = $('rig-preset')?.value || 'biped';
  const rigMode = $('rig-mode')?.value || 'blender_auto';
  const canRig = state.preset !== 'raw' && rigPreset !== 'prop' && rigMode !== 'none';
  if (rigChk) rigChk.disabled = state.preset === 'raw' || rigPreset === 'prop' || rigMode === 'none';
  const willRig = !!(rigChk && rigChk.checked && canRig);
  if (animChk) animChk.disabled = !willRig;
  const willAnim = !!(animChk && animChk.checked && willRig);
  const btn = $('btn-generate');
  if (btn) {
    if (willAnim) btn.textContent = 'Generate → Rig → Animate';
    else if (willRig) btn.textContent = 'Generate → Auto-Rig';
    else btn.textContent = 'Generate 3D Model';
  }
}

function getFormParams() {
  const vs = $('visual-style')?.value || 'pbr_clean';
  return {
    name: $('model-name').value.trim() || 'untitled_model',
    mode: state.preset,
    steps: parseInt($('gen-steps').value, 10) || 35,
    octree_depth: parseInt($('gen-octree').value, 10) || 8,
    seed: parseInt($('gen-seed').value, 10) || 42,
    target_faces: parseInt($('target-faces-num').value, 10) || 8000,
    target_height: parseFloat($('target-height').value) || 1.75,
    scale_mode: $('scale-mode')?.value || 'height',
    snap_grid: parseFloat($('snap-grid')?.value) || 2.0,
    tex_size: parseInt($('tex-size').value, 10) || 512,
    visual_style: vs,
    ps1: vs === 'ps1_retro',
    uv_mode: $('uv-mode').value,
    pivot: $('pivot-mode').value,
    normal_mode: $('normal-mode')?.value || 'project',
    normal_strength: parseFloat($('normal-strength')?.value ?? '1'),
    auto_pbr: !!$('opt-auto-pbr')?.checked,
    front_axis: $('front-axis').value,
    bg_remove: $('bg-remove').value,
    optimize: $('opt-optimize').checked,
  };
}

function populateFormFromModel(m) {
  const p = m.params || {};
  $('model-name').value = m.name || m.id;
  if (p.steps) $('gen-steps').value = p.steps;
  if (p.octree_depth) $('gen-octree').value = String(p.octree_depth);
  if (p.seed !== undefined) $('gen-seed').value = p.seed;
  if (p.target_faces) setTargetFaces(p.target_faces);
  if (p.target_height) $('target-height').value = p.target_height;
  if ($('scale-mode')) $('scale-mode').value = p.scale_mode || (m.mode === 'hand' ? 'longest' : (m.mode === 'modular' ? 'grid' : 'height'));
  if ($('snap-grid') && p.snap_grid !== undefined) $('snap-grid').value = String(p.snap_grid);
  if (p.tex_size) $('tex-size').value = String(p.tex_size);
  if ($('visual-style')) $('visual-style').value = p.visual_style || (p.ps1 ? 'ps1_retro' : 'pbr_clean');
  if ($('opt-auto-pbr')) $('opt-auto-pbr').checked = !!p.auto_pbr;
  if (p.uv_mode) $('uv-mode').value = p.uv_mode;
  else $('uv-mode').value = m.mode === 'prop' ? 'box' : 'front_back';
  if (p.pivot) $('pivot-mode').value = p.pivot;
  else $('pivot-mode').value = 'bottom';
  if ($('normal-mode')) $('normal-mode').value = p.normal_mode || 'project';
  const ns = Number(p.normal_strength ?? 1.0);
  if ($('normal-strength')) $('normal-strength').value = String(ns);
  if ($('normal-strength-val')) $('normal-strength-val').textContent = `${ns.toFixed(2)}×`;
  if (p.front_axis) $('front-axis').value = p.front_axis;
  if (p.bg_remove) $('bg-remove').value = p.bg_remove;
  if (p.optimize !== undefined) $('opt-optimize').checked = !!p.optimize;
  if (m.rig?.preset) $('rig-preset').value = m.rig.preset;
  if (m.rig?.rig_mode) $('rig-mode').value = m.rig.rig_mode;
  if (m.rig?.offsets) {
    const ho = Number(m.rig.offsets.hip_offset ?? 0);
    const so = Number(m.rig.offsets.shoulder_offset ?? 0);
    const ss = Number(m.rig.offsets.shoulder_scale ?? 1);
    const ls = Number(m.rig.offsets.leg_scale ?? 1);
    const tp = Number(m.rig.offsets.tail_pitch ?? 0);
    $('rig-hip-offset').value = String(ho);
    $('rig-hip-val').textContent = ho.toFixed(2);
    if ($('rig-shoulder-offset')) $('rig-shoulder-offset').value = String(so);
    if ($('rig-shoulder-off-val')) $('rig-shoulder-off-val').textContent = so.toFixed(2);
    $('rig-shoulder-scale').value = String(ss);
    $('rig-shoulder-val').textContent = `${ss.toFixed(2)}×`;
    if ($('rig-leg-scale')) $('rig-leg-scale').value = String(ls);
    if ($('rig-leg-val')) $('rig-leg-val').textContent = `${ls.toFixed(2)}×`;
    $('rig-tail-pitch').value = String(tp);
    $('rig-tail-val').textContent = tp.toFixed(2);
  }
  state.jointOverrides = (m.rig?.joint_overrides && typeof m.rig.joint_overrides === 'object')
    ? JSON.parse(JSON.stringify(m.rig.joint_overrides))
    : {};
  syncClipsForPreset($('rig-preset').value, false);
  applyPreset(m.mode || (p.ps1 ? 'ps1' : 'creature'), false);
}

function activeModelStats(m) {
  if (state.meshView === 'animated' && m.animated_stats) return m.animated_stats;
  if (state.meshView === 'rigged' && m.rigged_stats) return m.rigged_stats;
  if (state.meshView === 'raw' && m.raw_stats) return m.raw_stats;
  return m.stats;
}

function activeModelUrl(m) {
  if (state.meshView === 'animated' && m.urls.animated) return m.urls.animated;
  if (state.meshView === 'rigged' && m.urls.rigged) return m.urls.rigged;
  if (state.meshView === 'raw' && m.urls.raw) return m.urls.raw;
  return m.urls.baked || m.urls.raw || null;
}

function updateTopbarForModel(m) {
  if (!m) {
    $('model-stats-pill').textContent = 'No model loaded';
    $('btn-view-atlas').disabled = true;
    if ($('btn-export-pack')) $('btn-export-pack').disabled = true;
    $('btn-download-glb').disabled = true;
    $('btn-open-folder').disabled = true;
    $('btn-rebake').disabled = true;
    if ($('btn-mirror')) $('btn-mirror').disabled = true;
    $('btn-rig').disabled = true;
    $('btn-animate').disabled = true;
    return;
  }
  const st = activeModelStats(m);
  const bonePart = st.bones > 0 ? ` • ${st.bones} bones` : '';
  const clipCnt = Array.isArray(st.animations) ? st.animations.length : 0;
  const clipPart = clipCnt > 0 ? ` • ${clipCnt} clips` : '';
  $('model-stats-pill').textContent = `${(st.triangles || 0).toLocaleString()} tris${bonePart}${clipPart} • ${fmtBytes(st.bytes)} • ${st.height_m || '?'} m`;
  $('btn-view-atlas').disabled = !m.has_atlas;
  if ($('btn-export-pack')) $('btn-export-pack').disabled = !(m.has_baked || m.has_rigged || m.has_animated || m.has_raw);
  $('btn-download-glb').disabled = !(m.has_baked || m.has_rigged || m.has_animated || m.has_raw);
  $('btn-open-folder').disabled = false;
  $('btn-rebake').disabled = state.jobRunning || !m.has_raw;
  if ($('btn-mirror')) $('btn-mirror').disabled = state.jobRunning || !(m.has_baked || m.has_raw);
  $('btn-rig').disabled = state.jobRunning || !(m.has_baked || m.has_raw);
  $('btn-animate').disabled = state.jobRunning || !m.has_rigged;
}

function selectModel(modelId) {
  const m = state.models.find((x) => x.id === modelId);
  if (!m) return;
  state.selectedModel = m;
  state.frontDataUrl = null;
  state.backDataUrl = null;
  state.leftDataUrl = null;
  state.rightDataUrl = null;
  state.normalDataUrl = null;
  state.normal_backDataUrl = null;
  state.backCleared = false;
  state.leftCleared = false;
  state.rightCleared = false;
  state.normalCleared = false;
  state.normal_backCleared = false;

  setSlotPreview('front', m.urls.front, m.has_front ? 'loaded' : '');
  setSlotPreview('back', m.urls.back, m.has_back ? 'loaded' : '');
  setSlotPreview('left', m.urls.left, m.has_left ? 'loaded' : '');
  setSlotPreview('right', m.urls.right, m.has_right ? 'loaded' : '');
  setSlotPreview('normal', m.urls.normal, m.has_normal ? 'loaded' : '');
  setSlotPreview('normal_back', m.urls.normal_back, m.has_normal_back ? 'loaded' : '');
  populateFormFromModel(m);

  // Pick a valid mesh view
  if (state.meshView === 'animated' && !m.has_animated) state.meshView = m.has_rigged ? 'rigged' : (m.has_baked ? 'baked' : 'raw');
  else if (state.meshView === 'rigged' && !m.has_rigged) state.meshView = m.has_baked ? 'baked' : 'raw';
  else if (state.meshView === 'baked' && !m.has_baked) state.meshView = m.has_animated ? 'animated' : (m.has_rigged ? 'rigged' : 'raw');
  else if (state.meshView === 'raw' && !m.has_raw) state.meshView = m.has_baked ? 'baked' : 'rigged';

  document.querySelectorAll('#mesh-mode-group .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.mesh === state.meshView);
    if (b.dataset.mesh === 'baked') b.disabled = !m.has_baked;
    if (b.dataset.mesh === 'rigged') b.disabled = !m.has_rigged;
    if (b.dataset.mesh === 'animated') b.disabled = !m.has_animated;
    if (b.dataset.mesh === 'raw') b.disabled = !m.has_raw;
  });

  const url = activeModelUrl(m);
  const isNearestStyle = ['ps1_retro', 'pixel_3d'].includes(m.params?.visual_style) || !!m.params?.ps1;
  loadGlbUrl(url, !!(isNearestStyle && (state.meshView === 'baked' || state.meshView === 'rigged' || state.meshView === 'animated')));
  updateTopbarForModel(m);
  renderLibrary();
}

function renderLibrary() {
  const host = $('library-cards');
  host.innerHTML = '';
  $('library-count').textContent = `${state.models.length} model${state.models.length === 1 ? '' : 's'}`;
  for (const m of state.models) {
    const card = document.createElement('div');
    card.className = 'model-card' + (state.selectedModel?.id === m.id ? ' selected' : '');
    const thumb = m.urls.front ? `<img src="${m.urls.front}" alt="${m.name}" />` : `<div style="height:68px;background:#121622"></div>`;
    const delBtn = m.builtin ? '' : `<button type="button" class="card-del" title="Delete model">×</button>`;
    const badge = m.has_animated
      ? `<span class="card-badge card-badge-anim">ANIM</span>`
      : (m.has_rigged ? `<span class="card-badge">RIG</span>` : '');
    const clipCnt = m.animated_stats?.animations?.length || 0;
    const subText = m.has_animated && clipCnt
      ? `${m.rigged_stats?.bones || '?'}b • ${clipCnt} clips`
      : (m.has_rigged && m.rigged_stats?.bones
        ? `${(m.stats.triangles || 0).toLocaleString()}t • ${m.rigged_stats.bones}b`
        : `${(m.stats.triangles || 0).toLocaleString()} tris`);
    card.innerHTML = `
      ${thumb}
      ${badge}
      ${delBtn}
      <div class="card-body">
        <div class="card-name">${m.name}</div>
        <div class="card-sub">${subText}</div>
      </div>
    `;
    card.addEventListener('click', (e) => {
      if (e.target.classList.contains('card-del')) return;
      if (state.stageMode) {
        addModelToStage(m);
        return;
      }
      selectModel(m.id);
    });
    const dBtn = card.querySelector('.card-del');
    if (dBtn) {
      dBtn.addEventListener('click', async (e) => {
        e.stopPropagation();
        if (!confirm(`Delete "${m.name}"?`)) return;
        const r = await fetch('/api/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ model_id: m.id }),
        });
        if (!r.ok) {
          const j = await r.json().catch(() => ({}));
          toast(j.error || 'Delete failed', 'err');
          return;
        }
        toast(`Deleted ${m.name}`, 'ok');
        await refreshModels(state.selectedModel?.id === m.id ? null : state.selectedModel?.id);
      });
    }
    host.appendChild(card);
  }
}

function updateGpuPillWarm() {
  const pill = $('gpu-pill');
  if (state.gpuBaseLabel) {
    pill.textContent = state.workerWarm ? `${state.gpuBaseLabel} • Warm` : state.gpuBaseLabel;
  }
  const unloadBtn = $('btn-unload-gpu');
  if (unloadBtn) {
    unloadBtn.classList.toggle('hidden', !(state.workerWarm && !state.jobRunning));
  }
}

async function refreshDoctor() {
  try {
    const r = await fetch('/api/doctor');
    const d = await r.json();
    const pill = $('gpu-pill');
    const sub = $('brand-sub');
    state.workerWarm = !!d.worker_warm;
    const dev = d.active_device || '';
    if (d.ready && dev === 'cuda' && d.cuda_available) {
      const shortName = (d.cuda_device || (d.is_rocm ? 'AMD ROCm GPU' : 'NVIDIA CUDA GPU')).replace(/\s+/g, ' ').trim();
      const gb = d.cuda_memory_mb ? (d.cuda_memory_mb / 1024).toFixed(1) : '?';
      const tag = d.is_rocm ? 'ROCm' : 'CUDA';
      state.gpuBaseLabel = `${shortName} • ${gb} GB ${tag}`;
      if (sub) sub.textContent = `MIT • Offline • ${shortName} (${tag})`;
      pill.className = 'pill pill-ok';
      updateGpuPillWarm();
    } else if (d.ready && d.xpu_available && (dev === 'xpu' || !dev)) {
      const shortName = (d.xpu_device || 'Intel Arc').replace('Intel(R)', '').replace('(TM)', '').replace('Graphics', '').replace(/\s+/g, ' ').trim();
      const gb = d.xpu_memory_mb ? (d.xpu_memory_mb / 1024).toFixed(1) : '?';
      state.gpuBaseLabel = `${shortName} • ${gb} GB XPU`;
      if (sub) sub.textContent = `MIT • Offline • ${shortName} (XPU)`;
      pill.className = 'pill pill-ok';
      updateGpuPillWarm();
    } else if (d.ready && d.mps_available && dev === 'mps') {
      state.gpuBaseLabel = 'Apple Silicon • MPS';
      if (sub) sub.textContent = 'MIT • Offline • Apple Silicon (MPS)';
      pill.className = 'pill pill-ok';
      updateGpuPillWarm();
    } else if (d.ready && dev === 'cpu') {
      state.gpuBaseLabel = 'CPU Mode (fp32)';
      if (sub) sub.textContent = 'MIT • Offline • CPU Mode';
      pill.className = 'pill pill-muted';
      updateGpuPillWarm();
    } else if (d.ready && d.cuda_available) {
      state.gpuBaseLabel = `${d.cuda_device || 'CUDA GPU'}`;
      if (sub) sub.textContent = `MIT • Offline • ${state.gpuBaseLabel}`;
      pill.className = 'pill pill-ok';
      updateGpuPillWarm();
    } else {
      state.gpuBaseLabel = '';
      if (sub) sub.textContent = 'MIT • Offline • Local 3D Studio';
      pill.textContent = d.error ? 'GPU not ready' : 'Check doctor';
      pill.className = 'pill pill-err';
      pill.title = JSON.stringify(d, null, 2);
      updateGpuPillWarm();
    }
  } catch (e) {
    state.gpuBaseLabel = '';
    $('gpu-pill').textContent = 'Offline';
    $('gpu-pill').className = 'pill pill-err';
    updateGpuPillWarm();
  }
}

async function refreshModels(preferId = null) {
  const r = await fetch('/api/models');
  const data = await r.json();
  state.models = data.models || [];
  renderLibrary();
  if (preferId && state.models.some((m) => m.id === preferId)) {
    selectModel(preferId);
  } else if (!state.selectedModel && state.models.length > 0) {
    selectModel(state.models[0].id);
  } else if (state.selectedModel && !state.models.some((m) => m.id === state.selectedModel.id)) {
    state.selectedModel = null;
    if (state.models.length > 0) selectModel(state.models[0].id);
    else {
      clearViewportModel();
      $('vp-empty').classList.remove('hidden');
      updateTopbarForModel(null);
    }
  }
}

function setBusy(busy) {
  state.jobRunning = busy;
  $('btn-generate').disabled = busy;
  $('btn-rebake').disabled = busy || !state.selectedModel?.has_raw;
  if ($('btn-mirror')) $('btn-mirror').disabled = busy || !(state.selectedModel?.has_baked || state.selectedModel?.has_raw);
  $('btn-rig').disabled = busy || !(state.selectedModel?.has_baked || state.selectedModel?.has_raw);
  $('btn-animate').disabled = busy || !state.selectedModel?.has_rigged;
  const cancelBtn = $('btn-cancel-job');
  if (cancelBtn) cancelBtn.classList.toggle('hidden', !busy);
  updateGpuPillWarm();
}

function startPolling() {
  clearInterval(state.pollTimer);
  $('job-drawer').classList.remove('hidden');
  state.pollTimer = setInterval(pollJob, 700);
  pollJob();
}

async function pollJob() {
  try {
    const r = await fetch('/api/job');
    const j = await r.json();
    $('job-stage').textContent = j.stage || j.status;
    $('job-elapsed').textContent = `${(j.elapsed_s || 0).toFixed(1)}s`;
    $('job-progress').style.width = `${j.progress || 0}%`;
    const logsEl = $('job-logs');
    logsEl.textContent = (j.logs || []).join('\n');
    logsEl.scrollTop = logsEl.scrollHeight;

    state.workerWarm = !!j.worker_warm;
    const dot = $('job-dot');
    dot.className = 'job-dot' + (j.status === 'done' ? ' done' : (j.status === 'error' || j.status === 'canceled') ? ' error' : '');

    if (j.status === 'running') {
      setBusy(true);
    } else {
      clearInterval(state.pollTimer);
      setBusy(false);
      if (j.status === 'done' && j.model_id) {
        if (j.kind === 'stage_export') {
          toast('Combined stage GLB exported & saved to library!', 'ok');
          await refreshModels(state.stageMode ? state.selectedModel?.id : j.model_id);
          return;
        }
        if (j.kind === 'animate') {
          toast('Animations baked!', 'ok');
          state.meshView = 'animated';
          setRigGuideVisible(false);
        } else if (j.kind === 'rig') {
          toast('Auto-rig complete!', 'ok');
          state.meshView = 'rigged';
          setRigGuideVisible(false);
          state.showSkeleton = true;
          $('btn-skeleton')?.classList.add('active');
        } else {
          const fv = j.final_view || (state.preset === 'raw' ? 'raw' : 'baked');
          if (fv === 'animated') {
            toast('Generated, rigged & animated!', 'ok');
            setRigGuideVisible(false);
          } else if (fv === 'rigged') {
            toast('Generated & auto-rigged!', 'ok');
            setRigGuideVisible(false);
            state.showSkeleton = true;
            $('btn-skeleton')?.classList.add('active');
          } else {
            toast(j.kind === 'rebake' ? 'Re-bake complete!' : '3D model generated!', 'ok');
          }
          state.meshView = fv;
        }
        await refreshModels(j.model_id);
      } else if (j.status === 'canceled') {
        toast('Job canceled', 'err');
      } else if (j.status === 'error') {
        logsEl.classList.remove('hidden');
        toast(j.error || 'Job failed', 'err');
      }
    }
  } catch (e) {
    console.error('pollJob error:', e);
  }
}

async function handleGenerate() {
  if (!state.frontDataUrl && !state.selectedModel?.has_front) {
    toast('Drop a Front concept image first!', 'err');
    return;
  }
  let frontUrl = state.frontDataUrl;
  let backUrl = state.backDataUrl;
  let leftUrl = state.leftDataUrl;
  let rightUrl = state.rightDataUrl;
  let normalUrl = state.normalDataUrl;
  let normalBackUrl = state.normal_backDataUrl;
  // Allow re-generating from currently loaded model's images if user didn't drop new ones
  if (!frontUrl && state.selectedModel?.urls?.front) {
    frontUrl = await urlToDataUrl(state.selectedModel.urls.front);
  }
  if (!backUrl && !state.backCleared && state.selectedModel?.urls?.back) {
    backUrl = await urlToDataUrl(state.selectedModel.urls.back);
  }
  if (!leftUrl && !state.leftCleared && state.selectedModel?.urls?.left) {
    leftUrl = await urlToDataUrl(state.selectedModel.urls.left);
  }
  if (!rightUrl && !state.rightCleared && state.selectedModel?.urls?.right) {
    rightUrl = await urlToDataUrl(state.selectedModel.urls.right);
  }
  if (!normalUrl && !state.normalCleared && state.selectedModel?.urls?.normal) {
    normalUrl = await urlToDataUrl(state.selectedModel.urls.normal);
  }
  if (!normalBackUrl && !state.normal_backCleared && state.selectedModel?.urls?.normal_back) {
    normalBackUrl = await urlToDataUrl(state.selectedModel.urls.normal_back);
  }
  const rigChk = $('opt-chain-rig');
  const animChk = $('opt-chain-anim');
  const rigPreset = $('rig-preset').value;
  const rigMode = $('rig-mode').value;
  const autoRig = !!(rigChk && !rigChk.disabled && rigChk.checked && rigPreset !== 'prop' && rigMode !== 'none');
  const autoAnimate = !!(animChk && !animChk.disabled && animChk.checked && autoRig);
  const clips = Array.from(document.querySelectorAll('#anim-clips-grid input:checked')).map((el) => el.value);

  const payload = {
    ...getFormParams(),
    front_data_url: frontUrl,
    back_data_url: backUrl || null,
    left_data_url: leftUrl || null,
    right_data_url: rightUrl || null,
    normal_data_url: normalUrl || null,
    normal_back_data_url: normalBackUrl || null,
    auto_rig: autoRig,
    rig: {
      preset: rigPreset,
      rig_mode: rigMode,
      normalize: $('opt-rig-normalize').checked,
      ...getRigOffsets(),
      joint_overrides: state.jointOverrides || {},
    },
    auto_animate: autoAnimate,
    animate: {
      clips,
      in_place: $('opt-anim-inplace').checked,
      external_data_url: autoAnimate ? (state.extAnimDataUrl || null) : null,
      external_filename: autoAnimate ? (state.extAnimName || null) : null,
    },
  };
  setBusy(true);
  const r = await fetch('/api/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Failed to start generation', 'err');
    return;
  }
  startPolling();
}

async function handleRebake() {
  if (!state.selectedModel?.has_raw) return;
  const payload = {
    ...getFormParams(),
    model_id: state.selectedModel.id,
    front_data_url: state.frontDataUrl || null,
    back_data_url: state.backDataUrl || null,
    left_data_url: state.leftDataUrl || null,
    right_data_url: state.rightDataUrl || null,
    normal_data_url: state.normalDataUrl || null,
    normal_back_data_url: state.normal_backDataUrl || null,
    clear_back: state.backCleared,
    clear_left: state.leftCleared,
    clear_right: state.rightCleared,
    clear_normal: state.normalCleared,
    clear_normal_back: state.normal_backCleared,
  };
  setBusy(true);
  const r = await fetch('/api/rebake', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Failed to start re-bake', 'err');
    return;
  }
  startPolling();
}

async function handleRig(autoAnimate = false) {
  if (!state.selectedModel || !(state.selectedModel.has_baked || state.selectedModel.has_raw)) return;
  const clips = Array.from(document.querySelectorAll('#anim-clips-grid input:checked')).map((el) => el.value);
  const payload = {
    model_id: state.selectedModel.id,
    preset: $('rig-preset').value,
    rig_mode: $('rig-mode').value,
    normalize: $('opt-rig-normalize').checked,
    front_axis: $('front-axis').value,
    ...getRigOffsets(),
    joint_overrides: state.jointOverrides || {},
    auto_animate: Boolean(autoAnimate),
    animate: {
      clips,
      in_place: $('opt-anim-inplace')?.checked ?? true,
    },
  };
  setBusy(true);
  const r = await fetch('/api/rig', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Failed to start auto-rig', 'err');
    return;
  }
  startPolling();
}

async function handleAnimate() {
  if (!state.selectedModel?.has_rigged) return;
  const clips = Array.from(document.querySelectorAll('#anim-clips-grid input:checked')).map((el) => el.value);
  if (!clips.length && !state.extAnimDataUrl) {
    toast('Select at least one clip or attach a .glb/.fbx file!', 'err');
    return;
  }
  const payload = {
    model_id: state.selectedModel.id,
    clips,
    in_place: $('opt-anim-inplace').checked,
    external_data_url: state.extAnimDataUrl || null,
    external_filename: state.extAnimName || null,
  };
  setBusy(true);
  const r = await fetch('/api/animate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Failed to bake animations', 'err');
    return;
  }
  startPolling();
}

async function urlToDataUrl(url) {
  const blob = await (await fetch(url)).blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

// ---------------- Event Wiring ----------------
wireDropzone('front');
wireDropzone('back');
wireDropzone('left');
wireDropzone('right');
wireDropzone('normal');
wireDropzone('normal_back');

$('normal-strength')?.addEventListener('input', (e) => {
  const v = parseFloat(e.target.value);
  if ($('normal-strength-val')) $('normal-strength-val').textContent = `${v.toFixed(2)}×`;
});

$('target-faces').addEventListener('input', (e) => setTargetFaces(e.target.value));
$('target-faces-num').addEventListener('change', (e) => setTargetFaces(e.target.value));

document.querySelectorAll('.preset-btn').forEach((b) => {
  b.addEventListener('click', () => applyPreset(b.dataset.preset));
});

document.querySelectorAll('#mesh-mode-group .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    if (!state.selectedModel || b.disabled) return;
    state.meshView = b.dataset.mesh;
    if (state.meshView === 'animated' && state.showRigGuide) setRigGuideVisible(false);
    document.querySelectorAll('#mesh-mode-group .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
    const url = activeModelUrl(state.selectedModel);
    const isNearestStyle = ['ps1_retro', 'pixel_3d'].includes(state.selectedModel.params?.visual_style) || !!state.selectedModel.params?.ps1;
  loadGlbUrl(url, !!(isNearestStyle && (state.meshView === 'baked' || state.meshView === 'rigged' || state.meshView === 'animated')));
    updateTopbarForModel(state.selectedModel);
  });
});

document.querySelectorAll('#pose-mode-group .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    state.poseMode = b.dataset.pose;
    document.querySelectorAll('#pose-mode-group .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
    if (state.poseMode === 'rest') resetRigPose();
  });
});

$('btn-skeleton').addEventListener('click', () => {
  state.showSkeleton = !state.showSkeleton;
  $('btn-skeleton').classList.toggle('active', state.showSkeleton);
  if (state.skeletonHelper) state.skeletonHelper.visible = state.showSkeleton;
});

$('btn-rig-guide')?.addEventListener('click', () => {
  setRigGuideVisible(!state.showRigGuide);
});

$('rig-preset')?.addEventListener('change', () => {
  state.jointOverrides = {};
  syncClipsForPreset($('rig-preset').value, true);
  updatePipelineCta();
  if (state.meshVerts?.length) setRigGuideVisible(true);
});
$('rig-mode')?.addEventListener('change', updatePipelineCta);
$('opt-chain-rig')?.addEventListener('change', updatePipelineCta);
$('opt-chain-anim')?.addEventListener('change', updatePipelineCta);
$('rig-offsets-details')?.addEventListener('toggle', (e) => {
  if (e.target.open && state.meshVerts?.length) setRigGuideVisible(true);
});

$('light-preset').addEventListener('change', (e) => {
  state.lightMode = e.target.value;
  applyLighting();
});

$('btn-light-panel').addEventListener('click', () => {
  const pop = $('light-popover');
  const open = pop.classList.toggle('hidden') === false;
  $('btn-light-panel').classList.toggle('active', open);
});

$('lp-key').addEventListener('input', (e) => {
  state.keyScale = parseFloat(e.target.value);
  $('lp-key-val').textContent = `${state.keyScale.toFixed(2)}×`;
  applyLighting();
});
$('lp-angle').addEventListener('input', (e) => {
  state.lightAngle = parseInt(e.target.value, 10) || 0;
  $('lp-angle-val').textContent = `${state.lightAngle}°`;
  applyLighting();
});
$('lp-fill').addEventListener('input', (e) => {
  state.fillScale = parseFloat(e.target.value);
  $('lp-fill-val').textContent = `${state.fillScale.toFixed(2)}×`;
  applyLighting();
});
document.querySelectorAll('#backdrop-group .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    state.backdrop = b.dataset.bg;
    applyLighting();
  });
});
$('lp-grid').addEventListener('change', (e) => {
  state.showGrid = e.target.checked;
  applyLighting();
});

const onRigOffsetInput = (id, valId, fmt) => {
  $(id)?.addEventListener('input', (e) => {
    const v = parseFloat(e.target.value);
    if ($(valId)) $(valId).textContent = fmt(v);
    if (!state.showRigGuide && state.meshVerts?.length) state.showRigGuide = true;
    updateRigGuide();
  });
};
onRigOffsetInput('rig-hip-offset', 'rig-hip-val', (v) => v.toFixed(2));
onRigOffsetInput('rig-shoulder-offset', 'rig-shoulder-off-val', (v) => v.toFixed(2));
onRigOffsetInput('rig-shoulder-scale', 'rig-shoulder-val', (v) => `${v.toFixed(2)}×`);
onRigOffsetInput('rig-leg-scale', 'rig-leg-val', (v) => `${v.toFixed(2)}×`);
onRigOffsetInput('rig-tail-pitch', 'rig-tail-val', (v) => v.toFixed(2));

$('btn-reset-rig-offsets')?.addEventListener('click', () => {
  $('rig-hip-offset').value = '0'; $('rig-hip-val').textContent = '0.00';
  if ($('rig-shoulder-offset')) { $('rig-shoulder-offset').value = '0'; $('rig-shoulder-off-val').textContent = '0.00'; }
  $('rig-shoulder-scale').value = '1'; $('rig-shoulder-val').textContent = '1.00×';
  if ($('rig-leg-scale')) { $('rig-leg-scale').value = '1'; $('rig-leg-val').textContent = '1.00×'; }
  $('rig-tail-pitch').value = '0'; $('rig-tail-val').textContent = '0.00';
  state.jointOverrides = {};
  updateRigGuide();
});

$('btn-rgh-reset')?.addEventListener('click', () => {
  state.jointOverrides = {};
  updateRigGuide();
  toast('Reset custom joint points', 'ok');
});
$('btn-rgh-apply')?.addEventListener('click', () => handleRig(false));
$('btn-rgh-apply-anim')?.addEventListener('click', () => handleRig(true));

$('btn-wireframe').addEventListener('click', () => setWireframe(!state.wireframe));
$('btn-autospin').addEventListener('click', () => {
  state.autoSpin = !state.autoSpin;
  $('btn-autospin').classList.toggle('active', state.autoSpin);
});
$('btn-reset-cam').addEventListener('click', () => {
  if (state.currentRoot) {
    modelGroup.rotation.set(0, 0, 0);
    frameObject(modelGroup);
  }
});
$('btn-snapshot').addEventListener('click', () => {
  renderer.render(scene, camera);
  const a = document.createElement('a');
  a.href = canvas.toDataURL('image/png');
  a.download = `${state.selectedModel?.id || 'triposg'}_snapshot.png`;
  a.click();
});

$('anim-clip-select').addEventListener('change', (e) => {
  playGltfClip(parseInt(e.target.value, 10) || 0);
});
$('btn-anim-play').addEventListener('click', () => {
  state.animPlaying = !state.animPlaying;
  $('btn-anim-play').textContent = state.animPlaying ? 'Pause' : 'Play';
  $('btn-anim-play').classList.toggle('active', state.animPlaying);
});
$('anim-scrub').addEventListener('input', (e) => {
  if (!state.mixer || !state.activeAction) return;
  const dur = state.activeAction.getClip().duration || 1;
  state.activeAction.time = parseFloat(e.target.value) * dur;
  state.mixer.update(0);
  $('anim-time').textContent = `${state.activeAction.time.toFixed(1)}s`;
});
$('anim-speed').addEventListener('change', (e) => {
  state.animSpeed = parseFloat(e.target.value) || 1.0;
});

$('btn-pick-ext-anim').addEventListener('click', () => $('file-ext-anim').click());
$('file-ext-anim').addEventListener('change', (e) => {
  const f = e.target.files?.[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => {
    state.extAnimDataUrl = reader.result;
    state.extAnimName = f.name;
    $('ext-anim-name').textContent = f.name;
    $('clear-ext-anim').classList.remove('hidden');
  };
  reader.readAsDataURL(f);
  e.target.value = '';
});
$('clear-ext-anim').addEventListener('click', () => {
  state.extAnimDataUrl = null;
  state.extAnimName = '';
  $('ext-anim-name').textContent = 'Optional CC0 clip';
  $('clear-ext-anim').classList.add('hidden');
});

$('scale-mode')?.addEventListener('change', updateScaleModeUI);
$('visual-style')?.addEventListener('change', (e) => applyVisualStylePreset(e.target.value));
$('btn-mirror')?.addEventListener('click', async () => {
  if (!state.selectedModel) return;
  setBusy(true);
  const r = await fetch('/api/mirror', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: state.selectedModel.id }),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Mirror failed', 'err');
    return;
  }
  startPolling();
});

$('btn-export-pack')?.addEventListener('click', async () => {
  if (!state.selectedModel) return;
  const btn = $('btn-export-pack');
  btn.disabled = true;
  const prev = btn.textContent;
  btn.textContent = 'Packing...';
  try {
    const r = await fetch('/api/export-pack', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model_id: state.selectedModel.id }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.download_url) {
      toast(d.error || 'Export pack failed', 'err');
      return;
    }
    const a = document.createElement('a');
    a.href = d.download_url;
    a.click();
    toast(`Exported game pack (${fmtBytes(d.bytes)})`, 'ok');
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
});

// Batch Queue Modal
function renderBatchList(serverItems = null) {
  const host = $('batch-list');
  if (!host) return;
  const rows = serverItems || state.batchItems.map((it, i) => ({ name: it.name, status: 'queued', index: i }));
  host.innerHTML = '';
  rows.forEach((it) => {
    const el = document.createElement('div');
    el.className = 'batch-item';
    el.innerHTML = `<span>${it.name}</span><span class="batch-pill ${it.status || ''}">${it.status || 'queued'}</span>`;
    host.appendChild(el);
  });
  if ($('btn-batch-run')) $('btn-batch-run').disabled = state.batchItems.length === 0 || state.jobRunning;
}

$('btn-batch-modal')?.addEventListener('click', () => $('batch-modal')?.classList.remove('hidden'));
$('btn-close-batch')?.addEventListener('click', () => $('batch-modal')?.classList.add('hidden'));
$('batch-modal')?.addEventListener('click', (e) => { if (e.target === $('batch-modal')) $('batch-modal').classList.add('hidden'); });
$('drop-batch')?.addEventListener('click', () => $('file-batch')?.click());
$('drop-batch')?.addEventListener('dragover', (e) => { e.preventDefault(); $('drop-batch').classList.add('dragover'); });
$('drop-batch')?.addEventListener('dragleave', () => $('drop-batch').classList.remove('dragover'));
$('drop-batch')?.addEventListener('drop', (e) => {
  e.preventDefault();
  $('drop-batch').classList.remove('dragover');
  if (e.dataTransfer?.files?.length) addBatchFiles(e.dataTransfer.files);
});
$('file-batch')?.addEventListener('change', (e) => {
  if (e.target.files?.length) addBatchFiles(e.target.files);
  e.target.value = '';
});
function addBatchFiles(files) {
  Array.from(files).forEach((f) => {
    if (!f.type.startsWith('image/')) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.batchItems.push({ name: f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' '), front_data_url: reader.result });
      renderBatchList();
    };
    reader.readAsDataURL(f);
  });
}
$('btn-batch-clear')?.addEventListener('click', () => { state.batchItems = []; renderBatchList(); });
$('btn-batch-run')?.addEventListener('click', async () => {
  if (!state.batchItems.length) return;
  const rigChk = $('opt-chain-rig'), animChk = $('opt-chain-anim');
  const rigPreset = $('rig-preset').value, rigMode = $('rig-mode').value;
  const autoRig = !!(rigChk && !rigChk.disabled && rigChk.checked && rigPreset !== 'prop' && rigMode !== 'none');
  const autoAnimate = !!(animChk && !animChk.disabled && animChk.checked && autoRig);
  const clips = Array.from(document.querySelectorAll('#anim-clips-grid input:checked')).map((el) => el.value);
  const settings = {
    ...getFormParams(),
    auto_rig: autoRig,
    rig: { preset: rigPreset, rig_mode: rigMode, normalize: $('opt-rig-normalize').checked, ...getRigOffsets() },
    auto_animate: autoAnimate,
    animate: { clips, in_place: $('opt-anim-inplace').checked },
  };
  const r = await fetch('/api/batch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items: state.batchItems, settings }),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { toast(d.error || 'Batch failed to start', 'err'); return; }
  toast(`Batch started (${d.count} items)`, 'ok');
  startPolling();
  clearInterval(state.batchTimer);
  state.batchTimer = setInterval(async () => {
    const br = await fetch('/api/batch').then((x) => x.json()).catch(() => null);
    if (!br) return;
    renderBatchList(br.items);
    if (!br.running) { clearInterval(state.batchTimer); await refreshModels(); }
  }, 1000);
});

$('btn-generate').addEventListener('click', handleGenerate);
$('btn-rebake').addEventListener('click', handleRebake);
$('btn-rig').addEventListener('click', () => handleRig(false));
$('btn-animate').addEventListener('click', handleAnimate);
$('btn-toggle-logs').addEventListener('click', () => $('job-logs').classList.toggle('hidden'));
$('btn-hide-drawer').addEventListener('click', () => $('job-drawer').classList.add('hidden'));
$('btn-cancel-job').addEventListener('click', async () => {
  $('btn-cancel-job').disabled = true;
  try {
    await fetch('/api/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    toast('Canceling job...', 'err');
  } finally {
    setTimeout(() => { $('btn-cancel-job').disabled = false; }, 1200);
  }
});
$('btn-unload-gpu').addEventListener('click', async () => {
  const r = await fetch('/api/worker/unload', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  if (r.ok) {
    state.workerWarm = false;
    updateGpuPillWarm();
    toast('GPU VRAM freed', 'ok');
  } else {
    const j = await r.json().catch(() => ({}));
    toast(j.error || 'Could not unload GPU', 'err');
  }
});

$('btn-download-glb').addEventListener('click', () => {
  if (!state.selectedModel) return;
  const m = state.selectedModel;
  let key = 'raw';
  if (state.meshView === 'animated' && m.has_animated) key = 'animated';
  else if (state.meshView === 'rigged' && m.has_rigged) key = 'rigged';
  else if (state.meshView === 'baked' && m.has_baked) key = 'baked';
  else if (m.has_animated) key = 'animated';
  else if (m.has_baked) key = 'baked';
  else if (m.has_rigged) key = 'rigged';
  const url = `/api/files/${m.id}/${key}?download=1`;
  const a = document.createElement('a');
  a.href = url;
  a.click();
});

$('btn-open-folder').addEventListener('click', async () => {
  if (!state.selectedModel) return;
  await fetch('/api/open-folder', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model_id: state.selectedModel.id }),
  });
});

$('btn-view-atlas').addEventListener('click', () => {
  if (!state.selectedModel?.urls?.atlas) return;
  $('atlas-modal-img').src = state.selectedModel.urls.atlas;
  $('atlas-download-link').href = `/api/files/${state.selectedModel.id}/atlas?download=1`;
  $('atlas-modal').classList.remove('hidden');
});
$('btn-close-atlas').addEventListener('click', () => $('atlas-modal').classList.add('hidden'));
$('atlas-modal').addEventListener('click', (e) => {
  if (e.target === $('atlas-modal')) $('atlas-modal').classList.add('hidden');
});

// ---------------- Stage / Assembly Mode ----------------
const SOCKET_PRIORITY = ['GripSocket', 'TipSocket', 'RightHand', 'LeftHand', 'Head', 'Palm', 'Wrist', 'Chest', 'Neck', 'Forearm'];

function getStageItem(uid) {
  return state.stageItems.find((it) => it.uid === uid) || null;
}

function setStageGizmoMode(mode) {
  state.stageGizmoMode = mode;
  transformControls.setMode(mode);
  document.querySelectorAll('#stage-gizmo-group .seg-btn, #stage-tb-gizmo .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.gizmo === mode);
  });
}

function applyStageSnap() {
  if (state.stageSnap) {
    transformControls.setTranslationSnap(0.05);
    transformControls.setRotationSnap(THREE.MathUtils.degToRad(15));
    transformControls.setScaleSnap(0.05);
  } else {
    transformControls.setTranslationSnap(null);
    transformControls.setRotationSnap(null);
    transformControls.setScaleSnap(null);
  }
}

function setStageFpsCam(on) {
  state.stageFpsCam = !!on;
  $('btn-stage-fps-cam')?.classList.toggle('active', state.stageFpsCam);
  $('btn-stage-tb-fps')?.classList.toggle('active', state.stageFpsCam);
  if (state.stageFpsCam) {
    camera.fov = 70;
    camera.updateProjectionMatrix();
    camera.position.set(0.0, 0.24, 0.56);
    controls.target.set(0.0, 0.14, -0.35);
    controls.update();
  } else {
    camera.fov = 40;
    camera.updateProjectionMatrix();
    camera.position.set(0.85, 0.55, 1.35);
    controls.target.set(0.0, 0.18, 0.0);
    controls.update();
  }
}

function setStageMode(on) {
  state.stageMode = !!on;
  $('btn-stage-mode')?.classList.toggle('active', state.stageMode);
  $('single-sidebar-panels')?.classList.toggle('hidden', state.stageMode);
  $('stage-sidebar-panels')?.classList.toggle('hidden', !state.stageMode);

  // Viewport toolbar switch
  $('mesh-mode-group')?.classList.toggle('hidden', state.stageMode);
  $('btn-rig-guide')?.classList.toggle('hidden', state.stageMode);
  $('stage-toolbar')?.classList.toggle('hidden', !state.stageMode);
  if (state.stageMode) {
    $('rig-toolbar')?.classList.add('hidden');
    $('rig-guide-hud')?.classList.add('hidden');
    modelGroup.visible = false;
    if (state.skeletonHelper) state.skeletonHelper.visible = false;
    stageGroup.visible = true;
    const sel = getStageItem(state.selectedStageUid);
    if (sel) {
      transformControls.attach(sel.anchorGroup);
      tcHelper.visible = true;
    } else {
      transformControls.detach();
      tcHelper.visible = false;
    }
    renderStageList();
    renderStageInspector();
    if (!state.stageItems.length) {
      toast('Stage Mode: click any Saved Model below to add it', 'ok');
    }
  } else {
    transformControls.detach();
    tcHelper.visible = false;
    stageGroup.visible = false;
    modelGroup.visible = true;
    if (state.skeletonHelper) state.skeletonHelper.visible = state.showSkeleton;
    camera.fov = 40;
    camera.updateProjectionMatrix();
    if (state.meshView === 'rigged' || state.meshView === 'animated') {
      $('rig-toolbar')?.classList.remove('hidden');
    }
    updateRigGuideHud();
  }
}

function isStageDescendant(candUid, ancestorUid) {
  let cur = getStageItem(candUid);
  const guard = new Set();
  while (cur && cur.parentUid) {
    if (cur.parentUid === ancestorUid) return true;
    if (guard.has(cur.uid)) break;
    guard.add(cur.uid);
    cur = getStageItem(cur.parentUid);
  }
  return false;
}

function getStageItemWorldRestMatrix(uid) {
  const it = getStageItem(uid);
  if (!it) return new THREE.Matrix4();
  it.anchorGroup.updateMatrix();
  const localM = it.anchorGroup.matrix.clone();
  if (!it.parentUid) return localM;
  const parent = getStageItem(it.parentUid);
  if (!parent) return localM;
  const pWorld = getStageItemWorldRestMatrix(parent.uid);
  if (it.socketBone && parent.boneRestLocalToRoot[it.socketBone]) {
    pWorld.multiply(parent.boneRestLocalToRoot[it.socketBone]);
  }
  return pWorld.multiply(localM);
}

function selectStageItem(uid) {
  state.selectedStageUid = uid || null;
  const it = getStageItem(state.selectedStageUid);
  if (state.stageMode && it) {
    transformControls.attach(it.anchorGroup);
    tcHelper.visible = true;
  } else {
    transformControls.detach();
    tcHelper.visible = false;
  }
  renderStageList();
  renderStageInspector();
}

function setStageItemClip(uid, clipName) {
  const it = getStageItem(uid);
  if (!it) return;
  it.activeClipName = clipName || '';
  if (it.mixer) {
    it.mixer.stopAllAction();
    it.activeAction = null;
    if (it.activeClipName) {
      const clipObj = it.clips.find((c) => c.name === it.activeClipName);
      if (clipObj) {
        const act = it.mixer.clipAction(clipObj);
        act.reset();
        act.play();
        it.activeAction = act;
      }
    } else {
      // Reset bones to exact rest pose
      it.gltfRoot.traverse((o) => {
        if (o.isBone && it.boneRestPose[o.name]) {
          o.position.copy(it.boneRestPose[o.name].pos);
          o.quaternion.copy(it.boneRestPose[o.name].quat);
          o.scale.copy(it.boneRestPose[o.name].scale);
        }
      });
    }
  }
  renderStageList();
}

function attachStageItem(uid, newParentUid, newSocketBone, snapOrigin = false) {
  const it = getStageItem(uid);
  if (!it) return;
  const pUid = newParentUid || null;
  if (pUid === uid || (pUid && isStageDescendant(pUid, uid))) {
    toast('Cannot parent an item to itself or its descendant.', 'err');
    renderStageInspector();
    return;
  }
  const sBone = pUid && newSocketBone ? newSocketBone : '';
  const wasAttached = state.selectedStageUid === uid;
  if (wasAttached) transformControls.detach();

  if (it.anchorGroup.parent) it.anchorGroup.parent.remove(it.anchorGroup);
  if (pUid) {
    const parent = getStageItem(pUid);
    if (parent && sBone && parent.bonesByName[sBone]) {
      parent.bonesByName[sBone].add(it.anchorGroup);
    } else if (parent) {
      parent.anchorGroup.add(it.anchorGroup);
    } else {
      stageGroup.add(it.anchorGroup);
    }
  } else {
    stageGroup.add(it.anchorGroup);
  }
  it.parentUid = pUid;
  it.socketBone = sBone;
  if (snapOrigin) {
    it.anchorGroup.position.set(0, 0, 0);
    it.anchorGroup.rotation.set(0, 0, 0);
  }
  if (wasAttached && state.stageMode) {
    transformControls.attach(it.anchorGroup);
    tcHelper.visible = true;
  }
  renderStageList();
  renderStageInspector();
}

function removeStageItem(uid) {
  const idx = state.stageItems.findIndex((x) => x.uid === uid);
  if (idx < 0) return;
  const it = state.stageItems[idx];
  // Re-parent any children back to world
  for (const ch of state.stageItems) {
    if (ch.parentUid === uid) attachStageItem(ch.uid, null, '', false);
  }
  if (state.selectedStageUid === uid) {
    transformControls.detach();
    tcHelper.visible = false;
    state.selectedStageUid = null;
  }
  if (it.mixer) it.mixer.stopAllAction();
  if (it.anchorGroup.parent) it.anchorGroup.parent.remove(it.anchorGroup);
  state.stageItems.splice(idx, 1);
  renderStageList();
  renderStageInspector();
}

async function addModelToStage(m, opts = {}) {
  let variant = opts.variant || '';
  let glbUrl = '';
  if (variant && m.urls?.[variant]) {
    glbUrl = m.urls[variant];
  } else if (m.urls?.animated) { variant = 'animated'; glbUrl = m.urls.animated; }
  else if (m.urls?.rigged) { variant = 'rigged'; glbUrl = m.urls.rigged; }
  else if (m.urls?.baked) { variant = 'baked'; glbUrl = m.urls.baked; }
  else if (m.urls?.raw) { variant = 'raw'; glbUrl = m.urls.raw; }
  if (!glbUrl) {
    toast(`Model "${m.name}" has no loadable GLB`, 'err');
    return null;
  }

  return new Promise((resolve) => {
    loader.load(
      glbUrl,
      (gltf) => {
        const root = gltf.scene;
        const anchor = new THREE.Group();
        anchor.name = `StageAnchor_${m.id}`;
        anchor.add(root);

        const isNearest = ['ps1_retro', 'pixel_3d'].includes(m.params?.visual_style) || !!m.params?.ps1;
        root.traverse((obj) => {
          if (obj.isMesh) {
            obj.userData.stageUid = null; // filled below
            const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
            mats.forEach((mat) => {
              if (!mat) return;
              if (mat.map && isNearest) {
                mat.map.magFilter = THREE.NearestFilter;
                mat.map.minFilter = THREE.NearestMipmapNearestFilter;
                mat.map.needsUpdate = true;
              }
            });
          }
        });

        // Capture bone rest pose & rest matrix relative to root BEFORE starting any animation
        anchor.updateMatrixWorld(true);
        const rootInv = new THREE.Matrix4().copy(root.matrixWorld).invert();
        const bonesByName = {};
        const boneRestLocalToRoot = {};
        const boneRestPose = {};
        root.traverse((obj) => {
          if (obj.isBone && obj.name) {
            bonesByName[obj.name] = obj;
            boneRestLocalToRoot[obj.name] = new THREE.Matrix4().multiplyMatrices(rootInv, obj.matrixWorld);
            boneRestPose[obj.name] = {
              pos: obj.position.clone(),
              quat: obj.quaternion.clone(),
              scale: obj.scale.clone(),
            };
          }
        });

        // Default slight X offset so newly dropped items don't overlap identically
        if (opts.position) {
          anchor.position.set(opts.position[0], opts.position[1], opts.position[2]);
        } else {
          const freeCount = state.stageItems.filter((x) => !x.parentUid).length;
          if (freeCount > 0) anchor.position.x = (freeCount % 2 === 1 ? 1 : -1) * 0.36 * Math.ceil(freeCount / 2);
        }
        if (opts.rotationDeg) {
          anchor.rotation.set(
            THREE.MathUtils.degToRad(opts.rotationDeg[0]),
            THREE.MathUtils.degToRad(opts.rotationDeg[1]),
            THREE.MathUtils.degToRad(opts.rotationDeg[2]),
          );
        }
        if (opts.scale !== undefined) anchor.scale.setScalar(opts.scale);

        const uid = `st_${state.stageSeq++}`;
        root.traverse((obj) => {
          if (obj.isMesh) obj.userData.stageUid = uid;
        });

        const clips = Array.isArray(gltf.animations) ? gltf.animations : [];
        let mixer = null;
        if (clips.length > 0) {
          mixer = new THREE.AnimationMixer(root);
        }

        const item = {
          uid,
          modelId: m.id,
          name: opts.name || m.name,
          variant,
          glbUrl,
          anchorGroup: anchor,
          gltfRoot: root,
          bonesByName,
          boneRestLocalToRoot,
          boneRestPose,
          mixer,
          clips,
          activeClipName: '',
          activeAction: null,
          parentUid: null,
          socketBone: '',
          visible: true,
        };
        stageGroup.add(anchor);
        state.stageItems.push(item);

        const prefClip = opts.clip !== undefined ? opts.clip : (clips.find((c) => /idle/i.test(c.name))?.name || clips[0]?.name || '');
        if (prefClip) setStageItemClip(uid, prefClip);

        if (opts.parentUid) {
          attachStageItem(uid, opts.parentUid, opts.socketBone || '', !!opts.snapOrigin);
        }
        selectStageItem(uid);
        toast(`Added "${item.name}" to Stage`, 'ok');
        resolve(item);
      },
      undefined,
      (err) => {
        console.error(err);
        toast(`Failed to load "${m.name}" onto Stage`, 'err');
        resolve(null);
      },
    );
  });
}

function renderStageList() {
  const host = $('stage-items-list');
  const hint = $('stage-count-hint');
  if (hint) hint.textContent = `${state.stageItems.length} item${state.stageItems.length === 1 ? '' : 's'}`;
  const hasItems = state.stageItems.length > 0;
  if ($('btn-stage-export-glb')) $('btn-stage-export-glb').disabled = !hasItems || state.jobRunning;
  if ($('btn-stage-copy-json')) $('btn-stage-copy-json').disabled = !hasItems;
  if ($('btn-stage-download-json')) $('btn-stage-download-json').disabled = !hasItems;
  if (!host) return;
  host.innerHTML = '';
  if (!hasItems) {
    host.innerHTML = '<div class="hint" style="text-align:center;padding:12px 4px;">Click any Saved Model card below to spawn it into this scene.</div>';
    return;
  }
  for (const it of state.stageItems) {
    const row = document.createElement('div');
    row.className = `stage-item${it.uid === state.selectedStageUid ? ' active' : ''}`;
    const pObj = it.parentUid ? getStageItem(it.parentUid) : null;
    const pTxt = pObj ? `↳ ${pObj.name}${it.socketBone ? `:${it.socketBone}` : ''}` : 'World';
    const cTxt = it.activeClipName ? ` • ${it.activeClipName}` : '';
    row.innerHTML = `
      <div class="stage-item-info">
        <div class="stage-item-name">${it.name}</div>
        <div class="stage-item-sub">${pTxt}${cTxt}</div>
      </div>
      <div class="stage-item-actions">
        <button type="button" class="mini-btn st-vis" title="Toggle visibility">${it.visible ? '👁' : '🚫'}</button>
        <button type="button" class="mini-btn mini-btn-danger st-del" title="Remove">×</button>
      </div>
    `;
    row.addEventListener('click', (e) => {
      if (e.target.closest('.stage-item-actions')) return;
      selectStageItem(it.uid);
    });
    row.querySelector('.st-vis').addEventListener('click', (e) => {
      e.stopPropagation();
      it.visible = !it.visible;
      it.anchorGroup.visible = it.visible;
      renderStageList();
    });
    row.querySelector('.st-del').addEventListener('click', (e) => {
      e.stopPropagation();
      removeStageItem(it.uid);
    });
    host.appendChild(row);
  }
}

function syncStageInspectorTransformOnly() {
  const it = getStageItem(state.selectedStageUid);
  if (!it) return;
  const p = it.anchorGroup.position;
  const r = it.anchorGroup.rotation;
  const s = it.anchorGroup.scale.x;
  if ($('st-pos-x')) $('st-pos-x').value = p.x.toFixed(3);
  if ($('st-pos-y')) $('st-pos-y').value = p.y.toFixed(3);
  if ($('st-pos-z')) $('st-pos-z').value = p.z.toFixed(3);
  if ($('st-rot-x')) $('st-rot-x').value = Math.round(THREE.MathUtils.radToDeg(r.x));
  if ($('st-rot-y')) $('st-rot-y').value = Math.round(THREE.MathUtils.radToDeg(r.y));
  if ($('st-rot-z')) $('st-rot-z').value = Math.round(THREE.MathUtils.radToDeg(r.z));
  if ($('st-scale')) $('st-scale').value = Number(s.toFixed(3));
}

function renderStageInspector() {
  const insp = $('stage-inspector');
  const lbl = $('stage-sel-label');
  const it = getStageItem(state.selectedStageUid);
  if (!insp) return;
  if (!it) {
    insp.classList.add('is-empty');
    if (lbl) lbl.textContent = 'None selected';
    return;
  }
  insp.classList.remove('is-empty');
  if (lbl) lbl.textContent = it.name;
  syncStageInspectorTransformOnly();

  // Parent dropdown
  const pSel = $('stage-parent-select');
  if (pSel) {
    pSel.innerHTML = '<option value="">World (Free)</option>';
    for (const cand of state.stageItems) {
      if (cand.uid === it.uid || isStageDescendant(cand.uid, it.uid)) continue;
      const opt = document.createElement('option');
      opt.value = cand.uid;
      opt.textContent = cand.name;
      pSel.appendChild(opt);
    }
    pSel.value = it.parentUid || '';
  }

  // Socket bone dropdown (prioritizing sockets/hands/head)
  const sSel = $('stage-socket-select');
  if (sSel) {
    sSel.innerHTML = '<option value="">Root (Origin)</option>';
    const parent = it.parentUid ? getStageItem(it.parentUid) : null;
    if (parent) {
      const names = Object.keys(parent.bonesByName);
      names.sort((a, b) => {
        const ia = SOCKET_PRIORITY.indexOf(a);
        const ib = SOCKET_PRIORITY.indexOf(b);
        if (ia >= 0 && ib >= 0) return ia - ib;
        if (ia >= 0) return -1;
        if (ib >= 0) return 1;
        return a.localeCompare(b);
      });
      for (const bn of names) {
        const opt = document.createElement('option');
        opt.value = bn;
        opt.textContent = bn;
        sSel.appendChild(opt);
      }
      sSel.value = it.socketBone || '';
    }
    sSel.disabled = !parent;
  }

  // Clip dropdown
  const cSel = $('stage-clip-select');
  if (cSel) {
    cSel.innerHTML = '<option value="">Rest Pose</option>';
    for (const cl of it.clips) {
      const opt = document.createElement('option');
      opt.value = cl.name;
      opt.textContent = cl.name;
      cSel.appendChild(opt);
    }
    cSel.value = it.activeClipName || '';
  }
}

function arrangeFpsDualHands() {
  if (state.stageItems.length < 2) {
    toast('Add Left and Right hand models to Stage first!', 'err');
    return;
  }

  const getHandBasis = (item) => {
    const rest = item?.boneRestLocalToRoot || {};
    const pFore = rest.Forearm ? new THREE.Vector3().setFromMatrixPosition(rest.Forearm) : null;
    const pPalm = rest.Palm ? new THREE.Vector3().setFromMatrixPosition(rest.Palm) : null;
    const pThumb = rest.Thumb3
      ? new THREE.Vector3().setFromMatrixPosition(rest.Thumb3)
      : (rest.Thumb1 ? new THREE.Vector3().setFromMatrixPosition(rest.Thumb1) : null);
    const pPinky = rest.Pinky1 ? new THREE.Vector3().setFromMatrixPosition(rest.Pinky1) : null;
    if (!pFore || !pPalm || !pThumb || !pPinky) return null;

    const fSrc = new THREE.Vector3().subVectors(pPalm, pFore);
    if (fSrc.lengthSq() < 1e-8) return null;
    fSrc.normalize();

    const tRaw = new THREE.Vector3().subVectors(pThumb, pPinky);
    tRaw.addScaledVector(fSrc, -tRaw.dot(fSrc));
    if (tRaw.lengthSq() < 1e-8) return null;
    const tSrc = tRaw.normalize();
    const sSrc = new THREE.Vector3().crossVectors(fSrc, tSrc).normalize();

    let isAnatomicalLeft = null;
    if (rest.GripSocket) {
      const pGrip = new THREE.Vector3().setFromMatrixPosition(rest.GripSocket);
      const palmVec = new THREE.Vector3().subVectors(pGrip, pPalm);
      palmVec.addScaledVector(fSrc, -palmVec.dot(fSrc));
      if (palmVec.lengthSq() > 1e-8) {
        palmVec.normalize();
        // Left hand: fingers × thumb = +palm; Right hand: fingers × thumb = -palm (+dorsal)
        isAnatomicalLeft = sSrc.dot(palmVec) >= 0;
      }
    }

    return { pPalm, fSrc, tSrc, sSrc, isAnatomicalLeft };
  };

  const free = state.stageItems.filter((x) => !x.parentUid);
  const annotated = free.map((item) => ({ item, basis: getHandBasis(item) }));

  let left = annotated.find((x) => x.basis?.isAnatomicalLeft === true)?.item || null;
  let right = annotated.find((x) => x.basis?.isAnatomicalLeft === false)?.item || null;

  if (!left) left = free.find((x) => /left/i.test(x.name) && x !== right) || null;
  if (!right) right = free.find((x) => /right/i.test(x.name) && x !== left) || null;
  if (!left) left = free.find((x) => x !== right) || null;
  if (!right) right = free.find((x) => x !== left) || null;

  const placeHand = (item, side) => {
    if (!item) return;
    const basis = getHandBasis(item);
    if (!basis) {
      item.anchorGroup.position.set(side * 0.24, 0.02, 0.12);
      item.anchorGroup.rotation.set(0, THREE.MathUtils.degToRad(-side * 15), 0);
      return;
    }

    // Fingers forward (-Z), slightly angled inward and pitched slightly up
    const fDst = new THREE.Vector3(-side * 0.16, 0.10, -0.98).normalize();
    // Thumb on top (+Y), rolled ~16 deg inward so knuckles face outward-up and palms face inward
    const tRaw = new THREE.Vector3(-side * 0.28, 0.96, 0.0);
    const tDst = tRaw.addScaledVector(fDst, -tRaw.dot(fDst)).normalize();
    const sDst = new THREE.Vector3().crossVectors(fDst, tDst).normalize();

    const bSrc = new THREE.Matrix4().makeBasis(basis.fSrc, basis.tSrc, basis.sSrc);
    const bDst = new THREE.Matrix4().makeBasis(fDst, tDst, sDst);
    const bSrcT = bSrc.clone().transpose();
    const rotM = new THREE.Matrix4().multiplyMatrices(bDst, bSrcT);

    item.anchorGroup.quaternion.setFromRotationMatrix(rotM);
    const desiredPalm = new THREE.Vector3(side * 0.23, 0.03, 0.15);
    const palmOffset = basis.pPalm.clone().applyQuaternion(item.anchorGroup.quaternion);
    item.anchorGroup.position.copy(desiredPalm).sub(palmOffset);
  };

  placeHand(left, -1);
  placeHand(right, 1);

  setStageFpsCam(true);
  syncStageInspectorTransformOnly();
  toast('Arranged FPS dual hands + 70° viewmodel camera', 'ok');
}

function buildStageSocketJson() {
  const ordered = [];
  const visited = new Set();
  const visit = (it) => {
    if (visited.has(it.uid)) return;
    if (it.parentUid) {
      const p = getStageItem(it.parentUid);
      if (p) visit(p);
    }
    visited.add(it.uid);
    ordered.push(it);
  };
  state.stageItems.forEach(visit);
  return {
    scene_name: $('stage-name')?.value?.trim() || 'Stage Assembly',
    items: ordered.map((it) => {
      const p = it.parentUid ? getStageItem(it.parentUid) : null;
      return {
        name: it.name,
        model_id: it.modelId,
        variant: it.variant,
        parent: p ? p.name : null,
        socket_bone: it.socketBone || null,
        clip: it.activeClipName || null,
        visible: !!it.visible,
        local_position: [
          Number(it.anchorGroup.position.x.toFixed(4)),
          Number(it.anchorGroup.position.y.toFixed(4)),
          Number(it.anchorGroup.position.z.toFixed(4)),
        ],
        local_rotation_deg: [
          Number(THREE.MathUtils.radToDeg(it.anchorGroup.rotation.x).toFixed(2)),
          Number(THREE.MathUtils.radToDeg(it.anchorGroup.rotation.y).toFixed(2)),
          Number(THREE.MathUtils.radToDeg(it.anchorGroup.rotation.z).toFixed(2)),
        ],
        local_scale: Number(it.anchorGroup.scale.x.toFixed(4)),
      };
    }),
  };
}

async function handleStageExportGlb() {
  if (!state.stageItems.length) return;
  const ordered = [];
  const visited = new Set();
  const visit = (it) => {
    if (visited.has(it.uid)) return;
    if (it.parentUid) {
      const p = getStageItem(it.parentUid);
      if (p) visit(p);
    }
    visited.add(it.uid);
    ordered.push(it);
  };
  state.stageItems.forEach(visit);
  const idxMap = new Map(ordered.map((it, i) => [it.uid, i]));
  const itemsPayload = ordered.map((it) => ({
    model_id: it.modelId,
    variant: it.variant,
    name: it.name,
    world_rest_matrix_gltf: getStageItemWorldRestMatrix(it.uid).toArray().map((n) => Number(n.toFixed(6))),
    parent_index: it.parentUid && idxMap.has(it.parentUid) ? idxMap.get(it.parentUid) : null,
    socket_bone: it.socketBone || null,
    clip: it.activeClipName || null,
    visible: !!it.visible,
  }));
  const payload = {
    name: $('stage-name')?.value?.trim() || 'Stage Assembly',
    items: itemsPayload,
  };
  setBusy(true);
  const r = await fetch('/api/stage/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    setBusy(false);
    toast(data.error || 'Stage export failed', 'err');
    return;
  }
  startPolling();
}

// Viewport click-to-select in Stage Mode
let stageDownPos = null;
canvas.addEventListener('pointerdown', (e) => {
  if (!state.stageMode || e.button !== 0 || tcDragging) return;
  stageDownPos = { x: e.clientX, y: e.clientY };
});
canvas.addEventListener('pointerup', (e) => {
  if (!state.stageMode || !stageDownPos || tcDragging) { stageDownPos = null; return; }
  const moved = Math.hypot(e.clientX - stageDownPos.x, e.clientY - stageDownPos.y);
  stageDownPos = null;
  if (moved > 5) return;
  const rect = canvas.getBoundingClientRect();
  const ndc = new THREE.Vector2(
    ((e.clientX - rect.left) / rect.width) * 2 - 1,
    -((e.clientY - rect.top) / rect.height) * 2 + 1,
  );
  const rc = new THREE.Raycaster();
  rc.setFromCamera(ndc, camera);
  const hits = rc.intersectObjects(stageGroup.children, true);
  for (const h of hits) {
    const uid = h.object.userData?.stageUid;
    if (uid && getStageItem(uid)) {
      selectStageItem(uid);
      return;
    }
  }
});

// Stage Mode UI event wiring
$('btn-stage-mode')?.addEventListener('click', () => setStageMode(!state.stageMode));
$('btn-stage-fps-hands')?.addEventListener('click', arrangeFpsDualHands);
$('btn-stage-fps-cam')?.addEventListener('click', () => setStageFpsCam(!state.stageFpsCam));
$('btn-stage-tb-fps')?.addEventListener('click', () => setStageFpsCam(!state.stageFpsCam));
$('btn-stage-clear')?.addEventListener('click', () => {
  while (state.stageItems.length) removeStageItem(state.stageItems[0].uid);
  toast('Stage cleared', 'ok');
});
document.querySelectorAll('#stage-gizmo-group .seg-btn, #stage-tb-gizmo .seg-btn').forEach((b) => {
  b.addEventListener('click', () => setStageGizmoMode(b.dataset.gizmo));
});
$('stage-snap')?.addEventListener('change', (e) => { state.stageSnap = !!e.target.checked; applyStageSnap(); });
$('btn-stage-reset-xform')?.addEventListener('click', () => {
  const it = getStageItem(state.selectedStageUid);
  if (!it) return;
  it.anchorGroup.position.set(0, 0, 0);
  it.anchorGroup.rotation.set(0, 0, 0);
  it.anchorGroup.scale.setScalar(1);
  syncStageInspectorTransformOnly();
});

const bindVecInput = (id, fn) => {
  $(id)?.addEventListener('change', (e) => {
    const it = getStageItem(state.selectedStageUid);
    const val = parseFloat(e.target.value);
    if (!it || Number.isNaN(val)) return;
    fn(it.anchorGroup, val);
  });
};
bindVecInput('st-pos-x', (g, v) => { g.position.x = v; });
bindVecInput('st-pos-y', (g, v) => { g.position.y = v; });
bindVecInput('st-pos-z', (g, v) => { g.position.z = v; });
bindVecInput('st-rot-x', (g, v) => { g.rotation.x = THREE.MathUtils.degToRad(v); });
bindVecInput('st-rot-y', (g, v) => { g.rotation.y = THREE.MathUtils.degToRad(v); });
bindVecInput('st-rot-z', (g, v) => { g.rotation.z = THREE.MathUtils.degToRad(v); });
bindVecInput('st-scale', (g, v) => { g.scale.setScalar(Math.max(0.02, Math.min(20, v))); });

$('stage-parent-select')?.addEventListener('change', (e) => {
  if (!state.selectedStageUid) return;
  attachStageItem(state.selectedStageUid, e.target.value || null, '', false);
});
$('stage-socket-select')?.addEventListener('change', (e) => {
  const it = getStageItem(state.selectedStageUid);
  if (!it || !it.parentUid) return;
  attachStageItem(it.uid, it.parentUid, e.target.value || '', true);
});
$('btn-stage-snap-socket')?.addEventListener('click', () => {
  const it = getStageItem(state.selectedStageUid);
  if (!it) return;
  it.anchorGroup.position.set(0, 0, 0);
  it.anchorGroup.rotation.set(0, 0, 0);
  syncStageInspectorTransformOnly();
});
$('stage-clip-select')?.addEventListener('change', (e) => {
  if (!state.selectedStageUid) return;
  setStageItemClip(state.selectedStageUid, e.target.value || '');
});
$('btn-stage-play')?.addEventListener('click', () => {
  state.stagePlaying = !state.stagePlaying;
  $('btn-stage-play').textContent = state.stagePlaying ? 'Pause' : 'Play';
  $('btn-stage-play').classList.toggle('active', state.stagePlaying);
});
$('stage-speed')?.addEventListener('change', (e) => { state.stageSpeed = parseFloat(e.target.value) || 1.0; });
$('stage-scrub')?.addEventListener('input', (e) => {
  const u = Math.max(0, Math.min(1, parseFloat(e.target.value) || 0));
  state.stagePlaying = false;
  if ($('btn-stage-play')) {
    $('btn-stage-play').textContent = 'Play';
    $('btn-stage-play').classList.remove('active');
  }
  for (const it of state.stageItems) {
    if (it.mixer && it.activeAction) {
      const dur = it.activeAction.getClip().duration || 1;
      it.activeAction.time = u * dur;
      it.mixer.update(0);
    }
  }
  if ($('stage-time')) $('stage-time').textContent = `${(u).toFixed(2)}`;
});
$('btn-stage-export-glb')?.addEventListener('click', handleStageExportGlb);
$('btn-stage-copy-json')?.addEventListener('click', async () => {
  const txt = JSON.stringify(buildStageSocketJson(), null, 2);
  try {
    await navigator.clipboard.writeText(txt);
    toast('Copied Socket JSON to clipboard!', 'ok');
  } catch {
    toast('Clipboard blocked — use Save JSON instead', 'err');
  }
});
$('btn-stage-download-json')?.addEventListener('click', () => {
  const payload = buildStageSocketJson();
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${(payload.scene_name || 'stage').toLowerCase().replace(/[^a-z0-9]+/g, '_')}_sockets.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

window.addEventListener('keydown', (e) => {
  if (!state.stageMode) return;
  const tag = (document.activeElement?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
  const k = e.key.toLowerCase();
  if (k === 'g') setStageGizmoMode('translate');
  else if (k === 'r') setStageGizmoMode('rotate');
  else if (k === 's') setStageGizmoMode('scale');
  else if ((k === 'delete' || k === 'backspace') && state.selectedStageUid) removeStageItem(state.selectedStageUid);
});

// Read-only debug helper for Stage verification
window.__triposgStageInfo = () => ({
  stageMode: state.stageMode,
  selectedUid: state.selectedStageUid,
  socketJson: buildStageSocketJson(),
  items: state.stageItems.map((it) => ({ uid: it.uid, name: it.name, parentUid: it.parentUid, socketBone: it.socketBone, clip: it.activeClipName, clips: it.clips.map((c) => c.name), boneCount: Object.keys(it.bonesByName).length })),
});

// ---------------- Boot ----------------
syncClipsForPreset($('rig-preset')?.value || 'biped', false);
updatePipelineCta();
refreshDoctor();
refreshModels();
