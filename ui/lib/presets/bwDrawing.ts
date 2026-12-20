import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * B/W Drawing: crisp global-threshold binary tracing with high-iteration smooth splines
 * and preserved sharp ink tips.
 */
export const bwDrawingPreset: VisualPreset = {
  id: 'bw-drawing',
  label: 'B/W Drawing',
  description: 'Clean black-and-white ink & sketch tracing using global threshold.',
  options: {
    ...DEFAULT_OPTIONS,
    preset: 'bw',
    clustering: 'bw',
    mode: 'spline',
    filterSpeckle: 5,
    cornerThreshold: 55,
    lengthThreshold: 3.5,
    maxIterations: 14,
    spliceThreshold: 40,
    simplify: 1.5,
    pathPrecision: 3,
    optimize: 1,
    adaptive: false,
    binaryThreshold: 62,
  },
};
