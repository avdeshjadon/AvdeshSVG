'use client';

import React, { useState } from 'react';
import ColorBubbles, { ColorStat } from '@/components/ColorBubbles';
import { CornerKind, CornerSummary } from '@/lib/cornerDetector';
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
  onToggleCollapse?: () => void;
  isOutlinesMode?: boolean;
  cornerSummary?: CornerSummary;
  cornerFilter?: 'all' | CornerKind;
  onChangeCornerFilter?: (filter: 'all' | CornerKind) => void;
  selectedCornerId?: string | null;
  onSelectCorner?: (id: string | null) => void;
  cornerRadius?: number;
  onChangeCornerRadius?: (val: number) => void;
  onApplyCornerRadius?: () => void;
}

function CornerShapeIcon({ kind }: { kind: CornerKind }) {
  const color =
    kind === 'sharp'
      ? '#f43f5e'
      : kind === 'right'
        ? '#f59e0b'
        : kind === 'tight'
          ? '#8b5cf6'
          : '#2563eb';
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 16 16"
      fill="none"
      stroke={color}
      strokeWidth="2.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      style={{ flexShrink: 0 }}
    >
      {kind === 'right' ? (
        <polyline points="4,3 4,12 13,12" />
      ) : kind === 'sharp' ? (
        <polyline points="3,4 8,12 13,4" />
      ) : kind === 'tight' ? (
        <path d="M12 4 C5 4 5 12 12 12" />
      ) : (
        <path d="M3 11 Q8 3 13 11" />
      )}
    </svg>
  );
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
  onToggleCollapse,
  isOutlinesMode = false,
  cornerSummary,
  cornerFilter = 'all',
  onChangeCornerFilter,
  selectedCornerId = null,
  onSelectCorner,
  cornerRadius = 4,
  onChangeCornerRadius,
  onApplyCornerRadius,
}: PalettePanelProps) {
  const [paletteOpen, setPaletteOpen] = useState(true);
  const [bgOpen, setBgOpen] = useState(true);
  const [cornersOpen, setCornersOpen] = useState(true);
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
      {/* 1. Palette Section (collapsible) */}
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <button
            type="button"
            onClick={() => setPaletteOpen((o) => !o)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '6px',
              border: 0,
              background: 'transparent',
              padding: 0,
              font: 'inherit',
              textTransform: 'inherit',
              letterSpacing: 'inherit',
              cursor: 'pointer',
              flex: 1,
              textAlign: 'left',
            }}
          >
            <span>Palette</span>
            <span className="badge">{colorStats.length}</span>
            <span style={{ fontSize: '12px', marginLeft: '2px' }}>
              {paletteOpen ? '▾' : '▸'}
            </span>
          </button>
          {onToggleCollapse && (
            <button
              type="button"
              onClick={onToggleCollapse}
              className="panel-collapse-btn"
              title="Minimize left sidebar"
              aria-label="Minimize left sidebar"
            >
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="11 17 6 12 11 7" />
                <polyline points="18 17 13 12 18 7" />
              </svg>
            </button>
          )}
        </div>
        {paletteOpen && (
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
        )}
      </div>

      {/* 1.5 Corners Section (auto-shown in Outlines Mode, collapsible) */}
      {isOutlinesMode && cornerSummary && (
        <div className="accordion">
          <button
            type="button"
            className="accordion-head"
            onClick={() => setCornersOpen((o) => !o)}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
              <span>Corners</span>
              <span className="badge">{cornerSummary.corners.length}</span>
            </span>
            <span>{cornersOpen ? '▾' : '▸'}</span>
          </button>
          {cornersOpen && (
            <div className="accordion-body">
              <div className="corner-filter-grid">
                <button
                  type="button"
                  className={`corner-chip ${cornerFilter === 'all' && !selectedCornerId ? 'active' : ''}`}
                  style={{ gridColumn: '1 / -1' }}
                  onClick={() => {
                    onChangeCornerFilter?.('all');
                    onSelectCorner?.(null);
                  }}
                >
                  <span>All Corners</span>
                  <span>{cornerSummary.corners.length}</span>
                </button>
                <button
                  type="button"
                  className={`corner-chip ${cornerFilter === 'sharp' ? 'active' : ''}`}
                  onClick={() => {
                    onChangeCornerFilter?.('sharp');
                    onSelectCorner?.(null);
                  }}
                >
                  <span className="corner-chip-left">
                    <CornerShapeIcon kind="sharp" />
                    <span>Pointed</span>
                  </span>
                  <span>{cornerSummary.counts.sharp}</span>
                </button>
                <button
                  type="button"
                  className={`corner-chip ${cornerFilter === 'right' ? 'active' : ''}`}
                  onClick={() => {
                    onChangeCornerFilter?.('right');
                    onSelectCorner?.(null);
                  }}
                >
                  <span className="corner-chip-left">
                    <CornerShapeIcon kind="right" />
                    <span>90°</span>
                  </span>
                  <span>{cornerSummary.counts.right}</span>
                </button>
                <button
                  type="button"
                  className={`corner-chip ${cornerFilter === 'tight' ? 'active' : ''}`}
                  onClick={() => {
                    onChangeCornerFilter?.('tight');
                    onSelectCorner?.(null);
                  }}
                >
                  <span className="corner-chip-left">
                    <CornerShapeIcon kind="tight" />
                    <span>Tight R</span>
                  </span>
                  <span>{cornerSummary.counts.tight}</span>
                </button>
                <button
                  type="button"
                  className={`corner-chip ${cornerFilter === 'wide' ? 'active' : ''}`}
                  onClick={() => {
                    onChangeCornerFilter?.('wide');
                    onSelectCorner?.(null);
                  }}
                >
                  <span className="corner-chip-left">
                    <CornerShapeIcon kind="wide" />
                    <span>Wide R</span>
                  </span>
                  <span>{cornerSummary.counts.wide}</span>
                </button>
              </div>

              {/* Volume-bar style Corner Radius adjuster + Generate SVG */}
              <div className="tune-row" style={{ marginTop: '4px' }}>
                <div className="tune-head">
                  <span className="field-label">
                    Corner Radius (
                    {selectedCornerId
                      ? 'Selected'
                      : cornerFilter === 'all'
                        ? 'All'
                        : cornerFilter === 'right'
                          ? 'All 90°'
                          : cornerFilter === 'sharp'
                            ? 'All Pointed'
                            : cornerFilter === 'tight'
                              ? 'All Tight'
                              : 'All Wide'}
                    )
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={20}
                  step={0.5}
                  value={cornerRadius}
                  onChange={(e) => onChangeCornerRadius?.(Number(e.target.value))}
                  aria-label="Corner radius"
                />
              </div>

              <button
                type="button"
                disabled={cornerSummary.corners.length === 0}
                onClick={() => onApplyCornerRadius?.()}
                className="btn small primary full"
              >
                Generate SVG
              </button>

              <div className="corner-list">
                {cornerSummary.corners
                  .filter((c) => cornerFilter === 'all' || c.kind === cornerFilter)
                  .slice(0, 120)
                  .map((c) => {
                    const isSel = selectedCornerId === c.id;
                    const label =
                      c.kind === 'right'
                        ? '90° Angle'
                        : c.kind === 'sharp'
                          ? `Pointed (${c.angleDeg}°)`
                          : c.kind === 'tight'
                            ? 'Tight Curve'
                            : 'Wide Curve';
                    return (
                      <button
                        key={c.id}
                        type="button"
                        className={`corner-item ${isSel ? 'selected' : ''}`}
                        onClick={() => onSelectCorner?.(isSel ? null : c.id)}
                      >
                        <span className="corner-chip-left">
                          <CornerShapeIcon kind={c.kind} />
                          <span style={{ fontWeight: 700 }}>{label}</span>
                        </span>
                        <span className="corner-item-meta">
                          {c.radiusPx !== null ? `R ${c.radiusPx}px` : `${c.angleDeg}°`}
                        </span>
                      </button>
                    );
                  })}
              </div>
            </div>
          )}
        </div>
      )}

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
