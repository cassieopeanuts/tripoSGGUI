#!/usr/bin/env node
/**
 * Full interactive Playwright UI smoke & E2E audit for TripoSG Studio.
 * Tests every mode transition, modal, Escape close, Rename/Delete modal,
 * New Model flow, Stage Mode isolation, Undo/Redo, and 1280/1440/1920 layouts.
 *
 * Usage:
 *   node tests/smoke_ui.mjs http://127.0.0.1:8765
 */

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
const OUT_DIR = process.argv[3] || '';
const errors = [];

const browser = await chromium.launch({
  headless: true,
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});

const shot = async (page, name) => {
  if (!OUT_DIR) return;
  await page.screenshot({ path: `${OUT_DIR}/${name}` });
};

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));

  await page.goto(URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForTimeout(1400);
  await page.waitForFunction(() => !document.querySelector('#gpu-pill')?.textContent.includes('Checking'), { timeout: 18000 }).catch(() => {});

  const checkTopbar = async (label) => {
    const res = await page.evaluate(() => {
      const tb = document.querySelector('.topbar');
      const r = tb.getBoundingClientRect();
      const clipped = [];
      for (const el of tb.querySelectorAll('.btn:not(.hidden), .pill, .seg-btn:not(.hidden)')) {
        const er = el.getBoundingClientRect();
        if (er.width === 0) continue;
        if (er.right > r.right + 1 || er.left < r.left - 1) clipped.push(el.textContent.trim());
      }
      const gpuVis = !document.querySelector('#btn-unload-gpu')?.classList.contains('hidden');
      return { overflowX: tb.scrollWidth > tb.clientWidth + 1, clipped, gpuVis };
    });
    console.log(`TOPBAR ${label}:`, JSON.stringify(res));
    if (res.overflowX || res.clipped.length) errors.push(`Topbar clipped at ${label}: ${JSON.stringify(res)}`);
    if (!res.gpuVis) errors.push(`GPU Unload button hidden at ${label}`);
  };

  for (const [w, h] of [[1920, 1080], [1440, 900], [1280, 720]]) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(220);
    await checkTopbar(`${w}x${h}`);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(300);

  const cardCount = await page.locator('.model-card').count();
  console.log('SAVED_MODEL_CARDS:', cardCount);

  if (cardCount > 0) {
    // 1) Boot must prefer a non-stage single model so generation form is immediately interactive!
    const bootFormVisible = await page.locator('#single-edit-form').isVisible();
    if (!bootFormVisible) errors.push('#single-edit-form should be visible on boot (auto-select non-stage model)');
    console.log('BOOT_CREATE_UNLOCKED:', bootFormVisible);
    await shot(page, 'e2e_01_boot_create.png');

    // 2) Mask Preview modal + Escape close
    await page.click('#btn-mask-preview');
    await page.waitForFunction(() => {
      const el = document.querySelector('#mask-stats-bar');
      return el && !el.textContent.includes('Computing');
    }, { timeout: 15000 });
    console.log('MASK_PREVIEW:', await page.textContent('#mask-stats-bar'));
    await page.keyboard.press('Escape');
    await page.waitForTimeout(150);
    if (await page.locator('#mask-modal').isVisible()) errors.push('Escape failed to close #mask-modal');

    // 3) Batch modal + Escape close
    await page.click('#btn-batch-modal');
    await page.waitForTimeout(120);
    if (!(await page.locator('#batch-modal').isVisible())) errors.push('#batch-modal failed to open');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);
    if (await page.locator('#batch-modal').isVisible()) errors.push('Escape failed to close #batch-modal');

    // 4) Lights popover + Escape close
    await page.click('#btn-light-panel');
    await page.waitForTimeout(120);
    if (!(await page.locator('#light-popover').isVisible())) errors.push('#light-popover failed to open');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);

    // 5) Styled Rename & Delete modals (no blocking browser prompt/confirm) + Escape
    const firstCard = page.locator('.model-card').first();
    await firstCard.hover();
    await firstCard.locator('.card-rename').click();
    await page.waitForTimeout(120);
    if (!(await page.locator('#rename-modal').isVisible())) errors.push('#rename-modal failed to open');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);
    await firstCard.hover();
    await firstCard.locator('.card-del').click();
    await page.waitForTimeout(120);
    if (!(await page.locator('#delete-modal').isVisible())) errors.push('#delete-modal failed to open');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(120);
    console.log('MODALS_AND_ESCAPE: OK');

    // 6) Clicking a STAGE assembly card shows clean Stage banner & hides single form (never dead dimmed UI!)
    const stageCard = page.locator('.model-card', { hasText: /STAGE/i }).first();
    if (await stageCard.count() > 0) {
      await stageCard.click();
      await page.waitForTimeout(700);
      const stBanner = await page.locator('#stage-asset-banner').isVisible();
      const stFormHidden = !(await page.locator('#single-edit-form').isVisible());
      const stRgDisabled = await page.locator('#btn-rig-guide').isDisabled();
      console.log('STAGE_ASSET_INSPECTOR:', { stBanner, stFormHidden, stRgDisabled });
      if (!stBanner || !stFormHidden || !stRgDisabled) errors.push('Stage asset inspector state invalid');
      await shot(page, 'e2e_02_stage_asset.png');

      // "+ New Model" inside banner MUST immediately unlock fresh Create mode!
      await page.click('#btn-stage-banner-new');
      await page.waitForTimeout(300);
      const backToNew = await page.locator('#single-edit-form').isVisible();
      const emptyShown = await page.locator('#vp-empty').isVisible();
      if (!backToNew || !emptyShown) errors.push('+ New Model failed to return to fresh Create mode');
      console.log('NEW_MODEL_FLOW: OK', { backToNew, emptyShown });
      await shot(page, 'e2e_03_new_model.png');
    }

    // 7) Enable Bones on a rigged hand, switch into Stage Mode via [Create | Stage], verify total isolation!
    const handCard = page.locator('.model-card', { hasText: /Gloved Hand Right/i }).first();
    if (await handCard.count() > 0) {
      await handCard.click();
      await page.waitForTimeout(800);
      const rigViewBtn = page.locator('#mesh-mode-group [data-mesh="rigged"]');
      if (!(await rigViewBtn.isDisabled())) {
        await rigViewBtn.click();
        await page.waitForTimeout(700);
      }
      const bonesBtn = page.locator('#btn-skeleton');
      if (await bonesBtn.isVisible()) await bonesBtn.click();
      await page.click('#btn-rig-guide');
      await page.waitForTimeout(300);
      await page.evaluate(() => window.__triposgShowBoneHeatmap('Index1'));
      await page.dispatchEvent('#gl-canvas', 'pointerleave');
      if ((await page.evaluate(() => window.__triposgActiveHeatmapBone())) !== null) {
        errors.push('Heatmap stuck after pointerleave');
      }
      await shot(page, 'e2e_04_rig_guide.png');
    }

    await page.click('#btn-mode-stage');
    await page.waitForTimeout(350);
    const stageChecks = await page.evaluate(() => ({
      modeStageActive: document.querySelector('#btn-mode-stage')?.classList.contains('active'),
      modeCreateActive: document.querySelector('#btn-mode-create')?.classList.contains('active'),
      vpChHidden: document.querySelector('#vp-channel')?.classList.contains('hidden'),
      rigBarHidden: document.querySelector('#rig-toolbar')?.classList.contains('hidden'),
      spinHidden: document.querySelector('#btn-autospin')?.classList.contains('hidden'),
      guideHudHidden: document.querySelector('#rig-guide-hud')?.classList.contains('hidden'),
      tbOverflow: (() => { const tb = document.querySelector('.vp-toolbar'); return tb.scrollWidth > tb.clientWidth + 2; })(),
      qBonesCards: Array.from(document.querySelectorAll('.model-card .card-sub')).map((e) => e.textContent.trim()).filter((t) => t.includes('?b')),
    }));
    console.log('STAGE_ISOLATION:', JSON.stringify(stageChecks));
    if (!stageChecks.modeStageActive || stageChecks.modeCreateActive) errors.push('Mode switch state wrong in Stage');
    if (!stageChecks.vpChHidden || !stageChecks.rigBarHidden || !stageChecks.spinHidden || !stageChecks.guideHudHidden) {
      errors.push('Single-model UI leaked into Stage Mode');
    }
    if (stageChecks.tbOverflow) errors.push('.vp-toolbar overflowed in Stage Mode');
    if (stageChecks.qBonesCards.length) errors.push('Cards with ?b: ' + stageChecks.qBonesCards.join(', '));

    await page.locator('.model-card', { hasText: /Gloved Hand Right/i }).first().click();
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
    await shot(page, 'e2e_05_stage_mode.png');

    // 8) Return cleanly to Create Mode via [Create] button!
    await page.click('#btn-mode-create');
    await page.waitForTimeout(300);
    const backCreate = await page.evaluate(() => ({
      modeCreateActive: document.querySelector('#btn-mode-create')?.classList.contains('active'),
      singleVisible: !document.querySelector('#single-sidebar-panels')?.classList.contains('hidden'),
      stageHidden: document.querySelector('#stage-sidebar-panels')?.classList.contains('hidden'),
      formVisible: !document.querySelector('#single-edit-form')?.classList.contains('hidden'),
    }));
    console.log('RETURN_TO_CREATE:', JSON.stringify(backCreate));
    if (!backCreate.modeCreateActive || !backCreate.singleVisible || !backCreate.stageHidden) {
      errors.push('Failed to return cleanly from Stage to Create Mode');
    }
  }

  console.log(`ERRORS: ${errors.length}`, JSON.stringify(errors));
  if (errors.length > 0) process.exitCode = 1;
} finally {
  await browser.close();
}
