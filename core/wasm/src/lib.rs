//! WebAssembly core for the vtracer Node package.
//!
//! Exposes vectorization over encoded image bytes or a raw RGBA buffer. Image
//! decoding happens here (in wasm), so the JS layer only needs `fs` — no
//! native dependency. Options are a plain JS object matching [`Options`].

use std::io::Cursor;

use serde::Deserialize;
use cloudsvg::{Color, ColorImage, Config};
use wasm_bindgen::prelude::*;

/// Conversion options; a subset may be provided from JS (camelCase). Anything
/// omitted uses the framework default.
#[derive(Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
struct Options {
    /// Region forming: "color-cluster" | "bw" | "watershed".
    clustering: Option<String>,
    hierarchical: Option<String>,
    mode: Option<String>,
    filter_speckle: Option<usize>,
    color_precision: Option<i32>,
    layer_difference: Option<i32>,
    corner_threshold: Option<i32>,
    length_threshold: Option<f64>,
    max_iterations: Option<usize>,
    splice_threshold: Option<i32>,
    /// Curve simplification tolerance in px (omit = off).
    simplify: Option<f64>,
    path_precision: Option<u32>,
    palette: Option<Vec<String>>,
    max_colors: Option<usize>,
    optimize: Option<u8>,
    /// Binary-mode fixed threshold (0..=255).
    binary_threshold: Option<u8>,
    /// Binary mode: use Bradley–Roth adaptive thresholding.
    adaptive: Option<bool>,
    /// Adaptive window side length in px (0 = auto).
    adaptive_window: Option<u32>,
    /// Adaptive sensitivity: percent below the local mean (default 15).
    adaptive_t: Option<f64>,
    /// Binary mode: hybrid fixed dark cutoff + bounded adaptive pass.
    hybrid: Option<bool>,
    /// Upper intensity bound for adaptive candidates in hybrid mode (default 120).
    hybrid_max: Option<u8>,
    /// Watershed clustering: hierarchy cut level (default 128; higher = more
    /// regions, uncapped).
    watershed_detail: Option<u32>,
    /// One of "bw" | "poster" | "photo"; applied before the other fields.
    preset: Option<String>,
    /// Pixel mode: fill sub-pixel hairline gaps with a 0.6px matching stroke (default true).
    seam_fix: Option<bool>,
    /// Pre-trace raster upscale factor: 1 (off), 2, 4, or 8.
    upscale: Option<u8>,
    /// Pre-trace deblur / unsharp mask strength (0.0..=1.0).
    deblur: Option<f32>,
}

fn err(msg: impl std::fmt::Display) -> JsValue {
    JsValue::from_str(&msg.to_string())
}

fn parse_hex(token: &str) -> Result<Color, JsValue> {
    let hex = token.strip_prefix('#').unwrap_or(token);
    if hex.len() != 6 {
        return Err(err(format!("`{token}` is not a #rrggbb color")));
    }
    let b = |r: std::ops::Range<usize>| {
        u8::from_str_radix(&hex[r], 16).map_err(|_| err(format!("`{token}` is not a #rrggbb color")))
    };
    Ok(Color::new(b(0..2)?, b(2..4)?, b(4..6)?))
}

fn config_from(options: JsValue) -> Result<(Config, bool, u8, f32), JsValue> {
    let opts: Options = if options.is_undefined() || options.is_null() {
        Options::default()
    } else {
        serde_wasm_bindgen::from_value(options).map_err(err)?
    };
    let seam_fix = opts.seam_fix.unwrap_or(true);
    let upscale = opts.upscale.unwrap_or(1).clamp(1, 8);
    let deblur = opts.deblur.unwrap_or(0.0).clamp(0.0, 1.0);

    let mut config = match opts.preset.as_deref() {
        Some("bw") => Config::from_preset(cloudsvg::Preset::Bw),
        Some("poster") => Config::from_preset(cloudsvg::Preset::Poster),
        Some("photo") => Config::from_preset(cloudsvg::Preset::Photo),
        Some(other) => return Err(err(format!("unknown preset `{other}`"))),
        None => Config::default(),
    };

    if let Some(v) = opts.clustering {
        config.clustering = v.parse().map_err(err)?;
    }
    if let Some(v) = opts.hierarchical {
        config.hierarchical = v.parse().map_err(err)?;
    }
    if let Some(v) = opts.mode {
        config.mode = v.parse().map_err(err)?;
    }
    if let Some(v) = opts.filter_speckle {
        config.filter_speckle = v;
    }
    if let Some(v) = opts.color_precision {
        config.color_precision = v;
    }
    if let Some(v) = opts.layer_difference {
        config.layer_difference = v;
    }
    if let Some(v) = opts.corner_threshold {
        config.corner_threshold = v;
    }
    if let Some(v) = opts.length_threshold {
        config.length_threshold = v;
    }
    if let Some(v) = opts.max_iterations {
        config.max_iterations = v;
    }
    if let Some(v) = opts.splice_threshold {
        config.splice_threshold = v;
    }
    if let Some(v) = opts.simplify {
        config.simplify = Some(v);
    }
    if let Some(v) = opts.path_precision {
        config.path_precision = Some(v);
    }
    if let Some(list) = opts.palette {
        config.palette = list.iter().map(|s| parse_hex(s)).collect::<Result<_, _>>()?;
    }
    if let Some(v) = opts.max_colors {
        config.max_colors = Some(v);
    }
    if let Some(v) = opts.optimize {
        config.optimize = v;
    }
    if let Some(v) = opts.binary_threshold {
        config.binary_threshold = v;
    }
    // Any adaptive tuning field (or `adaptive: true`) switches on Bradley–Roth.
    if opts.adaptive == Some(true) || opts.adaptive_window.is_some() || opts.adaptive_t.is_some() {
        config.binary_adaptive = true;
    }
    if let Some(v) = opts.adaptive_window {
        config.binary_adaptive_window = v;
    }
    if let Some(v) = opts.adaptive_t {
        config.binary_adaptive_t = v;
    }
    if let Some(v) = opts.hybrid {
        config.binary_hybrid = v;
    }
    if let Some(v) = opts.hybrid_max {
        config.binary_hybrid_max = v;
    }
    if let Some(v) = opts.watershed_detail {
        config.watershed_detail = v;
    }
    Ok((config, seam_fix, upscale, deblur))
}

fn clean_alpha_fringe(pixels: &mut [u8]) {
    // Snap semi-transparent anti-aliased edge pixels (< 128) to transparent
    // so vtracer's keying pass discards outer-border fringe cleanly.
    for px in pixels.chunks_exact_mut(4) {
        if px[3] < 128 {
            px[0] = 0;
            px[1] = 0;
            px[2] = 0;
            px[3] = 0;
        }
    }
}

/// Snap anti-aliased transition pixels along high-contrast edges (horizontal,
/// vertical, and both diagonals, 2 passes) to the nearest flanking solid color.
/// Eliminates 2-3px wide edge slivers while keeping straight lines straight.
fn de_antialias(pixels: &mut [u8], width: usize, height: usize) {
    if width < 3 || height < 3 {
        return;
    }
    let stride = width * 4;
    let min_contrast2: i32 = 30 * 30 * 3;
    let max_perp2: f32 = 18.0 * 18.0 * 3.0;

    let try_pair = |p: &[u8], a: &[u8], b: &[u8]| -> Option<(i32, bool)> {
        if a[3] < 128 || b[3] < 128 {
            return None;
        }
        let dr = b[0] as i32 - a[0] as i32;
        let dg = b[1] as i32 - a[1] as i32;
        let db = b[2] as i32 - a[2] as i32;
        let len2 = dr * dr + dg * dg + db * db;
        if len2 <= min_contrast2 {
            return None;
        }
        let pr = p[0] as i32 - a[0] as i32;
        let pg = p[1] as i32 - a[1] as i32;
        let pb = p[2] as i32 - a[2] as i32;
        let dot = pr * dr + pg * dg + pb * db;
        let t = dot as f32 / len2 as f32;
        if t <= 0.08 || t >= 0.92 {
            return None;
        }
        let qr = pr as f32 - t * dr as f32;
        let qg = pg as f32 - t * dg as f32;
        let qb = pb as f32 - t * db as f32;
        if qr * qr + qg * qg + qb * qb > max_perp2 {
            return None;
        }
        Some((len2, t >= 0.5))
    };

    for _pass in 0..2 {
        let orig = pixels.to_vec();
        for y in 1..height - 1 {
            for x in 1..width - 1 {
                let idx = y * stride + x * 4;
                let p = &orig[idx..idx + 4];
                if p[3] < 128 {
                    continue;
                }

                let pairs = [
                    (idx - 4, idx + 4),                     // horizontal
                    (idx - stride, idx + stride),           // vertical
                    (idx - stride - 4, idx + stride + 4),   // diag \
                    (idx - stride + 4, idx + stride - 4),   // diag /
                ];

                let mut best: Option<(i32, usize)> = None;
                for (a_idx, b_idx) in pairs {
                    if let Some((contrast, pick_b)) =
                        try_pair(p, &orig[a_idx..a_idx + 4], &orig[b_idx..b_idx + 4])
                    {
                        if best.map_or(true, |(b_c, _)| contrast > b_c) {
                            best = Some((contrast, if pick_b { b_idx } else { a_idx }));
                        }
                    }
                }

                if let Some((_, src)) = best {
                    pixels[idx] = orig[src];
                    pixels[idx + 1] = orig[src + 1];
                    pixels[idx + 2] = orig[src + 2];
                }
            }
        }
    }
}

/// Bridge sub-pixel hairline seams between abutting pixel/cutout paths by
/// adding a 0.6px stroke matching each element's own `fill` color.
fn add_seam_stroke(svg: &str) -> String {
    let mut out = String::with_capacity(svg.len() + svg.len() / 6);
    let mut rest = svg;
    let needle = "fill=\"";
    while let Some(pos) = rest.find(needle) {
        out.push_str(&rest[..pos]);
        let after = &rest[pos + needle.len()..];
        if let Some(end) = after.find('"') {
            let color = &after[..end];
            out.push_str("fill=\"");
            out.push_str(color);
            out.push_str("\" stroke=\"");
            out.push_str(color);
            out.push_str("\" stroke-width=\"0.6\" stroke-linejoin=\"miter\"");
            rest = &after[end + 1..];
        } else {
            out.push_str(needle);
            rest = after;
        }
    }
    out.push_str(rest);
    out
}

/// Apply a fast 3x3 unsharp mask to RGB channels to reduce blur before tracing.
fn unsharp_deblur(pixels: &mut [u8], width: usize, height: usize, strength: f32) {
    if strength <= 0.01 || width < 3 || height < 3 {
        return;
    }
    let orig = pixels.to_vec();
    let stride = width * 4;
    let amount = strength * 1.8;

    for y in 1..height - 1 {
        for x in 1..width - 1 {
            let idx = y * stride + x * 4;
            if orig[idx + 3] < 128 {
                continue;
            }
            for c in 0..3 {
                // 3x3 Gaussian-like kernel: center 4, cardinal 2, corner 1 (sum 16)
                let blur = (orig[idx - stride - 4 + c] as i32
                    + 2 * orig[idx - stride + c] as i32
                    + orig[idx - stride + 4 + c] as i32
                    + 2 * orig[idx - 4 + c] as i32
                    + 4 * orig[idx + c] as i32
                    + 2 * orig[idx + 4 + c] as i32
                    + orig[idx + stride - 4 + c] as i32
                    + 2 * orig[idx + stride + c] as i32
                    + orig[idx + stride + 4 + c] as i32) as f32
                    / 16.0;
                let center = orig[idx + c] as f32;
                let sharp = center + amount * (center - blur);
                pixels[idx + c] = sharp.round().clamp(0.0, 255.0) as u8;
            }
        }
    }
}

/// Upscale RGBA image safely (capped at 3072px longest side to protect browser RAM).
fn enhance_rgba(
    mut pixels: Vec<u8>,
    width: usize,
    height: usize,
    upscale: u8,
    deblur: f32,
) -> (Vec<u8>, usize, usize) {
    if deblur > 0.01 {
        unsharp_deblur(&mut pixels, width, height, deblur);
    }
    if upscale <= 1 {
        return (pixels, width, height);
    }

    let max_dim = 3072.0_f32;
    let longest = width.max(height) as f32;
    let effective_scale = (upscale as f32).min(max_dim / longest).max(1.0);
    let new_w = ((width as f32) * effective_scale).round().max(1.0) as u32;
    let new_h = ((height as f32) * effective_scale).round().max(1.0) as u32;

    if let Some(buf) = image::RgbaImage::from_raw(width as u32, height as u32, pixels.clone()) {
        let resized = image::imageops::resize(
            &buf,
            new_w,
            new_h,
            image::imageops::FilterType::CatmullRom,
        );
        let mut out = resized.into_raw();
        if deblur > 0.01 {
            unsharp_deblur(&mut out, new_w as usize, new_h as usize, deblur * 0.65);
        }
        return (out, new_w as usize, new_h as usize);
    }
    (pixels, width, height)
}

fn to_svg(
    config: Config,
    mut img: ColorImage,
    seam_fix: bool,
    upscale: u8,
    deblur: f32,
) -> Result<String, JsValue> {
    clean_alpha_fringe(&mut img.pixels);
    let (pixels, w, h) = enhance_rgba(img.pixels, img.width, img.height, upscale, deblur);
    img = ColorImage {
        pixels,
        width: w,
        height: h,
    };
    if config.mode != cloudsvg::FitMode::Pixel {
        de_antialias(&mut img.pixels, img.width, img.height);
    }
    let is_pixel = config.mode == cloudsvg::FitMode::Pixel;
    let svg = config.build().map_err(err)?.to_svg(&img).map_err(err)?;
    if is_pixel && seam_fix {
        Ok(add_seam_stroke(&svg))
    } else {
        Ok(svg)
    }
}

/// Returns an enhanced PNG (for Before/After raster preview in the UI).
#[wasm_bindgen]
pub fn enhance_image_png(
    data: &[u8],
    upscale: u8,
    deblur: f32,
) -> Result<Vec<u8>, JsValue> {
    let img = image::ImageReader::new(Cursor::new(data))
        .with_guessed_format()
        .map_err(err)?
        .decode()
        .map_err(|e| err(format!("failed to decode image: {e}")))?
        .to_rgba8();
    let (w, h) = (img.width() as usize, img.height() as usize);
    let (pixels, nw, nh) = enhance_rgba(img.into_raw(), w, h, upscale.clamp(1, 8), deblur.clamp(0.0, 1.0));
    let out_img = image::RgbaImage::from_raw(nw as u32, nh as u32, pixels)
        .ok_or_else(|| err("failed to build enhanced image"))?;
    let mut out_bytes = Vec::new();
    out_img
        .write_to(&mut Cursor::new(&mut out_bytes), image::ImageFormat::Png)
        .map_err(err)?;
    Ok(out_bytes)
}

/// Vectorize encoded image bytes (PNG/JPEG/GIF/BMP). Returns the SVG string.
#[wasm_bindgen]
pub fn vectorize_bytes(data: &[u8], options: JsValue) -> Result<String, JsValue> {
    let (config, seam_fix, upscale, deblur) = config_from(options)?;
    let img = image::ImageReader::new(Cursor::new(data))
        .with_guessed_format()
        .map_err(err)?
        .decode()
        .map_err(|e| err(format!("failed to decode image: {e}")))?
        .to_rgba8();
    let (width, height) = (img.width() as usize, img.height() as usize);
    to_svg(
        config,
        ColorImage {
            pixels: img.into_raw(),
            width,
            height,
        },
        seam_fix,
        upscale,
        deblur,
    )
}

/// Vectorize a raw RGBA8 buffer (`width * height * 4` bytes). Returns the SVG.
#[wasm_bindgen]
pub fn vectorize_rgba(
    data: Vec<u8>,
    width: usize,
    height: usize,
    options: JsValue,
) -> Result<String, JsValue> {
    if data.len() != width * height * 4 {
        return Err(err(format!(
            "rgba length {} != width*height*4 ({})",
            data.len(),
            width * height * 4
        )));
    }
    let (config, seam_fix, upscale, deblur) = config_from(options)?;
    to_svg(
        config,
        ColorImage {
            pixels: data,
            width,
            height,
        },
        seam_fix,
        upscale,
        deblur,
    )
}
