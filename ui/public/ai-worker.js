import * as ort from '/ort/ort.wasm.min.mjs';

ort.env.wasm.wasmPaths = '/ort/';
ort.env.wasm.numThreads = 1;

let enhanceSessionPromise = null;
let lineartSessionPromise = null;

async function getEnhanceSession() {
  if (!enhanceSessionPromise) {
    enhanceSessionPromise = ort.InferenceSession.create(
      '/models/RealESRGAN_x4plus_anime_6B.onnx',
      {
        executionProviders: ['wasm'],
        graphOptimizationLevel: 'all',
      }
    );
  }
  return enhanceSessionPromise;
}

async function getLineartSession() {
  if (!lineartSessionPromise) {
    lineartSessionPromise = ort.InferenceSession.create(
      '/models/lineart.onnx',
      {
        executionProviders: ['wasm'],
        graphOptimizationLevel: 'all',
      }
    );
  }
  return lineartSessionPromise;
}

self.onmessage = async (e) => {
  const { id, task, srcData, srcW, srcH, alpha4xData } = e.data;
  try {
    if (task === 'lineart') {
      const session = await getLineartSession();
      const plane = srcW * srcH;
      const inputF32 = new Float32Array(3 * plane);
      for (let i = 0; i < plane; i++) {
        const sIdx = i * 4;
        // Composite transparent pixels over white paper before line extraction
        const a = srcData[sIdx + 3] / 255.0;
        const r = (srcData[sIdx] / 255.0) * a + (1.0 - a);
        const g = (srcData[sIdx + 1] / 255.0) * a + (1.0 - a);
        const b = (srcData[sIdx + 2] / 255.0) * a + (1.0 - a);
        inputF32[i] = r;
        inputF32[plane + i] = g;
        inputF32[2 * plane + i] = b;
      }

      const tensor = new ort.Tensor('float32', inputF32, [1, 3, srcH, srcW]);
      const results = await session.run({ [session.inputNames[0]]: tensor });
      const outTensor = results[session.outputNames[0]];
      const outF32 = outTensor.data;
      tensor.dispose();

      const outRgba = new Uint8ClampedArray(srcW * srcH * 4);
      for (let i = 0; i < plane; i++) {
        const v = Math.min(255, Math.max(0, Math.round(outF32[i] * 255)));
        const oIdx = i * 4;
        outRgba[oIdx] = v;
        outRgba[oIdx + 1] = v;
        outRgba[oIdx + 2] = v;
        outRgba[oIdx + 3] = 255;
      }
      outTensor.dispose();

      self.postMessage(
        { id, type: 'lineart-done', outRgba, width: srcW, height: srcH },
        [outRgba.buffer]
      );
      return;
    }

    const session = await getEnhanceSession();
    const modelScale = 4;
    const out4xW = srcW * modelScale;
    const out4xH = srcH * modelScale;

    const outRgba = new Uint8ClampedArray(out4xW * out4xH * 4);
    for (let i = 3; i < outRgba.length; i += 4) {
      outRgba[i] = alpha4xData[i];
    }

    const tileSize = 128;
    const pad = 8;
    const cols = Math.ceil(srcW / tileSize);
    const rows = Math.ceil(srcH / tileSize);
    const totalTiles = cols * rows;
    let doneTiles = 0;

    self.postMessage({ id, type: 'progress', done: 0, total: totalTiles });

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const x0 = c * tileSize;
        const y0 = r * tileSize;
        const x1 = Math.min(x0 + tileSize, srcW);
        const y1 = Math.min(y0 + tileSize, srcH);

        const px0 = Math.max(0, x0 - pad);
        const py0 = Math.max(0, y0 - pad);
        const px1 = Math.min(srcW, x1 + pad);
        const py1 = Math.min(srcH, y1 + pad);

        const pw = px1 - px0;
        const ph = py1 - py0;
        const plane = pw * ph;

        const inputF32 = new Float32Array(3 * plane);
        for (let ty = 0; ty < ph; ty++) {
          const sy = py0 + ty;
          for (let tx = 0; tx < pw; tx++) {
            const sx = px0 + tx;
            const sIdx = (sy * srcW + sx) * 4;
            const tIdx = ty * pw + tx;
            inputF32[tIdx] = srcData[sIdx] / 255.0;
            inputF32[plane + tIdx] = srcData[sIdx + 1] / 255.0;
            inputF32[2 * plane + tIdx] = srcData[sIdx + 2] / 255.0;
          }
        }

        const tensor = new ort.Tensor('float32', inputF32, [1, 3, ph, pw]);
        const feeds = { [session.inputNames[0]]: tensor };
        const results = await session.run(feeds);
        const outTensor = results[session.outputNames[0]];
        const outF32 = outTensor.data;
        tensor.dispose();

        const outPw = pw * modelScale;
        const cropLeft = (x0 - px0) * modelScale;
        const cropTop = (y0 - py0) * modelScale;
        const validW = (x1 - x0) * modelScale;
        const validH = (y1 - y0) * modelScale;
        const outPlane = outPw * (ph * modelScale);

        for (let ty = 0; ty < validH; ty++) {
          const dy = y0 * modelScale + ty;
          const sy = cropTop + ty;
          for (let tx = 0; tx < validW; tx++) {
            const dx = x0 * modelScale + tx;
            const sx = cropLeft + tx;
            const inIdx = sy * outPw + sx;
            const outIdx = (dy * out4xW + dx) * 4;

            outRgba[outIdx] = Math.min(255, Math.max(0, Math.round(outF32[inIdx] * 255)));
            outRgba[outIdx + 1] = Math.min(255, Math.max(0, Math.round(outF32[outPlane + inIdx] * 255)));
            outRgba[outIdx + 2] = Math.min(255, Math.max(0, Math.round(outF32[2 * outPlane + inIdx] * 255)));
          }
        }

        outTensor.dispose();
        doneTiles++;
        self.postMessage({ id, type: 'progress', done: doneTiles, total: totalTiles });
      }
    }

    self.postMessage(
      { id, type: 'done', outRgba, out4xW, out4xH },
      [outRgba.buffer]
    );
  } catch (err) {
    self.postMessage({
      id,
      type: 'error',
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
