import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Line Art: local adaptive thresholding to preserve fine pen strokes,
 * thin lines, and crisp junctions even under uneven lighting.
 */
export const lineArtPreset: VisualPreset = {
  id: 'line-art',
  label: 'Line Art',
  description: 'Adaptive B/W tracing tuned for thin pen strokes and detailed linework.',
  options: {
    ...DEFAULT_OPTIONS,
    preset: 'bw',
    clustering: 'bw',
    mode: 'spline',
    filterSpeckle: 2,
    cornerThreshold: 42,
    lengthThreshold: 2.8,
    maxIterations: 16,
    spliceThreshold: 28,
    pathPrecision: 3,
    optimize: 1,
    adaptive: true,
    adaptiveWindow: 15,
    adaptiveT: 12,
  },
};
