import * as THREE from 'three';
import { $, MAX_UNDO, state, toast, updateUndoButtons } from './state.js';
import { apiStageExport } from './api.js';
import {
  canvas, camera, controls, modelGroup, stageGroup,
  transformControls, tcHelper, loader, isTcDragging,
} from './viewer.js';
import { updateRigGuideHud } from './rig_guide.js';

let _stageHooks = {
  setBusy: () => {},
  startPolling: () => {},
  onEnterStage: () => {},
  onExitStage: () => {},
};
export function initStageHooks(hooks) {
  _stageHooks = { ..._stageHooks, ...hooks };
}

function captureStageSnapshot() {
  return state.stageItems.map((it) => ({
    uid: it.uid,
    pos: [it.anchorGroup.position.x, it.anchorGroup.position.y, it.anchorGroup.position.z],
    rot: [it.anchorGroup.rotation.x, it.anchorGroup.rotation.y, it.anchorGroup.rotation.z],
    scale: it.anchorGroup.scale.x,
    parentUid: it.parentUid,
    socketBone: it.socketBone,
  }));
}

function restoreStageSnapshot(snap) {
  if (!Array.isArray(snap)) return;
  for (const s of snap) {
    const it = getStageItem(s.uid);
    if (!it) continue;
    if (it.parentUid !== s.parentUid || it.socketBone !== s.socketBone) {
      attachStageItem(it.uid, s.parentUid, s.socketBone, false);
    }
    it.anchorGroup.position.set(s.pos[0], s.pos[1], s.pos[2]);
    it.anchorGroup.rotation.set(s.rot[0], s.rot[1], s.rot[2]);
    it.anchorGroup.scale.setScalar(s.scale);
  }
  syncStageInspectorTransformOnly();
  renderStageList();
  renderStageInspector();
}

export function pushStageUndo() {
  state.stageUndo.push(captureStageSnapshot());
  if (state.stageUndo.length > MAX_UNDO) state.stageUndo.shift();
  state.stageRedo.length = 0;
  updateUndoButtons();
}

export function undoStage() {
  if (!state.stageUndo.length) return;
  state.stageRedo.push(captureStageSnapshot());
  restoreStageSnapshot(state.stageUndo.pop());
  updateUndoButtons();
  toast('Undo Stage', 'ok');
}

export function redoStage() {
  if (!state.stageRedo.length) return;
  state.stageUndo.push(captureStageSnapshot());
  restoreStageSnapshot(state.stageRedo.pop());
  updateUndoButtons();
  toast('Redo Stage', 'ok');
}

const GRIP_OFFSET_PRESETS = {
  sword:  { label: 'Sword Hilt',     pos: [0.0, 0.0, 0.0],    rotDeg: [0, 0, 0],     scale: 1.0 },
  torch:  { label: 'Torch',          pos: [0.0, -0.02, 0.0],  rotDeg: [14, 0, 0],    scale: 1.0 },
  pistol: { label: 'Pistol',         pos: [0.0, 0.01, -0.03], rotDeg: [-90, 0, 0],   scale: 1.0 },
  flask:  { label: 'Flask / Potion', pos: [0.0, -0.03, 0.02], rotDeg: [0, 0, 0],     scale: 1.0 },
};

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
  $('btn-mode-create')?.classList.toggle('active', !state.stageMode);
  $('btn-mode-stage')?.classList.toggle('active', state.stageMode);
  $('library-strip')?.classList.toggle('stage-active', state.stageMode);
  const libHint = $('library-mode-hint');
  if (libHint) libHint.textContent = state.stageMode ? 'Stage Mode: click a card to ADD to scene' : 'Click to inspect';
  $('single-sidebar-panels')?.classList.toggle('hidden', state.stageMode);
  $('stage-sidebar-panels')?.classList.toggle('hidden', !state.stageMode);
  document.querySelector('.workspace')?.classList.toggle('is-stage', state.stageMode);

  // Viewport toolbar switch
  $('mesh-mode-group')?.classList.toggle('hidden', state.stageMode);
  $('btn-rig-guide')?.classList.toggle('hidden', state.stageMode);
  $('btn-paint3d')?.classList.toggle('hidden', state.stageMode);
  if (state.stageMode) $('paint3d-hud')?.classList.add('hidden');
  $('vp-channel')?.classList.toggle('hidden', state.stageMode);
  $('btn-autospin')?.classList.toggle('hidden', state.stageMode);
  $('stage-toolbar')?.classList.toggle('hidden', !state.stageMode);
  if (state.stageMode) {
    _stageHooks.onEnterStage();
    $('rig-toolbar')?.classList.add('hidden');
    $('rig-guide-hud')?.classList.add('hidden');
    $('poly-budget-pill')?.classList.add('hidden');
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
    if (state.selectedModel?.mode !== 'stage' && (state.meshView === 'rigged' || state.meshView === 'animated')) {
      $('rig-toolbar')?.classList.remove('hidden');
    } else if (state.selectedModel?.mode === 'stage' && state.meshView === 'animated') {
      $('rig-toolbar')?.classList.remove('hidden');
    }
    updateRigGuideHud();
    _stageHooks.onExitStage();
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
  if (state.stageMode) {
    const mp = $('model-stats-pill');
    if (mp) mp.textContent = `Stage: ${state.stageItems.length} item${state.stageItems.length === 1 ? '' : 's'}`;
  }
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
  const idxMap = new Map(ordered.map((it, i) => [it.uid, i]));
  return {
    version: 1,
    scene_name: $('stage-name')?.value?.trim() || 'Stage Assembly',
    fps_cam: !!state.stageFpsCam,
    items: ordered.map((it) => {
      const p = it.parentUid ? getStageItem(it.parentUid) : null;
      return {
        name: it.name,
        model_id: it.modelId,
        variant: it.variant,
        parent: p ? p.name : null,
        parent_index: p && idxMap.has(p.uid) ? idxMap.get(p.uid) : null,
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

async function loadStageFromJson(data) {
  if (!data || !Array.isArray(data.items) || !data.items.length) {
    toast('Invalid *.stage.json file (no items)', 'err');
    return { loaded: 0, missing: 0 };
  }
  while (state.stageItems.length) removeStageItem(state.stageItems[0].uid);
  state.stageUndo.length = 0;
  state.stageRedo.length = 0;
  updateUndoButtons();

  if ($('stage-name')) $('stage-name').value = data.scene_name || 'Stage Assembly';
  const spawned = [];
  let missing = 0;
  for (const entry of data.items) {
    const m = state.models.find((x) => x.id === entry.model_id);
    if (!m) {
      spawned.push(null);
      missing++;
      continue;
    }
    const it = await addModelToStage(m, {
      name: entry.name || m.name,
      variant: entry.variant || '',
      position: Array.isArray(entry.local_position) ? entry.local_position : [0, 0, 0],
      rotationDeg: Array.isArray(entry.local_rotation_deg) ? entry.local_rotation_deg : [0, 0, 0],
      scale: entry.local_scale !== undefined ? Number(entry.local_scale) : 1.0,
      clip: entry.clip || '',
    });
    if (it && entry.visible === false) {
      it.visible = false;
      it.anchorGroup.visible = false;
    }
    spawned.push(it);
  }
  // Wire parent/socket hierarchy after all items are spawned
  data.items.forEach((entry, idx) => {
    const it = spawned[idx];
    if (!it) return;
    let p = null;
    if (typeof entry.parent_index === 'number' && spawned[entry.parent_index]) {
      p = spawned[entry.parent_index];
    } else if (entry.parent) {
      p = spawned.find((x) => x && x.name === entry.parent) || null;
    }
    if (p) {
      attachStageItem(it.uid, p.uid, entry.socket_bone || '', false);
      if (Array.isArray(entry.local_position)) {
        it.anchorGroup.position.set(entry.local_position[0], entry.local_position[1], entry.local_position[2]);
      }
      if (Array.isArray(entry.local_rotation_deg)) {
        it.anchorGroup.rotation.set(
          THREE.MathUtils.degToRad(entry.local_rotation_deg[0]),
          THREE.MathUtils.degToRad(entry.local_rotation_deg[1]),
          THREE.MathUtils.degToRad(entry.local_rotation_deg[2]),
        );
      }
      if (entry.local_scale !== undefined) it.anchorGroup.scale.setScalar(Number(entry.local_scale) || 1);
    }
  });
  setStageFpsCam(!!data.fps_cam);
  renderStageList();
  renderStageInspector();
  const loaded = spawned.filter(Boolean).length;
  toast(missing ? `Loaded ${loaded} items (${missing} missing from library)` : `Loaded scene "${data.scene_name || 'Stage'}" (${loaded} items)`, missing ? 'err' : 'ok');
  return { loaded, missing };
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
  _stageHooks.setBusy(true);
  const res = await apiStageExport(payload);
  if (!res.ok) {
    _stageHooks.setBusy(false);
    toast(res.data.error || 'Stage export failed', 'err');
    return;
  }
  _stageHooks.startPolling();
}

// Viewport click-to-select in Stage Mode
let stageDownPos = null;
canvas.addEventListener('pointerdown', (e) => {
  if (!state.stageMode || e.button !== 0 || isTcDragging()) return;
  stageDownPos = { x: e.clientX, y: e.clientY };
});
canvas.addEventListener('pointerup', (e) => {
  if (!state.stageMode || !stageDownPos || isTcDragging()) { stageDownPos = null; return; }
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
$('btn-mode-create')?.addEventListener('click', () => setStageMode(false));
$('btn-mode-stage')?.addEventListener('click', () => setStageMode(true));
$('btn-stage-fps-hands')?.addEventListener('click', () => { pushStageUndo(); arrangeFpsDualHands(); });
$('btn-stage-undo')?.addEventListener('click', undoStage);
$('btn-stage-redo')?.addEventListener('click', redoStage);
$('btn-stage-fps-cam')?.addEventListener('click', () => setStageFpsCam(!state.stageFpsCam));
$('btn-stage-tb-fps')?.addEventListener('click', () => setStageFpsCam(!state.stageFpsCam));
$('btn-stage-clear')?.addEventListener('click', () => {
  while (state.stageItems.length) removeStageItem(state.stageItems[0].uid);
  state.stageUndo.length = 0;
  state.stageRedo.length = 0;
  updateUndoButtons();
  toast('Stage cleared', 'ok');
});
document.querySelectorAll('#stage-gizmo-group .seg-btn, #stage-tb-gizmo .seg-btn').forEach((b) => {
  b.addEventListener('click', () => setStageGizmoMode(b.dataset.gizmo));
});
$('stage-snap')?.addEventListener('change', (e) => { state.stageSnap = !!e.target.checked; applyStageSnap(); });
$('btn-stage-reset-xform')?.addEventListener('click', () => {
  const it = getStageItem(state.selectedStageUid);
  if (!it) return;
  pushStageUndo();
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
    pushStageUndo();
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
  pushStageUndo();
  attachStageItem(state.selectedStageUid, e.target.value || null, '', false);
});
$('stage-socket-select')?.addEventListener('change', (e) => {
  const it = getStageItem(state.selectedStageUid);
  if (!it || !it.parentUid) return;
  pushStageUndo();
  attachStageItem(it.uid, it.parentUid, e.target.value || '', true);
});
$('btn-stage-snap-socket')?.addEventListener('click', () => {
  const it = getStageItem(state.selectedStageUid);
  if (!it) return;
  pushStageUndo();
  it.anchorGroup.position.set(0, 0, 0);
  it.anchorGroup.rotation.set(0, 0, 0);
  syncStageInspectorTransformOnly();
});
$('btn-stage-apply-grip')?.addEventListener('click', () => {
  const it = getStageItem(state.selectedStageUid);
  if (!it) {
    toast('Select a staged prop/item first', 'err');
    return;
  }
  const key = $('stage-grip-preset')?.value || 'sword';
  const preset = GRIP_OFFSET_PRESETS[key];
  if (!preset) return;
  pushStageUndo();
  it.anchorGroup.position.set(preset.pos[0], preset.pos[1], preset.pos[2]);
  it.anchorGroup.rotation.set(
    THREE.MathUtils.degToRad(preset.rotDeg[0]),
    THREE.MathUtils.degToRad(preset.rotDeg[1]),
    THREE.MathUtils.degToRad(preset.rotDeg[2]),
  );
  syncStageInspectorTransformOnly();
  toast(`Applied "${preset.label}" GripSocket offset`, 'ok');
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
  a.download = `${(payload.scene_name || 'stage').toLowerCase().replace(/[^a-z0-9]+/g, '_')}.stage.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast('Saved *.stage.json scene!', 'ok');
});
$('btn-stage-load-json')?.addEventListener('click', () => $('file-stage-json')?.click());
$('file-stage-json')?.addEventListener('change', async (e) => {
  const f = e.target.files?.[0];
  e.target.value = '';
  if (!f) return;
  try {
    const parsed = JSON.parse(await f.text());
    await loadStageFromJson(parsed);
  } catch (err) {
    toast(`Failed to load scene: ${err.message}`, 'err');
  }
});


export {
  setStageMode, addModelToStage, syncStageInspectorTransformOnly,
  renderStageList, renderStageInspector, setStageGizmoMode, removeStageItem,
};
