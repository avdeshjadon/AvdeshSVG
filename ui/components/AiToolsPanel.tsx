'use client';

import React from 'react';

interface AiToolsPanelProps {
  hasImage: boolean;
  isEnhancing: boolean;
  isAlreadyEnhanced: boolean;
  enhanceProgressPct: number;
  onOpenEnhancer: () => void;
  onToggleCollapse?: () => void;
}

export default function AiToolsPanel({
  hasImage,
  isEnhancing,
  isAlreadyEnhanced,
  enhanceProgressPct,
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
            <span
              className="badge"
              style={
                isAlreadyEnhanced && !isEnhancing
                  ? { background: 'var(--mint)', color: 'var(--ink)', borderColor: 'var(--ink)' }
                  : isEnhancing
                    ? { background: 'var(--yellow)', color: 'var(--ink)', borderColor: 'var(--ink)' }
                    : undefined
              }
            >
              {isEnhancing
                ? 'Enhancing…'
                : isAlreadyEnhanced
                  ? 'Already Enhanced'
                  : '2x / 4x'}
            </span>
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
        </div>
      </div>
    </aside>
  );
}
