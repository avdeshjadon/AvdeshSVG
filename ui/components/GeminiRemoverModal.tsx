'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  GeminiPointHint,
  GeminiRemoveResult,
  removeGeminiSparkle,
  wmBoxSize,
} from '@/lib/geminiWatermarkRemover';

interface GeminiRemoverModalProps {
  open: boolean;
  onClose: () => void;
  onGenerateSvg: (cleanedFile: File) => void;
  currentImageFile?: File | null;
}

interface LoadedState {
  fileName: string;
  baseName: string;
  lossy: boolean;
  width: number;
  height: number;
  cornerSize: number;
  beforeCorner: ImageData;
  result: GeminiRemoveResult;
}

export default function GeminiRemoverModal({
  open,
  onClose,
  onGenerateSvg,
  currentImageFile,
}: GeminiRemoverModalProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const workCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const previewCanvasRef = useRef<HTMLCanvasElement>(null);

  const [isDragging, setIsDragging] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [showBefore, setShowBefore] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<LoadedState | null>(null);

  const drawPreview = useCallback(
    (state: LoadedState, before: boolean) => {
      const preview = previewCanvasRef.current;
      const work = workCanvasRef.current;
      if (!preview || !work) return;

      const { width, height, cornerSize, beforeCorner, result } = state;
      const maxW = 760;
      const maxH = 440;
      const scale = Math.min(1, maxW / width, maxH / height);
      const pw = Math.max(1, Math.round(width * scale));
      const ph = Math.max(1, Math.round(height * scale));
      if (preview.width !== pw || preview.height !== ph) {
        preview.width = pw;
        preview.height = ph;
      }

      const ctx = preview.getContext('2d');
      if (!ctx) return;

      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';

      // If no star found, zoom into bottom-right corner so user can tap it
      if (!result.ok) {
        const s = cornerSize;
        const sx = width - s;
        const sy = height - s;
        const tmp = document.createElement('canvas');
        tmp.width = s;
        tmp.height = s;
        tmp.getContext('2d')?.putImageData(beforeCorner, 0, 0);
        ctx.clearRect(0, 0, pw, ph);
        ctx.drawImage(tmp, 0, 0, s, s, 0, 0, pw, ph);
        return;
      }

      ctx.clearRect(0, 0, pw, ph);
      ctx.drawImage(work, 0, 0, width, height, 0, 0, pw, ph);

      if (before) {
        const tmp = document.createElement('canvas');
        tmp.width = cornerSize;
        tmp.height = cornerSize;
        tmp.getContext('2d')?.putImageData(beforeCorner, 0, 0);
        const dx = ((width - cornerSize) / width) * pw;
        const dy = ((height - cornerSize) / height) * ph;
        const dw = (cornerSize / width) * pw;
        const dh = (cornerSize / height) * ph;
        ctx.drawImage(tmp, 0, 0, cornerSize, cornerSize, dx, dy, dw, dh);
      }
    },
    [],
  );

  useEffect(() => {
    if (loaded) {
      drawPreview(loaded, showBefore);
    }
  }, [loaded, showBefore, drawPreview]);

  const runRemoval = useCallback(
    (
      state: Omit<LoadedState, 'result'>,
      hint: GeminiPointHint | null = null,
    ) => {
      const work = workCanvasRef.current;
      if (!work) return;
      const ctx = work.getContext('2d', { willReadFrequently: true });
      if (!ctx) return;

      const { width, height, cornerSize, beforeCorner, lossy } = state;
      ctx.putImageData(beforeCorner, width - cornerSize, height - cornerSize);
      const img = ctx.getImageData(0, 0, width, height);
      const result = removeGeminiSparkle(img.data, width, height, hint, lossy);
      if (result.ok) {
        ctx.putImageData(img, 0, 0);
      }
      setShowBefore(false);
      setLoaded({ ...state, result });
    },
    [],
  );

  const processFile = useCallback(
    async (file: File) => {
      setErrorMsg(null);
      setIsProcessing(true);
      try {
        const url = URL.createObjectURL(file);
        const img = await new Promise<HTMLImageElement>((resolve, reject) => {
          const im = new Image();
          im.onload = () => {
            URL.revokeObjectURL(url);
            resolve(im);
          };
          im.onerror = () => {
            URL.revokeObjectURL(url);
            reject(new Error('Could not read this file as an image.'));
          };
          im.src = url;
        });

        const width = img.naturalWidth;
        const height = img.naturalHeight;
        const work = document.createElement('canvas');
        work.width = width;
        work.height = height;
        const ctx = work.getContext('2d', { willReadFrequently: true });
        if (!ctx) throw new Error('Canvas 2D context unavailable.');
        ctx.drawImage(img, 0, 0);
        workCanvasRef.current = work;

        const cornerSize = Math.min(
          width,
          height,
          Math.max(wmBoxSize(width, height), Math.ceil(Math.min(width, height) * 0.24)),
        );
        const beforeCorner = ctx.getImageData(
          width - cornerSize,
          height - cornerSize,
          cornerSize,
          cornerSize,
        );

        const baseName = file.name.replace(/\.[^.]+$/, '') || 'image';
        runRemoval({
          fileName: file.name,
          baseName,
          lossy: file.type !== 'image/png',
          width,
          height,
          cornerSize,
          beforeCorner,
        });
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Failed to load image.');
      } finally {
        setIsProcessing(false);
      }
    },
    [runRemoval],
  );

  const handleCanvasPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!loaded) return;
    if (!loaded.result.ok) {
      const rect = e.currentTarget.getBoundingClientRect();
      const s = loaded.cornerSize;
      const x = Math.round(
        loaded.width - s + ((e.clientX - rect.left) / rect.width) * s,
      );
      const y = Math.round(
        loaded.height - s + ((e.clientY - rect.top) / rect.height) * s,
      );
      runRemoval(
        {
          fileName: loaded.fileName,
          baseName: loaded.baseName,
          lossy: loaded.lossy,
          width: loaded.width,
          height: loaded.height,
          cornerSize: loaded.cornerSize,
          beforeCorner: loaded.beforeCorner,
        },
        { x, y },
      );
      return;
    }
    setShowBefore(true);
  };

  const getCleanPngBlob = (): Promise<Blob> =>
    new Promise((resolve, reject) => {
      const work = workCanvasRef.current;
      if (!work) return reject(new Error('No image loaded'));
      work.toBlob(
        (b) => (b ? resolve(b) : reject(new Error('Failed to encode PNG'))),
        'image/png',
        1,
      );
    });

  const handleSavePng = async () => {
    if (!loaded || !loaded.result.ok) return;
    const blob = await getCleanPngBlob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${loaded.baseName}-no-star.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  };

  const handleGenerateSvg = async () => {
    if (!loaded || !loaded.result.ok) return;
    const blob = await getCleanPngBlob();
    const cleanFile = new File([blob], `${loaded.baseName}-no-star.png`, {
      type: 'image/png',
    });
    onGenerateSvg(cleanFile);
    onClose();
  };

  if (!open) return null;

  return (
    <div
      className="gemini-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="gemini-remover-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="gemini-modal">
        <div className="gemini-modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
              <path
                d="M12 0C12.9 7.2 16.8 11.1 24 12 16.8 12.9 12.9 16.8 12 24 11.1 16.8 7.2 12.9 0 12 7.2 11.1 11.1 7.2 12 0Z"
                fill="#f59e0b"
              />
            </svg>
            <div>
              <h2 id="gemini-remover-title" className="gemini-modal-title">
                Gemini Logo Remover
              </h2>
              <p className="gemini-modal-sub">
                Removes the Gemini sparkle star in your browser (100% private). Save PNG or generate SVG directly.
              </p>
            </div>
          </div>
          <button
            type="button"
            className="btn ghost"
            onClick={onClose}
            aria-label="Close Gemini Logo Remover"
          >
            Close
          </button>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          style={{ display: 'none' }}
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) processFile(f);
            e.target.value = '';
          }}
        />

        {!loaded ? (
          <div
            className={`gemini-dropzone ${isDragging ? 'dragging' : ''}`}
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              const f = e.dataTransfer.files?.[0];
              if (f) processFile(f);
            }}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                fileInputRef.current?.click();
              }
            }}
          >
            <strong>
              {isProcessing
                ? 'Removing Gemini star…'
                : 'Drop or click to upload your Gemini image'}
            </strong>
            <span>PNG, JPG, or WebP • Processed locally on your device</span>
            {currentImageFile && (
              <button
                type="button"
                className="btn primary"
                style={{ marginTop: '8px' }}
                onClick={(e) => {
                  e.stopPropagation();
                  processFile(currentImageFile);
                }}
              >
                Use Current Editor Image
              </button>
            )}
          </div>
        ) : (
          <div className="gemini-result-body">
            <div className="gemini-stage-wrap">
              <span
                className={`gemini-badge ${
                  loaded.result.ok && !showBefore ? 'good' : ''
                }`}
              >
                {!loaded.result.ok
                  ? 'Tap on the star in the corner'
                  : showBefore
                    ? 'Before'
                    : 'Star Removed'}
              </span>
              <canvas
                ref={previewCanvasRef}
                className={`gemini-preview-canvas ${
                  !loaded.result.ok ? 'pick' : ''
                }`}
                onPointerDown={handleCanvasPointerDown}
                onPointerUp={() => setShowBefore(false)}
                onPointerLeave={() => setShowBefore(false)}
                onPointerCancel={() => setShowBefore(false)}
                onContextMenu={(e) => e.preventDefault()}
              />
            </div>

            <div className="gemini-status-line">
              {loaded.result.ok ? (
                loaded.result.exact ? (
                  <span className="ok">
                    Star removed pixel-for-pixel. Press and hold the image to compare Before.
                  </span>
                ) : (
                  <span className="warn">
                    Filled from nearby pixels. Press and hold the image to compare Before.
                  </span>
                )
              ) : (
                <span className="warn">
                  No star auto-detected. Click or tap directly on the star in the corner preview above.
                </span>
              )}
            </div>

            <div className="gemini-actions">
              <button
                type="button"
                className="btn ghost"
                onClick={() => fileInputRef.current?.click()}
              >
                Upload Another
              </button>
              <button
                type="button"
                className="btn accent"
                disabled={!loaded.result.ok}
                onClick={handleSavePng}
              >
                Save PNG
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={!loaded.result.ok}
                onClick={handleGenerateSvg}
              >
                Generate SVG
              </button>
            </div>
          </div>
        )}

        {errorMsg && (
          <p className="gemini-error" role="alert">
            {errorMsg}
          </p>
        )}
      </div>
    </div>
  );
}
