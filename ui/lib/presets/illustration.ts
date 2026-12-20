import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Illustration: higher color fidelity & tighter layer steps for cartoon/anime art.
 */
export const illustrationPreset: VisualPreset = {
  id: 'illustration',
  label: 'Illustration',
  description: 'Rich color precision and finer gradient steps for character art.',
  options: {
    ...DEFAULT_OPTIONS,
    clustering: 'color-cluster',
    hierarchical: 'stacked',
    mode: 'spline',
    colorPrecision: 7,
    layerDifference: 12,
    filterSpeckle: 4,
    cornerThreshold: 60,
  },
};
