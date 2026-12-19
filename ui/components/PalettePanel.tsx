'use client';

import React, { useState } from 'react';
import ColorBubbles, { ColorStat } from '@/components/ColorBubbles';
import { VTracerOptions } from '@/lib/cloudsvg';

export type CanvasBg = 'checker' | 'light' | 'dark';

interface PalettePanelProps {
  options: VTracerOptions;
  onChange: (next: VTracerOptions) => void;
  colorStats: ColorStat[];
  onReplaceColor: (oldColor: string, newColor: string) => void;
  canvasBg: CanvasBg;
  onChangeCanvasBg: (bg: CanvasBg) => void;
  hasTransparency: boolean | null;
  bgRemoved: boolean;
  isRemovingBg: boolean;
  onRemoveBackground: () => void;
  onUndoBackground: () => void;
}

export default function PalettePanel({
  options,
  onChange,
  colorStats,
  onReplaceColor,
  canvasBg,
  onChangeCanvasBg,
  hasTransparency,
  bgRemoved,
  isRemovingBg,
  onRemoveBackground,
  onUndoBackground,
}: PalettePanelProps) {
  const [bgOpen, setBgOpen] = useState(true);
  const [outputOpen, setOutputOpen] = useState(false);

  const update = (patch: Partial<VTracerOptions>) => {
    onChange({ ...options, preset: undefined, ...patch });
  };

  const paletteText = (options.palette ?? []).join(', ');
  const handlePaletteChange = (raw: string) => {
    const tokens = raw
      .split(/[\s,]+/)
      .map((s) => s.trim())
      .filter((s) => /^#?[0-9a-fA-F]{6}$/.test(s))
      .map((s) => (s.startsWith('#') ? s : `#${s}`));
    update({ palette: tokens });
  };

  return (
    <aside className="panel left-panel">
      {/* 1. Palette Section */}
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <span>Palette</span>
          <span className="badge">{colorStats.length}</span>
        </div>
        <div className="accordion-body">
          {colorStats.length > 0 ? (
            <ColorBubbles
              colorStats={colorStats}
              onReplaceColor={onReplaceColor}
            />
          ) : (
            <p className="empty-note">
              Upload an image to inspect &amp; recolor extracted SVG colors.
            </p>
          )}
        </div>
      </div>

      {/* 2. Background Section (collapsible) */}
      <div className="accordion">
        <button
          type="button"
          className="accordion-head"
          onClick={() => setBgOpen((o) => !o)}
        >
          <span>Background</span>
          <span>{bgOpen ? '▾' : '▸'}</span>
        </button>
        {bgOpen && (
          <div className="accordion-body">
            <div
              className="inline-row"
              style={{ justifyContent: 'space-between', fontSize: 12 }}
            >
              <span className="field-label">Status</span>
              <span className="badge">
                {hasTransparency === null
                  ? 'No Image'
                  : bgRemoved
                    ? 'Removed'
                    : hasTransparency
                      ? 'No Background Available'
                      : 'Background Present'}
              </span>
            </div>

            {hasTransparency !== null && (
              <div>
                {bgRemoved ? (
                  <button
                    type="button"
                    onClick={onUndoBackground}
                    className="btn small ghost full"
                  >
                    Undo Remove Background
                  </button>
                ) : hasTransparency ? (
                  <p className="empty-note" style={{ margin: 0 }}>
                    No Background Available — this image already has a
                    transparent background.
                  </p>
                ) : (
                  <button
                    type="button"
                    disabled={isRemovingBg}
                    onClick={onRemoveBackground}
                    className="btn small primary full"
                  >
                    {isRemovingBg ? 'Removing…' : 'Remove Background'}
                  </button>
                )}
              </div>
            )}

            <div className="control-grid">
              <span className="field-label">Preview Backdrop</span>
              <div className="segmented" style={{ width: '100%' }}>
                {(
                  [
                    { id: 'checker', label: 'Grid' },
                    { id: 'light', label: 'Light' },
                    { id: 'dark', label: 'Dark' },
                  ] as { id: CanvasBg; label: string }[]
                ).map((b) => (
                  <button
                    key={b.id}
                    type="button"
                    style={{ flex: 1 }}
                    className={canvasBg === b.id ? 'active' : ''}
                    onClick={() => onChangeCanvasBg(b.id)}
                  >
                    {b.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* 3. Output & SVG Settings (collapsible) */}
      <div className="accordion">
        <button
          type="button"
          className="accordion-head"
          onClick={() => setOutputOpen((o) => !o)}
        >
          <span>Output &amp; SVG</span>
          <span>{outputOpen ? '▾' : '▸'}</span>
        </button>
        {outputOpen && (
          <div className="accordion-body">
            <div className="control-grid">
              <span className="field-label">SVG Optimization</span>
              <div className="segmented" style={{ width: '100%' }}>
                {[
                  { value: 0, label: 'Off' },
                  { value: 1, label: 'Standard' },
                  { value: 2, label: 'Max' },
                ].map((item) => (
                  <button
                    key={item.value}
                    type="button"
                    style={{ flex: 1 }}
                    className={
                      (options.optimize ?? 1) === item.value ? 'active' : ''
                    }
                    onClick={() => update({ optimize: item.value })}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="tune-row">
              <div className="tune-head">
                <span className="field-label">Path Precision</span>
                <span className="tune-val">{options.pathPrecision ?? 2}</span>
              </div>
              <input
                type="range"
                min={0}
                max={6}
                step={1}
                value={options.pathPrecision ?? 2}
                onChange={(e) =>
                  update({ pathPrecision: Number(e.target.value) })
                }
              />
            </div>

            <label className="check-label">
              <input
                type="checkbox"
                checked={options.maxColors !== undefined}
                onChange={(e) =>
                  update({ maxColors: e.target.checked ? 16 : undefined })
                }
              />
              Limit Max Colors
            </label>
            {options.maxColors !== undefined && (
              <div className="tune-row">
                <div className="tune-head">
                  <span className="field-label">Max Colors</span>
                  <span className="tune-val">{options.maxColors}</span>
                </div>
                <input
                  type="range"
                  min={2}
                  max={64}
                  step={1}
                  value={options.maxColors}
                  onChange={(e) =>
                    update({ maxColors: Number(e.target.value) })
                  }
                />
              </div>
            )}

            <div className="control-grid">
              <span className="field-label">
                Fixed Palette (#rrggbb, comma separated)
              </span>
              <input
                type="text"
                key={paletteText}
                defaultValue={paletteText}
                onBlur={(e) => handlePaletteChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    handlePaletteChange(e.currentTarget.value);
                  }
                }}
                placeholder="#101828, #6d4bd8, #f8df88"
              />
              {(options.palette?.length ?? 0) > 0 && (
                <button
                  type="button"
                  onClick={() => update({ palette: [] })}
                  className="btn small danger"
                >
                  Clear Fixed Palette
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </aside>
  );
}
