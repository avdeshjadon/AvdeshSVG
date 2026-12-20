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
  hybrid?: boolean;
  hybridMax?: number;
  watershedDetail?: number;
  seamFix?: boolean;
  upscale?: 1 | 2 | 4 | 8;
  deblur?: number;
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
  binaryThreshold: 62,
  adaptive: false,
  adaptiveWindow: 0,
  adaptiveT: 15,
  hybrid: false,
  hybridMax: 120,
  watershedDetail: 128,
  seamFix: true,
  upscale: 1,
  deblur: 0,
};

export interface VisualPreset {
  id: VisualPresetId;
  label: string;
  description: string;
  options: Partial<VTracerOptions>;
}
