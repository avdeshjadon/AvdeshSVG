import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Pixel Art: exact pixel-grid cutout tracing preserving every crisp pixel edge.
 */
export const pixelArtPreset: VisualPreset = {
  id: 'pixel-art',
  label: 'Pixel Art',
  description: 'Zero-speckle cutout pixel-grid vectorization for sprites and pixel art.',
  options: {
    ...DEFAULT_OPTIONS,
    clustering: 'color-cluster',
    hierarchical: 'cutout',
    mode: 'pixel',
    colorPrecision: 8,
    layerDifference: 1,
    filterSpeckle: 0,
  },
};
