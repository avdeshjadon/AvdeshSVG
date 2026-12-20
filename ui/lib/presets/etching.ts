import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Etching: tight local adaptive polygon tracing that keeps dense cross-hatching,
 * woodcut lines, and stipple textures razor-sharp.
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
    cornerThreshold: 25,
    lengthThreshold: 1.8,
    pathPrecision: 3,
    optimize: 1,
    adaptive: true,
    adaptiveWindow: 11,
    adaptiveT: 10,
  },
};
