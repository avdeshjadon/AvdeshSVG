import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Poster: bold flat-color grouping with clean large regions and smooth curves
 * for screenprint and pop-art style vector output.
 */
export const posterPreset: VisualPreset = {
  id: 'poster',
  label: 'Poster',
  description: 'Bold posterized color bands with clean layered fills.',
  options: {
    ...DEFAULT_OPTIONS,
    preset: 'poster',
    clustering: 'color-cluster',
    hierarchical: 'stacked',
    mode: 'spline',
    colorPrecision: 6,
    layerDifference: 28,
    filterSpeckle: 8,
    cornerThreshold: 65,
    lengthThreshold: 4.5,
    maxIterations: 14,
    spliceThreshold: 45,
    pathPrecision: 2,
    optimize: 1,
  },
};
