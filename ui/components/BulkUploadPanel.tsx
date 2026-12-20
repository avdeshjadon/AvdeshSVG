'use client';

import React, { useEffect, useRef } from 'react';

export interface BulkItem {
  id: string;
  name: string;
  status: 'queued' | 'converting' | 'done' | 'error';
  svg: string | null;
  pathCount?: number;
  error?: string;
}

function BulkSvgPreview({ svg }: { svg: string }) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const container = hostRef.current;
    if (!container) return;

    const parser = new DOMParser();
    const doc = parser.parseFromString(svg, 'image/svg+xml');
    const parsedSvg = doc.querySelector('svg');
    if (!parsedSvg) {
      container.innerHTML = '';
      return;
    }

    const svgW = parseFloat(parsedSvg.getAttribute('width') ?? '') || 512;
    const svgH = parseFloat(parsedSvg.getAttribute('height') ?? '') || 512;
    if (!parsedSvg.hasAttribute('viewBox')) {
      parsedSvg.setAttribute('viewBox', `0 0 ${svgW} ${svgH}`);
    }
    parsedSvg.setAttribute('width', '100%');
    parsedSvg.setAttribute('height', '100%');
    parsedSvg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

    const children = Array.from(parsedSvg.children);
    const total = children.length;

    parsedSvg.innerHTML = '';
    container.innerHTML = '';
    container.appendChild(document.importNode(parsedSvg, false));
    const liveSvg = container.firstElementChild as SVGSVGElement | null;
    if (!liveSvg || total === 0) return;

    const smallCount = total <= 36;
    const batchSize = smallCount ? 1 : Math.max(1, Math.ceil(total / 34));
    const stepDelayMs = smallCount
      ? Math.min(40, Math.max(16, Math.floor(680 / total)))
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
        if (stepDelayMs > 0) {
          timerId = setTimeout(() => {
            rafId = requestAnimationFrame(step);
          }, stepDelayMs);
        } else {
          rafId = requestAnimationFrame(step);
        }
      }
    };

    rafId = requestAnimationFrame(step);
    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
      if (timerId !== null) clearTimeout(timerId);
    };
  }, [svg]);

  return <div ref={hostRef} className="bulk-svg-box" />;
}

interface BulkUploadPanelProps {
  items: BulkItem[];
  onAddMore: () => void;
  onDownloadAll: () => void;
  onClose: () => void;
}

export default function BulkUploadPanel({
  items,
  onAddMore,
  onDownloadAll,
  onClose,
}: BulkUploadPanelProps) {
  const doneCount = items.filter((it) => it.status === 'done').length;
  const totalCount = items.length;
  const isProcessing = items.some(
    (it) => it.status === 'queued' || it.status === 'converting'
  );

  return (
    <div className="bulk-panel-overlay" role="dialog" aria-label="Bulk SVG Upload">
      <div className="bulk-panel">
        <div className="bulk-panel-header">
          <div className="bulk-panel-title-wrap">
            <h2 className="bulk-panel-title">Bulk SVG Converter</h2>
            <span className="bulk-progress-badge">
              {isProcessing && <span className="analyzing-spinner" />}
              <span>
                {doneCount} / {totalCount} ready
              </span>
            </span>
          </div>

          <div className="bulk-panel-actions">
            <button type="button" onClick={onAddMore} className="btn ghost">
              + Add Images
            </button>
            <button
              type="button"
              disabled={doneCount === 0}
              onClick={onDownloadAll}
              className="btn primary"
            >
              Download All (.zip)
            </button>
            <button type="button" onClick={onClose} className="btn danger">
              Close
            </button>
          </div>
        </div>

        <div className="bulk-grid">
          {items.map((item) => (
            <div key={item.id} className="bulk-card">
              <div className="bulk-card-preview">
                {item.status === 'done' && item.svg ? (
                  <BulkSvgPreview svg={item.svg} />
                ) : item.status === 'error' ? (
                  <div className="bulk-card-status error">
                    {item.error || 'Failed'}
                  </div>
                ) : (
                  <div className="bulk-card-status">
                    <span className="analyzing-spinner" />
                    <span>
                      {item.status === 'converting' ? 'Vectorizing…' : 'Queued'}
                    </span>
                  </div>
                )}
              </div>

              <div className="bulk-card-footer">
                <span className="bulk-card-name" title={`${item.name}.svg`}>
                  {item.name}.svg
                </span>
                <span className="bulk-card-meta">
                  {item.status === 'done'
                    ? `${item.pathCount ?? 0} paths`
                    : item.status === 'error'
                      ? 'Error'
                      : item.status === 'converting'
                        ? 'Working'
                        : 'Waiting'}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
