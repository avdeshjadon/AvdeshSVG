'use client';

let aiWorker: Worker | null = null;
let aiJobId = 1;
let activeAiReject: ((err: Error) => void) | null = null;

export interface AiEnhanceResult {
  url: string;
  bytes: Uint8Array;
  width: number;
  height: number;
}

export interface EnhanceJobState {
  status: 'idle' | 'queued' | 'enhancing' | 'done' | 'error';
  progress: number; // 0..100
  error?: string;
}

interface Cached4x {
  imageHash: string;
  outRgba: Uint8ClampedArray;
  out4xW: number;
  out4xH: number;
  origW: number;
  origH: number;
}

// In-memory cache & job state for all images in the current session
const memory4xCache = new Map<string, Cached4x>();
const jobStates = new Map<string, EnhanceJobState>();
const jobListeners = new Set<() => void>();

interface QueuedTask {
  imageHash: string;
  bytes: Uint8Array;
}
const taskQueue: QueuedTask[] = [];
let queueRunning = false;

const DB_NAME = 'cloudsvg_ai_cache';
const STORE_NAME = 'enhanced_4x';
const SESSION_KEY = 'cloudsvg_session_id';

function notifyJobListeners() {
  jobListeners.forEach((fn) => fn());
}

export function subscribeEnhanceJobs(listener: () => void): () => void {
  jobListeners.add(listener);
  return () => {
    jobListeners.delete(listener);
  };
}

const IDLE_JOB: EnhanceJobState = { status: 'idle', progress: 0 };
const DONE_JOB: EnhanceJobState = { status: 'done', progress: 100 };

export function getEnhanceJobState(imageHash: string | null): EnhanceJobState {
  if (!imageHash) return IDLE_JOB;
  if (memory4xCache.has(imageHash)) {
    return DONE_JOB;
  }
  return jobStates.get(imageHash) ?? IDLE_JOB;
}

function getSessionId(): string {
  if (typeof window === 'undefined') return 'ssr';
  let sid = window.sessionStorage.getItem(SESSION_KEY);
  if (!sid) {
    sid = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    window.sessionStorage.setItem(SESSION_KEY, sid);
    // New browser session: purge stale entries from previous sessions
    purgeOldSessionsFromDb(sid).catch(() => {});
  }
  return sid;
}

function openCacheDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB unavailable'));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'key' });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error('IDB open failed'));
  });
}

async function purgeOldSessionsFromDb(currentSessionId: string): Promise<void> {
  const db = await openCacheDb();
  const tx = db.transaction(STORE_NAME, 'readwrite');
  const store = tx.objectStore(STORE_NAME);
  const req = store.openCursor();
  req.onsuccess = () => {
    const cursor = req.result;
    if (!cursor) return;
    const val = cursor.value as { sessionId?: string };
    if (val.sessionId !== currentSessionId) {
      cursor.delete();
    }
    cursor.continue();
  };
}

async function loadFromDb(imageHash: string): Promise<Cached4x | null> {
  try {
    const sid = getSessionId();
    const db = await openCacheDb();
    const record = await new Promise<{
      key: string;
      sessionId: string;
      imageHash: string;
      blob4x: Blob;
      out4xW: number;
      out4xH: number;
      origW: number;
      origH: number;
    } | null>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly');
      const req = tx.objectStore(STORE_NAME).get(`${sid}:${imageHash}`);
      req.onsuccess = () => resolve(req.result ?? null);
      req.onerror = () => reject(req.error);
    });
    if (!record || !record.blob4x) return null;

    const url = URL.createObjectURL(record.blob4x);
    try {
      const img = new Image();
      img.src = url;
      await new Promise<void>((resolve, reject) => {
        img.onload = () => resolve();
        img.onerror = () => reject(new Error('Failed to decode cached 4x'));
      });
      const c = document.createElement('canvas');
      c.width = record.out4xW;
      c.height = record.out4xH;
      const ctx = c.getContext('2d');
      if (!ctx) return null;
      ctx.drawImage(img, 0, 0, record.out4xW, record.out4xH);
      const outRgba = new Uint8ClampedArray(
        ctx.getImageData(0, 0, record.out4xW, record.out4xH).data
      );
      return {
        imageHash,
        outRgba,
        out4xW: record.out4xW,
        out4xH: record.out4xH,
        origW: record.origW,
        origH: record.origH,
      };
    } finally {
      URL.revokeObjectURL(url);
    }
  } catch {
    return null;
  }
}

async function saveToDb(entry: Cached4x): Promise<void> {
  try {
    const sid = getSessionId();
    const c = document.createElement('canvas');
    c.width = entry.out4xW;
    c.height = entry.out4xH;
    const ctx = c.getContext('2d');
    if (!ctx) return;
    ctx.putImageData(
      new ImageData(
        new Uint8ClampedArray(entry.outRgba),
        entry.out4xW,
        entry.out4xH
      ),
      0,
      0
    );
    const blob4x = await new Promise<Blob | null>((resolve) =>
      c.toBlob((b) => resolve(b), 'image/png')
    );
    if (!blob4x) return;

    const db = await openCacheDb();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite');
      tx.objectStore(STORE_NAME).put({
        key: `${sid}:${entry.imageHash}`,
        sessionId: sid,
        imageHash: entry.imageHash,
        blob4x,
        out4xW: entry.out4xW,
        out4xH: entry.out4xH,
        origW: entry.origW,
        origH: entry.origH,
      });
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch {
    // Non-fatal: memory cache still holds the enhanced image for this session
  }
}

export async function computeImageHash(bytes: Uint8Array): Promise<string> {
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  const digest = await crypto.subtle.digest('SHA-256', copy.buffer);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

export function clearAiCache() {
  memory4xCache.clear();
  jobStates.clear();
  taskQueue.length = 0;
  cancelAiWorker();
  notifyJobListeners();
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

async function run4xInference(
  imageHash: string,
  bytes: Uint8Array,
  onProgress: (pct: number) => void
): Promise<Cached4x> {
  const blob = new Blob([new Uint8Array(bytes)]);
  const url = URL.createObjectURL(blob);
  try {
    const img = new Image();
    img.src = url;
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () =>
        reject(new Error('Failed to load image for AI enhancer'));
    });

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
          const total = Math.max(1, e.data.total ?? 1);
          const done = e.data.done ?? 0;
          const pct = Math.min(99, Math.max(5, Math.round((done / total) * 100)));
          onProgress(pct);
          return;
        }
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
        activeAiReject = null;
        cancelAiWorker();
        reject(new Error(err.message || 'AI worker failed'));
      };

      aiWorker!.postMessage(
        { id: jobId, srcData, srcW, srcH, alpha4xData },
        [srcData.buffer, alpha4xData.buffer]
      );
    });

    return {
      imageHash,
      outRgba: workerResult.outRgba,
      out4xW: workerResult.out4xW,
      out4xH: workerResult.out4xH,
      origW,
      origH,
    };
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function processQueue() {
  if (queueRunning) return;
  queueRunning = true;

  try {
    while (taskQueue.length > 0) {
      const next = taskQueue.shift()!;
      const { imageHash, bytes } = next;

      if (memory4xCache.has(imageHash)) {
        jobStates.set(imageHash, { status: 'done', progress: 100 });
        notifyJobListeners();
        continue;
      }

      // Check session IndexedDB first
      const cached = await loadFromDb(imageHash);
      if (cached) {
        memory4xCache.set(imageHash, cached);
        jobStates.set(imageHash, { status: 'done', progress: 100 });
        notifyJobListeners();
        continue;
      }

      jobStates.set(imageHash, { status: 'enhancing', progress: 5 });
      notifyJobListeners();

      try {
        const result4x = await run4xInference(imageHash, bytes, (pct) => {
          jobStates.set(imageHash, { status: 'enhancing', progress: pct });
          notifyJobListeners();
        });
        memory4xCache.set(imageHash, result4x);
        jobStates.set(imageHash, { status: 'done', progress: 100 });
        notifyJobListeners();
        await saveToDb(result4x);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (msg !== 'CANCELLED') {
          jobStates.set(imageHash, { status: 'error', progress: 0, error: msg });
          notifyJobListeners();
        }
      }
    }
  } finally {
    queueRunning = false;
  }
}

/**
 * Queues an image for automatic background AI enhancement without cancelling
 * previously queued images, and persists the 4x result in the current browser session.
 */
export async function enqueueBackgroundEnhance(
  imageHash: string,
  bytes: Uint8Array
): Promise<void> {
  getSessionId();

  if (memory4xCache.has(imageHash)) {
    jobStates.set(imageHash, { status: 'done', progress: 100 });
    notifyJobListeners();
    return;
  }

  const existing = jobStates.get(imageHash);
  if (existing && (existing.status === 'queued' || existing.status === 'enhancing')) {
    return;
  }

  // Fast-path: check IndexedDB before queuing worker work
  const dbCached = await loadFromDb(imageHash);
  if (dbCached) {
    memory4xCache.set(imageHash, dbCached);
    jobStates.set(imageHash, { status: 'done', progress: 100 });
    notifyJobListeners();
    return;
  }

  jobStates.set(imageHash, { status: 'queued', progress: 4 });
  taskQueue.push({ imageHash, bytes });
  notifyJobListeners();
  void processQueue();
}

/**
 * Renders the 2x or 4x enhanced PNG with the requested deblur strength
 * from the session-cached 4x base (~15ms).
 */
export async function renderEnhancedFromCache(
  imageHash: string,
  targetScale: 2 | 4,
  deblurStrength: number
): Promise<AiEnhanceResult | null> {
  let base4x = memory4xCache.get(imageHash) ?? null;
  if (!base4x) {
    base4x = await loadFromDb(imageHash);
    if (base4x) {
      memory4xCache.set(imageHash, base4x);
    }
  }
  if (!base4x) return null;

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
