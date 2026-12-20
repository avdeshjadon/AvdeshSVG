import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Etching: sharp polygon fitting with adaptive B/W thresholding for cross-hatching.
 */
export const etchingPreset: VisualPreset = {
  id: 'etching',
  label: 'Etching',
  description: 'Fine adaptive polygon tracing for engravings, hatching, and textures.',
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
};
