"""Minimal local web application for raster-to-SVG conversion using baidu/Unlimited-SVG."""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from converter import UnlimitedSVGConverter, fast_vectorize
from setup_weights import DEFAULT_TARGET_DIR, WeightsReport, discover_and_organize_weights, print_report

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_CONTENT_TYPES = {"image/png", "image/jpeg", "image/webp"}

app = FastAPI(title="Unlimited-SVG Local Studio", version="1.0.0")

_weights_report: WeightsReport | None = None
_converter: UnlimitedSVGConverter | None = None


def get_converter() -> UnlimitedSVGConverter:
    global _converter
    if _converter is None:
        _converter = UnlimitedSVGConverter(model_dir=DEFAULT_TARGET_DIR)
    return _converter


def _status_badge_text(report: WeightsReport, converter: UnlimitedSVGConverter) -> tuple[str, str]:
    """Return (label, tone) for the UI status pill."""
    if report.status == "missing_files":
        return "Missing Config/Tokenizer", "warn"
    if converter.is_loaded:
        return "Model Ready", "mint"
    if report.status == "moved_and_ready":
        return "Weights Found & Moved", "yellow"
    return "Model Ready (Lazy)", "mint"


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Unlimited-SVG · Local Raster to SVG</title>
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

    /* Subtle organic pastel blobs */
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

    header {
      text-align: center;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 10px;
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
      max-width: 560px;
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

    .stage img, .stage svg {
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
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

    .mode-switch {
      display: inline-flex;
      border: var(--border);
      border-radius: 14px;
      overflow: hidden;
      box-shadow: var(--shadow-sm);
      background: var(--card);
    }

    .mode-btn {
      border: none;
      border-radius: 0;
      box-shadow: none;
      padding: 7px 12px;
      font-size: 12.5px;
      background: transparent;
    }

    .mode-btn + .mode-btn { border-left: var(--border); }
    .mode-btn.active { background: var(--mint); }
    .mode-btn:hover:not(:disabled) { transform: none; box-shadow: none; }

    .preset-select {
      font-family: inherit;
      font-size: 12.5px;
      font-weight: 700;
      color: var(--ink);
      background: var(--lavender);
      border: var(--border);
      border-radius: 12px;
      padding: 7px 10px;
      box-shadow: var(--shadow-sm);
      cursor: pointer;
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
    <header>
      <span class="pill">baidu/Unlimited-SVG · Offline Local Studio</span>
      <h1>Raster to Clean SVG</h1>
      <p class="subtitle">Drop a PNG, JPG, or WebP image below to vectorize it locally using your downloaded weights.</p>
    </header>

    <section class="card">
      <div id="dropZone" class="drop-zone" tabindex="0" role="button" aria-label="Upload raster image">
        <input id="fileInput" type="file" accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp" hidden />
        <p class="drop-title" id="dropTitle">Drop an image here, or click to browse</p>
        <p class="drop-hint">Supports PNG, JPG, JPEG, and WebP · Automatically padded to 2048×2048</p>
      </div>

      <div class="toolbar">
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;">
          <span id="statusPill" class="pill mint">
            <span class="dot"></span>
            <span id="statusText">Checking local weights…</span>
          </span>

          <div class="mode-switch" role="group" aria-label="Conversion Engine">
            <button type="button" id="modeInstantBtn" class="mode-btn active">Instant (&lt;2s)</button>
            <button type="button" id="modeAiBtn" class="mode-btn">AI Live (Unlimited-SVG)</button>
          </div>

          <select id="presetSelect" class="preset-select" aria-label="Vectorizer Preset">
            <option value="illustration">Illustration (Crisp)</option>
            <option value="logo">Logo / Flat Icon</option>
            <option value="photo">Detailed Photo</option>
          </select>
        </div>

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
          <div id="svgRender" style="width:100%;height:100%;display:none;align-items:center;justify-content:center;"></div>
          <pre id="svgCode" class="svg-code"></pre>
        </div>
        <div id="paletteBar" class="palette-bar"></div>
      </div>
    </section>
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
    const modeInstantBtn = document.getElementById("modeInstantBtn");
    const modeAiBtn = document.getElementById("modeAiBtn");
    const presetSelect = document.getElementById("presetSelect");
    const paletteBar = document.getElementById("paletteBar");

    const rasterStage = document.getElementById("rasterStage");
    const rasterMeta = document.getElementById("rasterMeta");
    const svgMeta = document.getElementById("svgMeta");
    const svgPlaceholder = document.getElementById("svgPlaceholder");
    const svgRender = document.getElementById("svgRender");
    const svgCode = document.getElementById("svgCode");

    let selectedFile = null;
    let currentSvg = "";
    let showingCode = false;
    let objectUrl = null;
    let selectedMode = "instant";

    modeInstantBtn.addEventListener("click", () => {
      selectedMode = "instant";
      modeInstantBtn.classList.add("active");
      modeAiBtn.classList.remove("active");
      presetSelect.style.display = "inline-block";
    });

    modeAiBtn.addEventListener("click", () => {
      selectedMode = "ai";
      modeAiBtn.classList.add("active");
      modeInstantBtn.classList.remove("active");
      presetSelect.style.display = "none";
    });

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

    async function refreshStatus() {
      try {
        const res = await fetch("/api/status");
        const data = await res.json();
        setStatus(data.status_badge, data.status_tone);
        if (data.status === "missing_files") {
          showError(data.message);
        }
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
      setStatus("Converting…", "sky");
      svgMeta.textContent = "Starting local pipeline…";

      const form = new FormData();
      form.append("file", selectedFile);
      form.append("mode", selectedMode);
      form.append("preset", presetSelect.value);
      renderPalette([]);

      try {
        const res = await fetch("/api/convert/stream", { method: "POST", body: form });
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

            if (evt.type === "status") {
              setStatus(evt.stage === "loading" ? "Loading Model…" : "Converting…", "sky");
              svgMeta.textContent = evt.message;
            } else if (evt.type === "progress") {
              currentSvg = evt.svg;
              svgPlaceholder.style.display = "none";
              svgRender.innerHTML = currentSvg;
              svgCode.textContent = currentSvg;
              if (!showingCode) {
                svgRender.style.display = "flex";
                svgCode.style.display = "none";
              }
              toggleCodeBtn.disabled = false;
              svgMeta.textContent = `Live · ${evt.elements} shapes · ${evt.elapsed_seconds}s`;
            } else if (evt.type === "done") {
              currentSvg = evt.svg;
              svgPlaceholder.style.display = "none";
              svgRender.innerHTML = currentSvg;
              svgCode.textContent = currentSvg;
              if (!showingCode) {
                svgRender.style.display = "flex";
                svgCode.style.display = "none";
              }
              toggleCodeBtn.disabled = false;
              downloadBtn.disabled = false;
              copyBtn.disabled = false;
              svgMeta.textContent = `${evt.elapsed_seconds}s · ${evt.device} (${evt.dtype})`;
              renderPalette(evt.palette || []);
              setStatus("Model Ready", "mint");
            } else if (evt.type === "error") {
              throw new Error(evt.detail || "Conversion failed.");
            }
          }
        }
      } catch (err) {
        showError(err.message);
        svgMeta.textContent = "Error";
        await refreshStatus();
      } finally {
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
      svgRender.innerHTML = "";
      svgRender.style.display = "none";
      svgCode.textContent = "";
      svgCode.style.display = "none";
      toggleCodeBtn.disabled = true;
      toggleCodeBtn.textContent = "View Code";
      renderPalette([]);
      convertBtn.disabled = true;
      downloadBtn.disabled = true;
      copyBtn.disabled = true;
      showError("");
      refreshStatus();
    });

    refreshStatus();
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse(content=HTML_PAGE)


@app.get("/api/status")
async def status() -> JSONResponse:
    global _weights_report
    if _weights_report is None:
        _weights_report = discover_and_organize_weights()
    conv = get_converter()
    badge, tone = _status_badge_text(_weights_report, conv)
    payload = _weights_report.to_dict()
    payload.update(
        {
            "is_loaded": conv.is_loaded,
            "device": str(conv.device),
            "dtype": str(conv.dtype).replace("torch.", ""),
            "status_badge": badge,
            "status_tone": tone,
        }
    )
    return JSONResponse(payload)


@app.post("/api/convert")
async def convert_image(
    file: UploadFile = File(...),
    mode: str = Form("instant"),
    preset: str = Form("illustration"),
) -> JSONResponse:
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

    try:
        if mode == "instant":
            result = await asyncio.to_thread(fast_vectorize, raw_bytes, preset)
        else:
            conv = get_converter()
            result = await asyncio.to_thread(conv.convert, raw_bytes)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Conversion failed: {exc}") from exc

    return JSONResponse(result)


@app.post("/api/convert/stream")
async def convert_image_stream(
    file: UploadFile = File(...),
    mode: str = Form("instant"),
    preset: str = Form("illustration"),
) -> StreamingResponse:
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

    if mode == "instant":
        async def _instant_generator():
            try:
                yield json.dumps({"type": "status", "stage": "generating", "message": f"Vectorizing ({preset})…"}) + "\n"
                result = await asyncio.to_thread(fast_vectorize, raw_bytes, preset)
                yield json.dumps({"type": "done", **result}) + "\n"
            except Exception as exc:
                yield json.dumps({"type": "error", "detail": f"Conversion failed: {exc}"}) + "\n"

        return StreamingResponse(_instant_generator(), media_type="application/x-ndjson")

    conv = get_converter()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def _produce() -> None:
        try:
            for event in conv.convert_stream(raw_bytes):
                loop.call_soon_threadsafe(queue.put_nowait, json.dumps(event) + "\n")
        except Exception as exc:
            err_payload = json.dumps({"type": "error", "detail": f"Conversion failed: {exc}"}) + "\n"
            loop.call_soon_threadsafe(queue.put_nowait, err_payload)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=_produce, daemon=True).start()

    async def _event_generator():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    return StreamingResponse(_event_generator(), media_type="application/x-ndjson")


def main() -> int:
    global _weights_report, _converter

    parser = argparse.ArgumentParser(description="Launch the local Unlimited-SVG web studio.")
    parser.add_argument(
        "--weights-dir",
        type=str,
        default=None,
        help="Optional directory to scan for downloaded baidu/Unlimited-SVG files.",
    )
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=7860, help="Bind port (default: 7860).")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser.")
    args = parser.parse_args()

    _weights_report = discover_and_organize_weights(weights_dir=args.weights_dir)
    print_report(_weights_report)
    _converter = UnlimitedSVGConverter(model_dir=_weights_report.target_dir)

    url = f"http://{args.host}:{args.port}"
    if not args.no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()

    print(f"Starting Unlimited-SVG Local Studio at {url} ...")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
