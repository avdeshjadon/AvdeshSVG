'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ControlPanel from '@/components/ControlPanel';
import PalettePanel from '@/components/PalettePanel';
import PreviewCanvas, { ViewportMode } from '@/components/PreviewCanvas';
import {
  DEFAULT_OPTIONS,
  VISUAL_PRESETS,
  VTracerOptions,
  VisualPresetId,
  cancelActiveTrace,
  vectorizeBytes,
} from '@/lib/vtracer';

function extractSvgInfo(svgText: string | null): {
  colors: string[];
  pathCount: number;
} {
  if (!svgText || typeof DOMParser === 'undefined') {
    return { colors: [], pathCount: 0 };
  }
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const paths = doc.querySelectorAll('path');
  const colorSet = new Set<string>();
  paths.forEach((p) => {
    const fill = p.getAttribute('fill');
    if (fill && fill !== 'none') colorSet.add(fill);
  });
  return { colors: Array.from(colorSet), pathCount: paths.length };
}

export default function Home() {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState<string>('vector');
  const [imageBytes, setImageBytes] = useState<Uint8Array | null>(null);
  const [originalUrl, setOriginalUrl] = useState<string | null>(null);
  const [imageSize, setImageSize] = useState<{
    width: number;
    height: number;
  } | null>(null);

  const [viewMode, setViewMode] = useState<ViewportMode>('compare');
  const [options, setOptions] = useState<VTracerOptions>(DEFAULT_OPTIONS);
  const [activePreset, setActivePreset] = useState<VisualPresetId | null>(null);
  const [autoConvert, setAutoConvert] = useState<boolean>(true);
  const [svg, setSvg] = useState<string | null>(null);
  const [isConverting, setIsConverting] = useState<boolean>(false);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [toast, setToast] = useState<{ msg: string; isError?: boolean } | null>(
    null
  );

  const runCounter = useRef(0);

  const showToast = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
    setTimeout(() => {
      setToast((prev) => (prev?.msg === msg ? null : prev));
    }, 2600);
  }, []);

  const handleFile = useCallback(async (file: File) => {
    const buffer = new Uint8Array(await file.arrayBuffer());
    const baseName = file.name.replace(/\.[^.]+$/, '') || 'vector';
    const url = URL.createObjectURL(file);

    const img = new Image();
    img.onload = () => {
      setImageSize({ width: img.naturalWidth, height: img.naturalHeight });
    };
    img.src = url;

    setFileName(baseName);
    setImageBytes(buffer);
    setSvg(null);
    setOriginalUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
  }, []);

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (file) {
            handleFile(file);
            break;
          }
        }
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [handleFile]);

  const convert = useCallback(
    async (bytes: Uint8Array, opts: VTracerOptions) => {
      const id = ++runCounter.current;
      setIsConverting(true);
      const t0 = performance.now();
      try {
        const result = await vectorizeBytes(bytes, opts);
        if (id !== runCounter.current) return;
        setSvg(result);
        setDurationMs(Math.round(performance.now() - t0));
      } catch (err) {
        if (id !== runCounter.current) return;
        const msg = err instanceof Error ? err.message : String(err);
        if (msg === 'CANCELLED') return;
        showToast(msg, true);
      } finally {
        if (id === runCounter.current) {
          setIsConverting(false);
        }
      }
    },
    [showToast]
  );

  useEffect(() => {
    if (!imageBytes || !autoConvert) return;
    // Short 50ms debounce keeps slider drags smooth while feeling instant on clicks.
    const timer = setTimeout(() => {
      convert(imageBytes, options);
    }, 50);
    return () => clearTimeout(timer);
  }, [imageBytes, options, autoConvert, convert]);

  const svgInfo = useMemo(() => extractSvgInfo(svg), [svg]);

  const stats = useMemo(() => {
    if (!svg) return null;
    const kb = (new Blob([svg]).size / 1024).toFixed(1);
    return { paths: svgInfo.pathCount, kb, durationMs };
  }, [svg, svgInfo.pathCount, durationMs]);

  const handleSelectPreset = (id: VisualPresetId) => {
    const found = VISUAL_PRESETS.find((p) => p.id === id);
    if (!found) return;
    setActivePreset(id);
    setOptions({ ...DEFAULT_OPTIONS, ...found.options });
  };

  const handleOptionsChange = (next: VTracerOptions) => {
    setActivePreset(null);
    setOptions(next);
  };

  const handleReplaceColor = (oldColor: string, newColor: string) => {
    if (!svg) return;
    const escaped = oldColor.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const updated = svg.replace(
      new RegExp(`fill="${escaped}"`, 'gi'),
      `fill="${newColor}"`
    );
    setSvg(updated);
  };

  const handleDownload = () => {
    if (!svg) return;
    const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${fileName}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleCopy = async () => {
    if (!svg) return;
    await navigator.clipboard.writeText(svg);
    showToast('SVG copied to clipboard');
  };

  const handleResetAll = () => {
    runCounter.current += 1;
    cancelActiveTrace();
    setOriginalUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setFileName('vector');
    setImageBytes(null);
    setImageSize(null);
    setSvg(null);
    setIsConverting(false);
    setDurationMs(null);
    setActivePreset(null);
    setOptions({ ...DEFAULT_OPTIONS });
    setViewMode('compare');
    showToast('Everything reset');
  };

  return (
    <>
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/bmp,image/webp"
        style={{ display: 'none' }}
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) handleFile(file);
          e.target.value = '';
        }}
      />

      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">V</div>
          <div>
            <div className="brand-name">VTracer</div>
            <div className="brand-sub">Local WASM Vectorizer</div>
          </div>
        </div>

        <div className="top-actions">
          <div className="segmented">
            {(
              [
                { id: 'compare', label: 'Compare' },
                { id: 'vector', label: 'Vector' },
                { id: 'outlines', label: 'Outlines' },
              ] as { id: ViewportMode; label: string }[]
            ).map((m) => (
              <button
                key={m.id}
                type="button"
                className={viewMode === m.id ? 'active' : ''}
                onClick={() => setViewMode(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="btn ghost"
          >
            Open Image
          </button>

          <button
            type="button"
            onClick={handleResetAll}
            className="btn danger"
            title="Reset image, SVG, and all settings"
          >
            Reset All
          </button>

          <button
            type="button"
            disabled={!svg}
            onClick={handleCopy}
            className="btn accent"
          >
            Copy SVG
          </button>

          <button
            type="button"
            disabled={!svg}
            onClick={handleDownload}
            className="btn primary"
          >
            Save as SVG
          </button>
        </div>
      </header>

      <main className="layout">
        <PalettePanel
          options={options}
          onChange={handleOptionsChange}
          svg={svg}
          extractedColors={svgInfo.colors}
          onReplaceColor={handleReplaceColor}
          onCopySvg={handleCopy}
        />

        <PreviewCanvas
          originalUrl={originalUrl}
          imageSize={imageSize}
          svg={svg}
          mode={viewMode}
          isConverting={isConverting}
          onFileSelect={handleFile}
          stats={stats}
        />

        <ControlPanel
          options={options}
          onChange={handleOptionsChange}
          activePreset={activePreset}
          onSelectPreset={handleSelectPreset}
          autoConvert={autoConvert}
          onToggleAutoConvert={setAutoConvert}
          onConvertNow={() => imageBytes && convert(imageBytes, options)}
          isConverting={isConverting}
          hasImage={Boolean(imageBytes)}
        />
      </main>

      {toast && (
        <div className={`toast ${toast.isError ? 'error' : ''}`}>
          {toast.msg}
        </div>
      )}
    </>
  );
}
