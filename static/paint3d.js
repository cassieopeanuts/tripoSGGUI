// Direct 3D Raycast Seam Paint Tool for TripoSG Studio (MIT).
// Click/drag directly on the 3D mesh to paint, soften, or Alt-pick colors right onto the
// live CanvasTexture backing atlas.png — no UV jigsaw hunting! Right-drag orbits, wheel zooms.

import * as THREE from 'three';
import { $, state, toast } from './state.js';
import { canvas, camera, controls, modelGroup } from './viewer.js';

let _active = false;
let _tool = 'brush'; // 'brush' | 'soften' | 'pick'
let _color = '#c7bab0';
let _size = 18;
let _alpha = 0.78;
let _drawing = false;
let _lastHit = null;
let _prevAutoSpin = false;
let _prevMouseButtons = null;
let _undo = [];
let _redo = [];
let _texCanvas = null;
let _texCtx = null;
let _liveTex = null;
let _targetMeshes = [];
let _onSaved = null;
let _modelId = null;

const _raycaster = new THREE.Raycaster();
const _ndc = new THREE.Vector2();

function _syncUndo() {
  if ($('btn-p3d-undo')) $('btn-p3d-undo').disabled = _undo.length === 0;
  if ($('btn-p3d-redo')) $('btn-p3d-redo').disabled = _redo.length === 0;
}

function _pushUndo() {
  if (!_texCanvas || !_texCtx) return;
  _undo.push(_texCtx.getImageData(0, 0, _texCanvas.width, _texCanvas.height));
  if (_undo.length > 20) _undo.shift();
  _redo.length = 0;
  _syncUndo();
}

function _setTool(t) {
  _tool = t;
  document.querySelectorAll('#p3d-tools .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.tool === t);
  });
}

function _collectMeshes() {
  const out = [];
  if (!state.currentRoot) return out;
  state.currentRoot.traverse((o) => {
    if (o.isMesh && o.geometry?.attributes?.uv && o.material?.map) {
      out.push(o);
    }
  });
  return out;
}

function _bindLiveCanvas() {
  _targetMeshes = _collectMeshes();
  if (!_targetMeshes.length) return false;
  const srcMat = _targetMeshes[0].material;
  const srcTex = srcMat.map;
  const img = srcTex?.image;
  if (!img || !img.width || !img.height) return false;

  _texCanvas = document.createElement('canvas');
  _texCanvas.width = img.width;
  _texCanvas.height = img.height;
  _texCtx = _texCanvas.getContext('2d', { willReadFrequently: true });
  _texCtx.drawImage(img, 0, 0, img.width, img.height);

  _liveTex = new THREE.CanvasTexture(_texCanvas);
  _liveTex.flipY = srcTex.flipY;
  _liveTex.colorSpace = srcTex.colorSpace || THREE.SRGBColorSpace;
  _liveTex.magFilter = srcTex.magFilter;
  _liveTex.minFilter = srcTex.minFilter;
  _liveTex.wrapS = srcTex.wrapS;
  _liveTex.wrapT = srcTex.wrapT;
  _liveTex.needsUpdate = true;

  for (const m of _targetMeshes) {
    m.material.map = _liveTex;
    m.material.needsUpdate = true;
  }
  _undo.length = 0;
  _redo.length = 0;
  _syncUndo();
  return true;
}

function _uvToPx(uv) {
  const x = Math.max(0, Math.min(_texCanvas.width - 1, uv.x * (_texCanvas.width - 1)));
  // glTF textures use flipY=false (v=0 is top row); if flipY=true invert v
  const vImg = _liveTex?.flipY ? (1.0 - uv.y) : uv.y;
  const y = Math.max(0, Math.min(_texCanvas.height - 1, vImg * (_texCanvas.height - 1)));
  return [x, y];
}

function _dab(x, y) {
  if (!_texCtx) return;
  if (_tool === 'brush') {
    const rad = Math.max(1.5, _size * 0.5);
    const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(_color);
    _texCtx.save();
    _texCtx.globalAlpha = _alpha;
    if (m) {
      const rr = parseInt(m[1], 16), gg = parseInt(m[2], 16), bb = parseInt(m[3], 16);
      const gr = _texCtx.createRadialGradient(x, y, rad * 0.15, x, y, rad);
      gr.addColorStop(0, `rgba(${rr},${gg},${bb},1)`);
      gr.addColorStop(1, `rgba(${rr},${gg},${bb},0)`);
      _texCtx.fillStyle = gr;
    } else {
      _texCtx.fillStyle = _color;
    }
    _texCtx.beginPath();
    _texCtx.arc(x, y, rad, 0, Math.PI * 2);
    _texCtx.fill();
    _texCtx.restore();
  } else if (_tool === 'soften') {
    const r = Math.max(4, Math.round(_size * 0.55));
    const sx = Math.max(0, Math.round(x - r));
    const sy = Math.max(0, Math.round(y - r));
    const sw = Math.min(_texCanvas.width - sx, r * 2);
    const sh = Math.min(_texCanvas.height - sy, r * 2);
    if (sw <= 2 || sh <= 2) return;
    _texCtx.save();
    _texCtx.globalAlpha = Math.min(0.65, _alpha * 0.6);
    _texCtx.filter = 'blur(2.5px)';
    _texCtx.drawImage(_texCanvas, sx, sy, sw, sh, sx, sy, sw, sh);
    _texCtx.restore();
  }
  if (_liveTex) _liveTex.needsUpdate = true;
}

function _strokeUV(a, b) {
  if (!a || !b) return;
  const dist = Math.hypot(b[0] - a[0], b[1] - a[1]);
  // Guard against jumping across unrelated UV island seams on rapid drag
  if (dist > Math.max(_size * 2.5, 48)) {
    _dab(b[0], b[1]);
    return;
  }
  const step = Math.max(1.5, _size * 0.22);
  const n = Math.max(1, Math.ceil(dist / step));
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    _dab(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t);
  }
}

function _pickUV(x, y) {
  if (!_texCtx) return;
  const d = _texCtx.getImageData(Math.round(x), Math.round(y), 1, 1).data;
  const hex = '#' + [d[0], d[1], d[2]].map((v) => v.toString(16).padStart(2, '0')).join('');
  _color = hex;
  if ($('p3d-color')) $('p3d-color').value = hex;
  _setTool('brush');
  toast(`Picked ${hex} from 3D mesh`, 'ok');
}

function _raycast(e) {
  if (!_targetMeshes.length) return null;
  const r = canvas.getBoundingClientRect();
  _ndc.x = ((e.clientX - r.left) / Math.max(1, r.width)) * 2 - 1;
  _ndc.y = -((e.clientY - r.top) / Math.max(1, r.height)) * 2 + 1;
  _raycaster.setFromCamera(_ndc, camera);
  const hits = _raycaster.intersectObjects(_targetMeshes, false);
  return hits.length && hits[0].uv ? hits[0] : null;
}

export function isPaint3DActive() {
  return _active;
}

export function setPaint3DVisible(on) {
  const want = !!on;
  if (want === _active) return;
  if (want) {
    if (state.stageMode) return;
    if (!state.selectedModel || state.selectedModel.builtin || !state.currentRoot) {
      toast('Load a generated 3D model first to paint in 3D', 'warn');
      return;
    }
    if (!_bindLiveCanvas()) {
      toast('No paintable UV texture found on this model', 'warn');
      return;
    }
    _modelId = state.selectedModel.id;
    _active = true;
    _prevAutoSpin = state.autoSpin;
    state.autoSpin = false;
    $('btn-autospin')?.classList.remove('active');
    // Left button paints; Right button orbits; Middle button pans!
    _prevMouseButtons = { ...controls.mouseButtons };
    controls.mouseButtons = {
      LEFT: -1,
      MIDDLE: THREE.MOUSE.PAN,
      RIGHT: THREE.MOUSE.ROTATE,
    };
    canvas.style.cursor = 'crosshair';
    $('btn-paint3d')?.classList.add('active');
    $('paint3d-hud')?.classList.remove('hidden');
    toast('Paint 3D ON — Left-drag: paint • Alt-click: pick • Right-drag: orbit', 'ok');
  } else {
    _active = false;
    _drawing = false;
    _lastHit = null;
    if (_prevMouseButtons) {
      controls.mouseButtons = _prevMouseButtons;
      _prevMouseButtons = null;
    }
    state.autoSpin = _prevAutoSpin;
    $('btn-autospin')?.classList.toggle('active', state.autoSpin);
    canvas.style.cursor = '';
    $('btn-paint3d')?.classList.remove('active');
    $('paint3d-hud')?.classList.add('hidden');
  }
}

export function initPaint3D(onSaved) {
  _onSaved = onSaved;
  $('btn-paint3d')?.addEventListener('click', () => setPaint3DVisible(!_active));
  $('btn-p3d-exit')?.addEventListener('click', () => setPaint3DVisible(false));
  document.querySelectorAll('#p3d-tools .seg-btn').forEach((b) => {
    b.addEventListener('click', () => _setTool(b.dataset.tool));
  });
  $('p3d-color')?.addEventListener('input', (e) => { _color = e.target.value; });
  $('p3d-size')?.addEventListener('input', (e) => {
    _size = parseInt(e.target.value, 10) || 18;
    if ($('p3d-size-val')) $('p3d-size-val').textContent = `${_size}px`;
  });
  $('p3d-alpha')?.addEventListener('input', (e) => {
    _alpha = (parseInt(e.target.value, 10) || 78) / 100;
    if ($('p3d-alpha-val')) $('p3d-alpha-val').textContent = `${Math.round(_alpha * 100)}%`;
  });
  $('btn-p3d-undo')?.addEventListener('click', () => {
    if (!_undo.length || !_texCtx) return;
    _redo.push(_texCtx.getImageData(0, 0, _texCanvas.width, _texCanvas.height));
    _texCtx.putImageData(_undo.pop(), 0, 0);
    if (_liveTex) _liveTex.needsUpdate = true;
    _syncUndo();
  });
  $('btn-p3d-redo')?.addEventListener('click', () => {
    if (!_redo.length || !_texCtx) return;
    _undo.push(_texCtx.getImageData(0, 0, _texCanvas.width, _texCanvas.height));
    _texCtx.putImageData(_redo.pop(), 0, 0);
    if (_liveTex) _liveTex.needsUpdate = true;
    _syncUndo();
  });

  canvas.addEventListener('pointerdown', (e) => {
    if (!_active || e.button !== 0 || !modelGroup.visible) return;
    const hit = _raycast(e);
    if (!hit) return;
    const pt = _uvToPx(hit.uv);
    if (_tool === 'pick' || e.altKey) {
      _pickUV(pt[0], pt[1]);
      return;
    }
    _pushUndo();
    _drawing = true;
    _lastHit = pt;
    _dab(pt[0], pt[1]);
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!_active || !_drawing) return;
    const hit = _raycast(e);
    if (!hit) { _lastHit = null; return; }
    const pt = _uvToPx(hit.uv);
    _strokeUV(_lastHit, pt);
    _lastHit = pt;
  });
  const _end = () => { _drawing = false; _lastHit = null; };
  window.addEventListener('pointerup', _end);

  $('btn-p3d-save')?.addEventListener('click', async () => {
    if (!_texCanvas || !_modelId) return;
    const btn = $('btn-p3d-save');
    btn.disabled = true;
    const prev = btn.textContent;
    btn.textContent = 'Saving...';
    try {
      const dataUrl = _texCanvas.toDataURL('image/png');
      const r = await fetch('/api/atlas-save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: _modelId, atlas_data_url: dataUrl }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        toast(d.error || 'Could not save 3D paint', 'err');
        return;
      }
      toast(`Saved 3D paint to ${(d.updated_glbs || []).length} GLB(s)!`, 'ok');
      if (_onSaved) await _onSaved(_modelId);
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  });
}
