import init, { enhance_image_png, vectorize_bytes } from '/wasm/cloudsvg_wasm.js';

let ready = null;

async function ensureInit() {
  if (!ready) {
    ready = init({ module_or_path: '/wasm/cloudsvg_wasm_bg.wasm' });
  }
  await ready;
}

self.onmessage = async (e) => {
  const { id, type, data, options, upscale, deblur } = e.data;
  try {
    await ensureInit();
    if (type === 'enhance') {
      const pngBytes = enhance_image_png(data, upscale, deblur);
      const copy = new Uint8Array(pngBytes);
      self.postMessage({ id, pngBytes: copy }, [copy.buffer]);
    } else {
      const svg = vectorize_bytes(data, options);
      self.postMessage({ id, svg });
    }
  } catch (err) {
    self.postMessage({
      id,
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
