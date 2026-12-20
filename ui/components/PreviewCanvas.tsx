'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { FitMode } from '@/lib/cloudsvg';
import { CornerKind, CornerSummary } from '@/lib/cornerDetector';

export type ViewportMode = 'compare' | 'vector' | 'outlines' | 'enhance';

interface PreviewCanvasProps {
  originalUrl: string | null;
  enhancerBeforeUrl?: string | null;
  enhancedUrl: string | null;
  isEnhancing: boolean;
  enhanceProgressPct?: number;
  enhanceUpscale: 1 | 2 | 4;
  enhanceDeblur: number;
  onChangeEnhanceUpscale: (val: 1 | 2 | 4) => void;
  onChangeEnhanceDeblur: (val: number) => void;
  onGenerateForEnhanced: () => void;
  onDownloadEnhanced: () => void;
  hasEnhanced: boolean;
  imageSize: { width: number; height: number } | null;
  svg: string | null;
  mode: ViewportMode;
  fitMode: FitMode;
  highlightPixels: boolean;
  onToggleHighlightPixels: () => void;
  seamFix: boolean;
  onChangeSeamFix: (val: boolean) => void;
  canvasBg: 'checker' | 'light' | 'dark';
  isConverting: boolean;
  onFileSelect: (file: File) => void;
  stats: { paths: number; kb: string; durationMs: number | null } | null;
  hasTransparency: boolean | null;
  bgRemoved: boolean;
  isRemovingBg: boolean;
  onRemoveBackground: () => void;
  onUndoBackground: () => void;
  leftCollapsed?: boolean;
  rightCollapsed?: boolean;
  onToggleLeftCollapse?: () => void;
  onToggleRightCollapse?: () => void;
  showCorners?: boolean;
  onToggleCorners?: () => void;
  cornerSummary?: CornerSummary;
  cornerFilter?: 'all' | CornerKind;
  selectedCornerId?: string | null;
  onSelectCorner?: (id: string | null) => void;
}

export default function PreviewCanvas({
  originalUrl,
  enhancerBeforeUrl,
  enhancedUrl,
  isEnhancing,
  enhanceProgressPct = 0,
  enhanceUpscale,
  enhanceDeblur,
  onChangeEnhanceUpscale,
  onChangeEnhanceDeblur,
  onGenerateForEnhanced,
  onDownloadEnhanced,
  hasEnhanced,
  imageSize,
  svg,
  mode,
  fitMode,
  highlightPixels,
  onToggleHighlightPixels,
  seamFix,
  onChangeSeamFix,
  canvasBg,
  isConverting,
  onFileSelect,
  stats,
  hasTransparency,
  bgRemoved,
  isRemovingBg,
  onRemoveBackground,
  onUndoBackground,
  leftCollapsed = false,
  rightCollapsed = false,
  onToggleLeftCollapse,
  onToggleRightCollapse,
  showCorners = true,
  onToggleCorners,
  cornerSummary,
  cornerFilter = 'all',
  selectedCornerId = null,
  onSelectCorner,
}: PreviewCanvasProps) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const svgLayerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [split, setSplit] = useState(50);
  const [showOutlines, setShowOutlines] = useState(true);
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDraggingStage, setIsDraggingStage] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [streamProgress, setStreamProgress] = useState<{
    shown: number;
    total: number;
  } | null>(null);

  const isDraggingStageRef = useRef(false);
  const isDraggingDividerRef = useRef(false);
  const splitRef = useRef(50);
  const dragStart = useRef({ x: 0, y: 0, ox: 0, oy: 0 });

  const stageW = imageSize?.width ?? 600;
  const stageH = imageSize?.height ?? 600;

  const fitView = useCallback(() => {
    const vp = viewportRef.current;
    if (!vp || !imageSize) return;
    const rect = vp.getBoundingClientRect();
    const pad = 48;
    const s = Math.min(
      (rect.width - pad) / imageSize.width,
      (rect.height - pad) / imageSize.height,
      2
    );
    const clamped = Math.max(0.1, s);
    setScale(clamped);
    setOffset({
      x: (rect.width - imageSize.width * clamped) / 2,
      y: (rect.height - imageSize.height * clamped) / 2,
    });
  }, [imageSize]);

  useEffect(() => {
    fitView();
  }, [fitView, leftCollapsed, rightCollapsed]);

  useEffect(() => {
    const vp = viewportRef.current;
    if (!vp) return;
    let lastW = vp.clientWidth;
    let lastH = vp.clientHeight;
    const ro = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const { width, height } = entry.contentRect;
      if (Math.abs(width - lastW) > 1 || Math.abs(height - lastH) > 1) {
        lastW = width;
        lastH = height;
        fitView();
      }
    });
    ro.observe(vp);
    return () => ro.disconnect();
  }, [fitView]);

  // Progressive fast path-by-path SVG rendering so layers appear drawing live.
  useEffect(() => {
    const container = svgLayerRef.current;
    if (!container) return;

    if (!svg) {
      container.innerHTML = '';
      return;
    }

    const parser = new DOMParser();
    const doc = parser.parseFromString(svg, 'image/svg+xml');
    const parsedSvg = doc.querySelector('svg');
    if (!parsedSvg) {
      container.innerHTML = '';
      return;
    }

    if (!parsedSvg.hasAttribute('viewBox')) {
      const svgW = parseFloat(parsedSvg.getAttribute('width') ?? '') || stageW;
      const svgH = parseFloat(parsedSvg.getAttribute('height') ?? '') || stageH;
      parsedSvg.setAttribute('viewBox', `0 0 ${svgW} ${svgH}`);
    }

    const children = Array.from(parsedSvg.children);
    const total = children.length;

    // Detach children before mounting so we can stream them in fast batches.
    parsedSvg.innerHTML = '';
    container.innerHTML = '';
    container.appendChild(document.importNode(parsedSvg, false));
    const liveSvg = container.firstElementChild as SVGSVGElement | null;
    if (!liveSvg) return;

    if (total === 0) {
      return;
    }

    // Stream paths layer-by-layer over ~750ms so each layer's build-up is clearly visible.
    const smallCount = total <= 45;
    const batchSize = smallCount ? 1 : Math.max(1, Math.ceil(total / 42));
    const stepDelayMs = smallCount
      ? Math.min(45, Math.max(18, Math.floor(800 / total)))
      : 0;

    let index = 0;
    let rafId = 0;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    const step = () => {
      if (cancelled) return;
      const frag = document.createDocumentFragment();
      const end = Math.min(index + batchSize, total);
      for (let i = index; i < end; i++) {
        frag.appendChild(document.importNode(children[i], true));
      }
      liveSvg.appendChild(frag);
      index = end;

      if (index < total) {
        setStreamProgress({ shown: index, total });
        if (stepDelayMs > 0) {
          timerId = setTimeout(() => {
            rafId = requestAnimationFrame(step);
          }, stepDelayMs);
        } else {
          rafId = requestAnimationFrame(step);
        }
      } else {
        setStreamProgress(null);
      }
    };

    rafId = requestAnimationFrame(step);
    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
      if (timerId !== null) clearTimeout(timerId);
    };
  }, [svg, stageW, stageH]);

  const zoomBy = (factor: number) => {
    const vp = viewportRef.current;
    if (!vp || !originalUrl) return;
    const rect = vp.getBoundingClientRect();
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    const nextScale = Math.min(200, Math.max(0.05, scale * factor));
    const ratio = nextScale / scale;
    setOffset({
      x: cx - (cx - offset.x) * ratio,
      y: cy - (cy - offset.y) * ratio,
    });
    setScale(nextScale);
  };

  const handleWheel = (e: React.WheelEvent) => {
    if (!originalUrl) return;
    e.preventDefault();
    const vp = viewportRef.current;
    if (!vp) return;
    const rect = vp.getBoundingClientRect();
    const cx = e.clientX - rect.left;
    const cy = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    const nextScale = Math.min(200, Math.max(0.05, scale * factor));
    const ratio = nextScale / scale;
    setOffset({
      x: cx - (cx - offset.x) * ratio,
      y: cy - (cy - offset.y) * ratio,
    });
    setScale(nextScale);
  };

  const handleStagePointerDown = (e: React.PointerEvent) => {
    if (!originalUrl || isDraggingDividerRef.current) return;
    isDraggingStageRef.current = true;
    setIsDraggingStage(true);
    dragStart.current = {
      x: e.clientX,
      y: e.clientY,
      ox: offset.x,
      oy: offset.y,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };

  const handleStagePointerMove = (e: React.PointerEvent) => {
    if (isDraggingDividerRef.current && viewportRef.current) {
      const rect = viewportRef.current.getBoundingClientRect();
      const stageLeft = rect.left + offset.x;
      const stageWidth = stageW * scale;
      const pct = Math.max(
        0,
        Math.min(100, ((e.clientX - stageLeft) / stageWidth) * 100)
      );
      splitRef.current = pct;
      // Update CSS custom property directly to avoid React re-renders during drag
      viewportRef.current.style.setProperty('--split', `${pct}%`);
      return;
    }
    if (!isDraggingStageRef.current) return;
    setOffset({
      x: dragStart.current.ox + (e.clientX - dragStart.current.x),
      y: dragStart.current.oy + (e.clientY - dragStart.current.y),
    });
  };

  const handleStagePointerUp = () => {
    if (isDraggingDividerRef.current) {
      isDraggingDividerRef.current = false;
      setSplit(splitRef.current);
    }
    isDraggingStageRef.current = false;
    setIsDraggingStage(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) onFileSelect(file);
  };

  const modeLabel =
    mode === 'compare'
      ? 'Compare'
      : mode === 'vector'
        ? 'Vector'
        : mode === 'enhance'
          ? 'Before / After'
          : 'Outlines';

  const activeStreamProgress = svg ? streamProgress : null;

  return (
    <section className="workspace">
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/bmp,image/webp"
        style={{ display: 'none' }}
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) onFileSelect(file);
          e.target.value = '';
        }}
      />

      {/* Main Viewport */}
      <div
        ref={viewportRef}
        className={`viewport ${isDraggingStage ? 'dragging' : ''}`}
        data-mode={mode}
        data-bg={canvasBg}
        style={
          {
            '--split': `${split}%`,
            '--knob-size': `${Math.round(
              Math.min(36, Math.max(12, Math.min(stageW * scale, stageH * scale) * 0.14))
            )}px`,
          } as React.CSSProperties
        }
        onWheel={handleWheel}
        onPointerDown={handleStagePointerDown}
        onPointerMove={handleStagePointerMove}
        onPointerUp={handleStagePointerUp}
        onPointerCancel={handleStagePointerUp}
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragOver(true);
        }}
        onDragLeave={() => setIsDragOver(false)}
        onDrop={handleDrop}
      >
        <div className="viewport-topbar" onPointerDown={(e) => e.stopPropagation()}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {leftCollapsed && onToggleLeftCollapse && (
              <button
                type="button"
                onClick={onToggleLeftCollapse}
                className="panel-expand-pill"
                title="Show left panel"
                aria-label="Show left panel"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="13 17 18 12 13 7" />
                  <polyline points="6 17 11 12 6 7" />
                </svg>
                <span>Left Panel</span>
              </button>
            )}
            {mode !== 'enhance' && (
              <div className="mode-badge">
                {modeLabel}
                {stats && !isConverting && !activeStreamProgress
                  ? ` • ${stats.paths} paths • ${stats.kb} KB`
                  : ''}
              </div>
            )}
            {/* Left-aligned Upscale & Deblur Pill in Enhancer Mode */}
            {mode === 'enhance' && originalUrl && (
              <div className="enhancer-center-pill">
                <div className="segmented mini-pill">
                  {([1, 2, 4] as const).map((scaleVal) => (
                    <button
                      key={scaleVal}
                      type="button"
                      className={enhanceUpscale === scaleVal ? 'active' : ''}
                      onClick={() => onChangeEnhanceUpscale(scaleVal)}
                    >
                      {scaleVal === 1 ? 'Off' : `${scaleVal}x`}
                    </button>
                  ))}
                </div>
                <label className="enhancer-deblur-wrap" title="Deblur / Sharpen">
                  <span>Deblur</span>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={5}
                    value={Math.round(enhanceDeblur * 100)}
                    onChange={(e) =>
                      onChangeEnhanceDeblur(Number(e.target.value) / 100)
                    }
                  />
                </label>
                {isEnhancing && (
                  <div
                    className="ai-progress-track"
                    title="Enhancing in background"
                    aria-label="Enhancing progress"
                  >
                    <div
                      className="ai-progress-fill"
                      style={{ width: `${Math.max(8, enhanceProgressPct)}%` }}
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {(isConverting || activeStreamProgress) && mode !== 'enhance' ? (
              <div className="analyzing-pill">
                <span className="analyzing-spinner" />
                <span>
                  {isConverting
                    ? 'Analyzing & tracing…'
                    : `Drawing paths ${activeStreamProgress?.shown} / ${activeStreamProgress?.total}`}
                </span>
              </div>
            ) : mode === 'enhance' && originalUrl ? (
              <div className="bg-action-wrap">
                <button
                  type="button"
                  disabled={isEnhancing || !hasEnhanced}
                  onClick={onDownloadEnhanced}
                  className="bg-action-pill"
                  style={{ cursor: isEnhancing || !hasEnhanced ? 'not-allowed' : 'pointer', background: 'var(--mint)' }}
                >
                  Download
                </button>
                <button
                  type="button"
                  disabled={isEnhancing || isConverting}
                  onClick={onGenerateForEnhanced}
                  className="bg-action-pill action"
                >
                  {isEnhancing ? 'Enhancing…' : 'Use this as SVG'}
                </button>
              </div>
            ) : originalUrl && hasTransparency !== null ? (
              <div className="bg-action-wrap">
                {mode === 'outlines' && svg && (
                  <button
                    type="button"
                    onClick={() => setShowOutlines((prev) => !prev)}
                    className={`bg-action-pill ${showOutlines ? 'removed' : ''}`}
                    style={{
                      cursor: 'pointer',
                      background: showOutlines ? 'var(--yellow)' : '#fff',
                      color: 'var(--ink)',
                    }}
                    title={showOutlines ? 'Hide outlines on canvas' : 'Show outlines on canvas'}
                  >
                    {showOutlines ? 'Hide Outlines' : 'Show Outlines'}
                  </button>
                )}
                {mode === 'outlines' && svg && onToggleCorners && (
                  <button
                    type="button"
                    onClick={onToggleCorners}
                    className={`bg-action-pill ${showCorners ? 'removed' : ''}`}
                    style={{
                      cursor: 'pointer',
                      background: showCorners ? 'var(--yellow)' : '#fff',
                      color: 'var(--ink)',
                    }}
                    title={showCorners ? 'Hide corners on canvas' : 'Show corners on canvas'}
                  >
                    {showCorners ? 'Hide Corners' : 'Show Corners'}
                  </button>
                )}
                {fitMode === 'pixel' && svg && (
                  <>
                    <div className="segmented mini-pill">
                      <button
                        type="button"
                        className={seamFix ? 'active' : ''}
                        onClick={() => onChangeSeamFix(true)}
                        title="Fill sub-pixel hairline gaps seamlessly"
                      >
                        Seamless
                      </button>
                      <button
                        type="button"
                        className={!seamFix ? 'active' : ''}
                        onClick={() => onChangeSeamFix(false)}
                        title="Normal raw pixel paths"
                      >
                        Raw
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={onToggleHighlightPixels}
                      className={`bg-action-pill ${highlightPixels ? 'removed' : ''}`}
                      style={{ cursor: 'pointer' }}
                    >
                      {highlightPixels ? 'Unhighlight Pixels' : 'Highlight Pixels'}
                    </button>
                  </>
                )}
                {bgRemoved ? (
                  <div className="bg-action-pill removed">
                    <span>BG Removed</span>
                    <button
                      type="button"
                      onClick={onUndoBackground}
                      className="bg-pill-btn"
                    >
                      Undo
                    </button>
                  </div>
                ) : hasTransparency ? (
                  <div className="bg-action-pill muted">
                    <span>No Background Available</span>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={isRemovingBg}
                    onClick={onRemoveBackground}
                    className="bg-action-pill action"
                  >
                    {isRemovingBg ? 'Removing BG…' : 'Remove Background'}
                  </button>
                )}
              </div>
            ) : null}
            {rightCollapsed && onToggleRightCollapse && (
              <button
                type="button"
                onClick={onToggleRightCollapse}
                className="panel-expand-pill"
                title="Show right panel"
                aria-label="Show right panel"
              >
                <span>Right Panel</span>
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="11 17 6 12 11 7" />
                  <polyline points="18 17 13 12 18 7" />
                </svg>
              </button>
            )}
          </div>
        </div>

        <div className="zoom-readout">{Math.round(scale * 100)}%</div>

        {originalUrl && (
          <div
            className="floating-tools"
            onPointerDown={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              className="tool-btn"
              title="Zoom In"
              onClick={() => zoomBy(1.25)}
            >
              +
            </button>
            <button
              type="button"
              className="tool-btn"
              title="Zoom Out"
              onClick={() => zoomBy(0.8)}
            >
              −
            </button>
            <button
              type="button"
              className="tool-btn"
              title="Fit to View"
              onClick={fitView}
            >
              ⛶
            </button>
          </div>
        )}

        {originalUrl && (
          <div
            className="stage"
            style={{
              width: `${stageW * scale}px`,
              height: `${stageH * scale}px`,
              transform: `translate(${offset.x}px, ${offset.y}px)`,
            }}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              className="source-img"
              src={
                mode === 'enhance' && enhancerBeforeUrl
                  ? enhancerBeforeUrl
                  : originalUrl
              }
              alt="Original"
            />
            {mode === 'enhance' && (
              /* eslint-disable-next-line @next/next/no-img-element */
              <img
                className="enhanced-img source-img"
                src={enhancedUrl ?? originalUrl}
                alt="Enhanced"
              />
            )}
            <div
              ref={svgLayerRef}
              className={`svg-layer ${
                fitMode === 'pixel' && !highlightPixels ? 'crisp' : ''
              } ${fitMode === 'pixel' && highlightPixels ? 'highlight-pixels' : ''}`}
              style={
                mode === 'outlines' && !showOutlines
                  ? { display: 'none' }
                  : undefined
              }
            />
            {mode === 'outlines' &&
              showCorners &&
              cornerSummary &&
              cornerSummary.corners.length > 0 && (
                <svg
                  className="corner-overlay"
                  viewBox={`${cornerSummary.viewBox.minX} ${cornerSummary.viewBox.minY} ${cornerSummary.viewBox.width} ${cornerSummary.viewBox.height}`}
                  preserveAspectRatio="none"
                >
                  {cornerSummary.corners.map((c) => {
                    const matchesFilter =
                      cornerFilter === 'all' || c.kind === cornerFilter;
                    const isSelected = selectedCornerId === c.id;
                    const isActive = selectedCornerId
                      ? isSelected
                      : matchesFilter;
                    const color =
                      c.kind === 'sharp'
                        ? '#f43f5e'
                        : c.kind === 'right'
                          ? '#f59e0b'
                          : c.kind === 'tight'
                            ? '#8b5cf6'
                            : '#2563eb';
                    const sz = isSelected
                      ? Math.max(5.5, 8 / Math.sqrt(scale))
                      : Math.max(3.5, 5.2 / Math.sqrt(scale));
                    const strokeW = Math.max(1.2, 2.2 / Math.sqrt(scale));

                    return (
                      <g
                        key={c.id}
                        className={`corner-marker ${isActive ? 'active' : 'dimmed'}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectCorner?.(isSelected ? null : c.id);
                        }}
                      >
                        <title>
                          {c.kind === 'right'
                            ? '90° Angle'
                            : c.kind === 'sharp'
                              ? `Pointed (${c.angleDeg}°)`
                              : c.kind === 'tight'
                                ? `Tight Curve (R ${c.radiusPx}px)`
                                : `Wide Curve (R ${c.radiusPx}px)`}
                        </title>
                        <circle
                          cx={c.x}
                          cy={c.y}
                          r={sz * 1.45}
                          fill="transparent"
                        />
                        {isSelected && (
                          <circle
                            cx={c.x}
                            cy={c.y}
                            r={sz * 1.65}
                            fill="rgba(248, 223, 136, 0.35)"
                            stroke="#101828"
                            strokeWidth={strokeW * 0.9}
                          />
                        )}
                        {c.kind === 'right' ? (
                          /* L-shape for 90° right-angle */
                          <>
                            <polyline
                              points={`${c.x - sz * 0.7},${c.y - sz * 0.9} ${c.x - sz * 0.7},${c.y + sz * 0.7} ${c.x + sz * 0.9},${c.y + sz * 0.7}`}
                              fill="none"
                              stroke="#101828"
                              strokeWidth={strokeW * 1.8}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                            <polyline
                              points={`${c.x - sz * 0.7},${c.y - sz * 0.9} ${c.x - sz * 0.7},${c.y + sz * 0.7} ${c.x + sz * 0.9},${c.y + sz * 0.7}`}
                              fill="none"
                              stroke={color}
                              strokeWidth={strokeW}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </>
                        ) : c.kind === 'sharp' ? (
                          /* V-shape for pointed corners */
                          <>
                            <polyline
                              points={`${c.x - sz * 0.85},${c.y - sz * 0.65} ${c.x},${c.y + sz * 0.85} ${c.x + sz * 0.85},${c.y - sz * 0.65}`}
                              fill="none"
                              stroke="#101828"
                              strokeWidth={strokeW * 1.8}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                            <polyline
                              points={`${c.x - sz * 0.85},${c.y - sz * 0.65} ${c.x},${c.y + sz * 0.85} ${c.x + sz * 0.85},${c.y - sz * 0.65}`}
                              fill="none"
                              stroke={color}
                              strokeWidth={strokeW}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </>
                        ) : c.kind === 'tight' ? (
                          /* C-arc for tight curved corners */
                          <>
                            <path
                              d={`M ${c.x + sz * 0.65} ${c.y - sz * 0.75} C ${c.x - sz * 0.75} ${c.y - sz * 0.75} ${c.x - sz * 0.75} ${c.y + sz * 0.75} ${c.x + sz * 0.65} ${c.y + sz * 0.75}`}
                              fill="none"
                              stroke="#101828"
                              strokeWidth={strokeW * 1.8}
                              strokeLinecap="round"
                            />
                            <path
                              d={`M ${c.x + sz * 0.65} ${c.y - sz * 0.75} C ${c.x - sz * 0.75} ${c.y - sz * 0.75} ${c.x - sz * 0.75} ${c.y + sz * 0.75} ${c.x + sz * 0.65} ${c.y + sz * 0.75}`}
                              fill="none"
                              stroke={color}
                              strokeWidth={strokeW}
                              strokeLinecap="round"
                            />
                          </>
                        ) : (
                          /* Wide U-arc for smooth wide curves */
                          <>
                            <path
                              d={`M ${c.x - sz * 0.9} ${c.y + sz * 0.55} Q ${c.x} ${c.y - sz * 0.95} ${c.x + sz * 0.9} ${c.y + sz * 0.55}`}
                              fill="none"
                              stroke="#101828"
                              strokeWidth={strokeW * 1.8}
                              strokeLinecap="round"
                            />
                            <path
                              d={`M ${c.x - sz * 0.9} ${c.y + sz * 0.55} Q ${c.x} ${c.y - sz * 0.95} ${c.x + sz * 0.9} ${c.y + sz * 0.55}`}
                              fill="none"
                              stroke={color}
                              strokeWidth={strokeW}
                              strokeLinecap="round"
                            />
                          </>
                        )}
                      </g>
                    );
                  })}
                </svg>
              )}
            <div
              className="compare-divider"
              title="Drag to compare"
              onPointerDown={(e) => {
                e.stopPropagation();
                e.preventDefault();
                isDraggingStageRef.current = false;
                isDraggingDividerRef.current = true;
                setIsDraggingStage(false);
                viewportRef.current?.setPointerCapture(e.pointerId);
              }}
            >
              <div className="divider-handle">‹›</div>
            </div>
          </div>
        )}

        {/* Initial Upload Analyzing Overlay */}
        {originalUrl && isConverting && !svg && (
          <div className="analyzing-center">
            <div className="analyzing-card">
              <div className="analyzing-spinner" style={{ width: 26, height: 26 }} />
              <span>Analyzing image &amp; building vector paths…</span>
              <div className="analyzing-bar">
                <div className="analyzing-bar-fill" />
              </div>
            </div>
          </div>
        )}

        <div className="welcome" hidden={Boolean(originalUrl) && !isDragOver}>
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="welcome-card"
          >
            <div className="welcome-icon">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/logo.svg"
                alt="cloudSVG"
                style={{ width: '100%', height: '100%', objectFit: 'contain' }}
              />
            </div>
            <h1>Drag and Drop</h1>
            <p className="welcome-formats">PNG • JPG • GIF • BMP • WebP</p>
          </button>
        </div>
      </div>
    </section>
  );
}
