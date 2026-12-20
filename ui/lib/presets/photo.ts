import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Photo: aggressive speckle filtering & wider layer steps for photographic gradients.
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
    filterSpeckle: 10,
    colorPrecision: 8,
    layerDifference: 48,
    cornerThreshold: 180,
  },
};
