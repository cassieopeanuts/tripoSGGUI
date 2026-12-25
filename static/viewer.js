import * as THREE from 'three';
import { OrbitControls } from '/vendor/three/controls/OrbitControls.js';
import { TransformControls } from '/vendor/three/controls/TransformControls.js';
import { GLTFLoader } from '/vendor/three/loaders/GLTFLoader.js';
import { $, state } from './state.js';

let _hooks = {
  onClearRig: () => {},
  onStageDragStart: () => {},
  onStageObjectChange: () => {},
};
export function registerViewerHooks(hooks) {
  _hooks = { ..._hooks, ...hooks };
}

let tcDragging = false;
export function isTcDragging() {
  return tcDragging;
}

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
transformControls.addEventListener('dragging-changed', (event) => {
  tcDragging = !!event.value;
  controls.enabled = !event.value;
  if (event.value && state.stageMode) {
    _hooks.onStageDragStart();
  }
});
transformControls.addEventListener('objectChange', () => {
  if (state.stageMode && state.selectedStageUid) {
    _hooks.onStageObjectChange();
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
      const orig = child.userData.__origMaterial;
      if (orig) {
        const omats = Array.isArray(orig) ? orig : [orig];
        omats.forEach((m) => { m.wireframe = on; });
      }
    }
  });
}

function _extractChannelTex(tex, channelIdx) {
  const img = tex?.image;
  if (!img || !img.width || !img.height) return null;
  const c = document.createElement('canvas');
  c.width = Math.min(512, img.width);
  c.height = Math.min(512, img.height);
  const ctx = c.getContext('2d');
  if (!ctx) return null;
  ctx.drawImage(img, 0, 0, c.width, c.height);
  const id = ctx.getImageData(0, 0, c.width, c.height);
  const d = id.data;
  for (let i = 0; i < d.length; i += 4) {
    const v = d[i + channelIdx];
    d[i] = v;
    d[i + 1] = v;
    d[i + 2] = v;
    d[i + 3] = 255;
  }
  ctx.putImageData(id, 0, 0);
  const out = new THREE.CanvasTexture(c);
  out.flipY = tex.flipY;
  out.colorSpace = THREE.NoColorSpace;
  out.wrapS = tex.wrapS;
  out.wrapT = tex.wrapT;
  out.magFilter = tex.magFilter;
  out.minFilter = tex.minFilter;
  out.needsUpdate = true;
  return out;
}

function _disposePreviewMats(mesh) {
  const prev = mesh.userData.__previewMaterial;
  if (!prev) return;
  const list = Array.isArray(prev) ? prev : [prev];
  for (const m of list) {
    if (m.userData?.__ownedMap) m.userData.__ownedMap.dispose();
    m.dispose();
  }
  delete mesh.userData.__previewMaterial;
}

function applyViewportChannel(channel) {
  state.vpChannel = channel || 'pbr';
  const sel = $('vp-channel');
  if (sel && sel.value !== state.vpChannel) sel.value = state.vpChannel;
  if (!state.currentRoot) return;
  state.currentRoot.traverse((child) => {
    if (!child.isMesh || !child.material) return;
    if (!child.userData.__origMaterial) {
      child.userData.__origMaterial = child.material;
    }
    const orig = child.userData.__origMaterial;
    if (state.vpChannel === 'pbr') {
      child.material = orig;
      _disposePreviewMats(child);
      const om = Array.isArray(orig) ? orig : [orig];
      om.forEach((m) => { m.wireframe = state.wireframe; });
      return;
    }
    _disposePreviewMats(child);
    const makePreview = (m) => {
      let pm;
      if (state.vpChannel === 'albedo') {
        pm = new THREE.MeshBasicMaterial({
          map: m.map || null,
          color: m.map ? 0xffffff : (m.color ? m.color.clone() : new THREE.Color(0xffffff)),
          wireframe: state.wireframe,
          side: m.side,
        });
      } else if (state.vpChannel === 'normal') {
        if (m.normalMap) {
          pm = new THREE.MeshBasicMaterial({
            map: m.normalMap,
            wireframe: state.wireframe,
            side: m.side,
          });
        } else {
          pm = new THREE.MeshNormalMaterial({ wireframe: state.wireframe, side: m.side });
        }
      } else if (state.vpChannel === 'roughness') {
        const gTex = m.roughnessMap ? _extractChannelTex(m.roughnessMap, 1) : null;
        const rv = typeof m.roughness === 'number' ? m.roughness : 0.62;
        pm = new THREE.MeshBasicMaterial({
          map: gTex || null,
          color: gTex ? 0xffffff : new THREE.Color(rv, rv, rv),
          wireframe: state.wireframe,
          side: m.side,
        });
        if (gTex) pm.userData.__ownedMap = gTex;
      } else if (state.vpChannel === 'metallic') {
        const bTex = m.metalnessMap ? _extractChannelTex(m.metalnessMap, 2) : null;
        const mv = typeof m.metalness === 'number' ? m.metalness : 0.05;
        pm = new THREE.MeshBasicMaterial({
          map: bTex || null,
          color: bTex ? 0xffffff : new THREE.Color(mv, mv, mv),
          wireframe: state.wireframe,
          side: m.side,
        });
        if (bTex) pm.userData.__ownedMap = bTex;
      } else {
        return m;
      }
      return pm;
    };
    const next = Array.isArray(orig) ? orig.map(makePreview) : makePreview(orig);
    child.userData.__previewMaterial = next;
    child.material = next;
  });
}


function clearViewportModel() {
  if (state.mixer) {
    state.mixer.stopAllAction();
    state.mixer = null;
  }
  state.activeAction = null;
  state.gltfClips = [];
  state.meshVerts = null;
  _hooks.onClearRig();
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
          if (m.userData?.__ownedMap) m.userData.__ownedMap.dispose();
          if (m.map && !n.userData.__origMaterial) m.map.dispose();
          m.dispose();
        });
      }
      if (n.userData?.__origMaterial) {
        const omats = Array.isArray(n.userData.__origMaterial) ? n.userData.__origMaterial : [n.userData.__origMaterial];
        omats.forEach((m) => {
          if (m.map) m.map.dispose();
          m.dispose();
        });
        delete n.userData.__origMaterial;
      }
    });
  }
  state.currentRoot = null;
}


export {
  canvas, wrap, renderer, scene, camera, controls, grid,
  lightRig, LIGHT_PRESETS, pointLight,
  modelGroup, rigGuideGroup, stageGroup, transformControls, tcHelper,
  loader, applyLighting, frameObject, setWireframe, applyViewportChannel,
  clearViewportModel,
};
