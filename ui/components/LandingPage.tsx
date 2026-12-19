'use client';

import React, { useRef, useState } from 'react';

interface LandingPageProps {
  onFileSelect: (file: File) => void;
}

/** Generates a crisp sample illustration PNG in-browser for "Try an example". */
async function createSampleFile(): Promise<File> {
  const canvas = document.createElement('canvas');
  canvas.width = 640;
  canvas.height = 480;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    // Transparent background with a clean geometric badge illustration
    ctx.clearRect(0, 0, 640, 480);

    // Outer dark ink circle
    ctx.fillStyle = '#101828';
    ctx.beginPath();
    ctx.arc(320, 240, 170, 0, Math.PI * 2);
    ctx.fill();

    // Warm yellow inner disc
    ctx.fillStyle = '#f8df88';
    ctx.beginPath();
    ctx.arc(320, 240, 150, 0, Math.PI * 2);
    ctx.fill();

    // Purple mountain / wave shape
    ctx.fillStyle = '#6d4bd8';
    ctx.beginPath();
    ctx.moveTo(195, 290);
    ctx.lineTo(285, 175);
    ctx.lineTo(355, 255);
    ctx.lineTo(405, 200);
    ctx.lineTo(455, 290);
    ctx.closePath();
    ctx.fill();

    // Mint sun
    ctx.fillStyle = '#cdebd9';
    ctx.beginPath();
    ctx.arc(395, 155, 28, 0, Math.PI * 2);
    ctx.fill();
  }

  const blob = await new Promise<Blob>((resolve) =>
    canvas.toBlob((b) => resolve(b as Blob), 'image/png')
  );
  return new File([blob], 'sample-landscape.png', { type: 'image/png' });
}

export default function LandingPage({ onFileSelect }: LandingPageProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isDragging, setIsDragging] = useState(false);

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) onFileSelect(file);
  };

  const handleTryExample = async () => {
    const file = await createSampleFile();
    onFileSelect(file);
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
            <div className="brand-sub">Local WASM Vectorizer</div>
          </div>
        </div>

        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          className="btn primary"
        >
          Open Image
        </button>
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
              <div className="landing-drop-title">Drop an image here</div>
              <div className="landing-drop-sub">
                or <span className="landing-link">choose a file</span>
              </div>
              <p className="welcome-formats" style={{ marginTop: 8 }}>
                PNG • JPG • GIF • BMP • WebP
              </p>
            </div>

            <div
              className="landing-drop-foot"
              onClick={(e) => e.stopPropagation()}
            >
              <span className="landing-kbd">
                Or paste one <kbd>⌘V</kbd>
              </span>
              <button
                type="button"
                onClick={handleTryExample}
                className="landing-example-btn"
              >
                Try an example
              </button>
            </div>
          </div>
        </section>

        {/* Minimal Features Strip */}
        <section className="landing-features">
          <div className="feature-card">
            <div className="feature-pill">Private</div>
            <h3>100% Browser WASM</h3>
            <p>
              Runs locally on your device using WebAssembly. No server uploads,
              no limits.
            </p>
          </div>
          <div className="feature-card">
            <div className="feature-pill yellow">Precision</div>
            <h3>Unlimited Vector Zoom</h3>
            <p>
              Inspect Bezier splines, outlines, and edge accuracy at up to
              20,000% zoom.
            </p>
          </div>
          <div className="feature-card">
            <div className="feature-pill mint">Control</div>
            <h3>Palette &amp; BG Tools</h3>
            <p>
              Live color-bubble recoloring, one-click background removal, and
              SVG optimization.
            </p>
          </div>
        </section>
      </main>

      {/* Minimal Footer */}
      <footer className="landing-footer">
        <span>cloudSVG</span>
        <span>•</span>
        <span>100% Client-Side Raster to SVG</span>
      </footer>
    </div>
  );
}
