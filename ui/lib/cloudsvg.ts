export * from './presets';
import { VTracerOptions } from './presets';

let activeWorker: Worker | null = null;
let inFlightId: number | null = null;
let inFlightReject: ((err: Error) => void) | null = null;
let nextJobId = 1;

function getWorker(): Worker {
  if (!activeWorker) {
    activeWorker = new Worker('/wasm-worker.js', { type: 'module' });
  }
  return activeWorker;
}

export function cancelActiveTrace(): void {
  if (inFlightId !== null && activeWorker) {
    activeWorker.terminate();
    activeWorker = null;
    inFlightId = null;
    if (inFlightReject) {
      inFlightReject(new Error('CANCELLED'));
      inFlightReject = null;
    }
  }
}

export async function vectorizeBytes(
  data: Uint8Array,
  options: VTracerOptions
): Promise<string> {
  // Cancel any slow in-flight trace so the latest click always wins immediately.
  cancelActiveTrace();

  const payload: VTracerOptions = { ...options };
  if (payload.palette && payload.palette.length === 0) {
    delete payload.palette;
  }

  const jobId = nextJobId++;
  const worker = getWorker();

  return new Promise<string>((resolve, reject) => {
    inFlightId = jobId;
    inFlightReject = reject;

    worker.onmessage = (e: MessageEvent<{ id: number; svg?: string; error?: string }>) => {
      if (e.data.id !== jobId) return;
      inFlightId = null;
      inFlightReject = null;
      if (e.data.error) {
        reject(new Error(e.data.error));
      } else {
        resolve(e.data.svg ?? '');
      }
    };

    worker.onerror = (err) => {
      if (inFlightId !== jobId) return;
      inFlightId = null;
      inFlightReject = null;
      activeWorker?.terminate();
      activeWorker = null;
      reject(new Error(err.message || 'WASM worker error'));
    };

    // Pass a copy of the buffer so the main thread keeps its Uint8Array intact.
    const copy = new Uint8Array(data);
    worker.postMessage({ id: jobId, type: 'vectorize', data: copy, options: payload }, [copy.buffer]);
  });
}

let enhanceWorker: Worker | null = null;
let enhanceJobId = 1;
let inFlightEnhanceId: number | null = null;
let inFlightEnhanceReject: ((err: Error) => void) | null = null;

export async function enhanceImage(
  data: Uint8Array,
  upscale: number,
  deblur: number
): Promise<string> {
  if (inFlightEnhanceId !== null && enhanceWorker) {
    enhanceWorker.terminate();
    enhanceWorker = null;
    inFlightEnhanceId = null;
    if (inFlightEnhanceReject) {
      inFlightEnhanceReject(new Error('CANCELLED'));
      inFlightEnhanceReject = null;
    }
  }

  if (!enhanceWorker) {
    enhanceWorker = new Worker('/wasm-worker.js', { type: 'module' });
  }

  const jobId = enhanceJobId++;
  return new Promise<string>((resolve, reject) => {
    inFlightEnhanceId = jobId;
    inFlightEnhanceReject = reject;

    enhanceWorker!.onmessage = (
      e: MessageEvent<{ id: number; pngBytes?: Uint8Array; error?: string }>
    ) => {
      if (e.data.id !== jobId) return;
      inFlightEnhanceId = null;
      inFlightEnhanceReject = null;
      if (e.data.error) {
        reject(new Error(e.data.error));
      } else if (e.data.pngBytes) {
        const blob = new Blob([new Uint8Array(e.data.pngBytes)], {
          type: 'image/png',
        });
        resolve(URL.createObjectURL(blob));
      }
    };

    enhanceWorker!.onerror = (err) => {
      if (inFlightEnhanceId !== jobId) return;
      inFlightEnhanceId = null;
      inFlightEnhanceReject = null;
      enhanceWorker?.terminate();
      enhanceWorker = null;
      reject(new Error(err.message || 'Enhance worker error'));
    };

    const copy = new Uint8Array(data);
    enhanceWorker!.postMessage(
      { id: jobId, type: 'enhance', data: copy, upscale, deblur },
      [copy.buffer]
    );
  });
}
