'use client';

import React, { useRef, useState } from 'react';

interface LandingPageProps {
  onFileSelect: (file: File) => void;
  onOpenEditor: () => void;
  onOpenGeminiRemover?: () => void;
}

export default function LandingPage({
  onFileSelect,
  onOpenEditor,
  onOpenGeminiRemover,
}: LandingPageProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isDragging, setIsDragging] = useState(false);

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) onFileSelect(file);
  };

  return (
    <div
      className="landing-shell"
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={handleDrop}
    >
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

      <div className="landing-above-fold">
        {/* Minimal Landing Header */}
        <header className="landing-nav">
          <div className="brand">
            <div className="brand-mark">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/logo.svg"
                alt="cloudSVG"
                style={{ width: '100%', height: '100%', objectFit: 'contain' }}
              />
            </div>
            <div>
              <div className="brand-name">cloudSVG</div>
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            {onOpenGeminiRemover && (
              <button
                type="button"
                onClick={onOpenGeminiRemover}
                className="btn ghost"
                title="Remove Gemini star watermark from images"
              >
                ✦ Gemini Logo Remover
              </button>
            )}
            <button
              type="button"
              onClick={onOpenEditor}
              className="btn primary"
            >
              Open Editor
            </button>
          </div>
        </header>

        {/* Hero + Drag & Drop Card */}
        <main className="landing-main">
          <section className="landing-hero">
            <h1 className="landing-title">Turn any image into a crisp SVG</h1>
            <p className="landing-subtitle">
              A free PNG and JPG to SVG converter that traces right in your
              browser. Your image is never uploaded.
            </p>

            <div
              className={`landing-dropcard ${isDragging ? 'dragging' : ''}`}
              onClick={() => fileInputRef.current?.click()}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  fileInputRef.current?.click();
                }
              }}
            >
              <div className="landing-drop-body">
                <div className="welcome-icon">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src="/logo.svg"
                    alt="cloudSVG"
                    style={{ width: '100%', height: '100%', objectFit: 'contain' }}
                  />
                </div>
                <div className="landing-drop-title">
                  Drag and drop an image here
                </div>
                <p className="welcome-formats" style={{ marginTop: 8 }}>
                  PNG • JPG • GIF • BMP • WebP
                </p>
              </div>
            </div>
          </section>
        </main>
      </div>

      {/* Minimal Footer (revealed on scroll) */}
      <footer className="landing-footer">
        <span>Made by Avdesh Jadon</span>
        <span>•</span>
        <span>All Copyrights Reserved</span>
      </footer>
    </div>
  );
}
