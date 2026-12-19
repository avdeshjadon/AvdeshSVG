'use client';

import React from 'react';

interface AiToolsPanelProps {
  hasImage: boolean;
  activeTool: 'enhance' | 'ai';
  isExtractingOutlines: boolean;
  hasOutlineResult: boolean;
  onExtractOutlines: () => void;
  onDownloadOutlines: () => void;
  onOpenEnhancer: () => void;
  onOpenOutlineView: () => void;
}

export default function AiToolsPanel({
  hasImage,
  activeTool,
  isExtractingOutlines,
  hasOutlineResult,
  onExtractOutlines,
  onDownloadOutlines,
  onOpenEnhancer,
  onOpenOutlineView,
}: AiToolsPanelProps) {
  return (
    <aside className="panel left-panel">
      {/* 1. AI Enhancer */}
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
            className={`btn small full ${activeTool === 'enhance' ? 'primary' : 'ghost'}`}
          >
            Enhance
          </button>
        </div>
      </div>

      {/* 2. Outline Model */}
      <div className="accordion">
        <div className="accordion-head" style={{ cursor: 'default' }}>
          <span>Outline Model</span>
          <span className="badge">ONNX</span>
        </div>
        <div className="accordion-body">
          <button
            type="button"
            disabled={!hasImage || isExtractingOutlines}
            onClick={() => {
              onOpenOutlineView();
              onExtractOutlines();
            }}
            className={`btn small full ${activeTool === 'ai' ? 'primary' : 'ghost'}`}
          >
            {isExtractingOutlines
              ? 'Extracting Outlines…'
              : hasOutlineResult
                ? 'Re-Extract Outlines'
                : 'Extract Outlines'}
          </button>

          {hasOutlineResult && (
            <button
              type="button"
              onClick={onDownloadOutlines}
              className="btn small accent full"
            >
              Download Outlines PNG
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
