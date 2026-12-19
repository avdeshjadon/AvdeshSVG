'use client';

import React from 'react';

interface AiToolsPanelProps {
  hasImage: boolean;
  onOpenEnhancer: () => void;
}

export default function AiToolsPanel({
  hasImage,
  onOpenEnhancer,
}: AiToolsPanelProps) {
  return (
    <aside className="panel left-panel">
      {/* AI Enhancer */}
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <span>AI Enhancer</span>
          <span className="badge">2x / 4x</span>
        </div>
        <div className="accordion-body">
          <button
            type="button"
            disabled={!hasImage}
            onClick={onOpenEnhancer}
            className="btn small full primary"
          >
            Enhance
          </button>
        </div>
      </div>
    </aside>
  );
}
