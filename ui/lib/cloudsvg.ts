export type Preset = 'bw' | 'poster' | 'photo';
export type Clustering = 'color-cluster' | 'bw' | 'watershed';
export type Hierarchical = 'stacked' | 'cutout';
export type FitMode = 'pixel' | 'polygon' | 'spline';

export type VisualPresetId =
  | 'bw-drawing'
  | 'line-art'
  | 'graphic'
  | 'illustration'
  | 'poster'
  | 'photo'
  | 'etching'
  | 'pixel-art';

export interface VTracerOptions {
  preset?: Preset;
  clustering?: Clustering;
  hierarchical?: Hierarchical;
  mode?: FitMode;
  filterSpeckle?: number;
  colorPrecision?: number;
  layerDifference?: number;
  cornerThreshold?: number;
  lengthThreshold?: number;
  maxIterations?: number;
  spliceThreshold?: number;
  simplify?: number;
  pathPrecision?: number;
  palette?: string[];
  maxColors?: number;
  optimize?: number;
  binaryThreshold?: number;
  adaptive?: boolean;
  adaptiveWindow?: number;
  adaptiveT?: number;
  watershedDetail?: number;
  seamFix?: boolean;
}

export const DEFAULT_OPTIONS: Required<
  Omit<VTracerOptions, 'preset' | 'simplify' | 'palette' | 'maxColors'>
> & {
  preset?: Preset;
  simplify?: number;
  palette: string[];
  maxColors?: number;
} = {
  preset: undefined,
  clustering: 'color-cluster',
  hierarchical: 'stacked',
  mode: 'spline',
  filterSpeckle: 4,
  colorPrecision: 6,
  layerDifference: 16,
  cornerThreshold: 60,
  lengthThreshold: 4.0,
  maxIterations: 10,
  spliceThreshold: 45,
  simplify: undefined,
  pathPrecision: 2,
  palette: [],
  maxColors: undefined,
  optimize: 1,
  binaryThreshold: 128,
  adaptive: false,
  adaptiveWindow: 0,
  adaptiveT: 15,
  watershedDetail: 128,
  seamFix: true,
};

export interface VisualPreset {
  id: VisualPresetId;
  label: string;
  options: Partial<VTracerOptions>;
}

export const VISUAL_PRESETS: VisualPreset[] = [
  {
    id: 'bw-drawing',
    label: 'B/W Drawing',
    options: {
      ...DEFAULT_OPTIONS,
      preset: 'bw',
      clustering: 'bw',
      mode: 'spline',
      filterSpeckle: 4,
      cornerThreshold: 60,
      lengthThreshold: 4.0,
      spliceThreshold: 45,
      adaptive: false,
      binaryThreshold: 128,
    },
  },
  {
    id: 'line-art',
    label: 'Line Art',
    options: {
      ...DEFAULT_OPTIONS,
      preset: 'bw',
      clustering: 'bw',
      mode: 'spline',
      filterSpeckle: 2,
      cornerThreshold: 45,
      lengthThreshold: 3.5,
      spliceThreshold: 30,
      adaptive: true,
      adaptiveT: 15,
    },
  },
  {
    id: 'graphic',
    label: 'Graphic',
    options: {
      ...DEFAULT_OPTIONS,
      clustering: 'color-cluster',
      hierarchical: 'stacked',
      mode: 'spline',
      colorPrecision: 6,
      layerDifference: 16,
      filterSpeckle: 4,
      cornerThreshold: 60,
    },
  },
  {
    id: 'illustration',
    label: 'Illustration',
    options: {
      ...DEFAULT_OPTIONS,
      clustering: 'color-cluster',
      hierarchical: 'stacked',
      mode: 'spline',
      colorPrecision: 7,
      layerDifference: 12,
      filterSpeckle: 4,
      cornerThreshold: 60,
    },
  },
  {
    id: 'poster',
    label: 'Poster',
    options: {
      ...DEFAULT_OPTIONS,
      preset: 'poster',
      clustering: 'color-cluster',
      hierarchical: 'stacked',
      mode: 'spline',
      colorPrecision: 8,
      layerDifference: 16,
      filterSpeckle: 4,
    },
  },
  {
    id: 'photo',
    label: 'Photo',
    options: {
      ...DEFAULT_OPTIONS,
      preset: 'photo',
      clustering: 'color-cluster',
      hierarchical: 'stacked',
      mode: 'spline',
      filterSpeckle: 10,
      colorPrecision: 8,
      layerDifference: 48,
      cornerThreshold: 180,
    },
  },
  {
    id: 'etching',
    label: 'Etching',
    options: {
      ...DEFAULT_OPTIONS,
      clustering: 'bw',
      mode: 'polygon',
      filterSpeckle: 1,
      cornerThreshold: 30,
      lengthThreshold: 2.0,
      adaptive: true,
      adaptiveT: 12,
    },
  },
  {
    id: 'pixel-art',
    label: 'Pixel Art',
    options: {
      ...DEFAULT_OPTIONS,
      clustering: 'color-cluster',
      hierarchical: 'cutout',
      mode: 'pixel',
      colorPrecision: 8,
      layerDifference: 1,
      filterSpeckle: 0,
    },
  },
];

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
    worker.postMessage({ id: jobId, data: copy, options: payload }, [copy.buffer]);
  });
}
