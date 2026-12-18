"""Unified local web studio for Vectorizer.AI-style hybrid raster-to-SVG conversion."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import threading
import warnings
import webbrowser
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError
import uvicorn
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
import vtracer

from pipeline import VectorizePipeline

from editor.background import mask_to_geometry
from editor.corners import analyze_corners, set_corner_style, set_single_corner
from editor.document import Region, VectorDocument, parse_svg_document
from editor.geometry_ops import (
    detect_repetitions,
    simplify_regions,
    symmetrize_regions,
    sync_repeated_group,
    transform_regions,
)
from editor.palette import (
    add_color,
    merge_colors_into,
    merge_similar,
    palette_entries,
    recolor_color,
    recolor_regions,
    reduce_palette,
    remove_color,
    select_by_color,
)
from editor.primitives import clear_primitives, fit_primitives
from editor.session import STORE, Session
from editor.topology import (
    build_topology,
    merge_regions,
    neighbors_of,
    remove_regions,
    shared_boundary,
)

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_CONTENT_TYPES = {"image/png", "image/jpeg", "image/webp"}

MAX_UPLOAD_BYTES = int(os.environ.get("AVDESH_MAX_UPLOAD_BYTES", 20 * 1024 * 1024))
MAX_IMAGE_PIXELS = int(os.environ.get("AVDESH_MAX_IMAGE_PIXELS", 25_000_000))
MAX_IMAGE_DIM = int(os.environ.get("AVDESH_MAX_IMAGE_DIM", 8192))
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

app = FastAPI(title="AvdeshSVG · Hybrid Vectorizer", version="2.0.0")

_pipeline: VectorizePipeline | None = None


def get_pipeline() -> VectorizePipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = VectorizePipeline()
    return _pipeline


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AvdeshSVG · Hybrid Vectorizer</title>
  <style>
    :root {
      --bg: #FDFBF2;
      --ink: #0F172A;
      --muted: #475569;
      --card: #FFFFFF;
      --lavender: #E2DCFA;
      --mint: #C6EAD9;
      --yellow: #FCE588;
      --sky: #CEE4F8;
      --peach: #F7CFC5;
      --border: 2px solid #0F172A;
      --shadow-sm: 3px 3px 0px #0F172A;
      --shadow-md: 4px 4px 0px #0F172A;
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      color: var(--ink);
      background-color: var(--bg);
      position: relative;
      overflow-x: hidden;
      padding: 32px 20px 48px;
    }

    .blob {
      position: fixed;
      border-radius: 50%;
      filter: blur(50px);
      opacity: 0.55;
      z-index: 0;
      pointer-events: none;
    }
    .blob-1 { width: 340px; height: 340px; background: #C9E8D9; top: -80px; left: -90px; }
    .blob-2 { width: 380px; height: 380px; background: #DCD3F4; top: 40px; right: -110px; }
    .blob-3 { width: 300px; height: 300px; background: #FCE89B; bottom: -80px; left: 12%; }
    .blob-4 { width: 280px; height: 280px; background: #F7CFC5; bottom: -60px; right: 10%; }

    .container {
      position: relative;
      z-index: 1;
      max-width: 1060px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 22px;
    }

    header, nav.navbar, footer.footer {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 14px;
      flex-wrap: wrap;
    }

    nav.navbar {
      background: var(--card);
      border: var(--border);
      border-radius: 18px;
      box-shadow: var(--shadow-md);
      padding: 12px 20px;
    }

    .brand {
      display: inline-flex;
      align-items: center;
      gap: 10px;
      font-size: 19px;
      font-weight: 900;
      letter-spacing: -0.02em;
      color: var(--ink);
      text-decoration: none;
    }

    .brand-mark {
      width: 32px;
      height: 32px;
      border-radius: 10px;
      border: var(--border);
      background: var(--yellow);
      box-shadow: 2px 2px 0px #0F172A;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 15px;
      font-weight: 900;
    }

    footer.footer {
      background: var(--lavender);
      border: var(--border);
      border-radius: 18px;
      box-shadow: var(--shadow-md);
      padding: 14px 20px;
      font-size: 13px;
      font-weight: 700;
    }

    .pill {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 6px 14px;
      border-radius: 999px;
      border: var(--border);
      box-shadow: var(--shadow-sm);
      font-size: 13px;
      font-weight: 700;
      letter-spacing: 0.02em;
      background: var(--lavender);
    }

    .pill.mint { background: var(--mint); }
    .pill.yellow { background: var(--yellow); }
    .pill.sky { background: var(--sky); }
    .pill.warn { background: var(--peach); }

    .dot {
      width: 9px;
      height: 9px;
      border-radius: 50%;
      border: 1.5px solid var(--ink);
      background: var(--ink);
    }

    h1 {
      margin: 4px 0 0;
      font-size: clamp(28px, 4vw, 40px);
      font-weight: 800;
      letter-spacing: -0.02em;
    }

    .subtitle {
      margin: 0;
      color: var(--muted);
      font-size: 15px;
      max-width: 580px;
    }

    .card {
      background: var(--card);
      border: var(--border);
      border-radius: 22px;
      box-shadow: var(--shadow-md);
      padding: 22px;
    }

    .drop-zone {
      border: 2.5px dashed var(--ink);
      border-radius: 18px;
      background: #FAF8EE;
      padding: 28px 20px;
      text-align: center;
      cursor: pointer;
      transition: transform 0.12s ease, background-color 0.15s ease;
    }

    .drop-zone:hover, .drop-zone.drag-over {
      background: var(--sky);
      transform: translate(-1px, -1px);
    }

    .drop-title {
      font-size: 17px;
      font-weight: 700;
      margin: 0 0 6px;
    }

    .drop-hint {
      font-size: 13px;
      color: var(--muted);
      margin: 0;
    }

    .toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-top: 18px;
    }

    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }

    button {
      font-family: inherit;
      font-size: 14px;
      font-weight: 700;
      color: var(--ink);
      border: var(--border);
      border-radius: 14px;
      padding: 10px 18px;
      cursor: pointer;
      box-shadow: var(--shadow-sm);
      background: var(--card);
      transition: transform 0.08s ease, box-shadow 0.08s ease, opacity 0.15s ease;
    }

    button:hover:not(:disabled) {
      transform: translate(-1px, -1px);
      box-shadow: var(--shadow-md);
    }

    button:active:not(:disabled) {
      transform: translate(2px, 2px);
      box-shadow: 1px 1px 0px #0F172A;
    }

    button:disabled {
      opacity: 0.45;
      cursor: not-allowed;
      box-shadow: 2px 2px 0px #0F172A;
    }

    .btn-primary { background: var(--yellow); }
    .btn-mint { background: var(--mint); }
    .btn-lavender { background: var(--lavender); }
    .btn-sky { background: var(--sky); }

    .error-banner {
      display: none;
      margin-top: 14px;
      padding: 12px 16px;
      border-radius: 14px;
      border: var(--border);
      background: var(--peach);
      font-size: 14px;
      font-weight: 600;
    }

    .error-banner.visible { display: block; }

    .preview-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 20px;
    }

    @media (max-width: 780px) {
      .preview-grid { grid-template-columns: 1fr; }
    }

    .pane {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .pane-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    .pane-title {
      font-size: 15px;
      font-weight: 800;
      margin: 0;
    }

    .mini-toggle {
      padding: 5px 11px;
      font-size: 12px;
      border-radius: 10px;
      background: var(--lavender);
    }

    .stage {
      height: 360px;
      border: var(--border);
      border-radius: 16px;
      background: #FCFBF7;
      display: flex;
      align-items: center;
      justify-content: center;
      overflow: hidden;
      position: relative;
      padding: 12px;
    }

    .stage img {
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
    }

    .stage svg {
      width: 100%;
      height: 100%;
      max-width: 100%;
      max-height: 100%;
      display: block;
    }

    .stage-placeholder {
      color: var(--muted);
      font-size: 14px;
      text-align: center;
      padding: 16px;
    }

    pre.svg-code {
      margin: 0;
      width: 100%;
      height: 100%;
      overflow: auto;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      line-height: 1.5;
      white-space: pre-wrap;
      word-break: break-word;
      display: none;
    }

    .meta-line {
      font-size: 12px;
      color: var(--muted);
      font-weight: 600;
    }

    .palette-bar {
      display: none;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      padding-top: 4px;
    }

    .palette-bar.visible { display: flex; }

    .swatch {
      width: 20px;
      height: 20px;
      border-radius: 6px;
      border: 1.5px solid var(--ink);
      box-shadow: 1px 1px 0px var(--ink);
    }
  </style>
</head>
<body>
  <div class="blob blob-1"></div>
  <div class="blob blob-2"></div>
  <div class="blob blob-3"></div>
  <div class="blob blob-4"></div>

  <main class="container">
    <nav class="navbar">
      <a class="brand" href="/">
        <span class="brand-mark">A</span>
        <span>AvdeshSVG</span>
      </a>
      <span class="pill mint">Made by AvdeshJadon</span>
    </nav>

    <section class="card">
      <div id="dropZone" class="drop-zone" tabindex="0" role="button" aria-label="Upload raster image">
        <input id="fileInput" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp" hidden />
        <p class="drop-title" id="dropTitle">Drop an image here, or click to browse</p>
      </div>

      <div class="toolbar">
        <span id="statusPill" class="pill mint">
          <span class="dot"></span>
          <span id="statusText">Engine Ready</span>
        </span>

        <div class="actions">
          <button id="convertBtn" class="btn-primary" disabled>Convert to SVG</button>
          <button id="downloadBtn" class="btn-mint" disabled>Download .svg</button>
          <button id="copyBtn" class="btn-lavender" disabled>Copy SVG Code</button>
          <button id="resetBtn" class="btn-sky">Reset</button>
        </div>
      </div>

      <div id="errorBanner" class="error-banner"></div>
    </section>

    <section class="preview-grid">
      <div class="card pane">
        <div class="pane-head">
          <h2 class="pane-title">Original Raster</h2>
          <span id="rasterMeta" class="meta-line">No file selected</span>
        </div>
        <div class="stage" id="rasterStage">
          <span class="stage-placeholder">Your uploaded PNG, JPG, or WebP will appear here.</span>
        </div>
      </div>

      <div class="card pane">
        <div class="pane-head">
          <h2 class="pane-title">Generated SVG</h2>
          <div style="display:flex;align-items:center;gap:8px;">
            <span id="svgMeta" class="meta-line">Waiting</span>
            <button id="toggleCodeBtn" class="mini-toggle" disabled>View Code</button>
          </div>
        </div>
        <div class="stage" id="svgStage">
          <span class="stage-placeholder" id="svgPlaceholder">Generated vector preview will appear here.</span>
          <div id="svgRender" style="width:100%;height:100%;display:none;align-items:center;justify-content:center;">
            <svg id="liveSvg" xmlns="http://www.w3.org/2000/svg" shape-rendering="geometricPrecision"></svg>
          </div>
          <pre id="svgCode" class="svg-code"></pre>
        </div>
        <div id="paletteBar" class="palette-bar"></div>
      </div>
    </section>

    <footer class="footer">
      <span>AvdeshSVG Studio</span>
      <span>Made by AvdeshJadon</span>
    </footer>
  </main>

  <script>
    const dropZone = document.getElementById("dropZone");
    const fileInput = document.getElementById("fileInput");
    const dropTitle = document.getElementById("dropTitle");
    const statusPill = document.getElementById("statusPill");
    const statusText = document.getElementById("statusText");
    const errorBanner = document.getElementById("errorBanner");

    const convertBtn = document.getElementById("convertBtn");
    const downloadBtn = document.getElementById("downloadBtn");
    const copyBtn = document.getElementById("copyBtn");
    const resetBtn = document.getElementById("resetBtn");
    const toggleCodeBtn = document.getElementById("toggleCodeBtn");
    const paletteBar = document.getElementById("paletteBar");

    const rasterStage = document.getElementById("rasterStage");
    const rasterMeta = document.getElementById("rasterMeta");
    const svgMeta = document.getElementById("svgMeta");
    const svgPlaceholder = document.getElementById("svgPlaceholder");
    const svgRender = document.getElementById("svgRender");
    const liveSvg = document.getElementById("liveSvg");
    const svgCode = document.getElementById("svgCode");

    let selectedFile = null;
    let currentSvg = "";
    let showingCode = false;
    let objectUrl = null;
    let activeController = null;
    const svgParser = new DOMParser();

    function abortActiveConversion() {
      if (activeController) {
        activeController.abort();
        activeController = null;
      }
    }

    function initLiveSvg(width, height) {
      liveSvg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      liveSvg.replaceChildren();
      svgPlaceholder.style.display = "none";
      if (!showingCode) {
        svgRender.style.display = "flex";
        svgCode.style.display = "none";
      }
    }

    function appendLivePaths(pathItems) {
      if (!pathItems || !pathItems.length) return;
      const doc = svgParser.parseFromString(
        `<svg xmlns="http://www.w3.org/2000/svg">${pathItems.join("")}</svg>`,
        "image/svg+xml"
      );
      const frag = document.createDocumentFragment();
      for (const node of Array.from(doc.documentElement.children)) {
        frag.appendChild(document.importNode(node, true));
      }
      liveSvg.appendChild(frag);
    }

    function renderFinalSvg(svgText) {
      const doc = svgParser.parseFromString(svgText, "image/svg+xml");
      const root = doc.documentElement;
      if (root && root.tagName.toLowerCase() === "svg") {
        const vb = root.getAttribute("viewBox");
        if (vb) liveSvg.setAttribute("viewBox", vb);
        const frag = document.createDocumentFragment();
        for (const node of Array.from(root.children)) {
          frag.appendChild(document.importNode(node, true));
        }
        liveSvg.replaceChildren(frag);
      }
    }

    function setStatus(label, tone = "mint") {
      statusText.textContent = label;
      statusPill.className = "pill " + tone;
    }

    function showError(msg) {
      if (!msg) {
        errorBanner.textContent = "";
        errorBanner.classList.remove("visible");
        return;
      }
      errorBanner.textContent = msg;
      errorBanner.classList.add("visible");
    }

    function renderPalette(colors) {
      if (!colors || !colors.length) {
        paletteBar.innerHTML = "";
        paletteBar.classList.remove("visible");
        return;
      }
      paletteBar.innerHTML = `<span class="meta-line" style="margin-right:4px;">Palette (${colors.length}):</span>` +
        colors.map(c => `<span class="swatch" style="background:${c}" title="${c}"></span>`).join("");
      paletteBar.classList.add("visible");
    }

    async function refreshStatus() {
      try {
        const res = await fetch("/api/status");
        const data = await res.json();
        setStatus(data.status_badge || "Engine Ready", "mint");
      } catch (err) {
        setStatus("Server Offline", "warn");
      }
    }

    function handleFile(file) {
      if (!file) return;
      const ext = file.name.split(".").pop().toLowerCase();
      if (!["png", "jpg", "jpeg", "webp"].includes(ext)) {
        showError("Unsupported file type. Please choose a PNG, JPG, JPEG, or WebP image.");
        return;
      }
      abortActiveConversion();
      showError("");
      selectedFile = file;
      dropTitle.textContent = file.name;
      rasterMeta.textContent = `${(file.size / 1024).toFixed(1)} KB`;

      if (objectUrl) URL.revokeObjectURL(objectUrl);
      objectUrl = URL.createObjectURL(file);
      rasterStage.innerHTML = `<img src="${objectUrl}" alt="Uploaded raster preview" />`;
      convertBtn.disabled = false;
    }

    dropZone.addEventListener("click", () => fileInput.click());
    dropZone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fileInput.click();
      }
    });

    fileInput.addEventListener("change", (e) => handleFile(e.target.files[0]));
    dropZone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropZone.classList.add("drag-over");
    });
    dropZone.addEventListener("dragleave", () => dropZone.classList.remove("drag-over"));
    dropZone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropZone.classList.remove("drag-over");
      handleFile(e.dataTransfer.files[0]);
    });

    convertBtn.addEventListener("click", async () => {
      if (!selectedFile) return;
      showError("");
      convertBtn.disabled = true;
      downloadBtn.disabled = true;
      copyBtn.disabled = true;
      currentSvg = "";
      renderPalette([]);
      setStatus("Vectorizing…", "sky");
      svgMeta.textContent = "Starting hybrid pipeline…";

      const form = new FormData();
      form.append("file", selectedFile);

      abortActiveConversion();
      activeController = new AbortController();
      const { signal } = activeController;

      try {
        const res = await fetch("/api/convert/stream", { method: "POST", body: form, signal });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.detail || "Conversion failed.");
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop();

          for (const line of lines) {
            if (!line.trim()) continue;
            const evt = JSON.parse(line);

            if (evt.type === "init") {
              initLiveSvg(evt.width, evt.height);
            } else if (evt.type === "status") {
              setStatus("Vectorizing…", "sky");
              svgMeta.textContent = evt.message;
            } else if (evt.type === "progress") {
              const pct = Math.round((evt.fraction || 0) * 100);
              const label = evt.phase === "segment" ? "Clustering" : evt.phase === "compose" ? "Tracing" : "Optimizing";
              svgMeta.textContent = `${label} ${pct}%`;
            } else if (evt.type === "paths") {
              appendLivePaths(evt.items);
              svgMeta.textContent = `Live · ${evt.count} paths · ${evt.elapsed_seconds}s`;
            } else if (evt.type === "reconcile") {
              currentSvg = evt.svg;
              svgPlaceholder.style.display = "none";
              renderFinalSvg(currentSvg);
              svgMeta.textContent = `Reconciled · ${evt.path_count} paths`;
            } else if (evt.type === "done") {
              currentSvg = evt.svg;
              svgPlaceholder.style.display = "none";
              renderFinalSvg(currentSvg);
              svgCode.textContent = currentSvg;
              if (!showingCode) {
                svgRender.style.display = "flex";
                svgCode.style.display = "none";
              }
              toggleCodeBtn.disabled = false;
              downloadBtn.disabled = false;
              copyBtn.disabled = false;
              svgMeta.textContent = "Ready";
              renderPalette(evt.palette || []);
              setStatus("Engine Ready", "mint");
            } else if (evt.type === "error") {
              throw new Error(evt.detail || "Conversion failed.");
            }
          }
        }
      } catch (err) {
        if (err.name === "AbortError") {
          return;
        }
        showError(err.message);
        svgMeta.textContent = "Error";
        await refreshStatus();
      } finally {
        activeController = null;
        convertBtn.disabled = !selectedFile;
      }
    });

    toggleCodeBtn.addEventListener("click", () => {
      showingCode = !showingCode;
      svgRender.style.display = showingCode ? "none" : "flex";
      svgCode.style.display = showingCode ? "block" : "none";
      toggleCodeBtn.textContent = showingCode ? "View Preview" : "View Code";
    });

    downloadBtn.addEventListener("click", () => {
      if (!currentSvg) return;
      const blob = new Blob([currentSvg], { type: "image/svg+xml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const baseName = selectedFile ? selectedFile.name.replace(/\.[^.]+$/, "") : "converted";
      a.href = url;
      a.download = `${baseName}.svg`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    });

    copyBtn.addEventListener("click", async () => {
      if (!currentSvg) return;
      await navigator.clipboard.writeText(currentSvg);
      const orig = copyBtn.textContent;
      copyBtn.textContent = "Copied!";
      setTimeout(() => { copyBtn.textContent = orig; }, 1400);
    });

    resetBtn.addEventListener("click", () => {
      abortActiveConversion();
      selectedFile = null;
      currentSvg = "";
      showingCode = false;
      fileInput.value = "";
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
        objectUrl = null;
      }
      dropTitle.textContent = "Drop an image here, or click to browse";
      rasterMeta.textContent = "No file selected";
      rasterStage.innerHTML = `<span class="stage-placeholder">Your uploaded PNG, JPG, or WebP will appear here.</span>`;
      svgMeta.textContent = "Waiting";
      svgPlaceholder.style.display = "block";
      liveSvg.replaceChildren();
      svgRender.style.display = "none";
      svgCode.textContent = "";
      svgCode.style.display = "none";
      toggleCodeBtn.disabled = true;
      toggleCodeBtn.textContent = "View Code";
      convertBtn.disabled = true;
      downloadBtn.disabled = true;
      copyBtn.disabled = true;
      renderPalette([]);
      showError("");
      refreshStatus();
    });

    refreshStatus();
  </script>
</body>
</html>
"""


STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/", response_class=FileResponse)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/classic", response_class=HTMLResponse)
async def classic_index() -> HTMLResponse:
    return HTMLResponse(content=HTML_PAGE)


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/api/status")
async def status() -> JSONResponse:
    return JSONResponse({"status": "ready", "status_badge": "Engine Ready", "status_tone": "mint"})


async def _read_and_validate_upload(file: UploadFile) -> tuple[bytes, str, str]:
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS and file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file format. Please upload a PNG, JPG, JPEG, or WebP image.",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Uploaded file exceeds maximum allowed size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw_bytes)) as img:
                w, h = img.size
                if w <= 0 or h <= 0:
                    raise HTTPException(status_code=400, detail="Invalid image dimensions.")
                if w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM or (w * h) > MAX_IMAGE_PIXELS:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Image dimensions ({w}x{h}) exceed safety limits ({MAX_IMAGE_DIM}px / {MAX_IMAGE_PIXELS} pixels).",
                    )
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise HTTPException(status_code=413, detail=f"Image rejected by decompression-bomb guard: {exc}") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid or corrupted image file: {exc}") from exc

    return raw_bytes, (file.content_type or "image/png"), (filename or "upload")


def _parse_profile_params(profile: str | None, overrides: str | None) -> tuple[str | None, dict | None]:
    prof = profile.strip().lower() if profile and profile.strip() else None
    ov: dict | None = None
    if overrides and overrides.strip():
        try:
            parsed = json.loads(overrides)
            if isinstance(parsed, dict):
                ov = parsed
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid overrides JSON: {exc}") from exc
    return prof, ov


@app.get("/api/profiles")
async def get_profiles() -> JSONResponse:
    from dataclasses import asdict
    from pipeline.analyzer import PROFILE_NAMES, _build_profile

    presets = {
        name: asdict(_build_profile(name, 1024, 1024, 1, False))
        for name in PROFILE_NAMES
    }
    return JSONResponse({"profiles": presets, "names": list(PROFILE_NAMES)})


@app.post("/api/convert")
async def convert_image(
    file: UploadFile = File(...),
    profile: str | None = Form(None),
    overrides: str | None = Form(None),
) -> JSONResponse:
    raw_bytes, content_type, filename = await _read_and_validate_upload(file)
    prof, ov = _parse_profile_params(profile, overrides)

    try:
        result = await asyncio.to_thread(get_pipeline().run, raw_bytes, prof, ov)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Conversion failed: {exc}") from exc

    try:
        sess = await asyncio.to_thread(
            STORE.create,
            result.get("svg", ""),
            raw_bytes,
            content_type,
            filename,
        )
        result["session_id"] = sess.id
        result["source_url"] = f"/api/sessions/{sess.id}/source"
        result["svg_url"] = f"/api/sessions/{sess.id}/svg"
    except Exception as exc:
        result["session_error"] = f"Could not create editing session: {exc}"

    return JSONResponse(result)


@app.post("/api/convert/stream")
async def convert_image_stream(
    request: Request,
    file: UploadFile = File(...),
    profile: str | None = Form(None),
    overrides: str | None = Form(None),
) -> StreamingResponse:
    raw_bytes, content_type, filename = await _read_and_validate_upload(file)
    prof, ov = _parse_profile_params(profile, overrides)

    pipeline = get_pipeline()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    cancel_token = vtracer.CancelToken()

    def _produce() -> None:
        try:
            for event in pipeline.run_stream(raw_bytes, cancel_token=cancel_token, profile_name=prof, overrides=ov):
                if cancel_token.is_cancelled():
                    break
                if event.get("type") == "done":
                    try:
                        sess = STORE.create(
                            event.get("svg", ""),
                            raw_bytes,
                            content_type,
                            filename,
                        )
                        event["session_id"] = sess.id
                        event["source_url"] = f"/api/sessions/{sess.id}/source"
                        event["svg_url"] = f"/api/sessions/{sess.id}/svg"
                    except Exception as exc:
                        event["session_error"] = f"Could not create editing session: {exc}"
                loop.call_soon_threadsafe(queue.put_nowait, json.dumps(event) + "\n")
        except Exception as exc:
            if not cancel_token.is_cancelled():
                err_payload = json.dumps({"type": "error", "detail": f"Conversion failed: {exc}"}) + "\n"
                loop.call_soon_threadsafe(queue.put_nowait, err_payload)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=_produce, daemon=True).start()

    async def _event_generator():
        try:
            while True:
                if await request.is_disconnected():
                    cancel_token.cancel()
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue
                if item is None:
                    break
                yield item
        finally:
            cancel_token.cancel()

    return StreamingResponse(_event_generator(), media_type="application/x-ndjson")



# ---------------------------------------------------------------------------
# Editing session API
# ---------------------------------------------------------------------------

def _get_session(sid: str) -> Session:
    try:
        return STORE.get(sid)
    except KeyError:
        raise HTTPException(status_code=404, detail="Editing session not found or expired.")


def _run(sid: str, fn):
    sess = _get_session(sid)
    with sess.lock:
        try:
            result = fn(sess)
        except HTTPException:
            raise
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Operation failed: {exc}") from exc
        sess.touch()
        return {"result": result, "state": sess.snapshot()}


def _json_response(payload: dict, sid: str | None = None) -> JSONResponse:
    if sid:
        try:
            sess = STORE.get(sid)
            payload.setdefault("background", sess.background_status())
        except Exception:
            pass
    return JSONResponse(payload)


@app.get("/api/sessions/{sid}")
async def get_session_state(sid: str, corners: int = 0) -> JSONResponse:
    sess = _get_session(sid)
    with sess.lock:
        snap = sess.snapshot(include_geometry=bool(corners))
        if corners:
            snap["corners"] = sess._corners_summary()
        snap["background"] = sess.background_status()
    return JSONResponse(snap)


@app.get("/api/sessions/{sid}/svg")
async def get_session_svg(sid: str) -> Response:
    sess = _get_session(sid)
    with sess.lock:
        svg = sess.document.to_svg()
    headers = {"Content-Disposition": f'attachment; filename="{Path(sess.filename).stem or "vector"}.svg"'}
    return Response(content=svg, media_type="image/svg+xml", headers=headers)


@app.get("/api/sessions/{sid}/source")
async def get_session_source(sid: str) -> Response:
    sess = _get_session(sid)
    return Response(content=sess.source_bytes, media_type=sess.source_mime)


@app.post("/api/sessions/{sid}/undo")
async def session_undo(sid: str) -> JSONResponse:
    return JSONResponse(_run(sid, lambda s: {"undone": s.document.undo()}))


@app.post("/api/sessions/{sid}/redo")
async def session_redo(sid: str) -> JSONResponse:
    return JSONResponse(_run(sid, lambda s: {"redone": s.document.redo()}))


@app.post("/api/sessions/{sid}/selection")
async def session_selection(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        ids = [str(i) for i in payload.get("region_ids", [])]
        mode = payload.get("mode", "replace")
        valid = {r.id for r in sess.document.regions}
        ids = [i for i in ids if i in valid]
        if mode == "replace":
            sess.document.selection = set(ids)
        elif mode == "add":
            sess.document.selection |= set(ids)
        elif mode == "toggle":
            for i in ids:
                if i in sess.document.selection:
                    sess.document.selection.remove(i)
                else:
                    sess.document.selection.add(i)
        elif mode == "clear":
            sess.document.selection.clear()
        else:
            raise ValueError("selection mode must be replace, add, toggle or clear")
        return {"selection": sorted(sess.document.selection)}

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/regions/delete")
async def session_delete_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(_run(sid, lambda s: remove_regions(s.document, payload.get("region_ids", []))))


@app.post("/api/sessions/{sid}/regions/merge")
async def session_merge_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(sid, lambda s: merge_regions(s.document, payload.get("region_ids", []), payload.get("fill")))
    )


@app.post("/api/sessions/{sid}/regions/style")
async def session_style_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        raw_ids = payload.get("region_ids") or sorted(sess.document.selection)
        ids = set(str(i) for i in raw_ids)
        if not ids:
            raise ValueError("No regions selected.")
        valid = {r.id for r in sess.document.regions}
        missing = sorted(ids - valid)
        if missing:
            raise ValueError(f"Unknown regions: {missing}")
        changes: dict = {}
        if "fill" in payload and payload["fill"] is not None:
            from editor.color import normalize_hex

            hx = normalize_hex(str(payload["fill"]))
            if not hx:
                raise ValueError("Invalid fill color.")
            changes["fill"] = hx
        if "fill_opacity" in payload:
            changes["fill_opacity"] = max(0.0, min(1.0, float(payload["fill_opacity"])))
        if "visible" in payload:
            changes["visible"] = bool(payload["visible"])
        if "stroke" in payload:
            if payload["stroke"] in (None, "", "none"):
                changes["stroke"] = None
                changes["stroke_width"] = 0.0
            else:
                from editor.color import normalize_hex

                hx = normalize_hex(str(payload["stroke"]))
                if not hx:
                    raise ValueError("Invalid stroke color.")
                changes["stroke"] = hx
        if "stroke_width" in payload:
            changes["stroke_width"] = max(0.0, float(payload["stroke_width"]))
        if "fill_rule" in payload and payload["fill_rule"] in ("evenodd", "nonzero"):
            changes["fill_rule"] = payload["fill_rule"]
        if not changes:
            raise ValueError("No style changes supplied.")
        new_regions = [r.replace(**changes) if r.id in ids else r for r in sess.document.regions]
        sess.document.commit(regions=new_regions)
        return {"changed": len(ids), "changes": changes}

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/regions/recolor")
async def session_recolor_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(sid, lambda s: recolor_regions(s.document, payload.get("region_ids", []), payload.get("color", "")))
    )


@app.post("/api/sessions/{sid}/regions/transform")
async def session_transform_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        return transform_regions(
            sess.document,
            region_ids=payload.get("region_ids"),
            translate=payload.get("translate"),
            scale=payload.get("scale"),
            rotate=payload.get("rotate"),
            origin=payload.get("origin"),
            mirror_axis=payload.get("mirror_axis"),
            mirror_coordinate=payload.get("mirror_coordinate"),
        )

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/regions/simplify")
async def session_simplify_regions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(
            sid,
            lambda s: simplify_regions(
                s.document, float(payload.get("tolerance", 0.8)), payload.get("region_ids")
            ),
        )
    )


@app.post("/api/sessions/{sid}/regions/primitives")
async def session_fit_primitives(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(
            sid,
            lambda s: fit_primitives(
                s.document, payload.get("region_ids"), float(payload.get("tolerance", 0.025))
            ),
        )
    )


@app.post("/api/sessions/{sid}/regions/primitives/clear")
async def session_clear_primitives(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(_run(sid, lambda s: clear_primitives(s.document, payload.get("region_ids"))))


@app.post("/api/sessions/{sid}/regions/symmetrize")
async def session_symmetrize(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(
            sid,
            lambda s: symmetrize_regions(
                s.document,
                axis=payload.get("axis", "vertical"),
                mode=payload.get("mode", "union"),
                coordinate=payload.get("coordinate"),
                region_ids=payload.get("region_ids"),
            ),
        )
    )


@app.get("/api/sessions/{sid}/topology")
async def session_topology(sid: str) -> JSONResponse:
    sess = _get_session(sid)
    with sess.lock:
        return JSONResponse(build_topology(sess.document.regions))


@app.post("/api/sessions/{sid}/topology/neighbors")
async def session_topology_neighbors(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        rid = str(payload.get("region_id", ""))
        if not rid:
            raise ValueError("region_id is required")
        return {"region_id": rid, "neighbors": neighbors_of(sess.document.regions, rid, int(payload.get("depth", 1)))}

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/topology/shared-boundary")
async def session_shared_boundary(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _get_session(sid)
    a = sess.document.get(str(payload.get("a", "")))
    b = sess.document.get(str(payload.get("b", "")))
    if a is None or b is None:
        raise HTTPException(status_code=400, detail="Unknown region ids.")
    return JSONResponse(shared_boundary(a, b))


@app.get("/api/sessions/{sid}/palette")
async def session_palette(sid: str) -> JSONResponse:
    sess = _get_session(sid)
    with sess.lock:
        return JSONResponse({"palette": palette_entries(sess.document)})


@app.post("/api/sessions/{sid}/palette/recolor")
async def session_palette_recolor(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(sid, lambda s: recolor_color(s.document, payload.get("color", ""), payload.get("new_color", "")))
    )


@app.post("/api/sessions/{sid}/palette/merge")
async def session_palette_merge(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(sid, lambda s: merge_colors_into(s.document, payload.get("sources", []), payload.get("target", "")))
    )


@app.post("/api/sessions/{sid}/palette/similar")
async def session_palette_similar(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(
            sid,
            lambda s: merge_similar(
                s.document,
                float(payload.get("threshold", 8.0)),
                payload.get("max_colors"),
            ),
        )
    )


@app.post("/api/sessions/{sid}/palette/select")
async def session_palette_select(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        ids = select_by_color(
            sess.document,
            payload.get("color", ""),
            float(payload.get("tolerance", 0.0)),
            str(payload.get("method", "2000")),
        )
        sess.document.selection = set(ids)
        return {"region_ids": ids}

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/palette/add")
async def session_palette_add(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(_run(sid, lambda s: add_color(s.document, payload.get("color", ""))))


@app.post("/api/sessions/{sid}/palette/remove")
async def session_palette_remove(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(sid, lambda s: remove_color(s.document, payload.get("color", ""), payload.get("mode", "delete")))
    )


@app.post("/api/sessions/{sid}/palette/reduce")
async def session_palette_reduce(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    return JSONResponse(
        _run(
            sid,
            lambda s: reduce_palette(
                s.document, int(payload.get("max_colors", 8)), float(payload.get("threshold", 100.0))
            ),
        )
    )


@app.get("/api/sessions/{sid}/corners")
async def session_corners(sid: str, region_id: str | None = None) -> JSONResponse:
    sess = _get_session(sid)
    with sess.lock:
        try:
            if region_id is not None:
                r = sess.document.get(region_id)
                if r is None:
                    raise HTTPException(status_code=404, detail="Region not found.")
                return JSONResponse(analyze_corners(r))
            return JSONResponse(analyze_corners(sess.document))
        except HTTPException:
            raise


@app.post("/api/sessions/{sid}/corners/style")
async def session_corner_style(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        action = str(payload.get("action", payload.get("style", "round")))
        radius = float(payload.get("radius", 8.0))
        return set_corner_style(
            sess.document,
            action,
            radius,
            payload.get("region_ids"),
            payload.get("corner_ids"),
            float(payload.get("sharp_angle", 55.0)),
            float(payload.get("rounded_angle", 22.0)),
            float(payload.get("uncertain_angle", 12.0)),
        )

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/corners/single")
async def session_corner_single(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        return set_single_corner(
            sess.document,
            str(payload.get("corner_id", "")),
            str(payload.get("type", "round")),
            float(payload.get("radius", 8.0)),
        )

    return JSONResponse(_run(sid, op))


@app.get("/api/sessions/{sid}/repetitions")
async def session_repetitions(sid: str) -> JSONResponse:
    def op(sess: Session):
        groups = detect_repetitions(sess.document)
        sess.repetition_groups = groups
        return {"groups": groups}

    return JSONResponse(_run(sid, op))


@app.post("/api/sessions/{sid}/repetitions/sync")
async def session_sync_repetitions(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    def op(sess: Session):
        source_id = str(payload.get("source_id", ""))
        if not source_id:
            raise ValueError("source_id is required")
        groups = sess.repetition_groups or detect_repetitions(sess.document)
        sess.repetition_groups = groups
        group = None
        for g in groups:
            if source_id in g.get("members", []):
                group = g
                break
        if group is None:
            raise ValueError("Source region does not belong to a repeated-shape group.")
        return sync_repeated_group(sess.document, group["transforms"], source_id, payload.get("target_ids"))

    return JSONResponse(_run(sid, op))


# ---------------------------------------------------------------------------
# Background removal API
# ---------------------------------------------------------------------------

@app.get("/api/sessions/{sid}/background")
async def session_background(sid: str) -> JSONResponse:
    sess = _get_session(sid)
    return JSONResponse(sess.background_status())


def _bg_session(sid: str):
    sess = _get_session(sid)
    if sess.background is None:
        raise HTTPException(status_code=400, detail="Source image is unavailable for background editing.")
    return sess


@app.post("/api/sessions/{sid}/background/analyze")
async def session_background_analyze(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        try:
            st = sess.background.analyze(payload.get("tolerance"), payload.get("colors"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Background analysis failed: {exc}") from exc
        return JSONResponse({"result": st, "background": sess.background_status()})


@app.post("/api/sessions/{sid}/background/toggle")
async def session_background_toggle(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        try:
            st = sess.background.toggle_component(int(payload.get("component_id", 0)), payload.get("keep"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({"result": st, "background": sess.background_status()})


@app.post("/api/sessions/{sid}/background/toggle-at")
async def session_background_toggle_at(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        bg = sess.background
        if bg.labels is None:
            raise HTTPException(status_code=400, detail="No color components available; analyze an opaque image first.")
        nx = float(payload.get("x", 0.5))
        ny = float(payload.get("y", 0.5))
        px = max(0, min(bg.width - 1, int(nx * (bg.width - 1))))
        py = max(0, min(bg.height - 1, int(ny * (bg.height - 1))))
        cid = int(bg.labels[py, px])
        if cid == 0:
            raise HTTPException(status_code=400, detail="Clicked pixel is not part of an analyzed background-color component.")
        try:
            st = bg.toggle_component(cid, payload.get("keep"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({"result": st, "background": sess.background_status()})

@app.post("/api/sessions/{sid}/background/brush")
async def session_background_brush(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        try:
            st = sess.background.brush(payload.get("strokes", []))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({"result": st, "background": sess.background_status()})


@app.post("/api/sessions/{sid}/background/reset")
async def session_background_reset(sid: str) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        return JSONResponse({"result": sess.background.reset(), "background": sess.background_status()})


@app.post("/api/sessions/{sid}/background/apply")
async def session_background_apply(sid: str, payload: dict = Body(default={})) -> JSONResponse:
    sess = _bg_session(sid)
    with sess.lock:
        try:
            res = sess.background.apply(sess.document, float(payload.get("simplify_tol", 0.8)))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        sess.touch()
        return JSONResponse({"result": res, "background": sess.background_status(), "state": sess.snapshot()})


@app.get("/api/sessions/{sid}/background/mask.png")
async def session_background_mask(sid: str) -> Response:
    sess = _bg_session(sid)
    with sess.lock:
        data = sess.background.mask_png()
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/sessions/{sid}/background/cutout.png")
async def session_background_cutout(sid: str) -> Response:
    sess = _bg_session(sid)
    with sess.lock:
        data = sess.background.cutout_png()
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})


def main() -> int:
    global _pipeline

    parser = argparse.ArgumentParser(description="Launch AvdeshSVG Studio.")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=7860, help="Bind port (default: 7860).")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser.")
    args = parser.parse_args()

    _pipeline = VectorizePipeline()

    url = f"http://{args.host}:{args.port}"
    if not args.no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()

    print(f"Starting AvdeshSVG Hybrid Vectorizer at {url} ...")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
