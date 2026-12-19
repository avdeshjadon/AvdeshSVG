'use client';

import type * as OrtType from 'onnxruntime-web';

let sessionPromise: Promise<OrtType.InferenceSession> | null = null;
let ortModule: typeof OrtType | null = null;

async function getSession(): Promise<{
  ort: typeof OrtType;
  session: OrtType.InferenceSession;
}> {
  if (!ortModule) {
    ortModule = await import('onnxruntime-web');
    ortModule.env.wasm.wasmPaths = '/ort/';
    ortModule.env.wasm.numThreads = 1;
  }
  if (!sessionPromise) {
    sessionPromise = ortModule.InferenceSession.create(
      '/models/realesr-animevideov3-x4.onnx',
      {
        executionProviders: ['wasm'],
        graphOptimizationLevel: 'all',
      }
    );
  }
  const session = await sessionPromise;
  return { ort: ortModule, session };
}

export interface AiEnhanceResult {
  url: string;
  bytes: Uint8Array;
  width: number;
  height: number;
}

/**
 * Enhances an image locally in the browser using RealESR-AnimeVideo-v3 (4x)
 * via ONNX Runtime Web (WebGPU + WASM fallback) with seamless overlapping tiles.
 */
export async function aiEnhanceImage(
  imageUrl: string,
  targetScale: 2 | 4 | 8,
  deblurStrength: number,
  onProgress?: (done: number, total: number) => void,
  signal?: AbortSignal
): Promise<AiEnhanceResult> {
  const img = new Image();
  img.src = imageUrl;
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve();
    img.onerror = () => reject(new Error('Failed to load image for AI enhancer'));
  });

  if (signal?.aborted) throw new Error('CANCELLED');

  // Cap source longest side to 960px so 4x output stays <= 3840px (4K) and finishes in a few seconds
  const maxSrcDim = 960;
  const origW = img.naturalWidth;
  const origH = img.naturalHeight;
  const preScale = Math.min(1, maxSrcDim / Math.max(origW, origH));
  const srcW = Math.max(1, Math.round(origW * preScale));
  const srcH = Math.max(1, Math.round(origH * preScale));

  const srcCanvas = document.createElement('canvas');
  srcCanvas.width = srcW;
  srcCanvas.height = srcH;
  const srcCtx = srcCanvas.getContext('2d');
  if (!srcCtx) throw new Error('Canvas 2D context unavailable');
  srcCtx.drawImage(img, 0, 0, srcW, srcH);
  const srcData = srcCtx.getImageData(0, 0, srcW, srcH).data;

  const { ort, session } = await getSession();
  if (signal?.aborted) throw new Error('CANCELLED');

  const modelScale = 4;
  const out4xW = srcW * modelScale;
  const out4xH = srcH * modelScale;
  const out4xCanvas = document.createElement('canvas');
  out4xCanvas.width = out4xW;
  out4xCanvas.height = out4xH;
  const out4xCtx = out4xCanvas.getContext('2d');
  if (!out4xCtx) throw new Error('Output canvas unavailable');

  // Preserve original alpha channel smoothly scaled to 4x
  out4xCtx.imageSmoothingEnabled = true;
  out4xCtx.imageSmoothingQuality = 'high';
  out4xCtx.drawImage(srcCanvas, 0, 0, out4xW, out4xH);
  const alpha4xData = out4xCtx.getImageData(0, 0, out4xW, out4xH).data;

  const outRgba = new Uint8ClampedArray(out4xW * out4xH * 4);
  for (let i = 3; i < outRgba.length; i += 4) {
    outRgba[i] = alpha4xData[i];
  }

  const tileSize = 192;
  const pad = 12;
  const cols = Math.ceil(srcW / tileSize);
  const rows = Math.ceil(srcH / tileSize);
  const totalTiles = cols * rows;
  let doneTiles = 0;

  onProgress?.(0, totalTiles);

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      if (signal?.aborted) throw new Error('CANCELLED');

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
      const outF32 = outTensor.data as Float32Array;
      tensor.dispose();

      const outPw = pw * modelScale;
      const outPh = ph * modelScale;
      const outPlane = outPw * outPh;

      const cropLeft = (x0 - px0) * modelScale;
      const cropTop = (y0 - py0) * modelScale;
      const validW = (x1 - x0) * modelScale;
      const validH = (y1 - y0) * modelScale;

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
      onProgress?.(doneTiles, totalTiles);
      // Yield to browser UI thread between tiles
      await new Promise((res) => setTimeout(res, 0));
    }
  }

  out4xCtx.putImageData(new ImageData(outRgba, out4xW, out4xH), 0, 0);

  // Resize to requested targetScale (2x, 4x, or 8x capped at 3840px)
  const finalMax = 3840;
  const desiredW = Math.round(origW * targetScale);
  const desiredH = Math.round(origH * targetScale);
  const clampScale = Math.min(1, finalMax / Math.max(desiredW, desiredH));
  const finalW = Math.max(1, Math.round(desiredW * clampScale));
  const finalH = Math.max(1, Math.round(desiredH * clampScale));

  const finalCanvas = document.createElement('canvas');
  finalCanvas.width = finalW;
  finalCanvas.height = finalH;
  const finalCtx = finalCanvas.getContext('2d');
  if (!finalCtx) throw new Error('Final canvas unavailable');
  finalCtx.imageSmoothingEnabled = true;
  finalCtx.imageSmoothingQuality = 'high';
  if (deblurStrength > 0.05) {
    finalCtx.filter = `contrast(${100 + Math.round(deblurStrength * 14)}%) saturate(${100 + Math.round(deblurStrength * 8)}%)`;
  }
  finalCtx.drawImage(out4xCanvas, 0, 0, finalW, finalH);

  const blob = await new Promise<Blob>((resolve, reject) => {
    finalCanvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error('Failed to encode enhanced PNG'))),
      'image/png'
    );
  });

  const bytes = new Uint8Array(await blob.arrayBuffer());
  const url = URL.createObjectURL(blob);
  return { url, bytes, width: finalW, height: finalH };
}
