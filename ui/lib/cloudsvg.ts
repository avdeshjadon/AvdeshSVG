export * from './presets';
import { VTracerOptions } from './presets';

let activeWorker: Worker | null = null;
let inFlightId: number | null = null;
let inFlightReject: ((err: Error) => void) | null = null;
let nextJobId = 1;

let bgWorker: Worker | null = null;
let bgJobId = 1;

function getWorker(): Worker {
  if (!activeWorker) {
    activeWorker = new Worker('/wasm-worker.js', { type: 'module' });
  }
  return activeWorker;
}

function getBgWorker(): Worker {
  if (!bgWorker) {
    bgWorker = new Worker('/wasm-worker.js', { type: 'module' });
  }
  return bgWorker;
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

/**
 * Run a background vectorization in a separate worker so it never cancels
 * or delays the user's primary Compare / Vector trace.
 */
export async function vectorizeBackgroundBytes(
  data: Uint8Array,
  options: VTracerOptions
): Promise<string> {
  const payload: VTracerOptions = { ...options };
  if (payload.palette && payload.palette.length === 0) {
    delete payload.palette;
  }

  const jobId = bgJobId++;
  const worker = getBgWorker();

  return new Promise<string>((resolve, reject) => {
    const onMsg = (e: MessageEvent<{ id: number; svg?: string; error?: string }>) => {
      if (e.data.id !== jobId) return;
      worker.removeEventListener('message', onMsg);
      worker.removeEventListener('error', onErr);
      if (e.data.error) {
        reject(new Error(e.data.error));
      } else {
        resolve(e.data.svg ?? '');
      }
    };
    const onErr = (err: ErrorEvent) => {
      worker.removeEventListener('message', onMsg);
      worker.removeEventListener('error', onErr);
      reject(new Error(err.message || 'Background WASM worker error'));
    };
    worker.addEventListener('message', onMsg);
    worker.addEventListener('error', onErr);

    const copy = new Uint8Array(data);
    worker.postMessage({ id: jobId, type: 'vectorize', data: copy, options: payload }, [copy.buffer]);
  });
}
