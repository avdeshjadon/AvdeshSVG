import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Poster: bold high-precision flat color regions with smooth curves.
 */
export const posterPreset: VisualPreset = {
  id: 'poster',
  label: 'Poster',
  description: 'High color precision posterized vector output with clean layered fills.',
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
};
