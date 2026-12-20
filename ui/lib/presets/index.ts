import { bwDrawingPreset } from './bwDrawing';
import { etchingPreset } from './etching';
import { graphicPreset } from './graphic';
import { illustrationPreset } from './illustration';
import { lineArtPreset } from './lineArt';
import { photoPreset } from './photo';
import { pixelArtPreset } from './pixelArt';
import { posterPreset } from './poster';
import { VisualPreset, VisualPresetId } from './types';

export * from './types';
export {
  bwDrawingPreset,
  etchingPreset,
  graphicPreset,
  illustrationPreset,
  lineArtPreset,
  photoPreset,
  pixelArtPreset,
  posterPreset,
};

export const VISUAL_PRESETS: VisualPreset[] = [
  bwDrawingPreset,
  lineArtPreset,
  graphicPreset,
  illustrationPreset,
  posterPreset,
  photoPreset,
  etchingPreset,
  pixelArtPreset,
];

export function getPresetById(id: VisualPresetId): VisualPreset | undefined {
  return VISUAL_PRESETS.find((preset) => preset.id === id);
}
