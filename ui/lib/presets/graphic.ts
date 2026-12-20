import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Graphic: clean brand-accurate color clustering with crisp corners
 * and ultra-smooth splines for logos, badges, and UI icons.
 */
export const graphicPreset: VisualPreset = {
  id: 'graphic',
  label: 'Graphic',
  description: 'Balanced color vectorization for logos, badges, and flat graphics.',
  options: {
    ...DEFAULT_OPTIONS,
    clustering: 'color-cluster',
    hierarchical: 'stacked',
    mode: 'spline',
    colorPrecision: 7,
    layerDifference: 20,
    filterSpeckle: 5,
    cornerThreshold: 52,
    lengthThreshold: 3.5,
    maxIterations: 16,
    spliceThreshold: 40,
    pathPrecision: 3,
    optimize: 1,
  },
};
