'use client';

import React from 'react';

export interface BulkItem {
  id: string;
  name: string;
  status: 'queued' | 'converting' | 'done' | 'error';
  svg: string | null;
  pathCount?: number;
  error?: string;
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
                  <div
                    className="bulk-svg-box"
                    // eslint-disable-next-line react/no-danger
                    dangerouslySetInnerHTML={{ __html: item.svg }}
                  />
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
