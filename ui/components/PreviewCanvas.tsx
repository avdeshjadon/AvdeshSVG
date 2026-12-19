'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';

export type ViewportMode = 'compare' | 'vector' | 'outlines';

interface PreviewCanvasProps {
  originalUrl: string | null;
  imageSize: { width: number; height: number } | null;
  svg: string | null;
  mode: ViewportMode;
  isConverting: boolean;
  onFileSelect: (file: File) => void;
  stats: { paths: number; kb: string; durationMs: number | null } | null;
}

export default function PreviewCanvas({
  originalUrl,
  imageSize,
  svg,
  mode,
  isConverting,
  onFileSelect,
  stats,
}: PreviewCanvasProps) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const svgLayerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [split, setSplit] = useState(50);
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [isDraggingStage, setIsDraggingStage] = useState(false);
  const [isDraggingDivider, setIsDraggingDivider] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);
  const [streamProgress, setStreamProgress] = useState<{
    shown: number;
    total: number;
  } | null>(null);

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
      parsedSvg.setAttribute('viewBox', `0 0 ${stageW} ${stageH}`);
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

    // Target ~22 frames (~360ms at 60fps) regardless of whether there are 50 or 5,000 paths.
    const batchSize = Math.max(2, Math.ceil(total / 22));
    let index = 0;
    let rafId = 0;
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
        rafId = requestAnimationFrame(step);
      } else {
        setStreamProgress(null);
      }
    };

    rafId = requestAnimationFrame(step);
    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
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
    if (!originalUrl || isDraggingDivider) return;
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
    if (isDraggingDivider && viewportRef.current) {
      const rect = viewportRef.current.getBoundingClientRect();
      const stageLeft = rect.left + offset.x;
      const stageWidth = stageW * scale;
      const pct = ((e.clientX - stageLeft) / stageWidth) * 100;
      setSplit(Math.max(0, Math.min(100, pct)));
      return;
    }
    if (!isDraggingStage) return;
    setOffset({
      x: dragStart.current.ox + (e.clientX - dragStart.current.x),
      y: dragStart.current.oy + (e.clientY - dragStart.current.y),
    });
  };

  const handleStagePointerUp = () => {
    setIsDraggingStage(false);
    setIsDraggingDivider(false);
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
        style={{ '--split': `${split}%` } as React.CSSProperties}
        onWheel={handleWheel}
        onPointerDown={handleStagePointerDown}
        onPointerMove={handleStagePointerMove}
        onPointerUp={handleStagePointerUp}
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragOver(true);
        }}
        onDragLeave={() => setIsDragOver(false)}
        onDrop={handleDrop}
      >
        <div className="mode-badge">
          {modeLabel}
          {stats && !isConverting && !activeStreamProgress
            ? ` • ${stats.paths} paths • ${stats.kb} KB`
            : ''}
        </div>

        {(isConverting || activeStreamProgress) && (
          <div className="analyzing-pill">
            <span className="analyzing-spinner" />
            <span>
              {isConverting
                ? 'Analyzing & tracing…'
                : `Drawing paths ${activeStreamProgress?.shown} / ${activeStreamProgress?.total}`}
            </span>
          </div>
        )}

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
            <img className="source-img" src={originalUrl} alt="Original" />
            <div ref={svgLayerRef} className="svg-layer" />
            <div className="compare-divider">
              <div
                className="divider-handle"
                title="Drag to compare Original vs SVG"
                onPointerDown={(e) => {
                  e.stopPropagation();
                  setIsDraggingDivider(true);
                  viewportRef.current?.setPointerCapture(e.pointerId);
                }}
              >
                ‹›
              </div>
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
          <div className="welcome-card">
            <div className="welcome-icon" aria-hidden="true">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="#101828"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="M12 16V8" />
                <path d="m8.5 11.5 3.5-3.5 3.5 3.5" />
                <path d="M20 16.58A5 5 0 0 0 18 7h-1.26A8 8 0 1 0 4 15.25" />
              </svg>
            </div>
            <h1>VTracer</h1>
            <p>
              Drop any PNG, JPEG, GIF, BMP, or WebP image here to vectorize it
              into crisp SVG paths locally in your browser.
            </p>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="btn primary large"
            >
              Open Image
            </button>
            <p className="hint">
              Tip: You can also paste an image with Ctrl+V / Cmd+V
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
