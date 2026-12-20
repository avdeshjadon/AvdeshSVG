# cloudSVG

A local-first raster-to-vector SVG studio powered by a **Rust / WebAssembly** tracing engine (`cloudsvg`) and a **Next.js** interactive editor, with local **ONNX** AI upscaling (`RealESRGAN_x4plus_anime_6B`). Everything runs 100% in your browser — no server uploads required.

## Features

- **Real-Time Vector Tracing (WASM Web Worker):** Instant non-blocking tracing for PNG, JPG, GIF, BMP, and WebP images with smooth layer-by-layer progressive path rendering (`Drawing paths X / Y`).
- **4 Viewport Modes:**
  - **Compare:** Split-slider overlay comparing the original raster against the generated SVG (always opens as the default mode on new image upload, paired with Color clustering).
  - **Vector:** Full-canvas crisp vector inspection with unlimited zoom & pan.
  - **Outlines:** Clean path-stroke view powered by a hybrid chroma-safe ink extractor + 2x neural pre-sharpening (`RealESRGAN`) and geometric curve fitting, pre-computed in the background for instant, lag-free tab switching, with **Show/Hide Outlines** & **Show/Hide Corners** toggles.
  - **AI Enhancer:** Background **2x / 4x** local upscaling & deblurring (`RealESRGAN_x4plus_anime_6B.onnx`) with session-scoped IndexedDB caching, animated progress indicator, Before/After slider, and `Original` / `2x` / `4x` size readout.
- **Geometric Curve & Primitive Fitting:** Automatic circle fitting, straight-line snapping, and Schneider cubic simplification (`SimplifyCurves`), plus `90° (L)`, `Pointed (V)`, `Tight Curve (C)`, and `Wide Curve (U)` corner classification with **Corner Radius** adjustment.
- **3 Focused Presets:** Dedicated preset modules under `ui/lib/presets/` (`B/W Drawing`, `Poster`, `Pixel Art`).
- **Interactive Color Palette & Background Tools:** Clustered color bubble inspector with live recoloring, edge-flood background removal, and Grid/Light/Dark preview backdrops.
- **Collapsible Sidebars:** Independent left and right sidebar minimize/restore controls with automatic viewport centering.

## Project Structure

```text
AvdeshSVG/
├── core/
│   ├── cloudsvg/       # Rust vectorization engine (clustering, curve fitting, mosaic, optimize)
│   └── wasm/           # wasm-bindgen bindings compiled into ui/public/wasm/
├── ui/                 # Next.js 16 frontend studio
│   ├── app/            # App Router pages & styles
│   ├── components/     # LandingPage, PalettePanel, PreviewCanvas, ControlPanel, AiToolsPanel
│   ├── lib/
│   │   ├── presets/    # 8 modular preset configurations
│   │   ├── aiEnhancer.ts
│   │   ├── background.ts
│   │   ├── cloudsvg.ts
│   │   └── cornerDetector.ts
│   └── public/         # Web Workers, WASM binaries, ONNX runtime & models
├── LICENSE
└── README.md
```

## Getting Started

### Run the Web Studio

```bash
cd ui
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser.

### Build & Lint

```bash
cd ui
npm run build
npm run lint
```

### Rebuild WASM Core (Optional)

Requires Rust and `wasm-pack`:

```bash
cd core/wasm
wasm-pack build --target web --out-dir ../../ui/public/wasm
```

## License

This project is licensed under the [MIT License](LICENSE).

Made by **Avdesh Jadon**.
