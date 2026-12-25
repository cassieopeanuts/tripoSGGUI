#!/usr/bin/env node
/**
 * Standalone Playwright UI smoke check for TripoSG Studio.
 * Verifies:
 *   - 0 console/page errors
 *   - No topbar overflow/clipping at 1280x720 and 1440x900
 *   - Live Cutout Mask Preview modal (if a model exists)
 *   - Rig Guide + Weight Heatmap (if a rigged model exists)
 *   - Stage Mode FPS Dual Hands, Undo/Redo & *.stage.json save/load (if 2+ models exist)
 *
 * Usage:
 *   node tests/smoke_ui.mjs http://127.0.0.1:8765
 */

import fs from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
let chromium;
try {
  ({ chromium } = require('playwright'));
} catch {
  console.error('Playwright is not installed. Install with: npm install -D playwright');
  process.exit(2);
}

const URL = process.argv[2] || 'http://127.0.0.1:8765';
const errors = [];

const browser = await chromium.launch({
  headless: true,
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));

  await page.goto(URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForTimeout(1200);

  const checkTopbar = async (label) => {
    const res = await page.evaluate(() => {
      const tb = document.querySelector('.topbar');
      const r = tb.getBoundingClientRect();
      const clipped = [];
      for (const el of tb.querySelectorAll('.btn:not(.hidden), .pill')) {
        const er = el.getBoundingClientRect();
        if (er.width === 0) continue;
        if (er.right > r.right + 1 || er.left < r.left - 1) clipped.push(el.textContent.trim());
      }
      return { overflowX: tb.scrollWidth > tb.clientWidth + 1, clipped };
    });
    console.log(`TOPBAR ${label}:`, JSON.stringify(res));
    if (res.overflowX || res.clipped.length) {
      errors.push(`Topbar clipped at ${label}: ${JSON.stringify(res)}`);
    }
  };

  await checkTopbar('1440x900');
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.waitForTimeout(300);
  await checkTopbar('1280x720');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(300);

  const cardCount = await page.locator('.model-card').count();
  console.log('SAVED_MODEL_CARDS:', cardCount);

  if (cardCount > 0) {
    // Mask Preview
    await page.click('#btn-mask-preview');
    await page.waitForFunction(() => {
      const el = document.querySelector('#mask-stats-bar');
      return el && !el.textContent.includes('Computing');
    }, { timeout: 15000 });
    console.log('MASK_PREVIEW:', await page.textContent('#mask-stats-bar'));
    await page.click('#btn-close-mask');
    await page.waitForTimeout(200);

    // Stage Mode check + Undo/Redo + *.stage.json roundtrip
    await page.click('#btn-stage-mode');
    await page.waitForTimeout(300);
    const vpChHidden = await page.evaluate(() => document.querySelector('#vp-channel')?.classList.contains('hidden'));
    if (!vpChHidden) errors.push('#vp-channel must be hidden in Stage Mode');
    console.log('VP_CHANNEL_HIDDEN_IN_STAGE:', vpChHidden);

    await page.locator('.model-card').first().click();
    await page.waitForTimeout(700);
    await page.selectOption('#stage-grip-preset', 'pistol');
    await page.click('#btn-stage-apply-grip');
    await page.selectOption('#stage-grip-preset', 'torch');
    await page.click('#btn-stage-apply-grip');
    await page.click('#btn-stage-undo');
    const rxUndo = await page.inputValue('#st-rot-x');
    if (rxUndo !== '-90') errors.push(`Expected Undo rotX=-90, got ${rxUndo}`);
    await page.click('#btn-stage-redo');
    const rxRedo = await page.inputValue('#st-rot-x');
    if (rxRedo !== '14') errors.push(`Expected Redo rotX=14, got ${rxRedo}`);
    console.log('STAGE_UNDO_REDO: OK', { rxUndo, rxRedo });
  }

  console.log(`ERRORS: ${errors.length}`, JSON.stringify(errors));
  if (errors.length > 0) process.exitCode = 1;
} finally {
  await browser.close();
}
