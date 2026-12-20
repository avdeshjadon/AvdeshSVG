import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Photo: organic flowing curves, noise/speckle cleanup, and compact SVG optimization
 * for natural photographs, portraits, and landscapes.
 */
export const photoPreset: VisualPreset = {
  id: 'photo',
  label: 'Photo',
  description: 'Smooth gradient grouping and speckle cleanup for photographs.',
  options: {
    ...DEFAULT_OPTIONS,
    preset: 'photo',
    clustering: 'color-cluster',
    hierarchical: 'stacked',
    mode: 'spline',
    filterSpeckle: 12,
    colorPrecision: 8,
    layerDifference: 36,
    cornerThreshold: 140,
    lengthThreshold: 5.0,
    maxIterations: 12,
    spliceThreshold: 55,
    pathPrecision: 2,
    optimize: 2,
  },
};
