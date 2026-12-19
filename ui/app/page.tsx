'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import AiToolsPanel from '@/components/AiToolsPanel';
import ControlPanel from '@/components/ControlPanel';
import LandingPage from '@/components/LandingPage';
import PalettePanel, { CanvasBg } from '@/components/PalettePanel';
import PreviewCanvas, { ViewportMode } from '@/components/PreviewCanvas';
import { aiEnhanceImage, clearAiCache, extractAiOutlines } from '@/lib/aiEnhancer';
import { removeEdgeBackground } from '@/lib/background';
import {
  DEFAULT_OPTIONS,
  VISUAL_PRESETS,
  VTracerOptions,
  VisualPresetId,
  cancelActiveTrace,
  vectorizeBytes,
} from '@/lib/cloudsvg';

export interface ColorStat {
  color: string;
  count: number;
  weight: number;
}

function extractSvgInfo(svgText: string | null): {
  colors: ColorStat[];
  pathCount: number;
} {
  if (!svgText || typeof DOMParser === 'undefined') {
    return { colors: [], pathCount: 0 };
  }
  const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
  const paths = doc.querySelectorAll('path');
  const map = new Map<string, { count: number; weight: number }>();
  paths.forEach((p) => {
    const fill = p.getAttribute('fill');
    if (!fill || fill === 'none') return;
    const dLen = (p.getAttribute('d') ?? '').length;
    const prev = map.get(fill);
    if (prev) {
      prev.count += 1;
      prev.weight += Math.max(12, dLen);
    } else {
      map.set(fill, { count: 1, weight: Math.max(12, dLen) });
    }
  });
  const colors: ColorStat[] = Array.from(map.entries())
    .map(([color, v]) => ({ color, count: v.count, weight: v.weight }))
    .sort((a, b) => b.weight - a.weight);
  return { colors, pathCount: paths.length };
}

export default function Home() {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState<string>('vector');
  const [rawImageBytes, setRawImageBytes] = useState<Uint8Array | null>(null);
  const [rawOriginalUrl, setRawOriginalUrl] = useState<string | null>(null);
  const [imageBytes, setImageBytes] = useState<Uint8Array | null>(null);
  const [originalUrl, setOriginalUrl] = useState<string | null>(null);
  const [bgRemoved, setBgRemoved] = useState<boolean>(false);
  const [isRemovingBg, setIsRemovingBg] = useState<boolean>(false);
  const [enhancedUrl, setEnhancedUrl] = useState<string | null>(null);
  const [enhancedBytes, setEnhancedBytes] = useState<Uint8Array | null>(null);
  const [usingEnhanced, setUsingEnhanced] = useState<boolean>(false);
  const [isEnhancing, setIsEnhancing] = useState<boolean>(false);
  const [enhanceProgress, setEnhanceProgress] = useState<string | null>(null);
  const [enhanceUpscale, setEnhanceUpscale] = useState<1 | 2 | 4>(2);
  const [enhanceDeblur, setEnhanceDeblur] = useState<number>(0.2);
  const [aiOutlineUrl, setAiOutlineUrl] = useState<string | null>(null);
  const [isExtractingOutlines, setIsExtractingOutlines] = useState<boolean>(false);
  const [imageSize, setImageSize] = useState<{
    width: number;
    height: number;
  } | null>(null);

  const [viewMode, setViewMode] = useState<ViewportMode>('compare');
  const [showEditor, setShowEditor] = useState<boolean>(false);
  const [canvasBg, setCanvasBg] = useState<CanvasBg>('checker');
  const [hasTransparency, setHasTransparency] = useState<boolean | null>(null);
  const [highlightPixels, setHighlightPixels] = useState<boolean>(false);
  const [options, setOptions] = useState<VTracerOptions>(DEFAULT_OPTIONS);
  const [activePreset, setActivePreset] = useState<VisualPresetId | null>(null);
  const [autoConvert, setAutoConvert] = useState<boolean>(true);
  const [svg, setSvg] = useState<string | null>(null);
  const [isConverting, setIsConverting] = useState<boolean>(false);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [copied, setCopied] = useState<boolean>(false);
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
      const c = document.createElement('canvas');
      const sw = Math.min(64, img.naturalWidth);
      const sh = Math.min(64, img.naturalHeight);
      c.width = sw;
      c.height = sh;
      const ctx = c.getContext('2d');
      if (ctx) {
        ctx.drawImage(img, 0, 0, sw, sh);
        const data = ctx.getImageData(0, 0, sw, sh).data;
        let transparentCount = 0;
        for (let i = 3; i < data.length; i += 4) {
          if (data[i] < 240) transparentCount++;
        }
        setHasTransparency(transparentCount > sw * sh * 0.02);
      }
    };
    img.src = url;

    clearAiCache();
    setFileName(baseName);
    setRawImageBytes(buffer);
    setImageBytes(buffer);
    setBgRemoved(false);
    setUsingEnhanced(false);
    setEnhancedBytes(null);
    setEnhancedUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setAiOutlineUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setAiOutlineUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setSvg(null);
    setRawOriginalUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
    setOriginalUrl(url);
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

  // Run local RealESRGAN_x4plus_anime_6B AI enhancement when Enhancer tab is active
  useEffect(() => {
    if (viewMode !== 'enhance' || !rawOriginalUrl || enhanceUpscale <= 1) {
      return;
    }

    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setIsEnhancing(true);
      setEnhanceProgress('Loading AI…');
      try {
        const res = await aiEnhanceImage(
          rawOriginalUrl,
          enhanceUpscale as 2 | 4,
          enhanceDeblur,
          (done, total) => {
            if (!controller.signal.aborted) {
              setEnhanceProgress(`AI ${done}/${total}`);
            }
          },
          controller.signal
        );
        if (controller.signal.aborted) {
          URL.revokeObjectURL(res.url);
          return;
        }
        setEnhancedUrl((prev) => {
          if (prev && prev !== originalUrl) URL.revokeObjectURL(prev);
          return res.url;
        });
        setEnhancedBytes(res.bytes);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (msg !== 'CANCELLED' && !controller.signal.aborted) {
          showToast(msg, true);
        }
      } finally {
        if (!controller.signal.aborted) {
          setIsEnhancing(false);
          setEnhanceProgress(null);
        }
      }
    }, 120);

    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [viewMode, rawOriginalUrl, originalUrl, enhanceUpscale, enhanceDeblur, showToast]);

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
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(svg);
      } else {
        const ta = document.createElement('textarea');
        ta.value = svg;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
      showToast('SVG copied to clipboard');
    } catch {
      showToast('Failed to copy SVG', true);
    }
  };

  const handleRemoveBackground = async () => {
    const baseUrl = usingEnhanced && enhancedUrl ? enhancedUrl : rawOriginalUrl;
    if (!baseUrl || isRemovingBg) return;
    setIsRemovingBg(true);
    try {
      const { bytes, url } = await removeEdgeBackground(baseUrl);
      setOriginalUrl((prev) => {
        if (prev && prev !== rawOriginalUrl && prev !== enhancedUrl) {
          URL.revokeObjectURL(prev);
        }
        return url;
      });
      setImageBytes(bytes);
      setBgRemoved(true);
      setCanvasBg('checker');
      showToast('Background removed');
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), true);
    } finally {
      setIsRemovingBg(false);
    }
  };

  const handleUndoBackground = () => {
    const baseBytes = usingEnhanced && enhancedBytes ? enhancedBytes : rawImageBytes;
    const baseUrl = usingEnhanced && enhancedUrl ? enhancedUrl : rawOriginalUrl;
    if (!baseBytes || !baseUrl) return;
    setOriginalUrl((prev) => {
      if (prev && prev !== rawOriginalUrl && prev !== enhancedUrl) {
        URL.revokeObjectURL(prev);
      }
      return baseUrl;
    });
    setImageBytes(baseBytes);
    setBgRemoved(false);
    showToast('Background restored');
  };

  const handleResetAll = () => {
    runCounter.current += 1;
    cancelActiveTrace();
    clearAiCache();
    setOriginalUrl((prev) => {
      if (prev && prev !== rawOriginalUrl && prev !== enhancedUrl) {
        URL.revokeObjectURL(prev);
      }
      return null;
    });
    setRawOriginalUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setEnhancedUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setAiOutlineUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setAiOutlineUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setFileName('vector');
    setShowEditor(false);
    setRawImageBytes(null);
    setImageBytes(null);
    setEnhancedBytes(null);
    setUsingEnhanced(false);
    setBgRemoved(false);
    setImageSize(null);
    setHasTransparency(null);
    setCanvasBg('checker');
    setSvg(null);
    setIsConverting(false);
    setDurationMs(null);
    setActivePreset(null);
    setOptions({ ...DEFAULT_OPTIONS });
    setViewMode('compare');
    showToast('Everything reset');
  };

  const handleExtractAiOutlines = async () => {
    const src = originalUrl ?? rawOriginalUrl;
    if (!src || isExtractingOutlines) return;
    setIsExtractingOutlines(true);
    try {
      const url = await extractAiOutlines(src);
      setAiOutlineUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return url;
      });
      showToast('AI outlines extracted');
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg !== 'CANCELLED') showToast(msg, true);
    } finally {
      setIsExtractingOutlines(false);
    }
  };

  const handleDownloadAiOutlines = () => {
    if (!aiOutlineUrl) return;
    const a = document.createElement('a');
    a.href = aiOutlineUrl;
    a.download = `${fileName}-outlines.png`;
    a.click();
  };

  const handleDownloadEnhanced = () => {
    if (!enhancedUrl) return;
    const a = document.createElement('a');
    a.href = enhancedUrl;
    a.download = 'Cloud SVG.png';
    a.click();
  };

  const handleRevertToOriginalImage = () => {
    if (!rawImageBytes || !rawOriginalUrl) return;
    cancelActiveTrace();
    runCounter.current += 1;
    setSvg(null);
    setUsingEnhanced(false);
    setBgRemoved(false);
    setOriginalUrl(rawOriginalUrl);
    setImageBytes(rawImageBytes);
    if (!autoConvert) {
      convert(rawImageBytes, options);
    }
    showToast('Switched back to original image');
  };

  const handleGenerateForEnhanced = () => {
    const hasEnhanced = enhanceUpscale > 1 && Boolean(enhancedBytes && enhancedUrl);
    const targetBytes = hasEnhanced ? enhancedBytes! : imageBytes;
    if (!targetBytes) return;
    cancelActiveTrace();
    runCounter.current += 1;
    setSvg(null);
    const nextOpts: VTracerOptions = {
      ...options,
      upscale: 1,
      deblur: 0,
      ...(hasEnhanced && options.mode !== 'pixel'
        ? {
            filterSpeckle: Math.max(
              options.filterSpeckle ?? 4,
              enhanceUpscale === 4 ? 8 : 6
            ),
            maxIterations: Math.max(options.maxIterations ?? 10, 16),
          }
        : {}),
    };
    const isSameBytes = targetBytes === imageBytes;
    if (hasEnhanced && enhancedBytes && enhancedUrl) {
      setUsingEnhanced(true);
      setBgRemoved(false);
      setOriginalUrl(enhancedUrl);
      setImageBytes(enhancedBytes);
    }
    setOptions(nextOpts);
    setViewMode('compare');
    if (!autoConvert || isSameBytes) {
      convert(targetBytes, nextOpts);
    }
  };

  const enhanceActive = enhanceUpscale > 1;
  const activeEnhancedUrl = enhanceActive ? enhancedUrl : null;
  const activeIsEnhancing = enhanceActive ? isEnhancing : false;
  const activeEnhanceProgress = enhanceActive ? enhanceProgress : null;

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

      {!originalUrl && !showEditor ? (
        <LandingPage
          onFileSelect={handleFile}
          onOpenEditor={() => setShowEditor(true)}
        />
      ) : (
        <>
          <header className="topbar">
        <button
          type="button"
          onClick={handleResetAll}
          className="brand brand-btn"
          title="Back to Home"
        >
          <div className="brand-mark">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src="/logo.svg"
              alt="cloudSVG"
              style={{ width: '100%', height: '100%', objectFit: 'contain' }}
            />
          </div>
          <div className="brand-name">cloudSVG</div>
        </button>

        <div className="top-actions">
          {usingEnhanced && (
            <div className="enhanced-active-pill">
              <span>You are using enhanced image</span>
              <button
                type="button"
                onClick={handleRevertToOriginalImage}
                className="enhanced-revert-btn"
                title="Switch back to original uploaded image"
              >
                Original
              </button>
            </div>
          )}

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
            onClick={() =>
              setViewMode(
                viewMode === 'ai' || viewMode === 'enhance'
                  ? 'compare'
                  : 'enhance'
              )
            }
            className="btn"
            style={
              viewMode === 'ai' || viewMode === 'enhance'
                ? { background: 'var(--yellow)' }
                : undefined
            }
          >
            AI
          </button>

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
            {copied ? 'Copied!' : 'Copy SVG'}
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
        {viewMode === 'ai' || viewMode === 'enhance' ? (
          <AiToolsPanel
            hasImage={Boolean(originalUrl)}
            activeTool={viewMode === 'enhance' ? 'enhance' : 'ai'}
            isExtractingOutlines={isExtractingOutlines}
            hasOutlineResult={Boolean(aiOutlineUrl)}
            onExtractOutlines={handleExtractAiOutlines}
            onDownloadOutlines={handleDownloadAiOutlines}
            onOpenEnhancer={() => {
              if (enhanceUpscale === 1) setEnhanceUpscale(2);
              setViewMode('enhance');
            }}
            onOpenOutlineView={() => setViewMode('ai')}
          />
        ) : (
          <PalettePanel
            options={options}
            onChange={handleOptionsChange}
            colorStats={svgInfo.colors}
            onReplaceColor={handleReplaceColor}
            canvasBg={canvasBg}
            onChangeCanvasBg={setCanvasBg}
            hasTransparency={hasTransparency}
            bgRemoved={bgRemoved}
            isRemovingBg={isRemovingBg}
            onRemoveBackground={handleRemoveBackground}
            onUndoBackground={handleUndoBackground}
          />
        )}

        <PreviewCanvas
          originalUrl={originalUrl}
          enhancerBeforeUrl={rawOriginalUrl}
          enhancedUrl={activeEnhancedUrl}
          aiOutlineUrl={aiOutlineUrl}
          isEnhancing={activeIsEnhancing}
          isExtractingOutlines={isExtractingOutlines}
          enhanceProgress={activeEnhanceProgress}
          enhanceUpscale={enhanceUpscale}
          enhanceDeblur={enhanceDeblur}
          onChangeEnhanceUpscale={setEnhanceUpscale}
          onChangeEnhanceDeblur={setEnhanceDeblur}
          onGenerateForEnhanced={handleGenerateForEnhanced}
          onDownloadEnhanced={handleDownloadEnhanced}
          onExtractAiOutlines={handleExtractAiOutlines}
          hasEnhanced={Boolean(activeEnhancedUrl)}
          imageSize={imageSize}
          svg={svg}
          mode={viewMode}
          fitMode={options.mode ?? 'spline'}
          highlightPixels={highlightPixels}
          onToggleHighlightPixels={() => setHighlightPixels((prev) => !prev)}
          seamFix={options.seamFix ?? true}
          onChangeSeamFix={(val) =>
            setOptions((prev) => ({ ...prev, seamFix: val }))
          }
          canvasBg={canvasBg}
          isConverting={isConverting}
          onFileSelect={handleFile}
          stats={stats}
          hasTransparency={hasTransparency}
          bgRemoved={bgRemoved}
          isRemovingBg={isRemovingBg}
          onRemoveBackground={handleRemoveBackground}
          onUndoBackground={handleUndoBackground}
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
        </>
      )}

      {toast && (
        <div className={`toast ${toast.isError ? 'error' : ''}`}>
          {toast.msg}
        </div>
      )}
    </>
  );
}
