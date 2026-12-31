import * as THREE from 'three';
import { $, MAX_UNDO, state, toast, updateUndoButtons, resolveRigPreset } from './state.js';
import { canvas, camera, controls, modelGroup, rigGuideGroup } from './viewer.js';

export function pushRigUndo() {
  state.rigUndo.push(JSON.parse(JSON.stringify(state.jointOverrides || {})));
  if (state.rigUndo.length > MAX_UNDO) state.rigUndo.shift();
  state.rigRedo.length = 0;
  updateUndoButtons();
}

export function undoRigGuide() {
  if (!state.rigUndo.length) return;
  state.rigRedo.push(JSON.parse(JSON.stringify(state.jointOverrides || {})));
  state.jointOverrides = state.rigUndo.pop();
  updateRigGuide();
  updateUndoButtons();
  toast('Undo Joint Edit', 'ok');
}

export function redoRigGuide() {
  if (!state.rigRedo.length) return;
  state.rigUndo.push(JSON.parse(JSON.stringify(state.jointOverrides || {})));
  state.jointOverrides = state.rigRedo.pop();
  updateRigGuide();
  updateUndoButtons();
  toast('Redo Joint Edit', 'ok');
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
    const pRt = { x: pR.x, y: pR.y, z: pR.z + 0.16 * ls };
    const pGt = lax === 'z' ? { x: pG.x, y: pG.y, z: pG.z + 0.08 * ls } : { x: pG.x + 0.08 * ls, y: pG.y, z: pG.z };
    const pTt = lax === 'z' ? { x: pT.x, y: pT.y, z: pT.z + 0.06 * ls } : { x: pT.x + 0.06 * ls, y: pT.y, z: pT.z };
    bone('Root', pR, pRt, 'spine');
    conn(pR, pG, 'extra'); bone('GripSocket', pG, pGt, 'extra');
    conn(pR, pT, 'left'); bone('TipSocket', pT, pTt, 'left');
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
  const hasRig = !!state.selectedModel?.has_rigged;
  const applyBtn = $('btn-rgh-apply');
  const applyAnimBtn = $('btn-rgh-apply-anim');
  if (applyBtn) {
    applyBtn.textContent = hasRig ? 'Apply & Re-Rig' : 'Apply Auto-Rig';
    applyBtn.disabled = !state.selectedModel || !(state.selectedModel.has_baked || state.selectedModel.has_raw) || state.jobRunning;
  }
  if (applyAnimBtn) {
    applyAnimBtn.textContent = hasRig ? 'Rig & Re-Animate' : 'Rig & Animate';
    applyAnimBtn.disabled = !state.selectedModel || !(state.selectedModel.has_baked || state.selectedModel.has_raw) || state.jobRunning;
  }
  const placeBtn = $('btn-rbp-place3d');
  if (placeBtn) {
    placeBtn.classList.toggle('active', state.showRigGuide);
    placeBtn.textContent = state.showRigGuide ? 'Hide 3D Guide' : 'Place Joints in 3D';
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
  const preset = resolveRigPreset($('rig-preset')?.value || 'biped').basePreset;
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

function _heatmapRgb(w, out, idx) {
  // Perceptual cool->hot ramp: slate(0) -> cyan(0.25) -> green(0.5) -> yellow(0.75) -> red(1.0)
  const v = Math.max(0, Math.min(1, w));
  let r, g, b;
  if (v <= 0.01) {
    r = 0.15; g = 0.19; b = 0.27;
  } else if (v < 0.25) {
    const t = v / 0.25;
    r = 0.08 + (0.02 - 0.08) * t;
    g = 0.25 + (0.71 - 0.25) * t;
    b = 0.45 + (0.83 - 0.45) * t;
  } else if (v < 0.5) {
    const t = (v - 0.25) / 0.25;
    r = 0.02 + (0.13 - 0.02) * t;
    g = 0.71 + (0.77 - 0.71) * t;
    b = 0.83 + (0.37 - 0.83) * t;
  } else if (v < 0.75) {
    const t = (v - 0.5) / 0.25;
    r = 0.13 + (0.96 - 0.13) * t;
    g = 0.77 + (0.75 - 0.77) * t;
    b = 0.37 + (0.09 - 0.37) * t;
  } else {
    const t = (v - 0.75) / 0.25;
    r = 0.96 + (0.94 - 0.96) * t;
    g = 0.75 + (0.27 - 0.75) * t;
    b = 0.09 + (0.27 - 0.09) * t;
  }
  out[idx] = r;
  out[idx + 1] = g;
  out[idx + 2] = b;
}

function _ptSegDistSq(px, py, pz, ax, ay, az, bx, by, bz) {
  const abx = bx - ax, aby = by - ay, abz = bz - az;
  const denom = abx * abx + aby * aby + abz * abz;
  let t = 0;
  if (denom > 1e-10) {
    t = Math.max(0, Math.min(1, ((px - ax) * abx + (py - ay) * aby + (pz - az) * abz) / denom));
  }
  const dx = px - (ax + abx * t), dy = py - (ay + aby * t), dz = pz - (az + abz * t);
  return dx * dx + dy * dy + dz * dz;
}

function clearWeightHeatmap() {
  state.heatmapBone = null;
  if (!state.currentRoot) return;
  state.currentRoot.traverse((n) => {
    if (!n.isMesh) return;
    if (n.userData.__hmMaterial) {
      n.userData.__hmMaterial.dispose();
      delete n.userData.__hmMaterial;
    }
    if (n.userData.__hmOrigMat) {
      n.material = n.userData.__hmOrigMat;
      delete n.userData.__hmOrigMat;
    }
    if (n.userData.__hmHadColor !== undefined) {
      if (n.userData.__hmPrevColor) n.geometry.setAttribute('color', n.userData.__hmPrevColor);
      else n.geometry.deleteAttribute('color');
      delete n.userData.__hmPrevColor;
      delete n.userData.__hmHadColor;
    }
  });
}

function showWeightHeatmapForBone(boneName) {
  if (!state.showRigWeights || !state.showRigGuide || !state.currentRoot || !boneName) {
    clearWeightHeatmap();
    return { mode: 'off', affected: 0 };
  }
  if (state.heatmapBone === boneName) return { mode: 'cached', affected: 1 };
  clearWeightHeatmap();
  state.heatmapBone = boneName;

  const invGrp = new THREE.Matrix4().copy(modelGroup.matrixWorld).invert();
  const toLocal = new THREE.Matrix4();
  const v = new THREE.Vector3();
  const span = guideBBox ? Math.max(0.05, guideBBox.spanX, guideBBox.spanY, guideBBox.H) : 1.0;
  const eps = 0.024 * span;
  let usedMode = 'estimated';
  let affected = 0;

  state.currentRoot.traverse((n) => {
    if (!n.isMesh || !n.geometry?.attributes?.position) return;
    const geom = n.geometry;
    const pos = geom.attributes.position;
    const count = pos.count;
    const colArr = new Float32Array(count * 3);

    let skinIdx = -1;
    if (n.isSkinnedMesh && n.skeleton?.bones && geom.attributes.skinIndex && geom.attributes.skinWeight) {
      skinIdx = n.skeleton.bones.findIndex((b) => b.name === boneName);
    }

    if (skinIdx >= 0) {
      usedMode = 'baked';
      const sI = geom.attributes.skinIndex;
      const sW = geom.attributes.skinWeight;
      for (let i = 0; i < count; i++) {
        let w = 0;
        for (let k = 0; k < 4; k++) {
          if (sI.getComponent(i, k) === skinIdx) w += sW.getComponent(i, k);
        }
        if (w > 0.05) affected++;
        _heatmapRgb(w, colArr, i * 3);
      }
    } else if (guideBones.length > 0) {
      const targetIdx = guideBones.findIndex((b) => b.name === boneName);
      if (targetIdx < 0) return;
      toLocal.multiplyMatrices(invGrp, n.matrixWorld);
      const nb = guideBones.length;
      const segs = new Float32Array(nb * 6);
      for (let j = 0; j < nb; j++) {
        const gb = guideBones[j];
        segs[j * 6] = gb.head.x; segs[j * 6 + 1] = gb.head.y; segs[j * 6 + 2] = gb.head.z;
        segs[j * 6 + 3] = gb.tail.x; segs[j * 6 + 4] = gb.tail.y; segs[j * 6 + 5] = gb.tail.z;
      }
      for (let i = 0; i < count; i++) {
        v.fromBufferAttribute(pos, i).applyMatrix4(toLocal);
        const bx = v.x, by = -v.z, bz = v.y;
        let wSum = 0, wTgt = 0;
        // Top-3 closest bones inverse-cube weighting
        let d0 = Infinity, d1 = Infinity, d2 = Infinity;
        let i0 = -1, i1 = -1, i2 = -1;
        for (let j = 0; j < nb; j++) {
          const o = j * 6;
          const d = Math.sqrt(_ptSegDistSq(bx, by, bz, segs[o], segs[o + 1], segs[o + 2], segs[o + 3], segs[o + 4], segs[o + 5]));
          if (d < d0) { d2 = d1; i2 = i1; d1 = d0; i1 = i0; d0 = d; i0 = j; }
          else if (d < d1) { d2 = d1; i2 = i1; d1 = d; i1 = j; }
          else if (d < d2) { d2 = d; i2 = j; }
        }
        const pairs = [[i0, d0], [i1, d1], [i2, d2]];
        for (const [bi, bd] of pairs) {
          if (bi < 0) continue;
          const ww = 1.0 / Math.pow(Math.max(1e-4, bd + eps), 3);
          wSum += ww;
          if (bi === targetIdx) wTgt += ww;
        }
        const w = wSum > 0 ? wTgt / wSum : 0;
        if (w > 0.05) affected++;
        _heatmapRgb(w, colArr, i * 3);
      }
    } else {
      return;
    }

    n.userData.__hmHadColor = true;
    n.userData.__hmPrevColor = geom.attributes.color || null;
    geom.setAttribute('color', new THREE.BufferAttribute(colArr, 3));
    n.userData.__hmOrigMat = n.material;
    const hmMat = new THREE.MeshBasicMaterial({
      vertexColors: true,
      wireframe: state.wireframe,
      side: THREE.DoubleSide,
    });
    n.userData.__hmMaterial = hmMat;
    n.material = hmMat;
  });
  return { mode: usedMode, affected };
}

function _primaryBoneForHandle(handle) {
  if (!handle?.refs?.length) return null;
  const headRef = handle.refs.find((r) => r.end === 'head');
  return (headRef || handle.refs[0]).bone;
}

window.__triposgActiveHeatmapBone = () => state.heatmapBone;
window.__triposgShowBoneHeatmap = (boneName) => showWeightHeatmapForBone(boneName);

canvas.addEventListener('pointermove', (evt) => {
  if (state.stageMode) return;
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
      const pb = _primaryBoneForHandle(guideHoverHandle);
      if (state.showRigWeights && pb) {
        const res = showWeightHeatmapForBone(pb);
        const tag = res.mode === 'baked' ? 'exact weights' : 'est. weights';
        const lbl = $('rgh-label');
        if (lbl) lbl.textContent = `${pb} (${tag}) • Drag to move • R-click reset`;
      } else {
        const lbl = $('rgh-label');
        if (lbl) lbl.textContent = `Drag: ${guideHoverHandle.label} • Right-click to reset`;
      }
    } else {
      canvas.style.cursor = '';
      clearWeightHeatmap();
      updateRigGuideHud();
    }
  }
});

canvas.addEventListener('pointerdown', (evt) => {
  if (evt.button !== 0 || state.stageMode || !state.showRigGuide || !guideHitMeshes.length) return;
  const h = _pickGuideHandle(evt);
  if (!h) return;
  evt.stopPropagation();
  evt.preventDefault();
  pushRigUndo();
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
  clearWeightHeatmap();
  updateRigGuide();
});

canvas.addEventListener('pointerleave', () => {
  if (guideDragHandle) return;
  if (guideHoverHandle) {
    guideHoverHandle.dotMesh.scale.setScalar(1.0);
    guideHoverHandle = null;
  }
  canvas.style.cursor = '';
  if (state.heatmapBone) clearWeightHeatmap();
  updateRigGuideHud();
});

canvas.addEventListener('contextmenu', (evt) => {
  const h = _pickGuideHandle(evt);
  if (!h) return;
  evt.preventDefault();
  const hasAny = h.refs.some((r) => !!state.jointOverrides?.[`${r.bone}.${r.end}`]);
  if (hasAny) pushRigUndo();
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
  if (on && state.selectedModel?.mode === 'stage') {
    toast('Rig Guide is disabled for combined Stage assemblies', 'err');
    on = false;
  }
  state.showRigGuide = !!on;
  const btn = $('btn-rig-guide');
  if (btn) btn.classList.toggle('active', state.showRigGuide);
  if (state.showRigGuide) {
    // Pause autoSpin, clip playback & hide overlapping SkeletonHelper so Rig Guide dots sit accurately on the mesh
    if (state.autoSpin) {
      state.autoSpin = false;
      $('btn-autospin')?.classList.remove('active');
    }
    if (state.mixer && state.activeAction) {
      state.animPlaying = false;
      state.activeAction.time = 0;
      state.mixer.update(0);
      const playBtn = $('btn-anim-play');
      if (playBtn) {
        playBtn.textContent = 'Play';
        playBtn.classList.remove('active');
      }
    }
    if (state.skeletonHelper) state.skeletonHelper.visible = false;
    updateRigGuide();
  } else {
    clearWeightHeatmap();
    rigGuideGroup.visible = false;
    if (state.skeletonHelper) state.skeletonHelper.visible = state.showSkeleton && !state.stageMode;
    updateRigGuideHud();
  }
}


export {
  clearRigGuide, extractMeshVerts, getRigOffsets, computeSkeletonGuide,
  updateRigGuideHud, updateRigGuide, clearWeightHeatmap, showWeightHeatmapForBone,
  setRigGuideVisible,
};
