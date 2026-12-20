import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Graphic: balanced color clustering with stacked smooth splines for logos & icons.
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
    colorPrecision: 6,
    layerDifference: 16,
    filterSpeckle: 4,
    cornerThreshold: 60,
  },
};
