import * as THREE from 'three';
import { OrbitControls } from '/vendor/three/controls/OrbitControls.js';
import { GLTFLoader } from '/vendor/three/loaders/GLTFLoader.js';

const $ = (id) => document.getElementById(id);

const state = {
  models: [],
  selectedModel: null,
  frontDataUrl: null,
  backDataUrl: null,
  backCleared: false,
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
  rigBones: {}, // name -> { bone, restQuat, restPos, parentWorldInv, parentWorld }
  mixer: null,
  activeAction: null,
  gltfClips: [],
  animPlaying: true,
  animSpeed: 1.0,
  extAnimDataUrl: null,
  extAnimName: '',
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

function clearViewportModel() {
  if (state.mixer) {
    state.mixer.stopAllAction();
    state.mixer = null;
  }
  state.activeAction = null;
  state.gltfClips = [];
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
  while (modelGroup.children.length) {
    const child = modelGroup.children.pop();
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

      // Capture rest pose for procedural rig preview & optional SkeletonHelper
      root.updateMatrixWorld(true);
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

function applyProceduralPose(t) {
  if (!Object.keys(state.rigBones).length) return;
  resetRigPose();
  const mode = state.poseMode;
  if (mode === 'rest') return;

  if (mode === 'walk') {
    const w = t * 4.2;
    const s = Math.sin(w);
    const c = Math.cos(w);
    if (state.rigBones.FrontLeftLeg1) {
      // Quadruped alternating diagonal gait
      rotateBoneWorld('Hips', Math.sin(w * 2) * 0.03, s * 0.05, 0);
      rotateBoneWorld('Chest', -Math.sin(w * 2) * 0.02, -s * 0.05, 0);
      rotateBoneWorld('FrontLeftLeg1', s * 0.42, 0, 0);
      rotateBoneWorld('FrontLeftLeg2', Math.max(0, -c) * 0.45, 0, 0);
      rotateBoneWorld('BackRightLeg1', s * 0.42, 0, 0);
      rotateBoneWorld('BackRightLeg2', Math.max(0, -c) * 0.45, 0, 0);
      rotateBoneWorld('FrontRightLeg1', -s * 0.42, 0, 0);
      rotateBoneWorld('FrontRightLeg2', Math.max(0, c) * 0.45, 0, 0);
      rotateBoneWorld('BackLeftLeg1', -s * 0.42, 0, 0);
      rotateBoneWorld('BackLeftLeg2', Math.max(0, c) * 0.45, 0, 0);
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
      // Biped / avian gait
      const hips = state.rigBones.Hips;
      if (hips) {
        hips.bone.position.y = hips.restPos.y + Math.abs(s) * 0.035;
      }
      rotateBoneWorld('Hips', 0.04, s * 0.08, c * 0.03);
      rotateBoneWorld('Spine', 0.03, -s * 0.06, 0);
      rotateBoneWorld('Chest', 0.02, -s * 0.08, 0);
      rotateBoneWorld('Head', -0.04, s * 0.08, 0);

      rotateBoneWorld('LeftUpperLeg', s * 0.45, 0, 0);
      rotateBoneWorld('LeftLowerLeg', Math.max(0, -c) * 0.55, 0, 0);
      rotateBoneWorld('RightUpperLeg', -s * 0.45, 0, 0);
      rotateBoneWorld('RightLowerLeg', Math.max(0, c) * 0.55, 0, 0);

      rotateBoneWorld('LeftUpperArm', -s * 0.36, 0, 0.08);
      rotateBoneWorld('LeftLowerArm', -Math.max(0, -s) * 0.35, 0, 0);
      rotateBoneWorld('RightUpperArm', s * 0.36, 0, -0.08);
      rotateBoneWorld('RightLowerArm', -Math.max(0, s) * 0.35, 0, 0);

      for (let i = 1; i <= 4; i++) {
        rotateBoneWorld(`Tail${i}`, Math.sin(w - i * 0.6) * 0.12, Math.cos(w - i * 0.5) * 0.22, 0);
      }
    }
  } else if (mode === 'wave') {
    const w = t * 5.2;
    const breathe = Math.sin(t * 2.1);
    rotateBoneWorld('Chest', breathe * 0.03, 0.08, 0);
    rotateBoneWorld('Head', breathe * 0.02, -0.08, 0.08);
    rotateBoneWorld('RightUpperArm', -0.15, 0, -1.35);
    rotateBoneWorld('RightLowerArm', 0, 0, -0.45 + Math.sin(w) * 0.38);
    rotateBoneWorld('RightHand', 0, 0, Math.sin(w + 0.4) * 0.25);
    rotateBoneWorld('LeftUpperArm', 0.04, 0, 0.12 + breathe * 0.03);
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
        state.backDataUrl = dataUrl;
        state.backCleared = false;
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
    if (slot === 'front') state.frontDataUrl = null;
    else {
      state.backDataUrl = null;
      state.backCleared = true;
    }
    setSlotPreview(slot, null);
  });
}

function applyPreset(name, overwriteControls = true) {
  const uiMode = name === 'ps1' ? 'creature' : (['creature', 'prop', 'raw'].includes(name) ? name : 'creature');
  state.preset = name === 'ps1' ? 'creature' : uiMode;
  document.querySelectorAll('.preset-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.preset === uiMode);
  });
  if (overwriteControls) {
    if (uiMode === 'creature') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '1.75';
      $('uv-mode').value = 'front_back';
      $('pivot-mode').value = 'bottom';
      $('opt-ps1').checked = name === 'ps1';
      if ($('rig-preset').value === 'prop') $('rig-preset').value = 'biped';
    } else if (uiMode === 'prop') {
      setTargetFaces(6000);
      $('tex-size').value = '512';
      $('target-height').value = '1.0';
      $('uv-mode').value = 'box';
      $('pivot-mode').value = 'bottom';
      $('opt-ps1').checked = false;
      $('rig-preset').value = 'prop';
    }
  }
  $('bake-controls').style.opacity = uiMode === 'raw' ? '0.45' : '1';
}

function setTargetFaces(v) {
  const clamped = Math.max(400, Math.min(25000, parseInt(v, 10) || 8000));
  $('target-faces').value = String(Math.max(600, clamped));
  $('target-faces-num').value = String(clamped);
}

function getFormParams() {
  return {
    name: $('model-name').value.trim() || 'untitled_model',
    mode: state.preset,
    steps: parseInt($('gen-steps').value, 10) || 35,
    octree_depth: parseInt($('gen-octree').value, 10) || 8,
    seed: parseInt($('gen-seed').value, 10) || 42,
    target_faces: parseInt($('target-faces-num').value, 10) || 8000,
    target_height: parseFloat($('target-height').value) || 1.75,
    tex_size: parseInt($('tex-size').value, 10) || 512,
    ps1: $('opt-ps1').checked,
    uv_mode: $('uv-mode').value,
    pivot: $('pivot-mode').value,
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
  if (p.tex_size) $('tex-size').value = String(p.tex_size);
  if (p.ps1 !== undefined) $('opt-ps1').checked = !!p.ps1;
  if (p.uv_mode) $('uv-mode').value = p.uv_mode;
  else $('uv-mode').value = m.mode === 'prop' ? 'box' : 'front_back';
  if (p.pivot) $('pivot-mode').value = p.pivot;
  else $('pivot-mode').value = 'bottom';
  if (p.front_axis) $('front-axis').value = p.front_axis;
  if (p.bg_remove) $('bg-remove').value = p.bg_remove;
  if (p.optimize !== undefined) $('opt-optimize').checked = !!p.optimize;
  if (m.rig?.preset) $('rig-preset').value = m.rig.preset;
  if (m.rig?.rig_mode) $('rig-mode').value = m.rig.rig_mode;
  if (m.rig?.offsets) {
    const ho = Number(m.rig.offsets.hip_offset ?? 0);
    const ss = Number(m.rig.offsets.shoulder_scale ?? 1);
    const tp = Number(m.rig.offsets.tail_pitch ?? 0);
    $('rig-hip-offset').value = String(ho);
    $('rig-hip-val').textContent = ho.toFixed(2);
    $('rig-shoulder-scale').value = String(ss);
    $('rig-shoulder-val').textContent = `${ss.toFixed(2)}×`;
    $('rig-tail-pitch').value = String(tp);
    $('rig-tail-val').textContent = tp.toFixed(2);
  }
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
    $('btn-download-glb').disabled = true;
    $('btn-open-folder').disabled = true;
    $('btn-rebake').disabled = true;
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
  $('btn-download-glb').disabled = !(m.has_baked || m.has_rigged || m.has_animated || m.has_raw);
  $('btn-open-folder').disabled = false;
  $('btn-rebake').disabled = state.jobRunning || !m.has_raw;
  $('btn-rig').disabled = state.jobRunning || !(m.has_baked || m.has_raw);
  $('btn-animate').disabled = state.jobRunning || !m.has_rigged;
}

function selectModel(modelId) {
  const m = state.models.find((x) => x.id === modelId);
  if (!m) return;
  state.selectedModel = m;
  state.frontDataUrl = null;
  state.backDataUrl = null;
  state.backCleared = false;

  setSlotPreview('front', m.urls.front, m.has_front ? 'loaded' : '');
  setSlotPreview('back', m.urls.back, m.has_back ? 'loaded' : '');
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
  loadGlbUrl(url, !!(m.params?.ps1 && (state.meshView === 'baked' || state.meshView === 'rigged' || state.meshView === 'animated')));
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
        if (j.kind === 'animate') {
          toast('Animations baked!', 'ok');
          state.meshView = 'animated';
        } else if (j.kind === 'rig') {
          toast('Auto-rig complete!', 'ok');
          state.meshView = 'rigged';
        } else {
          toast(j.kind === 'rebake' ? 'Re-bake complete!' : '3D model generated!', 'ok');
          state.meshView = 'baked';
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
  // Allow re-generating from currently loaded model's images if user didn't drop new ones
  if (!frontUrl && state.selectedModel?.urls?.front) {
    frontUrl = await urlToDataUrl(state.selectedModel.urls.front);
  }
  if (!backUrl && !state.backCleared && state.selectedModel?.urls?.back) {
    backUrl = await urlToDataUrl(state.selectedModel.urls.back);
  }
  const payload = { ...getFormParams(), front_data_url: frontUrl, back_data_url: backUrl || null };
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
    clear_back: state.backCleared,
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

async function handleRig() {
  if (!state.selectedModel || !(state.selectedModel.has_baked || state.selectedModel.has_raw)) return;
  const payload = {
    model_id: state.selectedModel.id,
    preset: $('rig-preset').value,
    rig_mode: $('rig-mode').value,
    normalize: $('opt-rig-normalize').checked,
    front_axis: $('front-axis').value,
    hip_offset: parseFloat($('rig-hip-offset').value) || 0,
    shoulder_scale: parseFloat($('rig-shoulder-scale').value) || 1,
    tail_pitch: parseFloat($('rig-tail-pitch').value) || 0,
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

$('target-faces').addEventListener('input', (e) => setTargetFaces(e.target.value));
$('target-faces-num').addEventListener('change', (e) => setTargetFaces(e.target.value));

document.querySelectorAll('.preset-btn').forEach((b) => {
  b.addEventListener('click', () => applyPreset(b.dataset.preset));
});

document.querySelectorAll('#mesh-mode-group .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    if (!state.selectedModel || b.disabled) return;
    state.meshView = b.dataset.mesh;
    document.querySelectorAll('#mesh-mode-group .seg-btn').forEach((x) => x.classList.toggle('active', x === b));
    const url = activeModelUrl(state.selectedModel);
    loadGlbUrl(url, !!(state.selectedModel.params?.ps1 && (state.meshView === 'baked' || state.meshView === 'rigged' || state.meshView === 'animated')));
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

$('rig-hip-offset').addEventListener('input', (e) => {
  $('rig-hip-val').textContent = parseFloat(e.target.value).toFixed(2);
});
$('rig-shoulder-scale').addEventListener('input', (e) => {
  $('rig-shoulder-val').textContent = `${parseFloat(e.target.value).toFixed(2)}×`;
});
$('rig-tail-pitch').addEventListener('input', (e) => {
  $('rig-tail-val').textContent = parseFloat(e.target.value).toFixed(2);
});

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

$('btn-generate').addEventListener('click', handleGenerate);
$('btn-rebake').addEventListener('click', handleRebake);
$('btn-rig').addEventListener('click', handleRig);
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

// ---------------- Boot ----------------
refreshDoctor();
refreshModels();
