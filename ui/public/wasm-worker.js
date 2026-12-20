import init, { vectorize_bytes } from '/wasm/cloudsvg_wasm.js';

let ready = null;

async function ensureInit() {
  if (!ready) {
    ready = init({ module_or_path: '/wasm/cloudsvg_wasm_bg.wasm' });
  }
  await ready;
}

self.onmessage = async (e) => {
  const { id, data, options } = e.data;
  try {
    await ensureInit();
    const svg = vectorize_bytes(data, options);
    self.postMessage({ id, svg });
  } catch (err) {
    self.postMessage({
      id,
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
