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
    /// Watershed clustering: hierarchy cut level (default 128; higher = more
    /// regions, uncapped).
    watershed_detail: Option<u32>,
    /// One of "bw" | "poster" | "photo"; applied before the other fields.
    preset: Option<String>,
    /// Pixel mode: fill sub-pixel hairline gaps with a 0.6px matching stroke (default true).
    seam_fix: Option<bool>,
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

fn config_from(options: JsValue) -> Result<(Config, bool), JsValue> {
    let opts: Options = if options.is_undefined() || options.is_null() {
        Options::default()
    } else {
        serde_wasm_bindgen::from_value(options).map_err(err)?
    };
    let seam_fix = opts.seam_fix.unwrap_or(true);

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
    if let Some(v) = opts.watershed_detail {
        config.watershed_detail = v;
    }
    Ok((config, seam_fix))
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

fn to_svg(config: Config, mut img: ColorImage, seam_fix: bool) -> Result<String, JsValue> {
    clean_alpha_fringe(&mut img.pixels);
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

/// Vectorize encoded image bytes (PNG/JPEG/GIF/BMP). Returns the SVG string.
#[wasm_bindgen]
pub fn vectorize_bytes(data: &[u8], options: JsValue) -> Result<String, JsValue> {
    let (config, seam_fix) = config_from(options)?;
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
    let (config, seam_fix) = config_from(options)?;
    to_svg(
        config,
        ColorImage {
            pixels: data,
            width,
            height,
        },
        seam_fix,
    )
}
