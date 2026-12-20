import { bwDrawingPreset } from './bwDrawing';
import { pixelArtPreset } from './pixelArt';
import { posterPreset } from './poster';
import { VisualPreset, VisualPresetId } from './types';

export * from './types';
export {
  bwDrawingPreset,
  pixelArtPreset,
  posterPreset,
};

export const VISUAL_PRESETS: VisualPreset[] = [
  bwDrawingPreset,
  posterPreset,
  pixelArtPreset,
];

export function getPresetById(id: VisualPresetId): VisualPreset | undefined {
  return VISUAL_PRESETS.find((preset) => preset.id === id);
}
