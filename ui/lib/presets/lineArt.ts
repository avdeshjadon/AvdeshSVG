import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Line Art: adaptive thresholding to preserve fine pen strokes and thin lines.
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
    cornerThreshold: 45,
    lengthThreshold: 3.5,
    spliceThreshold: 30,
    adaptive: true,
    adaptiveT: 15,
  },
};
