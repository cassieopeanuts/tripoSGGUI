// Centralized HTTP API wrappers for TripoSG Studio local server.

async function _postJson(url, payload = {}) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, data };
}

export async function apiDoctor() {
  return (await fetch('/api/doctor')).json();
}

export async function apiListModels() {
  return (await fetch('/api/models')).json();
}

export async function apiJobStatus() {
  return (await fetch('/api/job')).json();
}

export async function apiBatchStatus() {
  const r = await fetch('/api/batch');
  return r.ok ? r.json().catch(() => null) : null;
}

export const apiGenerate = (payload) => _postJson('/api/generate', payload);
export const apiRebake = (payload) => _postJson('/api/rebake', payload);
export const apiRig = (payload) => _postJson('/api/rig', payload);
export const apiAnimate = (payload) => _postJson('/api/animate', payload);
export const apiMaskPreview = (payload) => _postJson('/api/mask-preview', payload);
export const apiMirror = (model_id) => _postJson('/api/mirror', { model_id });
export const apiExportPack = (model_id, engine = 'generic') => _postJson('/api/export-pack', { model_id, engine });
export const apiBatchStart = (payload) => _postJson('/api/batch', payload);
export const apiStageExport = (payload) => _postJson('/api/stage/export', payload);
export const apiCancelJob = () => _postJson('/api/cancel', {});
export const apiUnloadGpu = () => _postJson('/api/worker/unload', {});
export const apiOpenFolder = (model_id) => _postJson('/api/open-folder', { model_id });
export const apiRenameModel = (model_id, name) => _postJson('/api/rename', { model_id, name });
export const apiDeleteModel = (model_id) => _postJson('/api/delete', { model_id });

export async function apiGetStorage() {
  return (await fetch('/api/storage')).json();
}
export const apiSetStorage = (path) => _postJson('/api/storage', { path });
export const apiBrowseStorage = () => _postJson('/api/storage/browse', {});

export async function apiListRigPresets() {
  return (await fetch('/api/rig-presets')).json();
}
export const apiSaveRigPreset = (payload) => _postJson('/api/rig-presets', payload);
export const apiDeleteRigPreset = (id) => _postJson('/api/rig-presets/delete', { id });

export async function apiGetSettings() {
  return (await fetch('/api/settings')).json();
}
export const apiSaveSettings = (payload) => _postJson('/api/settings', payload);
export const apiCleanCache = (target) => _postJson('/api/cache/clean', { target });

export async function apiListAnimLibrary() {
  return (await fetch('/api/anim-library')).json();
}
export const apiImportAnimLibrary = (filename, data_url) => _postJson('/api/anim-library/import', { filename, data_url });
