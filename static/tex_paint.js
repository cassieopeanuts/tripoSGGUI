// Lightweight 2D Texture / Seam Paint Editor inside the Atlas modal.
// Supports Brush, Eyedropper, and Soften (blur seam), Undo/Redo, and saving back to atlas.png + model.glb.

import { $, toast } from './state.js';

let _canvas = null;
let _ctx = null;
let _undo = [];
let _redo = [];
let _drawing = false;
let _lastX = 0;
let _lastY = 0;
let _tool = 'brush'; // 'brush' | 'pick' | 'soften'
let _color = '#d97834';
let _size = 18;
let _alpha = 0.85;
let _loadedModelId = null;

function _syncUndoBtns() {
  if ($('btn-tp-undo')) $('btn-tp-undo').disabled = _undo.length === 0;
  if ($('btn-tp-redo')) $('btn-tp-redo').disabled = _redo.length === 0;
}

function _pushUndo() {
  if (!_canvas || !_ctx) return;
  _undo.push(_ctx.getImageData(0, 0, _canvas.width, _canvas.height));
  if (_undo.length > 20) _undo.shift();
  _redo.length = 0;
  _syncUndoBtns();
}

function _canvasPt(e) {
  const r = _canvas.getBoundingClientRect();
  return [
    (e.clientX - r.left) * (_canvas.width / Math.max(1, r.width)),
    (e.clientY - r.top) * (_canvas.height / Math.max(1, r.height)),
  ];
}

function _dab(x, y) {
  if (_tool === 'brush') {
    _ctx.save();
    _ctx.globalAlpha = _alpha;
    const rad = Math.max(1, _size / 2);
    const g = _ctx.createRadialGradient(x, y, rad * 0.15, x, y, rad);
    g.addColorStop(0, _color);
    g.addColorStop(1, 'rgba(0,0,0,0)');
    // Solid core blend using RGB hex so edge alpha stays clean
    const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(_color);
    if (m) {
      const rr = parseInt(m[1], 16), gg = parseInt(m[2], 16), bb = parseInt(m[3], 16);
      const gr = _ctx.createRadialGradient(x, y, rad * 0.2, x, y, rad);
      gr.addColorStop(0, `rgba(${rr},${gg},${bb},1)`);
      gr.addColorStop(1, `rgba(${rr},${gg},${bb},0)`);
      _ctx.fillStyle = gr;
    } else {
      _ctx.fillStyle = _color;
    }
    _ctx.beginPath();
    _ctx.arc(x, y, rad, 0, Math.PI * 2);
    _ctx.fill();
    _ctx.restore();
  } else if (_tool === 'soften') {
    const r = Math.max(4, Math.round(_size / 2));
    const sx = Math.max(0, Math.round(x - r));
    const sy = Math.max(0, Math.round(y - r));
    const sw = Math.min(_canvas.width - sx, r * 2);
    const sh = Math.min(_canvas.height - sy, r * 2);
    if (sw <= 2 || sh <= 2) return;
    _ctx.save();
    _ctx.globalAlpha = Math.min(0.6, _alpha * 0.55);
    _ctx.filter = 'blur(2.5px)';
    _ctx.drawImage(_canvas, sx, sy, sw, sh, sx, sy, sw, sh);
    _ctx.restore();
  }
}

function _strokeLine(x0, y0, x1, y1) {
  const dx = x1 - x0;
  const dy = y1 - y0;
  const dist = Math.hypot(dx, dy);
  const step = Math.max(1.5, _size * 0.22);
  const n = Math.max(1, Math.ceil(dist / step));
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    _dab(x0 + dx * t, y0 + dy * t);
  }
}

function _pickColorAt(x, y) {
  const px = Math.max(0, Math.min(_canvas.width - 1, Math.round(x)));
  const py = Math.max(0, Math.min(_canvas.height - 1, Math.round(y)));
  const d = _ctx.getImageData(px, py, 1, 1).data;
  const hex = '#' + [d[0], d[1], d[2]].map((v) => v.toString(16).padStart(2, '0')).join('');
  _color = hex;
  if ($('tp-color')) $('tp-color').value = hex;
  setTexPaintTool('brush');
  toast(`Picked ${hex}`, 'ok');
}

export function setTexPaintTool(tool) {
  _tool = tool;
  document.querySelectorAll('#tp-tools .seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.tool === tool);
  });
}

export function loadAtlasIntoPaintCanvas(imgUrl, modelId) {
  if (!_canvas || !_ctx || !imgUrl) return;
  _loadedModelId = modelId;
  _undo.length = 0;
  _redo.length = 0;
  _syncUndoBtns();
  const img = new Image();
  img.crossOrigin = 'anonymous';
  img.onload = () => {
    _canvas.width = img.naturalWidth || 512;
    _canvas.height = img.naturalHeight || 512;
    _ctx.clearRect(0, 0, _canvas.width, _canvas.height);
    _ctx.drawImage(img, 0, 0);
  };
  img.src = imgUrl;
}

export function initTexPaint(onSaved) {
  _canvas = $('atlas-paint-canvas');
  if (!_canvas) return;
  _ctx = _canvas.getContext('2d', { willReadFrequently: true });

  document.querySelectorAll('#tp-tools .seg-btn').forEach((b) => {
    b.addEventListener('click', () => setTexPaintTool(b.dataset.tool));
  });
  $('tp-color')?.addEventListener('input', (e) => { _color = e.target.value; });
  $('tp-size')?.addEventListener('input', (e) => {
    _size = parseInt(e.target.value, 10) || 18;
    if ($('tp-size-val')) $('tp-size-val').textContent = `${_size}px`;
  });
  $('tp-alpha')?.addEventListener('input', (e) => {
    _alpha = (parseInt(e.target.value, 10) || 85) / 100;
    if ($('tp-alpha-val')) $('tp-alpha-val').textContent = `${Math.round(_alpha * 100)}%`;
  });
  $('btn-tp-undo')?.addEventListener('click', () => {
    if (!_undo.length) return;
    _redo.push(_ctx.getImageData(0, 0, _canvas.width, _canvas.height));
    _ctx.putImageData(_undo.pop(), 0, 0);
    _syncUndoBtns();
  });
  $('btn-tp-redo')?.addEventListener('click', () => {
    if (!_redo.length) return;
    _undo.push(_ctx.getImageData(0, 0, _canvas.width, _canvas.height));
    _ctx.putImageData(_redo.pop(), 0, 0);
    _syncUndoBtns();
  });

  _canvas.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const [x, y] = _canvasPt(e);
    if (_tool === 'pick' || e.altKey) {
      _pickColorAt(x, y);
      return;
    }
    _pushUndo();
    _drawing = true;
    _lastX = x;
    _lastY = y;
    _dab(x, y);
    _canvas.setPointerCapture?.(e.pointerId);
  });
  _canvas.addEventListener('pointermove', (e) => {
    if (!_drawing) return;
    const [x, y] = _canvasPt(e);
    _strokeLine(_lastX, _lastY, x, y);
    _lastX = x;
    _lastY = y;
  });
  const _end = () => { _drawing = false; };
  _canvas.addEventListener('pointerup', _end);
  _canvas.addEventListener('pointercancel', _end);
  _canvas.addEventListener('pointerleave', _end);

  $('btn-tp-save')?.addEventListener('click', async () => {
    if (!_loadedModelId) return;
    const btn = $('btn-tp-save');
    btn.disabled = true;
    const prev = btn.textContent;
    btn.textContent = 'Saving...';
    try {
      const dataUrl = _canvas.toDataURL('image/png');
      const r = await fetch('/api/atlas-save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: _loadedModelId, atlas_data_url: dataUrl }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        toast(d.error || 'Could not save painted atlas', 'err');
        return;
      }
      toast('Saved painted atlas & updated 3D model!', 'ok');
      if (onSaved) await onSaved(_loadedModelId);
    } finally {
      btn.disabled = false;
      btn.textContent = prev;
    }
  });
}
