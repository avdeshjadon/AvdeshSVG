import { DEFAULT_OPTIONS, VisualPreset } from './types';

/**
 * Pixel Art: zero-speckle cutout pixel-grid tracing with seamless sub-pixel
 * gap fixing for crisp 8-bit/16-bit sprites.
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
    pathPrecision: 2,
    optimize: 1,
    seamFix: true,
  },
};
