'use client';

import React from 'react';
import { VTracerOptions } from '@/lib/vtracer';

interface PalettePanelProps {
  options: VTracerOptions;
  onChange: (next: VTracerOptions) => void;
  svg: string | null;
  extractedColors: string[];
  onReplaceColor: (oldColor: string, newColor: string) => void;
  onCopySvg: () => void;
}

export default function PalettePanel({
  options,
  onChange,
  svg,
  extractedColors,
  onReplaceColor,
  onCopySvg,
}: PalettePanelProps) {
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
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <span>Palette &amp; Output</span>
          <span className="badge">{extractedColors.length}</span>
        </div>
        <div className="accordion-body">
          {extractedColors.length > 0 ? (
            <div className="control-grid">
              <span className="field-label">
                Extracted Colors — click to recolor
              </span>
              <div className="palette-swatches">
                {extractedColors.slice(0, 32).map((hex) => (
                  <label
                    key={hex}
                    className="swatch-picker"
                    title={`Recolor ${hex}`}
                  >
                    <span
                      className="swatch"
                      style={{ backgroundColor: hex }}
                    />
                    <input
                      type="color"
                      value={/^#[0-9a-fA-F]{6}$/.test(hex) ? hex : '#000000'}
                      onChange={(e) => onReplaceColor(hex, e.target.value)}
                    />
                  </label>
                ))}
              </div>
            </div>
          ) : (
            <p className="empty-note">
              Upload an image to inspect &amp; recolor extracted SVG colors.
            </p>
          )}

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
                  className={(options.optimize ?? 1) === item.value ? 'active' : ''}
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
              onChange={(e) => update({ pathPrecision: Number(e.target.value) })}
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
                onChange={(e) => update({ maxColors: Number(e.target.value) })}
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

          {svg && (
            <div className="control-grid">
              <div
                className="inline-row"
                style={{ justifyContent: 'space-between' }}
              >
                <span className="field-label">SVG Code</span>
                <button
                  type="button"
                  onClick={onCopySvg}
                  className="btn small accent"
                >
                  Copy
                </button>
              </div>
              <pre className="code-box">{svg}</pre>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
