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
