
'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import AiToolsPanel, { ImageSizeMeta } from '@/components/AiToolsPanel';
import BulkUploadPanel, { BulkItem } from '@/components/BulkUploadPanel';
import ControlPanel from '@/components/ControlPanel';
import LandingPage from '@/components/LandingPage';
import PalettePanel, { CanvasBg } from '@/components/PalettePanel';
import PreviewCanvas, { ViewportMode } from '@/components/PreviewCanvas';
import {
  EnhanceJobState,
  clearAiCache,
  computeImageHash,
  enqueueBackgroundEnhance,
  getEnhanceJobState,
  renderEnhancedFromCache,
  subscribeEnhanceJobs,
} from '@/lib/aiEnhancer';
import { removeEdgeBackground } from '@/lib/background';
import {
  CornerKind,
  applyCornerRadiusToSvg,
  detectSvgCorners,
} from '@/lib/cornerDetector';
import {
  DEFAULT_OPTIONS,
  VISUAL_PRESETS,
  VTracerOptions,
  VisualPresetId,
  cancelActiveTrace,
  vectorizeBackgroundBytes,
  vectorizeBytes,
} from '@/lib/cloudsvg';
import { createZipBlob } from '@/lib/zip';

export interface ColorStat {
  color: string;
  count: number;
  weight: number;
}

interface HistorySnapshot {
  options: VTracerOptions;
  activePreset: VisualPresetId | null;
  svg: string | null;
  outlineSvg: string | null;
  canvasBg: CanvasBg;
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
  const [enhancedDimensions, setEnhancedDimensions] = useState<{
    width: number;
    height: number;
  } | null>(null);
  const [usingEnhanced, setUsingEnhanced] = useState<boolean>(false);
  const [activeImageHash, setActiveImageHash] = useState<string | null>(null);
  const enhanceJob = useSyncExternalStore<EnhanceJobState>(
    subscribeEnhanceJobs,
    () => getEnhanceJobState(activeImageHash),
    () => getEnhanceJobState(null)
  );
  const [enhanceUpscale, setEnhanceUpscale] = useState<1 | 2 | 4>(2);
  const [enhanceDeblur, setEnhanceDeblur] = useState<number>(0.2);
  const [imageSize, setImageSize] = useState<{
    width: number;
    height: number;
  } | null>(null);

  const [viewMode, setViewMode] = useState<ViewportMode>('compare');
  const [leftCollapsed, setLeftCollapsed] = useState<boolean>(false);
  const [rightCollapsed, setRightCollapsed] = useState<boolean>(false);
  const [showCorners, setShowCorners] = useState<boolean>(true);
  const [cornerFilter, setCornerFilter] = useState<'all' | CornerKind>('all');
  const [selectedCornerId, setSelectedCornerId] = useState<string | null>(null);
  const [cornerRadius, setCornerRadius] = useState<number>(4);
  const [showEditor, setShowEditor] = useState<boolean>(false);
  const [canvasBg, setCanvasBg] = useState<CanvasBg>('checker');
  const [hasTransparency, setHasTransparency] = useState<boolean | null>(null);
  const [highlightPixels, setHighlightPixels] = useState<boolean>(false);
  const [options, setOptions] = useState<VTracerOptions>(DEFAULT_OPTIONS);
  const [activePreset, setActivePreset] = useState<VisualPresetId | null>(null);
  const [autoConvert, setAutoConvert] = useState<boolean>(true);
  const [svg, setSvg] = useState<string | null>(null);
  const [outlineSvg, setOutlineSvg] = useState<string | null>(null);
  const [outlineIsNeural, setOutlineIsNeural] = useState<boolean>(false);
  const [isConverting, setIsConverting] = useState<boolean>(false);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [copied, setCopied] = useState<boolean>(false);
  const [undoStack, setUndoStack] = useState<HistorySnapshot[]>([]);
  const [bulkOpen, setBulkOpen] = useState<boolean>(false);
  const [bulkItems, setBulkItems] = useState<BulkItem[]>([]);
  const [toast, setToast] = useState<{ msg: string; isError?: boolean } | null>(
    null
  );

  const runCounter = useRef(0);
  const lastUndoPushRef = useRef<number>(0);
  const bulkInputRef = useRef<HTMLInputElement | null>(null);
  const bulkRunRef = useRef(0);

  const pushUndoSnapshot = useCallback(
    (coalesce = false) => {
      const now = performance.now();
      if (coalesce && now - lastUndoPushRef.current < 450) {
        return;
      }
      lastUndoPushRef.current = now;
      setUndoStack((prev) => {
        const snap: HistorySnapshot = {
          options: { ...options, palette: options.palette ? [...options.palette] : [] },
          activePreset,
          svg,
          outlineSvg,
          canvasBg,
        };
        const next = [...prev, snap];
        return next.length > 40 ? next.slice(next.length - 40) : next;
      });
    },
    [options, activePreset, svg, outlineSvg, canvasBg]
  );

  const handleUndo = useCallback(() => {
    setUndoStack((prev) => {
      if (prev.length === 0) return prev;
      const snap = prev[prev.length - 1];
      setOptions(snap.options);
      setActivePreset(snap.activePreset);
      setCanvasBg(snap.canvasBg);
      if (snap.svg !== null) setSvg(snap.svg);
      if (snap.outlineSvg !== null) setOutlineSvg(snap.outlineSvg);
      return prev.slice(0, -1);
    });
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'z') {
        const tag = (e.target as HTMLElement | null)?.tagName;
        const type = (e.target as HTMLInputElement | null)?.type;
        if (tag === 'TEXTAREA' || (tag === 'INPUT' && type !== 'range' && type !== 'checkbox')) {
          return;
        }
        if (undoStack.length > 0) {
          e.preventDefault();
          handleUndo();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [undoStack.length, handleUndo]);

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

    setFileName(baseName);
    setViewMode('compare');
    setActivePreset(null);
    setOptions({ ...DEFAULT_OPTIONS });
    setShowCorners(false);
    setSelectedCornerId(null);
    setOutlineSvg(null);
    setOutlineIsNeural(false);
    setUndoStack([]);
    setRawImageBytes(buffer);
    setImageBytes(buffer);
    setBgRemoved(false);
    setUsingEnhanced(false);
    setEnhancedBytes(null);
    setEnhancedDimensions(null);
    setEnhancedUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
    setSvg(null);
    setRawOriginalUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
    setOriginalUrl(url);

    // Immediately start background AI enhancement & session caching for this image
    computeImageHash(buffer)
      .then((hash) => {
        setActiveImageHash(hash);
        return enqueueBackgroundEnhance(hash, buffer);
      })
      .catch(() => {});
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
    setOutlineSvg(null);
    setOutlineIsNeural(false);
  }, [imageBytes]);

  // Pre-compute clean Outlines in a separate background worker AFTER the main
  // SVG is ready, so Compare/Vector rendering on upload is never cancelled.
  useEffect(() => {
    if (!imageBytes || !svg) return;
    const useNeural = Boolean(activeImageHash && enhanceJob.status === 'done');
    if (outlineSvg && (!useNeural || outlineIsNeural)) return;

    let cancelled = false;
    (async () => {
      try {
        let targetBytes = imageBytes;
        let is2x = false;
        if (useNeural && activeImageHash) {
          const enhanced = await renderEnhancedFromCache(activeImageHash, 2, 0.25);
          if (enhanced) {
            URL.revokeObjectURL(enhanced.url);
            targetBytes = enhanced.bytes;
            is2x = true;
          }
        }
        if (cancelled) return;
        const res = await vectorizeBackgroundBytes(targetBytes, {
          preset: 'bw',
          clustering: 'bw',
          mode: 'spline',
          filterSpeckle: is2x ? 6 : 3,
          cornerThreshold: 55,
          lengthThreshold: is2x ? 4.5 : 3.5,
          maxIterations: 16,
          spliceThreshold: 40,
          simplify: is2x ? 2.0 : 1.4,
          pathPrecision: 3,
          optimize: 1,
          hybrid: true,
          hybridMax: 165,
          binaryThreshold: 62,
          adaptiveWindow: is2x ? 35 : 19,
          adaptiveT: 15,
        });
        if (!cancelled) {
          setOutlineSvg(res);
          setOutlineIsNeural(is2x);
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (!cancelled && msg !== 'CANCELLED' && viewMode === 'outlines') {
          showToast(msg, true);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [imageBytes, svg, activeImageHash, enhanceJob.status, outlineSvg, outlineIsNeural, viewMode, showToast]);

  useEffect(() => {
    if (!imageBytes || !autoConvert) return;
    // Short 50ms debounce keeps slider drags smooth while feeling instant on clicks.
    const timer = setTimeout(() => {
      convert(imageBytes, options);
    }, 50);
    return () => clearTimeout(timer);
  }, [imageBytes, options, autoConvert, convert]);

  // Render 2x/4x preview from session cache as soon as background AI finishes or scale/deblur changes
  useEffect(() => {
    if (
      !activeImageHash ||
      enhanceJob.status !== 'done' ||
      enhanceUpscale <= 1
    ) {
      return;
    }

    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const res = await renderEnhancedFromCache(
          activeImageHash,
          enhanceUpscale as 2 | 4,
          enhanceDeblur
        );
        if (cancelled || !res) {
          if (res) URL.revokeObjectURL(res.url);
          return;
        }
        setEnhancedUrl((prev) => {
          if (prev && prev !== originalUrl) URL.revokeObjectURL(prev);
          return res.url;
        });
        setEnhancedBytes(res.bytes);
        setEnhancedDimensions({ width: res.width, height: res.height });
      } catch (err) {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : String(err);
          showToast(msg, true);
        }
      }
    }, 40);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [activeImageHash, enhanceJob.status, enhanceUpscale, enhanceDeblur, originalUrl, showToast]);

  const displayedSvg = viewMode === 'outlines' ? outlineSvg : svg;

  const svgInfo = useMemo(() => extractSvgInfo(displayedSvg), [displayedSvg]);
  const cornerSummary = useMemo(
    () => (viewMode === 'outlines' ? detectSvgCorners(displayedSvg) : undefined),
    [displayedSvg, viewMode]
  );

  const handleApplyCornerRadius = () => {
    const baseSvg = viewMode === 'outlines' ? outlineSvg : svg;
    if (!baseSvg || !cornerSummary || cornerSummary.corners.length === 0) return;
    const targets = selectedCornerId
      ? cornerSummary.corners.filter((c) => c.id === selectedCornerId)
      : cornerSummary.corners.filter(
          (c) => cornerFilter === 'all' || c.kind === cornerFilter
        );
    if (targets.length === 0) return;
    pushUndoSnapshot(false);
    const nextSvg = applyCornerRadiusToSvg(baseSvg, targets, cornerRadius);
    if (viewMode === 'outlines') {
      setOutlineSvg(nextSvg);
    } else {
      setSvg(nextSvg);
    }
    setSelectedCornerId(null);
    showToast('SVG updated with new corner radius');
  };

  const stats = useMemo(() => {
    if (!svg) return null;
    const kb = (new Blob([svg]).size / 1024).toFixed(1);
    return { paths: svgInfo.pathCount, kb, durationMs };
  }, [svg, svgInfo.pathCount, durationMs]);

  const handleSelectPreset = (id: VisualPresetId) => {
    const found = VISUAL_PRESETS.find((p) => p.id === id);
    if (!found) return;
    pushUndoSnapshot(false);
    setActivePreset(id);
    setOptions({ ...DEFAULT_OPTIONS, ...found.options });
  };

  const handleOptionsChange = (next: VTracerOptions) => {
    pushUndoSnapshot(true);
    setActivePreset(null);
    setOptions(next);
  };

  const handleReplaceColor = (oldColor: string, newColor: string) => {
    if (!svg) return;
    pushUndoSnapshot(false);
    const escaped = oldColor.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const updated = svg.replace(
      new RegExp(`fill="${escaped}"`, 'gi'),
      `fill="${newColor}"`
    );
    setSvg(updated);
  };

  const handleCanvasBgChange = (nextBg: CanvasBg) => {
    if (nextBg === canvasBg) return;
    pushUndoSnapshot(false);
    setCanvasBg(nextBg);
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
    setFileName('vector');
    setUndoStack([]);
    setShowEditor(false);
    setRawImageBytes(null);
    setImageBytes(null);
    setActiveImageHash(null);
    setEnhancedBytes(null);
    setEnhancedDimensions(null);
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

  const handleBulkFiles = useCallback(
    async (fileList: FileList | null) => {
      if (!fileList || fileList.length === 0) return;
      const files = Array.from(fileList).filter((f) =>
        f.type.startsWith('image/')
      );
      if (files.length === 0) {
        showToast('Please select image files for Bulk Upload', true);
        return;
      }

      const runId = ++bulkRunRef.current;
      const initial: BulkItem[] = files.map((file, idx) => ({
        id: `${runId}-${idx}-${file.name}`,
        name: file.name.replace(/\.[^.]+$/, '') || `image-${idx + 1}`,
        status: 'queued',
        svg: null,
      }));

      setBulkItems((prev) =>
        bulkOpen && prev.length > 0 ? [...prev, ...initial] : initial
      );
      setBulkOpen(true);

      for (let i = 0; i < files.length; i++) {
        if (bulkRunRef.current !== runId) return;
        const itemId = initial[i].id;
        setBulkItems((prev) =>
          prev.map((it) =>
            it.id === itemId ? { ...it, status: 'converting' } : it
          )
        );
        try {
          const buf = new Uint8Array(await files[i].arrayBuffer());
          const svgOut = await vectorizeBackgroundBytes(buf, DEFAULT_OPTIONS);
          if (bulkRunRef.current !== runId) return;
          const pathCount = (svgOut.match(/<(path|rect|circle|ellipse|polygon|polyline)\b/g) || []).length;
          setBulkItems((prev) =>
            prev.map((it) =>
              it.id === itemId
                ? { ...it, status: 'done', svg: svgOut, pathCount }
                : it
            )
          );
          // Small yield so cards visibly populate one by one
          await new Promise((r) => setTimeout(r, 60));
        } catch (err) {
          if (bulkRunRef.current !== runId) return;
          const msg = err instanceof Error ? err.message : String(err);
          setBulkItems((prev) =>
            prev.map((it) =>
              it.id === itemId ? { ...it, status: 'error', error: msg } : it
            )
          );
        }
      }
    },
    [bulkOpen, showToast]
  );

  const handleBulkDownloadAll = useCallback(() => {
    const ready = bulkItems.filter((it) => it.status === 'done' && it.svg);
    if (ready.length === 0) return;

    const usedNames = new Map<string, number>();
    const entries = ready.map((it) => {
      const base = it.name || 'vector';
      const count = usedNames.get(base) ?? 0;
      usedNames.set(base, count + 1);
      const fileName = count === 0 ? `${base}.svg` : `${base}-${count + 1}.svg`;
      return { name: fileName, content: it.svg! };
    });

    const zipBlob = createZipBlob(entries);
    const url = URL.createObjectURL(zipBlob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'cloudsvg-bulk.zip';
    a.click();
    URL.revokeObjectURL(url);
  }, [bulkItems]);

  const handleCloseBulk = useCallback(() => {
    bulkRunRef.current += 1;
    setBulkOpen(false);
    setBulkItems([]);
  }, []);

  const enhanceActive = enhanceUpscale > 1;
  const activeEnhancedUrl = enhanceActive ? enhancedUrl : null;
  const isEnhancingNow =
    enhanceJob.status === 'queued' || enhanceJob.status === 'enhancing';
  const activeIsEnhancing = enhanceActive ? isEnhancingNow : false;
  const activeEnhanceProgressPct = enhanceActive ? enhanceJob.progress : 0;
  const isAlreadyEnhanced = enhanceJob.status === 'done' && Boolean(activeEnhancedUrl);

  const formatByteSize = (len: number) =>
    len >= 1024 * 1024
      ? `${(len / (1024 * 1024)).toFixed(2)} MB`
      : `${(len / 1024).toFixed(1)} KB`;

  const beforeSizeInfo: ImageSizeMeta | null =
    rawImageBytes && imageSize
      ? {
          width: imageSize.width,
          height: imageSize.height,
          sizeText: formatByteSize(rawImageBytes.length),
        }
      : null;

  const afterSizeInfo: ImageSizeMeta | null =
    enhanceActive && enhancedBytes && enhancedDimensions
      ? {
          width: enhancedDimensions.width,
          height: enhancedDimensions.height,
          sizeText: formatByteSize(enhancedBytes.length),
        }
      : null;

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
              setViewMode(viewMode === 'enhance' ? 'compare' : 'enhance')
            }
            className="btn"
            style={
              viewMode === 'enhance'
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
            onClick={() => bulkInputRef.current?.click()}
            className="btn ghost"
            title="Upload multiple images and convert to SVGs in bulk"
          >
            Bulk Upload
          </button>

          <button
            type="button"
            disabled={undoStack.length === 0}
            onClick={handleUndo}
            className="btn ghost"
            title="Undo last palette or tool change (Cmd/Ctrl + Z)"
          >
            Undo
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

      <main
        className={`layout ${leftCollapsed ? 'left-collapsed' : ''} ${
          rightCollapsed ? 'right-collapsed' : ''
        }`}
      >
        {viewMode === 'enhance' ? (
          <AiToolsPanel
            hasImage={Boolean(originalUrl)}
            isEnhancing={activeIsEnhancing}
            isAlreadyEnhanced={isAlreadyEnhanced}
            enhanceProgressPct={activeEnhanceProgressPct}
            enhanceUpscale={enhanceUpscale}
            beforeSize={beforeSizeInfo}
            afterSize={afterSizeInfo}
            onOpenEnhancer={() => {
              if (enhanceUpscale === 1) setEnhanceUpscale(2);
              setViewMode('enhance');
            }}
            onToggleCollapse={() => setLeftCollapsed((prev) => !prev)}
          />
        ) : (
          <PalettePanel
            options={options}
            onChange={handleOptionsChange}
            colorStats={svgInfo.colors}
            onReplaceColor={handleReplaceColor}
            canvasBg={canvasBg}
            onChangeCanvasBg={handleCanvasBgChange}
            hasTransparency={hasTransparency}
            bgRemoved={bgRemoved}
            isRemovingBg={isRemovingBg}
            onRemoveBackground={handleRemoveBackground}
            onUndoBackground={handleUndoBackground}
            onToggleCollapse={() => setLeftCollapsed((prev) => !prev)}
            isOutlinesMode={viewMode === 'outlines'}
            cornerSummary={cornerSummary}
            cornerFilter={cornerFilter}
            onChangeCornerFilter={setCornerFilter}
            selectedCornerId={selectedCornerId}
            onSelectCorner={setSelectedCornerId}
            cornerRadius={cornerRadius}
            onChangeCornerRadius={setCornerRadius}
            onApplyCornerRadius={handleApplyCornerRadius}
          />
        )}

        <PreviewCanvas
          originalUrl={originalUrl}
          enhancerBeforeUrl={rawOriginalUrl}
          enhancedUrl={activeEnhancedUrl}
          isEnhancing={activeIsEnhancing}
          enhanceProgressPct={activeEnhanceProgressPct}
          enhanceUpscale={enhanceUpscale}
          enhanceDeblur={enhanceDeblur}
          onChangeEnhanceUpscale={setEnhanceUpscale}
          onChangeEnhanceDeblur={setEnhanceDeblur}
          onGenerateForEnhanced={handleGenerateForEnhanced}
          onDownloadEnhanced={handleDownloadEnhanced}
          hasEnhanced={Boolean(activeEnhancedUrl)}
          imageSize={imageSize}
          svg={displayedSvg}
          mode={viewMode}
          fitMode={options.mode ?? 'spline'}
          highlightPixels={highlightPixels}
          onToggleHighlightPixels={() => setHighlightPixels((prev) => !prev)}
          seamFix={options.seamFix ?? true}
          onChangeSeamFix={(val) => {
            pushUndoSnapshot(false);
            setOptions((prev) => ({ ...prev, seamFix: val }));
          }}
          canvasBg={canvasBg}
          isConverting={isConverting}
          onFileSelect={handleFile}
          stats={stats}
          hasTransparency={hasTransparency}
          bgRemoved={bgRemoved}
          isRemovingBg={isRemovingBg}
          onRemoveBackground={handleRemoveBackground}
          onUndoBackground={handleUndoBackground}
          leftCollapsed={leftCollapsed}
          rightCollapsed={rightCollapsed}
          onToggleLeftCollapse={() => setLeftCollapsed((prev) => !prev)}
          onToggleRightCollapse={() => setRightCollapsed((prev) => !prev)}
          showCorners={showCorners}
          onToggleCorners={() => setShowCorners((prev) => !prev)}
          cornerSummary={cornerSummary}
          cornerFilter={cornerFilter}
          selectedCornerId={selectedCornerId}
          onSelectCorner={setSelectedCornerId}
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
              onToggleCollapse={() => setRightCollapsed((prev) => !prev)}
            />
          </main>
        </>
      )}

      <input
        ref={bulkInputRef}
        type="file"
        accept="image/*"
        multiple
        style={{ display: 'none' }}
        onChange={(e) => {
          handleBulkFiles(e.target.files);
          e.target.value = '';
        }}
      />

      {bulkOpen && (
        <BulkUploadPanel
          items={bulkItems}
          onAddMore={() => bulkInputRef.current?.click()}
          onDownloadAll={handleBulkDownloadAll}
          onClose={handleCloseBulk}
        />
      )}

      {toast && (
        <div className={`toast ${toast.isError ? 'error' : ''}`}>
          {toast.msg}
        </div>
      )}
    </>
  );
}
