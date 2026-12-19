'use client';

import React, { useState } from 'react';
import {
  Clustering,
  DEFAULT_OPTIONS,
  FitMode,
  Hierarchical,
  VISUAL_PRESETS,
  VTracerOptions,
  VisualPresetId,
} from '@/lib/vtracer';

interface ControlPanelProps {
  options: VTracerOptions;
  onChange: (next: VTracerOptions) => void;
  activePreset: VisualPresetId | null;
  onSelectPreset: (id: VisualPresetId) => void;
  autoConvert: boolean;
  onToggleAutoConvert: (value: boolean) => void;
  onConvertNow: () => void;
  isConverting: boolean;
  hasImage: boolean;
  svg: string | null;
  extractedColors: string[];
  onReplaceColor: (oldColor: string, newColor: string) => void;
  onCopySvg: () => void;
}

function TuneSlider({
  label,
  value,
  min,
  max,
  step = 1,
  unit = '',
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  unit?: string;
  onChange: (val: number) => void;
}) {
  return (
    <div className="tune-row">
      <div className="tune-head">
        <span className="field-label">{label}</span>
        <span className="tune-val">
          {value}
          {unit}
        </span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </div>
  );
}

function Accordion({
  title,
  defaultOpen = true,
  children,
}: {
  title: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="accordion">
      <button
        type="button"
        className="accordion-head"
        onClick={() => setOpen((o) => !o)}
      >
        <span>{title}</span>
        <span>{open ? '▾' : '▸'}</span>
      </button>
      {open && <div className="accordion-body">{children}</div>}
    </div>
  );
}

export default function ControlPanel({
  options,
  onChange,
  activePreset,
  onSelectPreset,
  autoConvert,
  onToggleAutoConvert,
  onConvertNow,
  isConverting,
  hasImage,
  svg,
  extractedColors,
  onReplaceColor,
  onCopySvg,
}: ControlPanelProps) {
  const clustering = options.clustering ?? 'color-cluster';
  const hierarchical = options.hierarchical ?? 'stacked';
  const mode = options.mode ?? 'spline';
  const adaptive = options.adaptive ?? false;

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
    <aside className="panel right-panel">
      {/* Top Action Strip */}
      <div
        style={{
          padding: '10px 14px',
          borderBottom: '1.5px solid var(--line)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '8px',
        }}
      >
        <label className="check-label">
          <input
            type="checkbox"
            checked={autoConvert}
            onChange={(e) => onToggleAutoConvert(e.target.checked)}
          />
          Auto-update
        </label>
        <div className="inline-row">
          <button
            type="button"
            onClick={() => onChange({ ...DEFAULT_OPTIONS })}
            className="btn small ghost"
            title="Reset tracing settings"
          >
            Reset
          </button>
          <button
            type="button"
            disabled={!hasImage || isConverting}
            onClick={onConvertNow}
            className="btn small primary"
          >
            {isConverting ? 'Tracing…' : 'Vectorize'}
          </button>
        </div>
      </div>

      {/* 0. Presets */}
      <Accordion title="Presets" defaultOpen>
        <div className="preset-grid">
          {VISUAL_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              className={`preset-card ${activePreset === preset.id ? 'active' : ''}`}
              onClick={() => onSelectPreset(preset.id)}
            >
              <span className="preset-label">{preset.label}</span>
            </button>
          ))}
        </div>
      </Accordion>

      {/* 1. Clustering */}
      <Accordion title="Clustering" defaultOpen>
        <div className="segmented" style={{ width: '100%' }}>
          {(
            [
              { id: 'bw', label: 'B/W' },
              { id: 'color-cluster', label: 'Color' },
              { id: 'watershed', label: 'Watershed' },
            ] as { id: Clustering; label: string }[]
          ).map((c) => (
            <button
              key={c.id}
              type="button"
              style={{ flex: 1 }}
              className={clustering === c.id ? 'active' : ''}
              onClick={() => update({ clustering: c.id })}
            >
              {c.label}
            </button>
          ))}
        </div>

        {clustering === 'color-cluster' && (
          <>
            <TuneSlider
              label="Color Precision"
              value={options.colorPrecision ?? 6}
              min={1}
              max={8}
              onChange={(v) => update({ colorPrecision: v })}
            />
            <TuneSlider
              label="Gradient Step"
              value={options.layerDifference ?? 16}
              min={0}
              max={128}
              onChange={(v) => update({ layerDifference: v })}
            />
          </>
        )}

        {clustering === 'watershed' && (
          <TuneSlider
            label="Watershed Detail"
            value={options.watershedDetail ?? 128}
            min={0}
            max={300}
            onChange={(v) => update({ watershedDetail: v })}
          />
        )}

        {clustering === 'bw' && (
          <>
            <label className="check-label">
              <input
                type="checkbox"
                checked={adaptive}
                onChange={(e) => update({ adaptive: e.target.checked })}
              />
              Adaptive Threshold (Bradley-Roth)
            </label>
            {!adaptive ? (
              <TuneSlider
                label="Binary Threshold"
                value={options.binaryThreshold ?? 128}
                min={0}
                max={255}
                onChange={(v) => update({ binaryThreshold: v })}
              />
            ) : (
              <>
                <TuneSlider
                  label="Adaptive Window (0 = Auto)"
                  value={options.adaptiveWindow ?? 0}
                  min={0}
                  max={100}
                  unit="px"
                  onChange={(v) => update({ adaptiveWindow: v })}
                />
                <TuneSlider
                  label="Adaptive Sensitivity (t)"
                  value={options.adaptiveT ?? 15}
                  min={1}
                  max={50}
                  step={0.5}
                  unit="%"
                  onChange={(v) => update({ adaptiveT: v })}
                />
              </>
            )}
          </>
        )}
      </Accordion>

      {/* 2. Compositing */}
      <Accordion title="Compositing" defaultOpen>
        {clustering !== 'bw' && (
          <div className="segmented" style={{ width: '100%' }}>
            {(
              [
                { id: 'stacked', label: 'Stacked' },
                { id: 'cutout', label: 'Cutout' },
              ] as { id: Hierarchical; label: string }[]
            ).map((h) => (
              <button
                key={h.id}
                type="button"
                style={{ flex: 1 }}
                className={hierarchical === h.id ? 'active' : ''}
                onClick={() => update({ hierarchical: h.id })}
              >
                {h.label}
              </button>
            ))}
          </div>
        )}

        <TuneSlider
          label="Filter Speckle"
          value={options.filterSpeckle ?? 4}
          min={0}
          max={64}
          unit="px"
          onChange={(v) => update({ filterSpeckle: v })}
        />
      </Accordion>

      {/* 3. Curve Fitting */}
      <Accordion title="Curve Fitting" defaultOpen>
        <div className="segmented" style={{ width: '100%' }}>
          {(
            [
              { id: 'pixel', label: 'Pixel' },
              { id: 'polygon', label: 'Polygon' },
              { id: 'spline', label: 'Spline' },
            ] as { id: FitMode; label: string }[]
          ).map((m) => (
            <button
              key={m.id}
              type="button"
              style={{ flex: 1 }}
              className={mode === m.id ? 'active' : ''}
              onClick={() => update({ mode: m.id })}
            >
              {m.label}
            </button>
          ))}
        </div>

        {mode !== 'pixel' && (
          <>
            <TuneSlider
              label="Corner Threshold"
              value={options.cornerThreshold ?? 60}
              min={0}
              max={180}
              unit="°"
              onChange={(v) => update({ cornerThreshold: v })}
            />
            <TuneSlider
              label="Segment Length"
              value={options.lengthThreshold ?? 4}
              min={0.5}
              max={20}
              step={0.5}
              unit="px"
              onChange={(v) => update({ lengthThreshold: v })}
            />
            <TuneSlider
              label="Splice Threshold"
              value={options.spliceThreshold ?? 45}
              min={0}
              max={180}
              unit="°"
              onChange={(v) => update({ spliceThreshold: v })}
            />
          </>
        )}

        {mode === 'spline' && (
          <>
            <TuneSlider
              label="Max Iterations"
              value={options.maxIterations ?? 10}
              min={1}
              max={30}
              onChange={(v) => update({ maxIterations: v })}
            />
            <label className="check-label">
              <input
                type="checkbox"
                checked={options.simplify !== undefined}
                onChange={(e) =>
                  update({ simplify: e.target.checked ? 1.5 : undefined })
                }
              />
              Simplify Curves
            </label>
            {options.simplify !== undefined && (
              <TuneSlider
                label="Simplify Tolerance"
                value={options.simplify}
                min={0.1}
                max={5}
                step={0.1}
                unit="px"
                onChange={(v) => update({ simplify: v })}
              />
            )}
          </>
        )}
      </Accordion>

      {/* 4. Palette & Output */}
      <Accordion title="Palette & Output" defaultOpen={false}>
        {extractedColors.length > 0 && (
          <div className="control-grid">
            <span className="field-label">
              Extracted Colors ({extractedColors.length}) — click to recolor
            </span>
            <div className="palette-swatches">
              {extractedColors.slice(0, 24).map((hex) => (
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

        <TuneSlider
          label="Path Precision"
          value={options.pathPrecision ?? 2}
          min={0}
          max={6}
          onChange={(v) => update({ pathPrecision: v })}
        />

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
          <TuneSlider
            label="Max Colors"
            value={options.maxColors}
            min={2}
            max={64}
            onChange={(v) => update({ maxColors: v })}
          />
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
      </Accordion>
    </aside>
  );
}
