'use client';

let aiWorker: Worker | null = null;
let aiJobId = 1;
let activeAiReject: ((err: Error) => void) | null = null;

interface Cached4x {
  imageUrl: string;
  outRgba: Uint8ClampedArray;
  out4xW: number;
  out4xH: number;
  origW: number;
  origH: number;
}

let cached4x: Cached4x | null = null;

export function clearAiCache() {
  cached4x = null;
  cancelAiWorker();
}

function cancelAiWorker() {
  if (aiWorker) {
    aiWorker.terminate();
    aiWorker = null;
  }
  if (activeAiReject) {
    activeAiReject(new Error('CANCELLED'));
    activeAiReject = null;
  }
}

export interface AiEnhanceResult {
  url: string;
  bytes: Uint8Array;
  width: number;
  height: number;
}

/**
 * Enhances an image locally in a background Web Worker using RealESRGAN_x4plus_anime_6B
 * so the main UI thread (split slider, zoom, pan) stays 100% smooth at 60 FPS.
 */
export async function aiEnhanceImage(
  imageUrl: string,
  targetScale: 2 | 4,
  deblurStrength: number,
  onProgress?: (done: number, total: number) => void,
  signal?: AbortSignal
): Promise<AiEnhanceResult> {
  if (signal?.aborted) throw new Error('CANCELLED');

  let base4x = cached4x && cached4x.imageUrl === imageUrl ? cached4x : null;

  if (!base4x) {
    const img = new Image();
    img.src = imageUrl;
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () =>
        reject(new Error('Failed to load image for AI enhancer'));
    });

    if (signal?.aborted) throw new Error('CANCELLED');

    cancelAiWorker();

    const maxSrcDim = 768;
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
    const srcData = new Uint8ClampedArray(
      srcCtx.getImageData(0, 0, srcW, srcH).data
    );

    const out4xW = srcW * 4;
    const out4xH = srcH * 4;
    const alphaCanvas = document.createElement('canvas');
    alphaCanvas.width = out4xW;
    alphaCanvas.height = out4xH;
    const alphaCtx = alphaCanvas.getContext('2d');
    if (!alphaCtx) throw new Error('Output canvas unavailable');

    alphaCtx.imageSmoothingEnabled = true;
    alphaCtx.imageSmoothingQuality = 'high';
    alphaCtx.drawImage(srcCanvas, 0, 0, out4xW, out4xH);
    const alpha4xData = new Uint8ClampedArray(
      alphaCtx.getImageData(0, 0, out4xW, out4xH).data
    );

    const jobId = aiJobId++;
    if (!aiWorker) {
      aiWorker = new Worker('/ai-worker.js', { type: 'module' });
    }

    const workerResult = await new Promise<{
      outRgba: Uint8ClampedArray<ArrayBuffer>;
      out4xW: number;
      out4xH: number;
    }>((resolve, reject) => {
      activeAiReject = reject;

      const onAbort = () => {
        cancelAiWorker();
      };
      signal?.addEventListener('abort', onAbort, { once: true });

      aiWorker!.onmessage = (
        e: MessageEvent<{
          id: number;
          type: 'progress' | 'done' | 'error';
          done?: number;
          total?: number;
          outRgba?: Uint8ClampedArray<ArrayBuffer>;
          out4xW?: number;
          out4xH?: number;
          error?: string;
        }>
      ) => {
        if (e.data.id !== jobId) return;
        if (e.data.type === 'progress') {
          onProgress?.(e.data.done ?? 0, e.data.total ?? 1);
          return;
        }
        signal?.removeEventListener('abort', onAbort);
        activeAiReject = null;
        if (e.data.type === 'error') {
          reject(new Error(e.data.error || 'AI worker error'));
        } else if (e.data.type === 'done' && e.data.outRgba) {
          resolve({
            outRgba: e.data.outRgba,
            out4xW: e.data.out4xW ?? out4xW,
            out4xH: e.data.out4xH ?? out4xH,
          });
        }
      };

      aiWorker!.onerror = (err) => {
        signal?.removeEventListener('abort', onAbort);
        activeAiReject = null;
        cancelAiWorker();
        reject(new Error(err.message || 'AI worker failed'));
      };

      aiWorker!.postMessage(
        { id: jobId, srcData, srcW, srcH, alpha4xData },
        [srcData.buffer, alpha4xData.buffer]
      );
    });

    if (signal?.aborted) throw new Error('CANCELLED');

    base4x = {
      imageUrl,
      outRgba: workerResult.outRgba,
      out4xW: workerResult.out4xW,
      out4xH: workerResult.out4xH,
      origW,
      origH,
    };
    cached4x = base4x;
  }

  const out4xCanvas = document.createElement('canvas');
  out4xCanvas.width = base4x.out4xW;
  out4xCanvas.height = base4x.out4xH;
  const out4xCtx = out4xCanvas.getContext('2d');
  if (!out4xCtx) throw new Error('Output canvas unavailable');
  out4xCtx.putImageData(
    new ImageData(
      new Uint8ClampedArray(base4x.outRgba),
      base4x.out4xW,
      base4x.out4xH
    ),
    0,
    0
  );

  const finalMax = 3072;
  const desiredW = Math.round(base4x.origW * targetScale);
  const desiredH = Math.round(base4x.origH * targetScale);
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

  // Targeted Ink/Outline Crisp Pass
  if (deblurStrength > 0.05) {
    const imgData = finalCtx.getImageData(0, 0, finalW, finalH);
    const px = imgData.data;
    const inkFactor = deblurStrength * 0.65;
    for (let i = 0; i < px.length; i += 4) {
      if (px[i + 3] < 128) continue;
      const r = px[i];
      const g = px[i + 1];
      const b = px[i + 2];
      const luma = 0.299 * r + 0.587 * g + 0.114 * b;
      const maxC = Math.max(r, g, b);
      const minC = Math.min(r, g, b);
      if (luma < 68 && maxC - minC < 38) {
        const pull = (1 - luma / 68) * inkFactor;
        px[i] = Math.round(r * (1 - pull));
        px[i + 1] = Math.round(g * (1 - pull));
        px[i + 2] = Math.round(b * (1 - pull));
      }
    }
    finalCtx.putImageData(imgData, 0, 0);
  }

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

/**
 * Extracts pure black-and-white character/logo outlines using Informative Drawings ONNX
 * in the background Web Worker (for preview/inspection without altering the SVG pipeline).
 */
export async function extractAiOutlines(
  imageUrl: string,
  signal?: AbortSignal
): Promise<string> {
  const img = new Image();
  img.src = imageUrl;
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve();
    img.onerror = () => reject(new Error('Failed to load image for outline AI'));
  });

  if (signal?.aborted) throw new Error('CANCELLED');

  // Round dimensions to multiple of 8, capped at 512px for fast 2-4s inference
  const maxDim = 512;
  const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
  const srcW = Math.max(64, Math.round((img.naturalWidth * scale) / 8) * 8);
  const srcH = Math.max(64, Math.round((img.naturalHeight * scale) / 8) * 8);

  const srcCanvas = document.createElement('canvas');
  srcCanvas.width = srcW;
  srcCanvas.height = srcH;
  const srcCtx = srcCanvas.getContext('2d');
  if (!srcCtx) throw new Error('Canvas 2D context unavailable');
  srcCtx.drawImage(img, 0, 0, srcW, srcH);
  const srcData = new Uint8ClampedArray(
    srcCtx.getImageData(0, 0, srcW, srcH).data
  );

  const jobId = aiJobId++;
  if (!aiWorker) {
    aiWorker = new Worker('/ai-worker.js', { type: 'module' });
  }

  const result = await new Promise<{
    outRgba: Uint8ClampedArray<ArrayBuffer>;
    width: number;
    height: number;
  }>((resolve, reject) => {
    activeAiReject = reject;

    const onAbort = () => cancelAiWorker();
    signal?.addEventListener('abort', onAbort, { once: true });

    aiWorker!.onmessage = (
      e: MessageEvent<{
        id: number;
        type: string;
        outRgba?: Uint8ClampedArray<ArrayBuffer>;
        width?: number;
        height?: number;
        error?: string;
      }>
    ) => {
      if (e.data.id !== jobId) return;
      if (e.data.type === 'lineart-done' && e.data.outRgba) {
        signal?.removeEventListener('abort', onAbort);
        activeAiReject = null;
        resolve({
          outRgba: e.data.outRgba,
          width: e.data.width ?? srcW,
          height: e.data.height ?? srcH,
        });
      } else if (e.data.type === 'error') {
        signal?.removeEventListener('abort', onAbort);
        activeAiReject = null;
        reject(new Error(e.data.error || 'Outline AI error'));
      }
    };

    aiWorker!.onerror = (err) => {
      signal?.removeEventListener('abort', onAbort);
      activeAiReject = null;
      cancelAiWorker();
      reject(new Error(err.message || 'Outline AI worker failed'));
    };

    aiWorker!.postMessage(
      { id: jobId, task: 'lineart', srcData, srcW, srcH },
      [srcData.buffer]
    );
  });

  const outCanvas = document.createElement('canvas');
  outCanvas.width = result.width;
  outCanvas.height = result.height;
  const outCtx = outCanvas.getContext('2d');
  if (!outCtx) throw new Error('Output canvas unavailable');
  outCtx.putImageData(
    new ImageData(result.outRgba, result.width, result.height),
    0,
    0
  );

  const blob = await new Promise<Blob>((resolve, reject) => {
    outCanvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error('Failed to encode outline PNG'))),
      'image/png'
    );
  });
  return URL.createObjectURL(blob);
}
