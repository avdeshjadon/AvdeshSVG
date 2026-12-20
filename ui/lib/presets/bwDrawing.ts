import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * B/W Drawing: crisp global-threshold binary tracing with smooth spline curves.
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
    filterSpeckle: 4,
    cornerThreshold: 60,
    lengthThreshold: 4.0,
    spliceThreshold: 45,
    adaptive: false,
    binaryThreshold: 128,
  },
};
