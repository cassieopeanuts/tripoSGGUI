// Shared DOM helper, studio state, notifications & formatting utilities.

export const $ = (id) => document.getElementById(id);

export const MAX_UNDO = 50;

export const state = {
  models: [],
  selectedModel: null,
  frontDataUrl: null,
  backDataUrl: null,
  leftDataUrl: null,
  rightDataUrl: null,
  topDataUrl: null,
  normalDataUrl: null,
  normal_backDataUrl: null,
  backCleared: false,
  leftCleared: false,
  rightCleared: false,
  topCleared: false,
  normalCleared: false,
  normal_backCleared: false,
  meshView: 'baked', // 'baked' | 'rigged' | 'animated' | 'raw'
  vpChannel: 'pbr', // 'pbr' | 'albedo' | 'normal' | 'roughness' | 'metallic'
  maskModalSlot: 'front',
  maskModalView: 'overlay',
  maskModalData: null,
  atlasModalMap: 'atlas',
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
  showRigWeights: true,
  heatmapBone: null,
  meshVerts: null, // array of {x, y, z} in Blender Z-up coords (Front=-Y, Left=+X, Up=+Z)
  jointOverrides: {}, // "Bone.head" | "Bone.tail" -> [u, v, w] normalized bbox coords
  rigBones: {}, // name -> { bone, restQuat, restPos, parentWorldInv, parentWorld }
  mixer: null,
  activeAction: null,
  gltfClips: [],
  animPlaying: true,
  animSpeed: 1.0,
  extAnimDataUrl: null,
  extAnimLibRel: null,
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
  stageUndo: [],
  stageRedo: [],
  rigUndo: [],
  rigRedo: [],
  customRigPresets: [],
  builtinRigPresets: [],
  prefs: { visual_style: 'pbr_clean', target_faces: 8000, uv_mode: 'blend', mv_quality: 'balanced', mirror_side: true, octree_depth: 0 },
  recommendedOctree: 8,
  unirigReady: false,
  mvReady: false,
};

export function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function resolveRigPreset(val) {
  const s = String(val || 'biped');
  if (s.startsWith('builtin_')) {
    const bp = (state.builtinRigPresets || []).find((p) => p.id === s) || null;
    return { basePreset: bp?.base_preset || 'biped', custom: bp, isBuiltin: true };
  }
  if (s.startsWith('custom:')) {
    const id = s.slice(7);
    const custom = (state.customRigPresets || []).find((p) => p.id === id) || null;
    return { basePreset: custom?.base_preset || 'biped', custom, isBuiltin: false };
  }
  return { basePreset: s, custom: null, isBuiltin: false };
}

let toastTimer = null;
export function toast(msg, kind = '') {
  const el = $('toast');
  if (!el) return;
  el.textContent = msg;
  el.className = `toast ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
}

export function fmtBytes(b) {
  if (!b) return '0 B';
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${Math.round(b / 1024)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

export function updateUndoButtons() {
  if ($('btn-stage-undo')) $('btn-stage-undo').disabled = state.stageUndo.length === 0;
  if ($('btn-stage-redo')) $('btn-stage-redo').disabled = state.stageRedo.length === 0;
  if ($('btn-rgh-undo')) $('btn-rgh-undo').disabled = state.rigUndo.length === 0;
  if ($('btn-rgh-redo')) $('btn-rgh-redo').disabled = state.rigRedo.length === 0;
}

export async function urlToDataUrl(url) {
  const blob = await (await fetch(url)).blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}
