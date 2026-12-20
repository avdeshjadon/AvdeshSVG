'use client';

import React from 'react';

export interface ImageSizeMeta {
  width: number;
  height: number;
  sizeText: string;
}

interface AiToolsPanelProps {
  hasImage: boolean;
  isEnhancing: boolean;
  isAlreadyEnhanced: boolean;
  enhanceProgressPct: number;
  enhanceUpscale: 1 | 2 | 4;
  beforeSize?: ImageSizeMeta | null;
  afterSize?: ImageSizeMeta | null;
  onOpenEnhancer: () => void;
  onToggleCollapse?: () => void;
}

export default function AiToolsPanel({
  hasImage,
  isEnhancing,
  isAlreadyEnhanced,
  enhanceProgressPct,
  enhanceUpscale,
  beforeSize,
  afterSize,
  onOpenEnhancer,
  onToggleCollapse,
}: AiToolsPanelProps) {
  return (
    <aside className="panel left-panel">
      {/* AI Enhancer */}
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <span>AI Enhancer</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            {isEnhancing && (
              <span
                className="badge"
                style={{ background: 'var(--yellow)', color: 'var(--ink)', borderColor: 'var(--ink)' }}
              >
                Enhancing…
              </span>
            )}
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
        </div>
        <div className="accordion-body">
          {hasImage && isEnhancing && (
            <div className="ai-progress-track full" aria-label="Enhancing in background">
              <div
                className="ai-progress-fill"
                style={{ width: `${Math.max(8, enhanceProgressPct)}%` }}
              />
            </div>
          )}
          <button
            type="button"
            disabled={!hasImage}
            onClick={onOpenEnhancer}
            className="btn small full primary"
          >
            {isEnhancing
              ? 'Enhancing in Background…'
              : isAlreadyEnhanced
                ? 'Already Enhanced'
                : 'Enhance'}
          </button>

          {beforeSize && (
            <div className="info-block" style={{ marginTop: '4px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: '6px' }}>
                <strong>Original:</strong>
                <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: '11px' }}>
                  {beforeSize.width}×{beforeSize.height} • {beforeSize.sizeText}
                </span>
              </div>
              {afterSize && enhanceUpscale > 1 && (
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    gap: '6px',
                    marginTop: '6px',
                    paddingTop: '6px',
                    borderTop: '1px solid var(--line)',
                  }}
                >
                  <strong>{enhanceUpscale}x:</strong>
                  <span style={{ fontFamily: 'ui-monospace, monospace', fontSize: '11px', color: 'var(--accent)', fontWeight: 700 }}>
                    {afterSize.width}×{afterSize.height} • {afterSize.sizeText}
                  </span>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
