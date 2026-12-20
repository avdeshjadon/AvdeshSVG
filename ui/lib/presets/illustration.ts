import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Illustration: rich color fidelity, cel-shading preservation, and smooth
 * high-iteration curves for cartoon, anime, and character artwork.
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
    layerDifference: 14,
    filterSpeckle: 4,
    cornerThreshold: 58,
    lengthThreshold: 3.2,
    maxIterations: 16,
    spliceThreshold: 42,
    pathPrecision: 3,
    optimize: 1,
  },
};
