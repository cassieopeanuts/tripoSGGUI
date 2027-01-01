import * as THREE from 'three';
import { $, state, toast, fmtBytes, updateUndoButtons, urlToDataUrl, escapeHtml, resolveRigPreset } from './state.js';
import {
  apiDoctor, apiListModels, apiJobStatus, apiBatchStatus,
  apiGenerate, apiRebake, apiRig, apiAnimate, apiMaskPreview,
  apiMirror, apiExportPack, apiBatchStart, apiCancelJob,
  apiUnloadGpu, apiOpenFolder, apiRenameModel, apiDeleteModel,
  apiGetStorage, apiSetStorage, apiBrowseStorage,
  apiListRigPresets, apiSaveRigPreset, apiDeleteRigPreset,
  apiGetSettings, apiSaveSettings, apiCleanCache,
  apiListAnimLibrary, apiImportAnimLibrary,
} from './api.js';
import { attachHelpBadges, initGuideModal } from './help.js';
import { RIG_BLUEPRINTS, renderRigBlueprintSvg } from './rig_preview.js';
import { initTexPaint, loadAtlasIntoPaintCanvas } from './tex_paint.js';
import { initPaint3D, isPaint3DActive, setPaint3DVisible } from './paint3d.js';
import {
  canvas, renderer, scene, camera, controls,
  LIGHT_PRESETS, pointLight, modelGroup, loader,
  applyLighting, frameObject, setWireframe, applyViewportChannel,
  clearViewportModel, registerViewerHooks,
} from './viewer.js';
import {
  clearRigGuide, extractMeshVerts, getRigOffsets, updateRigGuide, clearWeightHeatmap,
  setRigGuideVisible, pushRigUndo, undoRigGuide, redoRigGuide,
  updateRigGuideHud,
} from './rig_guide.js';
import {
  initStageHooks, pushStageUndo, undoStage, redoStage,
  addModelToStage, syncStageInspectorTransformOnly,
  setStageGizmoMode, removeStageItem, setStageMode,
} from './stage.js';

registerViewerHooks({
  onClearRig: () => {
    clearWeightHeatmap();
    clearRigGuide();
    state.meshVerts = null;
  },
  onStageDragStart: () => pushStageUndo(),
  onStageObjectChange: () => syncStageInspectorTransformOnly(),
});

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
      updateRigBlueprintCard();
      if (state.vpChannel && state.vpChannel !== 'pbr') applyViewportChannel(state.vpChannel);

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
          helper.visible = state.showSkeleton && !state.stageMode && !state.showRigGuide;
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
        if (rigBar && !state.stageMode) rigBar.classList.remove('hidden');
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
      modelGroup.rotation.y += dt * 0.18;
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
    updateBlendViewsWarn();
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
  updateBlendViewsWarn();
}

function activeBaseRigPreset() {
  return resolveRigPreset($('rig-preset')?.value || 'biped').basePreset;
}

function updateBlendViewsWarn() {
  const el = $('blend-views-warn');
  if (!el) return;
  const uvMode = $('uv-mode')?.value || 'blend';
  const show = uvMode === 'blend' && _slotHasImage('front') && !_slotHasImage('left') && !_slotHasImage('right');
  el.classList.toggle('hidden', !show);
}

function updateUnirigWarn() {
  const sel = $('rig-mode');
  const opt = sel?.querySelector('option[value="unirig_worker"]');
  if (opt) opt.textContent = state.unirigReady ? 'UniRig Worker (CUDA)' : 'UniRig Worker (CUDA — not configured)';
  const el = $('unirig-warn');
  if (!el) return;
  el.classList.toggle('hidden', !(sel?.value === 'unirig_worker' && !state.unirigReady));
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
        if (!state.selectedModel && $('model-stats-pill')) {
          $('model-stats-pill').textContent = 'New model ready';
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
  dz.addEventListener('dragenter', (e) => {
    e.preventDefault();
    e.stopPropagation();
    dz.classList.add('dragover');
  });
  dz.addEventListener('dragover', (e) => {
    e.preventDefault();
    e.stopPropagation();
    dz.classList.add('dragover');
  });
  dz.addEventListener('dragleave', (e) => {
    e.stopPropagation();
    dz.classList.remove('dragover');
  });
  dz.addEventListener('drop', (e) => {
    e.preventDefault();
    e.stopPropagation();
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
    Heavy_Attack: !isHand && !isHead && !isProp && preset !== 'quadruped' && preset !== 'arachnid' && preset !== 'serpent' && preset !== 'avian',
    Block: !isHand && !isHead && !isProp && preset !== 'quadruped' && preset !== 'arachnid' && preset !== 'serpent' && preset !== 'avian',
    Cast_Spell: !isHand && !isHead && !isProp && preset !== 'quadruped' && preset !== 'arachnid' && preset !== 'serpent' && preset !== 'avian',
    Wave: !isHand && !isHead && !isProp && preset !== 'quadruped' && preset !== 'arachnid' && preset !== 'serpent' && preset !== 'avian',
    Interact: !isHand && !isHead && !isProp && preset !== 'quadruped' && preset !== 'arachnid' && preset !== 'serpent' && preset !== 'avian',
    Zombie_Walk: ['biped', 'creature_tail', 'humanoid_wings'].includes(preset),
    Crouch_Walk: ['biped', 'creature_tail', 'humanoid_wings'].includes(preset),
    Dance: ['biped', 'creature_tail', 'humanoid_wings'].includes(preset),
    Sit: ['biped', 'creature_tail', 'humanoid_wings'].includes(preset),
    Dodge_Roll: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
    Crouch: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
    Sneak: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
    Swim: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
    Roar: ['biped', 'creature_tail', 'humanoid_wings', 'quadruped'].includes(preset),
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
    Grip_Pistol: isHand,
    Grip_Sword: isHand,
    Grip_Torch: isHand,
    Grip_TwoHanded: isHand,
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
    ? new Set(['Hand_Idle', 'Grip_Handle', 'Grip_Trigger', 'Grip_Pistol', 'Grip_Sword', 'Grip_Torch', 'Grip_TwoHanded', 'Fist', 'Open_Spread', 'Point', 'Pinch'])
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

const CREATURE_RIG_PRESETS = new Set(['biped', 'creature_tail', 'humanoid_wings', 'quadruped', 'avian', 'arachnid', 'serpent']);

function syncRigDefaultsForMode(uiMode) {
  const rp = $('rig-preset');
  const rigChk = $('opt-chain-rig');
  const animChk = $('opt-chain-anim');
  const hideCustomDel = () => $('btn-rig-preset-del')?.classList.add('hidden');
  if (uiMode === 'creature') {
    if (rp && (rp.value.startsWith('prop') || rp.value.startsWith('hand_') || rp.value === 'head_bust')) { rp.value = 'biped'; hideCustomDel(); }
    if (rigChk) rigChk.checked = true;
    if (animChk) animChk.checked = true;
  } else if (uiMode === 'prop' || uiMode === 'modular') {
    if (rp) { rp.value = 'prop'; hideCustomDel(); }
    if (rigChk) rigChk.checked = false;
    if (animChk) animChk.checked = false;
  } else if (uiMode === 'hand') {
    if (rp) { rp.value = 'hand_right'; hideCustomDel(); }
    if (rigChk) rigChk.checked = true;
    if (animChk) animChk.checked = true;
  } else if (uiMode === 'head') {
    if (rp) { rp.value = 'head_bust'; hideCustomDel(); }
    if (rigChk) rigChk.checked = true;
    if (animChk) animChk.checked = true;
  } else {
    if (rigChk) rigChk.checked = false;
    if (animChk) animChk.checked = false;
  }
}

function applyPreset(name, overwriteControls = true) {
  const known = ['creature', 'prop', 'hand', 'head', 'modular', 'raw'];
  const isStage = name === 'stage';
  const uiMode = name === 'ps1' ? 'creature' : (known.includes(name) ? name : (isStage ? '' : 'creature'));
  state.preset = name === 'ps1' ? 'creature' : (uiMode || 'creature');
  document.querySelectorAll('.preset-btn').forEach((b) => {
    b.classList.toggle('active', !!uiMode && b.dataset.preset === uiMode);
  });
  if (overwriteControls) {
    if (uiMode === 'creature') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '1.75';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'blend';
      $('pivot-mode').value = 'bottom';
      if ($('visual-style')) $('visual-style').value = name === 'ps1' ? 'ps1_retro' : ($('visual-style').value || 'pbr_clean');
    } else if (uiMode === 'prop') {
      setTargetFaces(6000);
      $('tex-size').value = '512';
      $('target-height').value = '1.0';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'blend';
      $('pivot-mode').value = 'bottom';
    } else if (uiMode === 'hand') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '0.42';
      if ($('scale-mode')) $('scale-mode').value = 'longest';
      $('uv-mode').value = 'blend';
      $('pivot-mode').value = 'wrist';
      if ($('opt-auto-pbr')) $('opt-auto-pbr').checked = true;
    } else if (uiMode === 'head') {
      setTargetFaces(8000);
      $('tex-size').value = '512';
      $('target-height').value = '0.38';
      if ($('scale-mode')) $('scale-mode').value = 'height';
      $('uv-mode').value = 'blend';
      $('pivot-mode').value = 'bottom';
    } else if (uiMode === 'modular') {
      setTargetFaces(6000);
      $('tex-size').value = '512';
      $('target-height').value = '2.0';
      if ($('scale-mode')) $('scale-mode').value = 'grid';
      if ($('snap-grid')) $('snap-grid').value = '2.0';
      $('uv-mode').value = 'blend';
      $('pivot-mode').value = 'bottom';
    }
    syncRigDefaultsForMode(uiMode);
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
  const rigPreset = activeBaseRigPreset();
  const rigMode = $('rig-mode')?.value || 'blender_auto';
  const canRig = state.preset !== 'raw' && rigPreset !== 'prop' && rigMode !== 'none';
  if (rigChk) rigChk.disabled = state.preset === 'raw' || rigPreset === 'prop' || rigMode === 'none';
  const willRig = !!(rigChk && rigChk.checked && canRig);
  if (animChk) animChk.disabled = !willRig;
  const willAnim = !!(animChk && animChk.checked && willRig);
  const propCreatureMismatch = willRig && (state.preset === 'prop' || state.preset === 'modular') && CREATURE_RIG_PRESETS.has(rigPreset);

  const rigBadge = $('rig-status-badge');
  if (rigBadge) {
    if (!willRig) {
      rigBadge.textContent = 'OFF';
      rigBadge.className = 'sum-badge';
    } else if (propCreatureMismatch) {
      rigBadge.textContent = `! ${rigPreset} on ${state.preset}`;
      rigBadge.className = 'sum-badge is-warn';
    } else {
      rigBadge.textContent = rigPreset;
      rigBadge.className = 'sum-badge is-on';
    }
  }
  const animBadge = $('anim-status-badge');
  if (animBadge) {
    if (!willAnim) {
      animBadge.textContent = 'OFF';
      animBadge.className = 'sum-badge';
    } else {
      const clipCnt = document.querySelectorAll('#anim-clips-grid input[type="checkbox"]:checked:not(:disabled)').length;
      animBadge.textContent = `${clipCnt} clip${clipCnt === 1 ? '' : 's'}`;
      animBadge.className = propCreatureMismatch ? 'sum-badge is-warn' : 'sum-badge is-on';
    }
  }

  const btn = $('btn-generate');
  if (btn) {
    if (propCreatureMismatch) btn.textContent = willAnim ? `Generate → Rig (${rigPreset}) → Anim` : `Generate → Rig (${rigPreset})`;
    else if (willAnim) btn.textContent = 'Generate → Rig → Animate';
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
    remove_holes: $('opt-remove-holes') ? !!$('opt-remove-holes').checked : true,
    erode_px: parseInt($('mask-erode-px')?.value ?? '1', 10),
    hole_fill: $('hole-fill')?.value || 'voronoi',
    mesh_repair: $('mesh-repair')?.value || 'auto',
    front_axis: $('front-axis').value,
    bg_remove: $('bg-remove').value,
    optimize: $('opt-optimize').checked,
    mirror_side: state.prefs?.mirror_side !== false,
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
  if ($('opt-remove-holes')) $('opt-remove-holes').checked = p.remove_holes !== false;
  const erPx = p.erode_px !== undefined ? Math.max(0, Math.min(3, parseInt(p.erode_px, 10) || 0)) : 1;
  if ($('mask-erode-px')) $('mask-erode-px').value = String(erPx);
  if ($('mask-erode-val')) $('mask-erode-val').textContent = `${erPx} px`;
  if ($('hole-fill')) $('hole-fill').value = p.hole_fill === 'inpaint' ? 'inpaint' : 'voronoi';
  if ($('mesh-repair')) $('mesh-repair').value = ['auto', 'solid', 'remesh', 'direct'].includes(p.mesh_repair) ? p.mesh_repair : 'auto';
  if (p.uv_mode) $('uv-mode').value = p.uv_mode;
  else $('uv-mode').value = 'blend';
  if (p.pivot) $('pivot-mode').value = p.pivot;
  else $('pivot-mode').value = 'bottom';
  if ($('normal-mode')) $('normal-mode').value = p.normal_mode || 'project';
  const ns = Number(p.normal_strength ?? 1.0);
  if ($('normal-strength')) $('normal-strength').value = String(ns);
  if ($('normal-strength-val')) $('normal-strength-val').textContent = `${ns.toFixed(2)}×`;
  if (p.front_axis) $('front-axis').value = p.front_axis;
  if (p.bg_remove) $('bg-remove').value = p.bg_remove;
  if (p.optimize !== undefined) $('opt-optimize').checked = !!p.optimize;
  const inferredMode = m.mode || (p.ps1 ? 'ps1' : 'creature');
  const uiModeForRig = inferredMode === 'ps1' ? 'creature' : inferredMode;
  if (m.rig?.preset) {
    $('rig-preset').value = m.rig.preset;
    if ($('opt-chain-rig')) $('opt-chain-rig').checked = !!(m.rig.rigged && m.rig.preset !== 'prop');
    if ($('opt-chain-anim')) $('opt-chain-anim').checked = !!(m.has_animated || m.animations?.animated);
  } else {
    syncRigDefaultsForMode(uiModeForRig);
  }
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
  syncClipsForPreset(activeBaseRigPreset(), false);
  $('btn-rig-preset-del')?.classList.add('hidden');
  updateRigBlueprintCard();
  updateBlendViewsWarn();
  updateUnirigWarn();
  applyPreset(inferredMode, false);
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
  const banner = $('stage-asset-banner');
  const stageInfo = $('stage-asset-info');
  const editForm = $('single-edit-form');
  if (!m) {
    $('model-stats-pill').textContent = state.frontDataUrl ? 'New model ready' : 'New model';
    $('poly-budget-pill')?.classList.add('hidden');
    $('btn-view-atlas').disabled = true;
    if ($('btn-export-pack')) $('btn-export-pack').disabled = true;
    $('btn-download-glb').disabled = true;
    $('btn-open-folder').disabled = true;
    $('btn-rebake').disabled = true;
    if ($('btn-ai-repair-seams')) $('btn-ai-repair-seams').disabled = true;
    if ($('btn-mirror')) $('btn-mirror').disabled = true;
    $('btn-rig').disabled = true;
    $('btn-animate').disabled = true;
    if ($('btn-rig-guide')) $('btn-rig-guide').disabled = true;
    if (banner) banner.classList.add('hidden');
    if (editForm) editForm.classList.remove('hidden');
    if ($('btn-generate')) $('btn-generate').disabled = state.jobRunning;
    return;
  }
  const isStage = m.mode === 'stage';
  const st = activeModelStats(m);
  const boneCnt = st.bones || 0;
  const bonePart = boneCnt > 0 ? ` • ${boneCnt} bone${boneCnt === 1 ? '' : 's'}` : '';
  const clipCnt = Array.isArray(st.animations) ? st.animations.length : 0;
  const clipPart = clipCnt > 0 ? ` • ${clipCnt} clip${clipCnt === 1 ? '' : 's'}` : '';
  $('model-stats-pill').textContent = `${(st.triangles || 0).toLocaleString()} tris${bonePart}${clipPart} • ${fmtBytes(st.bytes)} • ${st.height_m || '?'} m`;
  const bud = $('poly-budget-pill');
  if (bud) {
    const t = st.triangles || 0;
    if (t > 0) {
      bud.classList.remove('hidden', 'is-mobile', 'is-pc', 'is-hero');
      if (t <= 4500) { bud.textContent = 'Mobile'; bud.classList.add('is-mobile'); }
      else if (t <= 12500) { bud.textContent = 'PC'; bud.classList.add('is-pc'); }
      else { bud.textContent = 'Hero'; bud.classList.add('is-hero'); }
    } else {
      bud.classList.add('hidden');
    }
  }
  $('btn-view-atlas').disabled = !m.has_atlas;
  if ($('btn-export-pack')) $('btn-export-pack').disabled = !(m.has_baked || m.has_rigged || m.has_animated || m.has_raw);
  $('btn-download-glb').disabled = !(m.has_baked || m.has_rigged || m.has_animated || m.has_raw);
  $('btn-open-folder').disabled = false;
  $('btn-rebake').disabled = isStage || state.jobRunning || !m.has_raw;
  if ($('btn-ai-repair-seams')) $('btn-ai-repair-seams').disabled = isStage || state.jobRunning || !(m.has_front || m.has_raw);
  if ($('btn-mirror')) $('btn-mirror').disabled = isStage || state.jobRunning || !(m.has_baked || m.has_raw);
  $('btn-rig').disabled = isStage || state.jobRunning || !(m.has_baked || m.has_raw);
  $('btn-animate').disabled = isStage || state.jobRunning || !m.has_rigged;
  const rgBtn = $('btn-rig-guide');
  if (rgBtn) {
    rgBtn.disabled = isStage;
    rgBtn.title = isStage
      ? 'Rig Guide is disabled for combined Stage assemblies'
      : 'Preview & adjust skeleton landmarks live in 3D';
  }
  if (banner) {
    banner.classList.toggle('hidden', !isStage);
    if (isStage && stageInfo) {
      const itemsCnt = m.stage?.items?.length || 0;
      const names = (m.stage?.items || []).map((it) => it.name).filter(Boolean).join(' + ');
      stageInfo.textContent = `Combined scene${itemsCnt ? ` (${itemsCnt} items${names ? `: ${names}` : ''})` : ''} • ${boneCnt} bones • ${(st.triangles || 0).toLocaleString()} tris. Open in Stage Mode or start a new model.`;
    }
  }
  if (editForm) editForm.classList.toggle('hidden', isStage);
  if ($('btn-generate')) $('btn-generate').disabled = state.jobRunning;
}

function startNewModel(focusName = true) {
  if (state.stageMode) setStageMode(false);
  state.selectedModel = null;
  state.frontDataUrl = null;
  state.backDataUrl = null;
  state.leftDataUrl = null;
  state.rightDataUrl = null;
  state.topDataUrl = null;
  state.normalDataUrl = null;
  state.normal_backDataUrl = null;
  state.backCleared = false;
  state.leftCleared = false;
  state.rightCleared = false;
  state.topCleared = false;
  state.normalCleared = false;
  state.normal_backCleared = false;
  state.jointOverrides = {};
  state.vpChannel = 'pbr';
  if ($('vp-channel')) $('vp-channel').value = 'pbr';
  if ($('uv-mode')) $('uv-mode').value = 'blend';
  if ($('model-name')) $('model-name').value = '';
  _applyRecommendedOctreeIfFresh();
  for (const s of ['front', 'back', 'left', 'right', 'top', 'normal', 'normal_back']) {
    setSlotPreview(s, null);
  }
  if (state.showRigGuide) setRigGuideVisible(false);
  if (isPaint3DActive()) setPaint3DVisible(false);
  clearWeightHeatmap();
  clearViewportModel();
  $('vp-empty')?.classList.remove('hidden');
  const vpTitle = document.querySelector('#vp-empty .vp-empty-title');
  if (vpTitle) vpTitle.textContent = 'Drop a Front image anywhere to generate your 3D model';
  const nextPreset = (state.preset && state.preset !== 'stage') ? state.preset : 'creature';
  updateTopbarForModel(null);
  syncRigDefaultsForMode(nextPreset);
  syncClipsForPreset($('rig-preset').value, true);
  applyPreset(nextPreset, false);
  renderLibrary();
  if (focusName) $('model-name')?.focus();
}

function selectModel(modelId) {
  const m = state.models.find((x) => x.id === modelId);
  if (!m) return;
  const changed = state.selectedModel?.id !== m.id;
  state.selectedModel = m;
  state.frontDataUrl = null;
  state.backDataUrl = null;
  state.leftDataUrl = null;
  state.rightDataUrl = null;
  state.topDataUrl = null;
  state.normalDataUrl = null;
  state.normal_backDataUrl = null;
  state.backCleared = false;
  state.leftCleared = false;
  state.rightCleared = false;
  state.topCleared = false;
  state.normalCleared = false;
  state.normal_backCleared = false;

  if (changed) {
    clearWeightHeatmap();
    if (state.vpChannel !== 'pbr') {
      state.vpChannel = 'pbr';
      if ($('vp-channel')) $('vp-channel').value = 'pbr';
    }
  }
  if (m.mode === 'stage' && state.showRigGuide) {
    setRigGuideVisible(false);
  }

  setSlotPreview('front', m.urls.front, m.has_front ? 'loaded' : '');
  setSlotPreview('back', m.urls.back, m.has_back ? 'loaded' : '');
  setSlotPreview('left', m.urls.left, m.has_left ? 'loaded' : '');
  setSlotPreview('right', m.urls.right, m.has_right ? 'loaded' : '');
  setSlotPreview('top', m.urls.top, m.has_top ? 'loaded' : '');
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
    const safeName = escapeHtml(m.name);
    const thumb = m.urls.front ? `<img src="${m.urls.front}" alt="${safeName}" />` : `<div style="height:68px;background:#121622"></div>`;
    const renameBtn = m.builtin ? '' : `<button type="button" class="card-rename" title="Rename model">✎</button>`;
    const delBtn = m.builtin ? '' : `<button type="button" class="card-del" title="Delete model">×</button>`;
    const badge = m.mode === 'stage'
      ? `<span class="card-badge card-badge-stage">STAGE</span>`
      : (m.has_animated
        ? `<span class="card-badge card-badge-anim">ANIM</span>`
        : (m.has_rigged ? `<span class="card-badge">RIG</span>` : ''));
    const clipCnt = m.animated_stats?.animations?.length || 0;
    const boneCnt = m.animated_stats?.bones || m.rigged_stats?.bones || m.stats?.bones || 0;
    const subText = m.has_animated && clipCnt
      ? `${boneCnt || '?'}b • ${clipCnt} clip${clipCnt === 1 ? '' : 's'}`
      : (m.has_rigged && m.rigged_stats?.bones
        ? `${(m.stats.triangles || 0).toLocaleString()}t • ${m.rigged_stats.bones}b`
        : `${(m.stats.triangles || 0).toLocaleString()} tris`);
    card.innerHTML = `
      ${thumb}
      ${badge}
      ${renameBtn}
      ${delBtn}
      <div class="card-body">
        <div class="card-name">${safeName}</div>
        <div class="card-sub">${subText}</div>
      </div>
    `;
    card.addEventListener('click', (e) => {
      if (e.target.classList.contains('card-del') || e.target.classList.contains('card-rename')) return;
      if (state.stageMode) {
        addModelToStage(m);
        return;
      }
      selectModel(m.id);
    });
    const rBtn = card.querySelector('.card-rename');
    if (rBtn) {
      rBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openRenameModal(m);
      });
    }
    const dBtn = card.querySelector('.card-del');
    if (dBtn) {
      dBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        openDeleteModal(m);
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
    unloadBtn.classList.remove('hidden');
    if (state.jobRunning) {
      unloadBtn.disabled = true;
      unloadBtn.classList.remove('is-warm');
      unloadBtn.textContent = 'GPU Busy';
      unloadBtn.title = 'Wait or cancel the active job before unloading GPU VRAM';
    } else if (state.workerWarm) {
      unloadBtn.disabled = false;
      unloadBtn.classList.add('is-warm');
      unloadBtn.textContent = 'Unload GPU';
      unloadBtn.title = 'Free TripoSG weights from GPU VRAM now';
    } else {
      unloadBtn.disabled = true;
      unloadBtn.classList.remove('is-warm');
      unloadBtn.textContent = 'VRAM Free';
      unloadBtn.title = 'GPU VRAM is already free (worker cold)';
    }
  }
}

function _applyRecommendedOctreeIfFresh() {
  const sel = $('gen-octree');
  if (!sel) return;
  const pref = Number(state.prefs?.octree_depth || 0);
  if ([7, 8, 9, 10].includes(pref)) {
    sel.value = String(pref);
    return;
  }
  const rec = state.recommendedOctree || 8;
  sel.value = String(rec);
}

async function refreshDoctor() {
  try {
    const d = await apiDoctor();
    const pill = $('gpu-pill');
    const sub = $('brand-sub');
    state.workerWarm = !!d.worker_warm;
    state.unirigReady = !!d.unirig_ready;
    state.mvReady = !!d.mv_ready;
    const vramMb = Math.max(Number(d.cuda_memory_mb || 0), Number(d.xpu_memory_mb || 0));
    const mpsMb = Number(d.mps_memory_mb || 0);
    state.recommendedOctree = (d.ready && (vramMb >= 10000 || mpsMb >= 24000)) ? 9 : 8;
    if (!state.selectedModel) _applyRecommendedOctreeIfFresh();
    updateUnirigWarn();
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
      const chip = (d.mps_device || 'Apple Silicon').replace(/\s+/g, ' ').trim();
      const gb = d.mps_memory_mb ? ` • ${(d.mps_memory_mb / 1024).toFixed(0)} GB` : '';
      state.gpuBaseLabel = `${chip}${gb} MPS`;
      if (sub) sub.textContent = `MIT • Offline • ${chip} (MPS)`;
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
  const data = await apiListModels();
  state.models = data.models || [];
  renderLibrary();
  if (preferId && state.models.some((m) => m.id === preferId)) {
    selectModel(preferId);
  } else if (!state.selectedModel && state.models.length > 0) {
    // Prefer newest single (non-stage) model on boot so generation controls are immediately unlocked
    const firstSingle = state.models.find((m) => m.mode !== 'stage') || state.models[0];
    selectModel(firstSingle.id);
  } else if (state.selectedModel && !state.models.some((m) => m.id === state.selectedModel.id)) {
    state.selectedModel = null;
    const nextSingle = state.models.find((m) => m.mode !== 'stage') || state.models[0];
    if (nextSingle) selectModel(nextSingle.id);
    else {
      clearViewportModel();
      $('vp-empty').classList.remove('hidden');
      updateTopbarForModel(null);
    }
  }
}

function setBusy(busy) {
  state.jobRunning = busy;
  const isStage = state.selectedModel?.mode === 'stage';
  $('btn-generate').disabled = busy || (isStage && !state.frontDataUrl);
  $('btn-rebake').disabled = busy || isStage || !state.selectedModel?.has_raw;
  if ($('btn-ai-repair-seams')) $('btn-ai-repair-seams').disabled = busy || isStage || !(state.selectedModel?.has_front || state.selectedModel?.has_raw);
  if ($('btn-mirror')) $('btn-mirror').disabled = busy || isStage || !(state.selectedModel?.has_baked || state.selectedModel?.has_raw);
  $('btn-rig').disabled = busy || isStage || !(state.selectedModel?.has_baked || state.selectedModel?.has_raw);
  $('btn-animate').disabled = busy || isStage || !state.selectedModel?.has_rigged;
  const cancelBtn = $('btn-cancel-job');
  if (cancelBtn) cancelBtn.classList.toggle('hidden', !busy);
  updateGpuPillWarm();
}

let _drawerAutoHideTimer = null;
function _scheduleDrawerAutoHide() {
  clearTimeout(_drawerAutoHideTimer);
  _drawerAutoHideTimer = setTimeout(() => {
    const logsEl = $('job-logs');
    if (!state.jobRunning && logsEl && logsEl.classList.contains('hidden')) {
      $('job-drawer')?.classList.add('hidden');
    }
  }, 5000);
}

function startPolling() {
  clearInterval(state.pollTimer);
  clearTimeout(_drawerAutoHideTimer);
  $('job-drawer').classList.remove('hidden');
  state.pollTimer = setInterval(pollJob, 700);
  pollJob();
}

async function pollJob() {
  try {
    const j = await apiJobStatus();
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
      if (j.status === 'done') {
        _scheduleDrawerAutoHide();
        if (j.kind === 'mv_views') {
          let loaded = 0;
          const overwrite = !!j.mv_overwrite;
          for (const slot of ['back', 'left', 'right', 'top']) {
            if (j.mv_views?.[slot] && (overwrite || !_slotHasImage(slot))) {
              state[`${slot}DataUrl`] = j.mv_views[slot];
              state[`${slot}Cleared`] = false;
              setSlotPreview(slot, j.mv_views[slot]);
              loaded++;
            }
          }
          if ($('uv-mode')) {
            $('uv-mode').value = 'blend';
            updateBlendViewsWarn();
          }
          toast(`Generated ${loaded} AI view(s) — Seamless Blend selected!`, 'ok');
          if (j.model_id) await refreshModels(j.model_id);
          return;
        }
        if (j.kind === 'ai_repair' && j.model_id) {
          if ($('uv-mode')) {
            $('uv-mode').value = 'blend';
            updateBlendViewsWarn();
          }
          state.meshView = 'baked';
          toast('AI Seam Repair & Seamless Blend complete!', 'ok');
          await refreshModels(j.model_id);
          return;
        }
        if (!j.model_id) return;
        if (j.kind === 'stage_export') {
          if ($('stage-name')) $('stage-name').value = '';
          toast('Combined stage GLB exported! Scene Name cleared for next export.', 'ok');
          await refreshModels(state.stageMode ? null : j.model_id);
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
  if (!state.frontDataUrl && (!state.selectedModel?.has_front || state.selectedModel?.mode === 'stage')) {
    toast('Drop a Front concept image first!', 'err');
    return;
  }
  let frontUrl = state.frontDataUrl;
  let backUrl = state.backDataUrl;
  let leftUrl = state.leftDataUrl;
  let rightUrl = state.rightDataUrl;
  let topUrl = state.topDataUrl;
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
  if (!topUrl && !state.topCleared && state.selectedModel?.urls?.top) {
    topUrl = await urlToDataUrl(state.selectedModel.urls.top);
  }
  if (!normalUrl && !state.normalCleared && state.selectedModel?.urls?.normal) {
    normalUrl = await urlToDataUrl(state.selectedModel.urls.normal);
  }
  if (!normalBackUrl && !state.normal_backCleared && state.selectedModel?.urls?.normal_back) {
    normalBackUrl = await urlToDataUrl(state.selectedModel.urls.normal_back);
  }
  const rigChk = $('opt-chain-rig');
  const animChk = $('opt-chain-anim');
  const rigPreset = activeBaseRigPreset();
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
    top_data_url: topUrl || null,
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
      anim_library_rel: autoAnimate ? (state.extAnimLibRel || null) : null,
      external_data_url: autoAnimate && !state.extAnimLibRel ? (state.extAnimDataUrl || null) : null,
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
  const pendingName = ($('model-name')?.value || '').trim();
  if (pendingName && !state.selectedModel.builtin && pendingName !== state.selectedModel.name) {
    await renameSelectedModel(pendingName);
  }
  const payload = {
    ...getFormParams(),
    model_id: state.selectedModel.id,
    front_data_url: state.frontDataUrl || null,
    back_data_url: state.backDataUrl || null,
    left_data_url: state.leftDataUrl || null,
    right_data_url: state.rightDataUrl || null,
    top_data_url: state.topDataUrl || null,
    normal_data_url: state.normalDataUrl || null,
    normal_back_data_url: state.normal_backDataUrl || null,
    clear_back: state.backCleared,
    clear_left: state.leftCleared,
    clear_right: state.rightCleared,
    clear_top: state.topCleared,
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
    preset: activeBaseRigPreset(),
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
  if (!clips.length && !state.extAnimDataUrl && !state.extAnimLibRel) {
    toast('Select at least one clip or attach a .glb/.fbx file!', 'err');
    return;
  }
  const payload = {
    model_id: state.selectedModel.id,
    clips,
    in_place: $('opt-anim-inplace').checked,
    anim_library_rel: state.extAnimLibRel || null,
    external_data_url: !state.extAnimLibRel ? (state.extAnimDataUrl || null) : null,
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


// ---------------- Event Wiring ----------------
wireDropzone('front');
wireDropzone('back');
wireDropzone('left');
wireDropzone('right');
wireDropzone('top');
wireDropzone('normal');
wireDropzone('normal_back');

$('mask-erode-px')?.addEventListener('input', (e) => {
  const v = parseInt(e.target.value, 10) || 0;
  if ($('mask-erode-val')) $('mask-erode-val').textContent = `${v} px`;
  if ($('mm-erode-px')) $('mm-erode-px').value = String(v);
  if ($('mm-erode-val')) $('mm-erode-val').textContent = `${v} px`;
});
$('opt-remove-holes')?.addEventListener('change', (e) => {
  if ($('mm-remove-holes')) $('mm-remove-holes').checked = !!e.target.checked;
});
$('vp-channel')?.addEventListener('change', (e) => {
  applyViewportChannel(e.target.value);
});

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
  if (state.skeletonHelper) state.skeletonHelper.visible = state.showSkeleton && !state.showRigGuide;
});

$('btn-rig-guide')?.addEventListener('click', () => {
  if (isPaint3DActive()) setPaint3DVisible(false);
  setRigGuideVisible(!state.showRigGuide);
});

$('uv-mode')?.addEventListener('change', updateBlendViewsWarn);
function updateRigBlueprintCard() {
  const wrap = $('rbp-svg-wrap');
  const titleEl = $('rbp-title');
  const hintEl = $('rbp-hint');
  const btn = $('btn-rbp-place3d');
  if (!wrap || !titleEl || !hintEl) return;
  const { basePreset, custom } = resolveRigPreset($('rig-preset')?.value || 'biped');
  const bp = RIG_BLUEPRINTS[basePreset] || RIG_BLUEPRINTS.biped;
  wrap.innerHTML = renderRigBlueprintSvg(basePreset);
  const label = custom ? custom.name : basePreset.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
  titleEl.textContent = bp.bones > 0 ? `${label} • ${bp.bones}b` : `${label} • No Rig`;
  hintEl.textContent = custom
    ? `${bp.hint} (custom offsets)`
    : bp.hint;
  if (btn) {
    const canPlace = !state.stageMode && basePreset !== 'prop' && !!(state.meshVerts?.length) && state.selectedModel?.mode !== 'stage';
    btn.disabled = !canPlace;
    btn.classList.toggle('active', canPlace && state.showRigGuide);
    btn.textContent = !canPlace && basePreset !== 'prop'
      ? 'Generate mesh to place'
      : (state.showRigGuide ? 'Hide 3D Guide' : 'Place Joints in 3D');
    btn.classList.toggle('hidden', basePreset === 'prop');
  }
}

function autoPreviewRigPresetIn3D(basePreset) {
  updateRigBlueprintCard();
  if (state.stageMode || isPaint3DActive()) return;
  if (basePreset === 'prop') {
    if (state.showRigGuide) setRigGuideVisible(false);
    return;
  }
  if (state.meshVerts?.length && state.selectedModel?.mode !== 'stage') {
    setRigGuideVisible(true);
    updateRigBlueprintCard();
  }
}

$('btn-rbp-place3d')?.addEventListener('click', () => {
  if (isPaint3DActive()) setPaint3DVisible(false);
  if (!state.meshVerts?.length) {
    toast('Generate or select a 3D model first to drag joints in 3D.', '');
    return;
  }
  setRigGuideVisible(!state.showRigGuide);
  updateRigBlueprintCard();
});
$('btn-rgh-done')?.addEventListener('click', () => {
  setRigGuideVisible(false);
  updateRigBlueprintCard();
});

$('rig-preset')?.addEventListener('change', () => {
  const { basePreset, custom } = resolveRigPreset($('rig-preset').value);
  if (custom) {
    applyCustomRigPreset(custom);
    return;
  }
  $('btn-rig-preset-del')?.classList.add('hidden');
  state.jointOverrides = {};
  syncClipsForPreset(basePreset, true);
  updatePipelineCta();
  autoPreviewRigPresetIn3D(basePreset);
});
$('rig-mode')?.addEventListener('change', () => {
  updatePipelineCta();
  updateUnirigWarn();
});
$('opt-chain-rig')?.addEventListener('change', updatePipelineCta);
$('opt-chain-anim')?.addEventListener('change', updatePipelineCta);
$('anim-clips-grid')?.addEventListener('change', updatePipelineCta);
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

$('btn-rgh-weights')?.addEventListener('click', () => {
  state.showRigWeights = !state.showRigWeights;
  $('btn-rgh-weights')?.classList.toggle('active', state.showRigWeights);
  if (!state.showRigWeights) clearWeightHeatmap();
  else toast('Hover a joint dot to inspect vertex weights', 'ok');
});
$('btn-rgh-reset')?.addEventListener('click', () => {
  if (Object.keys(state.jointOverrides || {}).length) pushRigUndo();
  state.jointOverrides = {};
  updateRigGuide();
  toast('Reset custom joint points', 'ok');
});
$('btn-rgh-undo')?.addEventListener('click', undoRigGuide);
$('btn-rgh-redo')?.addEventListener('click', redoRigGuide);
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

function _setSelectedExtAnim(name, { dataUrl = null, libRel = null } = {}) {
  state.extAnimDataUrl = dataUrl;
  state.extAnimLibRel = libRel;
  state.extAnimName = name || '';
  if ($('ext-anim-name')) $('ext-anim-name').textContent = name || 'Optional CC0 clip';
  if ($('clear-ext-anim')) $('clear-ext-anim').classList.toggle('hidden', !name);
}

$('btn-pick-ext-anim').addEventListener('click', () => $('file-ext-anim').click());
$('file-ext-anim').addEventListener('change', (e) => {
  const f = e.target.files?.[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => _setSelectedExtAnim(f.name, { dataUrl: reader.result, libRel: null });
  reader.readAsDataURL(f);
  e.target.value = '';
});
$('clear-ext-anim').addEventListener('click', () => _setSelectedExtAnim(''));

$('btn-clips-core')?.addEventListener('click', () => {
  const preset = activeBaseRigPreset();
  syncClipsForPreset(preset, true);
  updatePipelineCta();
});
$('btn-clips-all')?.addEventListener('click', () => {
  document.querySelectorAll('#anim-clips-grid label').forEach((lbl) => {
    const inp = lbl.querySelector('input');
    if (inp && !lbl.classList.contains('clip-unsupported')) inp.checked = true;
  });
  updatePipelineCta();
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

function closeExportModal() { $('export-modal')?.classList.add('hidden'); }
$('btn-export-pack')?.addEventListener('click', () => {
  if (!state.selectedModel) return;
  $('export-modal')?.classList.remove('hidden');
});
$('btn-close-export')?.addEventListener('click', closeExportModal);
$('btn-export-cancel')?.addEventListener('click', closeExportModal);
$('export-modal')?.addEventListener('click', (e) => { if (e.target === $('export-modal')) closeExportModal(); });
$('btn-export-confirm')?.addEventListener('click', async () => {
  if (!state.selectedModel) return;
  const engine = $('export-engine')?.value || 'godot4';
  const btn = $('btn-export-confirm');
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Packing...';
  try {
    const res = await apiExportPack(state.selectedModel.id, engine);
    if (!res.ok || !res.data?.download_url) {
      toast(res.data?.error || 'Export pack failed', 'err');
      return;
    }
    const a = document.createElement('a');
    a.href = res.data.download_url;
    a.click();
    closeExportModal();
    toast(`Exported ${engine.toUpperCase()} pack (${fmtBytes(res.data.bytes)})`, 'ok');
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
$('drop-batch')?.addEventListener('dragenter', (e) => { e.preventDefault(); e.stopPropagation(); $('drop-batch').classList.add('dragover'); });
$('drop-batch')?.addEventListener('dragover', (e) => { e.preventDefault(); e.stopPropagation(); $('drop-batch').classList.add('dragover'); });
$('drop-batch')?.addEventListener('dragleave', (e) => { e.stopPropagation(); $('drop-batch').classList.remove('dragover'); });
$('drop-batch')?.addEventListener('drop', (e) => {
  e.preventDefault();
  e.stopPropagation();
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
  const rigPreset = activeBaseRigPreset(), rigMode = $('rig-mode').value;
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
$('btn-open-in-stage')?.addEventListener('click', () => {
  const m = state.selectedModel;
  setStageMode(true);
  if (m) addModelToStage(m);
});
$('btn-new-model')?.addEventListener('click', () => startNewModel(true));
$('btn-stage-banner-new')?.addEventListener('click', () => startNewModel(true));
$('btn-lib-new')?.addEventListener('click', () => startNewModel(true));

function _applyRenameInState(oldId, newId, savedName) {
  const rewriteUrls = (obj) => {
    if (!obj || !obj.urls || newId === oldId) return;
    const next = {};
    for (const [k, v] of Object.entries(obj.urls)) {
      next[k] = typeof v === 'string' ? v.replace(`/api/files/${oldId}/`, `/api/files/${newId}/`) : v;
    }
    obj.urls = next;
  };
  const entry = state.models.find((x) => x.id === oldId);
  if (entry) {
    entry.id = newId;
    entry.name = savedName;
    rewriteUrls(entry);
  }
  if (state.selectedModel?.id === oldId) {
    state.selectedModel.id = newId;
    state.selectedModel.name = savedName;
    rewriteUrls(state.selectedModel);
    if ($('model-name')) $('model-name').value = savedName;
  }
  if (Array.isArray(state.stageItems)) {
    for (const it of state.stageItems) {
      if (it.model_id === oldId) {
        it.model_id = newId;
        it.name = savedName;
      }
    }
  }
}

async function renameSelectedModel(rawName) {
  const m = state.selectedModel;
  if (!m || m.builtin || m.mode === 'stage') return false;
  const nextName = String(rawName || '').trim();
  if (!nextName || nextName === m.name) return false;
  const oldId = m.id;
  const res = await apiRenameModel(oldId, nextName);
  if (!res.ok) {
    toast(res.data?.error || 'Rename failed', 'err');
    if ($('model-name')) $('model-name').value = m.name;
    return false;
  }
  const savedName = res.data?.name || nextName;
  const newId = res.data?.model_id || oldId;
  _applyRenameInState(oldId, newId, savedName);
  renderLibrary();
  toast(res.data?.folder_renamed ? `Renamed to "${savedName}" (folder: ${newId})` : `Renamed to "${savedName}"`, 'ok');
  return true;
}

$('model-name')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    e.target.blur();
  }
});
$('model-name')?.addEventListener('blur', (e) => {
  if (state.selectedModel && !state.selectedModel.builtin && state.selectedModel.mode !== 'stage') {
    renameSelectedModel(e.target.value);
  }
});

// Styled Rename & Delete Modals (no blocking browser prompt/confirm)
let _renameTarget = null;
function openRenameModal(m) {
  _renameTarget = m;
  const inp = $('rename-input');
  if (inp) inp.value = m.name || m.id;
  $('rename-modal')?.classList.remove('hidden');
  setTimeout(() => { inp?.focus(); inp?.select(); }, 20);
}
function closeRenameModal() {
  _renameTarget = null;
  $('rename-modal')?.classList.add('hidden');
}
async function confirmRenameModal() {
  if (!_renameTarget) return;
  const oldId = _renameTarget.id;
  const nextName = ($('rename-input')?.value || '').trim();
  if (!nextName) { toast('Name cannot be empty', 'err'); return; }
  const res = await apiRenameModel(oldId, nextName);
  if (!res.ok) { toast(res.data.error || 'Rename failed', 'err'); return; }
  const savedName = res.data.name || nextName;
  const newId = res.data.model_id || oldId;
  _applyRenameInState(oldId, newId, savedName);
  closeRenameModal();
  renderLibrary();
  toast(res.data?.folder_renamed ? `Renamed to "${savedName}" (folder: ${newId})` : `Renamed to "${savedName}"`, 'ok');
}
$('btn-close-rename')?.addEventListener('click', closeRenameModal);
$('btn-rename-cancel')?.addEventListener('click', closeRenameModal);
$('btn-rename-save')?.addEventListener('click', confirmRenameModal);
$('rename-modal')?.addEventListener('click', (e) => { if (e.target === $('rename-modal')) closeRenameModal(); });
$('rename-input')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); confirmRenameModal(); }
});

let _deleteTarget = null;
function openDeleteModal(m) {
  _deleteTarget = m;
  if ($('delete-model-name')) $('delete-model-name').textContent = `"${m.name}"`;
  $('delete-modal')?.classList.remove('hidden');
}
function closeDeleteModal() {
  _deleteTarget = null;
  $('delete-modal')?.classList.add('hidden');
}
async function confirmDeleteModal() {
  if (!_deleteTarget) return;
  const target = _deleteTarget;
  closeDeleteModal();
  const res = await apiDeleteModel(target.id);
  if (!res.ok) { toast(res.data.error || 'Delete failed', 'err'); return; }
  toast(`Deleted ${target.name}`, 'ok');
  await refreshModels(state.selectedModel?.id === target.id ? null : state.selectedModel?.id);
}
$('btn-close-delete')?.addEventListener('click', closeDeleteModal);
$('btn-delete-cancel')?.addEventListener('click', closeDeleteModal);
$('btn-delete-confirm')?.addEventListener('click', confirmDeleteModal);
$('delete-modal')?.addEventListener('click', (e) => { if (e.target === $('delete-modal')) closeDeleteModal(); });

// Global Drag-and-Drop: dropping an image anywhere starts a new model into FRONT slot
let _gdoDepth = 0;
const _isFileDrag = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
const _anyModalOpen = () => !!document.querySelector('.modal:not(.hidden)');
window.addEventListener('dragenter', (e) => {
  if (!_isFileDrag(e)) return;
  if (_anyModalOpen() || e.target.closest?.('.dropzone')) return;
  _gdoDepth++;
  $('global-drop-overlay')?.classList.remove('hidden');
});
window.addEventListener('dragover', (e) => {
  if (!_isFileDrag(e)) return;
  e.preventDefault();
});
window.addEventListener('dragleave', (e) => {
  if (!_isFileDrag(e)) return;
  _gdoDepth = Math.max(0, _gdoDepth - 1);
  if (_gdoDepth === 0) $('global-drop-overlay')?.classList.add('hidden');
});
window.addEventListener('drop', (e) => {
  _gdoDepth = 0;
  $('global-drop-overlay')?.classList.add('hidden');
  if (_anyModalOpen() || e.target.closest?.('.dropzone')) return;
  const f = e.dataTransfer?.files?.[0];
  if (!f || !f.type.startsWith('image/')) return;
  e.preventDefault();
  if (state.stageMode || state.selectedModel?.mode === 'stage') startNewModel(false);
  readImageFile(f, 'front');
  toast('Loaded image into FRONT slot', 'ok');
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

function _renderAtlasModalTab(mapKey) {
  const m = state.selectedModel;
  if (!m) return;
  const isPaint = mapKey === 'paint';
  const key = isPaint ? 'paint' : (m.urls?.[mapKey] ? mapKey : 'atlas');
  state.atlasModalMap = key;
  document.querySelectorAll('#atlas-map-tabs .seg-btn').forEach((b) => {
    const k = b.dataset.map;
    b.disabled = (k === 'paint') ? (!m.urls?.atlas || !!m.builtin) : !m.urls?.[k];
    b.classList.toggle('active', k === key);
  });
  $('atlas-modal-img')?.classList.toggle('hidden', isPaint);
  $('atlas-paint-panel')?.classList.toggle('hidden', !isPaint);
  if (isPaint) {
    loadAtlasIntoPaintCanvas(`${m.urls.atlas}&_t=${Date.now()}`, m.id);
    $('atlas-download-link').href = `/api/files/${m.id}/atlas?download=1`;
  } else {
    $('atlas-modal-img').src = m.urls[key];
    $('atlas-download-link').href = `/api/files/${m.id}/${key}?download=1`;
  }
  const uvLink = $('atlas-uv-wire-link');
  if (uvLink) uvLink.href = `/api/uv-template/${m.id}?atlas=1&download=1`;
}

$('btn-view-atlas').addEventListener('click', () => {
  if (!state.selectedModel?.urls?.atlas) return;
  _renderAtlasModalTab('atlas');
  $('atlas-modal').classList.remove('hidden');
});
document.querySelectorAll('#atlas-map-tabs .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    if (!b.disabled) _renderAtlasModalTab(b.dataset.map);
  });
});
$('btn-close-atlas').addEventListener('click', () => $('atlas-modal').classList.add('hidden'));
$('atlas-modal').addEventListener('click', (e) => {
  if (e.target === $('atlas-modal')) $('atlas-modal').classList.add('hidden');
});

// Live Cutout Mask Preview Modal
function _slotHasImage(slot) {
  if (state[`${slot}DataUrl`]) return true;
  if (slot === 'front') return !!state.selectedModel?.has_front;
  if (state[`${slot}Cleared`]) return false;
  return !!state.selectedModel?.[`has_${slot}`];
}

function _renderMaskModalView() {
  const d = state.maskModalData;
  const img = $('mask-modal-img');
  const bar = $('mask-stats-bar');
  document.querySelectorAll('#mask-view-tabs .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === state.maskModalView);
  });
  if (!d) return;
  img.src = state.maskModalView === 'mask' ? d.mask_data_url : d.overlay_data_url;
  const bgHex = Array.isArray(d.bg_rgb) && d.bg_rgb.length === 3
    ? '#' + d.bg_rgb.map((v) => Math.max(0, Math.min(255, v)).toString(16).padStart(2, '0')).join('')
    : '';
  bar.textContent = `${String(d.bg_mode || '').toUpperCase()} ${bgHex} • FG ${((d.fg_ratio || 0) * 100).toFixed(1)}% • Holes ${(d.holes_removed_px || 0).toLocaleString()} px • Erode ${d.erode_applied ?? 0}px  (Red=BG, Magenta=Hole)`;
}

async function fetchMaskPreview(slot) {
  const targetSlot = slot || state.maskModalSlot || 'front';
  state.maskModalSlot = targetSlot;
  document.querySelectorAll('#mask-slot-tabs .seg-btn').forEach((b) => {
    const s = b.dataset.slot;
    b.disabled = !_slotHasImage(s);
    b.classList.toggle('active', s === targetSlot);
  });
  const bar = $('mask-stats-bar');
  if (!_slotHasImage(targetSlot)) {
    if (bar) bar.textContent = `No image loaded in ${targetSlot.toUpperCase()} slot.`;
    return;
  }
  const removeHoles = $('mm-remove-holes') ? !!$('mm-remove-holes').checked : true;
  const erodePx = parseInt($('mm-erode-px')?.value ?? '2', 10) || 0;
  if ($('mm-erode-val')) $('mm-erode-val').textContent = `${erodePx} px`;
  if ($('opt-remove-holes')) $('opt-remove-holes').checked = removeHoles;
  if ($('mask-erode-px')) $('mask-erode-px').value = String(erodePx);
  if ($('mask-erode-val')) $('mask-erode-val').textContent = `${erodePx} px`;

  if (bar) bar.textContent = 'Computing cutout mask...';
  const payload = {
    remove_holes: removeHoles,
    erode_px: erodePx,
    slot: targetSlot,
  };
  if (state[`${targetSlot}DataUrl`]) {
    payload.image_data_url = state[`${targetSlot}DataUrl`];
  } else if (state.selectedModel?.id) {
    payload.model_id = state.selectedModel.id;
  }
  const r = await fetch('/api/mask-preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (bar) bar.textContent = d.error || 'Mask preview failed';
    return;
  }
  state.maskModalData = d;
  _renderMaskModalView();
}

$('btn-mask-preview')?.addEventListener('click', () => {
  const firstSlot = ['front', 'back', 'left', 'right', 'top'].find((s) => _slotHasImage(s));
  if (!firstSlot) {
    toast('Load or drop a concept image first!', 'err');
    return;
  }
  if ($('mm-remove-holes') && $('opt-remove-holes')) $('mm-remove-holes').checked = !!$('opt-remove-holes').checked;
  if ($('mm-erode-px') && $('mask-erode-px')) {
    $('mm-erode-px').value = $('mask-erode-px').value;
    if ($('mm-erode-val')) $('mm-erode-val').textContent = `${$('mask-erode-px').value} px`;
  }
  $('mask-modal')?.classList.remove('hidden');
  fetchMaskPreview(firstSlot);
});
$('btn-close-mask')?.addEventListener('click', () => $('mask-modal')?.classList.add('hidden'));
$('mask-modal')?.addEventListener('click', (e) => {
  if (e.target === $('mask-modal')) $('mask-modal').classList.add('hidden');
});
document.querySelectorAll('#mask-slot-tabs .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    if (!b.disabled) fetchMaskPreview(b.dataset.slot);
  });
});
document.querySelectorAll('#mask-view-tabs .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    state.maskModalView = b.dataset.view;
    _renderMaskModalView();
  });
});
$('mm-remove-holes')?.addEventListener('change', () => fetchMaskPreview(state.maskModalSlot));
$('mm-erode-px')?.addEventListener('input', (e) => {
  const v = parseInt(e.target.value, 10) || 0;
  if ($('mm-erode-val')) $('mm-erode-val').textContent = `${v} px`;
  fetchMaskPreview(state.maskModalSlot);
});


window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    for (const id of ['rename-modal', 'delete-modal', 'mask-modal', 'atlas-modal', 'batch-modal', 'mv-modal', 'refsheet-modal', 'storage-modal', 'rig-preset-modal', 'guide-modal', 'settings-modal', 'export-modal']) {
      const el = $(id);
      if (el && !el.classList.contains('hidden')) { el.classList.add('hidden'); return; }
    }
    const lp = $('light-popover');
    if (lp && !lp.classList.contains('hidden')) {
      lp.classList.add('hidden');
      $('btn-light-panel')?.classList.remove('active');
      return;
    }
    if (state.showRigGuide) { setRigGuideVisible(false); return; }
    if (isPaint3DActive()) { setPaint3DVisible(false); return; }
  }
  const tag = (document.activeElement?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
  const k = e.key.toLowerCase();
  // Cross-mode Undo / Redo (Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z)
  if ((e.ctrlKey || e.metaKey) && k === 'z') {
    e.preventDefault();
    if (e.shiftKey) {
      if (state.stageMode) redoStage();
      else if (state.showRigGuide) redoRigGuide();
    } else {
      if (state.stageMode) undoStage();
      else if (state.showRigGuide) undoRigGuide();
    }
    return;
  }
  if ((e.ctrlKey || e.metaKey) && k === 'y') {
    e.preventDefault();
    if (state.stageMode) redoStage();
    else if (state.showRigGuide) redoRigGuide();
    return;
  }
  if (!state.stageMode) return;
  if (k === 'g') setStageGizmoMode('translate');
  else if (k === 'r') setStageGizmoMode('rotate');
  else if (k === 's') setStageGizmoMode('scale');
  else if ((k === 'delete' || k === 'backspace') && state.selectedStageUid) removeStageItem(state.selectedStageUid);
});


initStageHooks({
  setBusy,
  startPolling,
  onEnterStage: () => {
    if (state.showRigGuide) setRigGuideVisible(false);
    if (isPaint3DActive()) setPaint3DVisible(false);
    clearWeightHeatmap();
    $('light-popover')?.classList.add('hidden');
    $('btn-light-panel')?.classList.remove('active');
  },
  onExitStage: () => updateTopbarForModel(state.selectedModel),
});

// Optional AI Multi-View Side Generator (MV-Adapter Apache-2.0 / TRIPOSG_MV_CMD)
function closeMvModal() {
  $('mv-modal')?.classList.add('hidden');
}
async function openMvModal() {
  if (!_slotHasImage('front')) {
    toast('Load or drop a FRONT concept image first!', 'err');
    return;
  }
  $('mv-modal')?.classList.remove('hidden');
  const banner = $('mv-status-banner');
  const setupBox = $('mv-setup-box');
  const runBox = $('mv-run-box');
  if (banner) banner.textContent = 'Checking optional multi-view backend...';
  setupBox?.classList.add('hidden');
  runBox?.classList.add('hidden');
  try {
    const res = await fetch('/api/mv-status');
    const st = await res.json();
    state.mvReady = !!st.ready;
    if (st.ready) {
      if (banner) banner.textContent = `${st.backend} ready (${st.license}). Generates back/left/right views for Seamless Blend.`;
      if ($('mv-prompt') && !$('mv-prompt').value) $('mv-prompt').value = $('model-name')?.value || '';
      runBox?.classList.remove('hidden');
    } else {
      if (banner) banner.textContent = st.message || 'Optional AI multi-view backend not installed.';
      if ($('mv-install-cmd')) $('mv-install-cmd').textContent = st.install_cmd || '';
      setupBox?.classList.remove('hidden');
    }
  } catch (err) {
    if (banner) banner.textContent = `Status check failed: ${err.message || err}`;
  }
}
$('btn-close-mv')?.addEventListener('click', closeMvModal);
$('mv-modal')?.addEventListener('click', (e) => { if (e.target === $('mv-modal')) closeMvModal(); });
$('btn-mv-views')?.addEventListener('click', openMvModal);

// 4-View Sheet (Pixel-locked Nano Banana / Photoshop Round-Trip)
let _rsMode = 'textured';
function closeRefSheetModal() {
  $('refsheet-modal')?.classList.add('hidden');
}
function _updateRefSheetPreview() {
  const m = state.selectedModel;
  if (!m) return;
  const img = $('rs-preview-img');
  const dl = $('rs-download-link');
  if (img) img.src = `/api/ref-sheet/${m.id}?mode=${_rsMode}&_t=${Date.now()}`;
  if (dl) dl.href = `/api/ref-sheet/${m.id}?mode=${_rsMode}&download=1`;
  document.querySelectorAll('#rs-mode-tabs .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.mode === _rsMode);
  });
}
function openRefSheetModal() {
  if (!state.selectedModel) {
    toast('Select or generate a 3D model first to export its 4-View Sheet', 'warn');
    return;
  }
  _updateRefSheetPreview();
  $('refsheet-modal')?.classList.remove('hidden');
}
$('btn-ref-sheet')?.addEventListener('click', openRefSheetModal);
$('btn-right-paint')?.addEventListener('click', () => {
  if (!state.selectedModel?.urls?.atlas || state.selectedModel.builtin) {
    toast('Select a generated model with an atlas first', 'warn');
    return;
  }
  if (state.showRigGuide) setRigGuideVisible(false);
  setPaint3DVisible(true);
});
$('btn-right-uv-wire')?.addEventListener('click', () => {
  if (!state.selectedModel?.urls?.atlas) {
    toast('Select a baked model with UVs first', 'warn');
    return;
  }
  const a = document.createElement('a');
  a.href = `/api/uv-template/${state.selectedModel.id}?atlas=1&download=1`;
  a.download = `${state.selectedModel.id}_uv_wire.png`;
  document.body.appendChild(a);
  a.click();
  a.remove();
});
const _importAtlasPngFile = (file) => {
  const m = state.selectedModel;
  if (!file || !m || m.builtin) return;
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const r = await fetch('/api/atlas-save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: m.id, atlas_data_url: reader.result }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        toast(d.error || 'Atlas import failed', 'err');
        return;
      }
      toast(`Replaced atlas & updated ${(d.updated_glbs || []).length} GLB(s)!`, 'ok');
      await refreshModels(m.id);
      selectModel(m.id);
      _renderAtlasModalTab('atlas');
    } catch (err) {
      toast(`Atlas import failed: ${err.message || err}`, 'err');
    }
  };
  reader.readAsDataURL(file);
};
$('btn-import-atlas')?.addEventListener('click', () => $('file-import-atlas')?.click());
$('file-import-atlas')?.addEventListener('change', (e) => {
  const file = e.target.files?.[0];
  e.target.value = '';
  if (file) _importAtlasPngFile(file);
});
$('atlas-modal')?.addEventListener('dragover', (e) => {
  if (_isFileDrag(e)) e.preventDefault();
});
$('atlas-modal')?.addEventListener('drop', (e) => {
  if (!_isFileDrag(e)) return;
  e.preventDefault();
  e.stopPropagation();
  const file = e.dataTransfer?.files?.[0];
  if (file && file.type.startsWith('image/')) _importAtlasPngFile(file);
});
$('btn-close-refsheet')?.addEventListener('click', closeRefSheetModal);
$('refsheet-modal')?.addEventListener('click', (e) => { if (e.target === $('refsheet-modal')) closeRefSheetModal(); });
document.querySelectorAll('#rs-mode-tabs .seg-btn').forEach((b) => {
  b.addEventListener('click', () => {
    _rsMode = b.dataset.mode === 'clay' ? 'clay' : 'textured';
    _updateRefSheetPreview();
  });
});
$('btn-rs-copy-prompt')?.addEventListener('click', async () => {
  const name = state.selectedModel?.name || 'the character';
  const prompt = `Repaint this exact 2x2 orthographic turnaround sheet (FRONT, BACK, LEFT, RIGHT) of ${name} on a clean pure white background (#FFFFFF). Keep EVERY silhouette, pose, proportion, arm, tail, and quadrant divider strictly pixel-locked in place. Crisp seamless game-ready hand-painted textures, no extra shadows, no text.`;
  try {
    await navigator.clipboard.writeText(prompt);
    toast('Copied Nano Banana prompt!', 'ok');
  } catch {
    toast('Could not copy to clipboard', 'warn');
  }
});
async function _importRefSheetFile(file) {
  const m = state.selectedModel;
  if (!file || !m) return;
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const res = await fetch('/api/ref-sheet/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: m.id, image_data_url: reader.result }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok || !d.ok) {
        toast(d.error || '4-View import failed', 'err');
        return;
      }
      for (const slot of ['front', 'back', 'left', 'right']) {
        if (d.views?.[slot]) {
          state[`${slot}DataUrl`] = d.views[slot];
          state[`${slot}Cleared`] = false;
          setSlotPreview(slot, d.views[slot], '4-View');
        }
      }
      closeRefSheetModal();
      if ($('rs-auto-rebake')?.checked && m.has_raw) {
        if ($('uv-mode')) $('uv-mode').value = 'blend';
        toast('Imported 4 views — starting Seamless Blend Re-Bake...', 'ok');
        await handleRebake();
      } else {
        toast('Imported FRONT / BACK / LEFT / RIGHT!', 'ok');
      }
    } catch (err) {
      toast(`Import failed: ${err.message || err}`, 'err');
    }
  };
  reader.readAsDataURL(file);
}
const _rsDrop = $('drop-refsheet');
const _rsFile = $('file-refsheet');
_rsDrop?.addEventListener('click', () => _rsFile?.click());
_rsFile?.addEventListener('change', (e) => { if (e.target.files?.[0]) _importRefSheetFile(e.target.files[0]); e.target.value = ''; });
_rsDrop?.addEventListener('dragenter', (e) => { e.preventDefault(); e.stopPropagation(); _rsDrop.classList.add('dragover'); });
_rsDrop?.addEventListener('dragover', (e) => { e.preventDefault(); e.stopPropagation(); _rsDrop.classList.add('dragover'); });
_rsDrop?.addEventListener('dragleave', (e) => { e.stopPropagation(); _rsDrop.classList.remove('dragover'); });
_rsDrop?.addEventListener('drop', (e) => {
  e.preventDefault();
  e.stopPropagation();
  _rsDrop.classList.remove('dragover');
  if (e.dataTransfer?.files?.[0]) _importRefSheetFile(e.dataTransfer.files[0]);
});
$('refsheet-modal')?.addEventListener('dragover', (e) => {
  if (_isFileDrag(e)) e.preventDefault();
});
$('refsheet-modal')?.addEventListener('drop', (e) => {
  if (!_isFileDrag(e)) return;
  e.preventDefault();
  e.stopPropagation();
  const f = e.dataTransfer?.files?.[0];
  if (f && f.type.startsWith('image/')) _importRefSheetFile(f);
});

async function startMvViewsJob({ overwrite = false, promptOverride = null, seedOverride = null, qualityOverride = null, autoRebake = false }) {
  const payload = {
    image_data_url: state.frontDataUrl || undefined,
    model_id: state.selectedModel?.id || undefined,
    prompt: promptOverride ?? ($('mv-prompt')?.value || $('ai-repair-prompt')?.value || ''),
    seed: seedOverride ?? (parseInt($('mv-seed')?.value || $('gen-seed')?.value || '42', 10) || 42),
    quality: qualityOverride ?? ($('mv-quality')?.value || state.prefs?.mv_quality || 'balanced'),
    overwrite: !!overwrite,
    auto_rebake: !!autoRebake,
    rebake_params: autoRebake ? getFormParams() : undefined,
  };
  const res = await fetch('/api/mv-views', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || 'Could not start AI multi-view job');
  }
  setBusy(true);
  $('job-logs')?.classList.remove('hidden');
  startPolling();
  return data;
}

$('btn-mv-run')?.addEventListener('click', async () => {
  const btn = $('btn-mv-run');
  if (!btn) return;
  btn.disabled = true;
  try {
    await startMvViewsJob({
      overwrite: !!$('mv-overwrite')?.checked,
      autoRebake: false,
    });
    closeMvModal();
    toast('AI Views started — watch progress bar & Logs below', 'ok');
  } catch (err) {
    toast(`Multi-view error: ${err.message || err}`, 'err');
  } finally {
    btn.disabled = false;
  }
});

// One-click AI Seam Repair: async MV-Adapter views -> Seamless Blend -> Re-Bake (with live progress bar & logs!)
$('btn-ai-repair-seams')?.addEventListener('click', async () => {
  if (!_slotHasImage('front')) {
    toast('Load or drop a FRONT concept image first!', 'err');
    return;
  }
  if (state.jobRunning) {
    toast('Wait or cancel the active job first', 'err');
    return;
  }
  const btn = $('btn-ai-repair-seams');
  if (btn) btn.disabled = true;
  try {
    const stRes = await fetch('/api/mv-status');
    const st = await stRes.json().catch(() => ({}));
    state.mvReady = !!st.ready;
    if (!st.ready) {
      openMvModal();
      return;
    }
    const willRebake = !!state.selectedModel?.has_raw;
    if (state.selectedModel && !state.selectedModel.builtin) {
      const pendingName = ($('model-name')?.value || '').trim();
      if (pendingName && pendingName !== state.selectedModel.name) {
        await renameSelectedModel(pendingName);
      }
    }
    await startMvViewsJob({
      overwrite: false,
      promptOverride: ($('ai-repair-prompt')?.value || $('mv-prompt')?.value || '').trim(),
      seedOverride: parseInt($('gen-seed')?.value || '42', 10) || 42,
      qualityOverride: $('mv-quality')?.value || state.prefs?.mv_quality || 'balanced',
      autoRebake: willRebake,
    });
    toast(
      willRebake
        ? 'AI Seam Repair running — watch progress bar & Logs below!'
        : 'AI Views running — watch progress bar & Logs below!',
      'ok',
    );
  } catch (err) {
    setBusy(false);
    toast(`AI Repair failed: ${err.message || err}`, 'err');
  } finally {
    if (btn) {
      btn.disabled = state.jobRunning || !state.selectedModel || state.selectedModel.mode === 'stage' || !(state.selectedModel.has_front || state.selectedModel.has_raw);
    }
  }
});

// ---------------- Saved Assets Folder Selector ----------------
function closeStorageModal() {
  $('storage-modal')?.classList.add('hidden');
}
async function openStorageModal() {
  $('storage-modal')?.classList.remove('hidden');
  try {
    const d = await apiGetStorage();
    if ($('storage-path-input')) $('storage-path-input').value = d.path || '';
    $('storage-env-note')?.classList.toggle('hidden', !d.env_override);
  } catch (err) {
    toast(`Could not load assets folder: ${err.message || err}`, 'err');
  }
}
$('btn-storage-dir')?.addEventListener('click', openStorageModal);
$('btn-close-storage')?.addEventListener('click', closeStorageModal);
$('btn-storage-cancel')?.addEventListener('click', closeStorageModal);
$('storage-modal')?.addEventListener('click', (e) => { if (e.target === $('storage-modal')) closeStorageModal(); });
$('btn-storage-browse')?.addEventListener('click', async () => {
  const btn = $('btn-storage-browse');
  if (btn) btn.disabled = true;
  try {
    const res = await apiBrowseStorage();
    if (!res.ok) {
      toast(res.data?.error || 'Could not open folder picker', 'err');
      return;
    }
    if (!res.data?.canceled && res.data?.path && $('storage-path-input')) {
      $('storage-path-input').value = res.data.path;
    }
  } finally {
    if (btn) btn.disabled = false;
  }
});
async function applyStorageFolder() {
  const targetPath = ($('storage-path-input')?.value || '').trim();
  if (!targetPath) { toast('Folder path cannot be empty', 'err'); return; }
  const btn = $('btn-storage-save');
  if (btn) btn.disabled = true;
  try {
    const res = await apiSetStorage(targetPath);
    if (!res.ok) { toast(res.data?.error || 'Could not switch folder', 'err'); return; }
    state.selectedModel = null;
    state.models = res.data?.models || [];
    state.customRigPresets = res.data?.rig_presets || [];
    renderCustomRigPresets(state.customRigPresets);
    closeStorageModal();
    await refreshModels();
    toast(`Assets folder set to ${res.data.path}`, 'ok');
  } finally {
    if (btn) btn.disabled = false;
  }
}
$('btn-storage-save')?.addEventListener('click', applyStorageFolder);
$('storage-path-input')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); applyStorageFolder(); }
});

// ---------------- Saved Custom Bone Presets ----------------
function renderCustomRigPresets(presets, builtinPresets = null) {
  const grp = $('custom-rig-presets-group');
  const bgrp = $('builtin-rig-presets-group');
  const sel = $('rig-preset');
  if (!grp || !sel) return;
  const prevVal = sel.value;
  if (Array.isArray(builtinPresets) && bgrp) {
    state.builtinRigPresets = builtinPresets;
    bgrp.innerHTML = '';
    for (const bp of builtinPresets) {
      const opt = document.createElement('option');
      opt.value = bp.id;
      opt.textContent = `${bp.name} (${bp.base_preset})`;
      bgrp.appendChild(opt);
    }
    bgrp.classList.toggle('hidden', builtinPresets.length === 0);
  }
  const list = Array.isArray(presets) ? presets : [];
  state.customRigPresets = list;
  grp.innerHTML = '';
  for (const p of list) {
    const opt = document.createElement('option');
    opt.value = `custom:${p.id}`;
    opt.textContent = `${p.name} (${p.base_preset})`;
    grp.appendChild(opt);
  }
  grp.classList.toggle('hidden', list.length === 0);
  if (prevVal && Array.from(sel.options).some((o) => o.value === prevVal)) {
    sel.value = prevVal;
  }
  const { custom, isBuiltin } = resolveRigPreset(sel.value);
  $('btn-rig-preset-del')?.classList.toggle('hidden', !custom || isBuiltin);
}

async function refreshRigPresets() {
  try {
    const d = await apiListRigPresets();
    renderCustomRigPresets(d.presets || [], d.builtin_presets || []);
  } catch (err) {
    console.warn('refreshRigPresets failed:', err);
  }
}

function applyCustomRigPreset(entry) {
  if (!entry) return;
  const off = entry.offsets || {};
  const ho = Number(off.hip_offset ?? 0);
  const so = Number(off.shoulder_offset ?? 0);
  const ss = Number(off.shoulder_scale ?? 1);
  const ls = Number(off.leg_scale ?? 1);
  const tp = Number(off.tail_pitch ?? 0);
  if ($('rig-hip-offset')) $('rig-hip-offset').value = String(ho);
  if ($('rig-hip-val')) $('rig-hip-val').textContent = ho.toFixed(2);
  if ($('rig-shoulder-offset')) $('rig-shoulder-offset').value = String(so);
  if ($('rig-shoulder-off-val')) $('rig-shoulder-off-val').textContent = so.toFixed(2);
  if ($('rig-shoulder-scale')) $('rig-shoulder-scale').value = String(ss);
  if ($('rig-shoulder-val')) $('rig-shoulder-val').textContent = `${ss.toFixed(2)}×`;
  if ($('rig-leg-scale')) $('rig-leg-scale').value = String(ls);
  if ($('rig-leg-val')) $('rig-leg-val').textContent = `${ls.toFixed(2)}×`;
  if ($('rig-tail-pitch')) $('rig-tail-pitch').value = String(tp);
  if ($('rig-tail-val')) $('rig-tail-val').textContent = tp.toFixed(2);
  state.jointOverrides = (entry.joint_overrides && typeof entry.joint_overrides === 'object')
    ? JSON.parse(JSON.stringify(entry.joint_overrides))
    : {};
  $('btn-rig-preset-del')?.classList.toggle('hidden', !!entry.builtin);
  syncClipsForPreset(entry.base_preset, false);
  updatePipelineCta();
  autoPreviewRigPresetIn3D(entry.base_preset);
  toast(`Applied bone preset "${entry.name}"`, 'ok');
}

function openRigPresetModal() {
  const { basePreset, custom } = resolveRigPreset($('rig-preset')?.value || 'biped');
  const inp = $('rig-preset-name-input');
  if (inp) inp.value = custom ? custom.name : '';
  const dotCount = Object.keys(state.jointOverrides || {}).length;
  const off = getRigOffsets();
  if ($('rp-summary')) {
    $('rp-summary').textContent = `Base: ${basePreset} • Hip ${off.hip_offset.toFixed(2)} • Shldr ${off.shoulder_offset.toFixed(2)} / ${off.shoulder_scale.toFixed(2)}× • Leg ${off.leg_scale.toFixed(2)}× • Tail ${off.tail_pitch.toFixed(2)} • ${dotCount} dragged dot(s)`;
  }
  $('rig-preset-modal')?.classList.remove('hidden');
  setTimeout(() => { inp?.focus(); inp?.select(); }, 20);
}
function closeRigPresetModal() {
  $('rig-preset-modal')?.classList.add('hidden');
}
async function saveRigPresetFromModal() {
  const name = ($('rig-preset-name-input')?.value || '').trim();
  if (!name) { toast('Preset name cannot be empty', 'err'); return; }
  const basePreset = activeBaseRigPreset();
  const res = await apiSaveRigPreset({
    name,
    base_preset: basePreset,
    offsets: getRigOffsets(),
    joint_overrides: state.jointOverrides || {},
  });
  if (!res.ok) { toast(res.data?.error || 'Could not save preset', 'err'); return; }
  renderCustomRigPresets(res.data?.presets || []);
  const savedId = res.data?.preset?.id;
  if (savedId && $('rig-preset')) {
    $('rig-preset').value = `custom:${savedId}`;
    $('btn-rig-preset-del')?.classList.remove('hidden');
  }
  closeRigPresetModal();
  toast(`Saved bone preset "${res.data?.preset?.name || name}"`, 'ok');
}
$('btn-rig-preset-save')?.addEventListener('click', openRigPresetModal);
$('btn-rgh-save-preset')?.addEventListener('click', openRigPresetModal);
$('btn-close-rp')?.addEventListener('click', closeRigPresetModal);
$('btn-rp-cancel')?.addEventListener('click', closeRigPresetModal);
$('btn-rp-save')?.addEventListener('click', saveRigPresetFromModal);
$('rig-preset-modal')?.addEventListener('click', (e) => { if (e.target === $('rig-preset-modal')) closeRigPresetModal(); });
$('rig-preset-name-input')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); saveRigPresetFromModal(); }
});
$('btn-rig-preset-del')?.addEventListener('click', async () => {
  const { basePreset, custom } = resolveRigPreset($('rig-preset')?.value || '');
  if (!custom) return;
  const res = await apiDeleteRigPreset(custom.id);
  if (!res.ok) { toast(res.data?.error || 'Could not delete preset', 'err'); return; }
  renderCustomRigPresets(res.data?.presets || []);
  if ($('rig-preset')) $('rig-preset').value = basePreset || 'biped';
  $('btn-rig-preset-del')?.classList.add('hidden');
  updatePipelineCta();
  if (state.showRigGuide && state.meshVerts?.length) updateRigGuide();
  toast(`Deleted bone preset "${custom.name}"`, 'ok');
});

// ---------------- Unified Settings & Cache Manager ----------------
function _renderCacheRows(c) {
  const host = $('cache-rows');
  if (!host || !c) return;
  const items = [
    ['TripoSG Weights', c.weights_bytes || 0],
    ['Saved Assets', c.output_bytes || 0],
    ['HF Cache (total)', c.hf_cache_bytes || 0],
    ['Redundant fp32 SDXL', c.sdxl_fp32_bytes || 0],
    ['u2net / rembg Cache', c.u2net_cache_bytes || 0],
    ['Unused bria-rmbg', c.bria_rmbg_bytes || 0],
    ['MV-Adapter Repo', c.mv_adapter_bytes || 0],
    ['Temp (.tmp)', c.tmp_bytes || 0],
  ];
  host.innerHTML = items.map(([k, b]) => `<div class="cache-row-item"><span>${k}</span><span>${fmtBytes(b)}</span></div>`).join('');
  const total = (c.weights_bytes || 0) + (c.hf_cache_bytes || 0) + (c.u2net_cache_bytes || 0) + (c.tmp_bytes || 0);
  if ($('cache-total-hint')) $('cache-total-hint').textContent = `Caches + weights: ${fmtBytes(total)}`;
  if ($('btn-clean-fp32')) $('btn-clean-fp32').disabled = (c.sdxl_fp32_bytes || 0) === 0;
  if ($('btn-clean-bria')) $('btn-clean-bria').disabled = (c.bria_rmbg_bytes || 0) === 0;
  if ($('btn-clean-tmp')) $('btn-clean-tmp').disabled = (c.tmp_bytes || 0) === 0;
}

function closeSettingsModal() { $('settings-modal')?.classList.add('hidden'); }
async function openSettingsModal() {
  $('settings-modal')?.classList.remove('hidden');
  try {
    const d = await apiGetSettings();
    if ($('set-weights-dir')) $('set-weights-dir').value = d.weights_dir || '';
    if ($('set-output-dir')) $('set-output-dir').value = d.output_dir || '';
    if ($('set-device')) $('set-device').value = d.device || 'auto';
    if ($('set-blender-bin')) $('set-blender-bin').value = d.blender_bin || '';
    if (d.prefs) {
      state.prefs = { ...state.prefs, ...d.prefs };
      if ($('set-pref-style')) $('set-pref-style').value = state.prefs.visual_style || 'pbr_clean';
      if ($('set-pref-faces')) $('set-pref-faces').value = String(state.prefs.target_faces || 8000);
      if ($('set-pref-mvq')) $('set-pref-mvq').value = state.prefs.mv_quality || 'balanced';
      if ($('set-pref-octree')) $('set-pref-octree').value = String(state.prefs.octree_depth ?? 0);
      if ($('set-pref-mirror-side')) $('set-pref-mirror-side').checked = state.prefs.mirror_side !== false;
    }
    _renderCacheRows(d.caches);
  } catch (err) {
    toast(`Could not load settings: ${err.message || err}`, 'err');
  }
}
$('btn-settings')?.addEventListener('click', openSettingsModal);
$('btn-close-settings')?.addEventListener('click', closeSettingsModal);
$('btn-settings-cancel')?.addEventListener('click', closeSettingsModal);
$('settings-modal')?.addEventListener('click', (e) => { if (e.target === $('settings-modal')) closeSettingsModal(); });
$('btn-settings-save')?.addEventListener('click', async () => {
  const payload = {
    weights_dir: ($('set-weights-dir')?.value || '').trim(),
    output_dir: ($('set-output-dir')?.value || '').trim(),
    device: $('set-device')?.value || 'auto',
    blender_bin: ($('set-blender-bin')?.value || '').trim(),
    prefs: {
      visual_style: $('set-pref-style')?.value || 'pbr_clean',
      target_faces: parseInt($('set-pref-faces')?.value || '8000', 10) || 8000,
      mv_quality: $('set-pref-mvq')?.value || 'balanced',
      octree_depth: parseInt($('set-pref-octree')?.value || '0', 10) || 0,
      mirror_side: !!$('set-pref-mirror-side')?.checked,
    },
  };
  const res = await apiSaveSettings(payload);
  if (!res.ok) { toast(res.data?.error || 'Could not save settings', 'err'); return; }
  state.prefs = { ...state.prefs, ...(res.data?.prefs || {}) };
  if ($('mv-quality')) $('mv-quality').value = state.prefs.mv_quality || 'balanced';
  if (!state.selectedModel) _applyRecommendedOctreeIfFresh();
  state.models = res.data?.models || [];
  renderCustomRigPresets(res.data?.rig_presets || []);
  _renderCacheRows(res.data?.caches);
  await refreshModels();
  closeSettingsModal();
  toast('Settings saved!', 'ok');
});
for (const [btnId, target] of [['btn-clean-fp32', 'sdxl_fp32'], ['btn-clean-bria', 'bria_rmbg'], ['btn-clean-tmp', 'tmp']]) {
  $(btnId)?.addEventListener('click', async () => {
    const res = await apiCleanCache(target);
    if (!res.ok) { toast(res.data?.error || 'Cleanup failed', 'err'); return; }
    _renderCacheRows(res.data?.caches);
    toast(`Freed ${fmtBytes(res.data?.freed_bytes || 0)}`, 'ok');
  });
}

// ---------------- CC0 Animation Library Modal (1-Click Drop) ----------------
let _animLibClips = [];

function _renderAnimLibClips() {
  const host = $('anim-lib-clips');
  const cnt = $('anim-lib-count');
  if (!host) return;
  const q = ($('anim-lib-filter')?.value || '').trim().toLowerCase();
  const list = q
    ? _animLibClips.filter((c) => `${c.name} ${c.pack} ${c.filename}`.toLowerCase().includes(q))
    : _animLibClips;
  if (cnt) cnt.textContent = `${list.length} clip${list.length === 1 ? '' : 's'}`;
  if (!list.length) {
    host.innerHTML = `<div class="hint" style="text-align:center;padding:18px 8px;">${
      _animLibClips.length ? 'No clips match your filter.' : 'No external CC0 packs dropped yet. Download a pack below and drop its <code>.zip</code> (or any <code>.glb / .fbx</code>) right onto this window!'
    }</div>`;
    return;
  }
  host.innerHTML = list.map((c) => `
    <button type="button" class="anim-lib-clip-item" data-rel="${escapeHtml(c.rel)}" data-name="${escapeHtml(c.name)}">
      <span>${escapeHtml(c.name)}</span>
      <span class="anim-lib-clip-meta">${escapeHtml(c.pack)} • .${escapeHtml(c.ext)} • ${fmtBytes(c.bytes)}</span>
    </button>
  `).join('');
  host.querySelectorAll('.anim-lib-clip-item').forEach((btn) => {
    btn.addEventListener('click', () => {
      _setSelectedExtAnim(btn.dataset.name || btn.dataset.rel, { dataUrl: null, libRel: btn.dataset.rel });
      $('anim-lib-modal')?.classList.add('hidden');
      toast(`Attached "${btn.dataset.name}" — click Bake Animations!`, 'ok');
    });
  });
}

function _renderAnimLibPacks(packs = []) {
  const host = $('anim-lib-packs');
  if (!host) return;
  host.innerHTML = packs.map((p) => `
    <a class="anim-pack-card" href="${escapeHtml(p.url)}" target="_blank" rel="noopener noreferrer">
      <div class="anim-pack-head">
        <span>${escapeHtml(p.name)}</span>
        <span class="anim-pack-badge">${escapeHtml(p.license)} • ${escapeHtml(p.size)}</span>
      </div>
      <div class="anim-pack-desc">${escapeHtml(p.clips)} — ${escapeHtml(p.desc)}</div>
    </a>
  `).join('');
}

async function openAnimLibModal() {
  const modal = $('anim-lib-modal');
  if (!modal) return;
  modal.classList.remove('hidden');
  try {
    const data = await apiListAnimLibrary();
    _animLibClips = Array.isArray(data?.clips) ? data.clips : [];
    _renderAnimLibClips();
    _renderAnimLibPacks(data?.packs || []);
  } catch (err) {
    toast(`Could not load CC0 library: ${err.message || err}`, 'err');
  }
}

async function _importAnimLibFile(file) {
  if (!file) return;
  const low = file.name.toLowerCase();
  if (!/\.(zip|glb|gltf|fbx)$/.test(low)) {
    toast('Drop a .zip pack or a .glb / .gltf / .fbx animation file.', 'err');
    return;
  }
  toast(`Importing ${file.name}...`, '');
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const res = await apiImportAnimLibrary(file.name, reader.result);
      if (!res.ok || !res.data?.ok) {
        toast(res.data?.error || 'Import failed', 'err');
        return;
      }
      _animLibClips = Array.isArray(res.data.clips) ? res.data.clips : [];
      _renderAnimLibClips();
      const added = res.data.added || [];
      if (!low.endsWith('.zip') && added.length === 1) {
        const rel = added[0];
        const hit = _animLibClips.find((c) => c.rel === rel);
        _setSelectedExtAnim(hit?.name || file.name, { dataUrl: null, libRel: rel });
        $('anim-lib-modal')?.classList.add('hidden');
        toast(`Imported & selected "${hit?.name || file.name}"!`, 'ok');
      } else {
        toast(`Imported ${added.length} animation file${added.length === 1 ? '' : 's'} into CC0 Library!`, 'ok');
      }
    } catch (err) {
      toast(`Import failed: ${err.message || err}`, 'err');
    }
  };
  reader.readAsDataURL(file);
}

$('btn-open-anim-lib')?.addEventListener('click', openAnimLibModal);
$('btn-close-anim-lib')?.addEventListener('click', () => $('anim-lib-modal')?.classList.add('hidden'));
$('anim-lib-modal')?.addEventListener('click', (e) => {
  if (e.target === $('anim-lib-modal')) $('anim-lib-modal').classList.add('hidden');
});
$('anim-lib-filter')?.addEventListener('input', _renderAnimLibClips);
const _dzAnim = $('drop-anim-lib');
_dzAnim?.addEventListener('click', () => $('file-anim-lib')?.click());
$('file-anim-lib')?.addEventListener('change', (e) => {
  const f = e.target.files?.[0];
  e.target.value = '';
  if (f) _importAnimLibFile(f);
});
for (const el of [_dzAnim, $('anim-lib-modal')]) {
  el?.addEventListener('dragover', (e) => {
    if (_isFileDrag(e)) {
      e.preventDefault();
      e.stopPropagation();
      _dzAnim?.classList.add('dragover');
    }
  });
  el?.addEventListener('dragleave', (e) => {
    if (el === _dzAnim) _dzAnim.classList.remove('dragover');
  });
  el?.addEventListener('drop', (e) => {
    if (!_isFileDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    _dzAnim?.classList.remove('dragover');
    const f = e.dataTransfer?.files?.[0];
    if (f) _importAnimLibFile(f);
  });
}

// ---------------- Boot ----------------
attachHelpBadges();
initGuideModal();
initPaint3D(async (modelId) => {
  await refreshModels(modelId);
});

initTexPaint(async (modelId) => {
  await refreshModels(modelId);
  if (state.selectedModel?.urls?.atlas) {
    loadAtlasIntoPaintCanvas(`${state.selectedModel.urls.atlas}&_t=${Date.now()}`, modelId);
  }
});
apiGetSettings().then((d) => {
  if (d?.prefs) {
    state.prefs = { ...state.prefs, ...d.prefs };
    if ($('mv-quality')) $('mv-quality').value = state.prefs.mv_quality || 'balanced';
    if (!state.selectedModel) _applyRecommendedOctreeIfFresh();
  }
}).catch(() => {});
syncClipsForPreset(activeBaseRigPreset(), false);
updateRigBlueprintCard();
updatePipelineCta();
updateBlendViewsWarn();
updateUnirigWarn();
refreshDoctor();
refreshRigPresets();
refreshModels();
