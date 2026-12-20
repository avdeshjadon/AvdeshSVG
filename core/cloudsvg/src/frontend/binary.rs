use visioncortex::{BinaryImage, Color, ColorImage, PointI32, SummedAreaTable};

use crate::error::Error;
use crate::ir::{Layer, Paint, RegionMask, Segmentation};

use super::Frontend;

/// Grayscale intensity (0..=255) on a white backdrop. Transparent pixels
/// (`a == 0`, often stored as RGBA `0,0,0,0`) map to `255` (white background)
/// instead of `0` (black foreground), and semi-transparent anti-aliased edges
/// blend smoothly onto white.
#[inline]
fn chroma(c: Color) -> u8 {
    c.r.max(c.g).max(c.b) - c.r.min(c.g).min(c.b)
}

#[inline]
fn intensity(c: Color) -> u32 {
    if c.a == 255 {
        (c.r as u32 + c.g as u32 + c.b as u32) / 3
    } else if c.a == 0 {
        255
    } else {
        let a = c.a as u32;
        let rgb_sum = c.r as u32 + c.g as u32 + c.b as u32;
        (rgb_sum * a + 765 * (255 - a)) / 765
    }
}

/// Composite an RGBA image onto an opaque white backdrop so `SummedAreaTable`
/// (which ignores alpha) treats transparent regions as white background.
fn composite_on_white(img: &ColorImage) -> ColorImage {
    let mut pixels = img.pixels.clone();
    for px in pixels.chunks_exact_mut(4) {
        let a = px[3];
        if a == 0 {
            px[0] = 255;
            px[1] = 255;
            px[2] = 255;
            px[3] = 255;
        } else if a < 255 {
            let a_u = a as u32;
            let inv = 255 - a_u;
            px[0] = ((px[0] as u32 * a_u + 255 * inv) / 255) as u8;
            px[1] = ((px[1] as u32 * a_u + 255 * inv) / 255) as u8;
            px[2] = ((px[2] as u32 * a_u + 255 * inv) / 255) as u8;
            px[3] = 255;
        }
    }
    ColorImage {
        pixels,
        width: img.width,
        height: img.height,
    }
}

/// How the binary frontend separates foreground (dark) from background pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Threshold {
    /// Global cutoff: a pixel is foreground when its intensity is below this
    /// value (0..=255). Fast and predictable; best for clean, evenly-lit input.
    Fixed(u8),
    /// Bradley–Roth adaptive threshold: a pixel is foreground when its
    /// intensity is more than `t` percent below the mean of the surrounding
    /// `window`×`window` block. Handles uneven lighting and shadows that defeat
    /// a single global cutoff. Computed in one pass with a summed-area table,
    /// so it stays O(pixels) regardless of window size.
    Adaptive {
        /// Window side length in pixels; `0` auto-derives ~1/8 of the shorter
        /// image dimension (the value suggested by the paper).
        window: u32,
        /// Sensitivity, as a percentage below the local mean (paper default 15).
        t: f64,
    },
    /// Hybrid ink + local-edge thresholding: combines a strict global dark
    /// cutoff (`fixed_cutoff`) for solid dark fills/outer boundaries with a
    /// bounded Bradley–Roth adaptive pass (`window`, `t`, `max_intensity`) for
    /// clean interior linework on shaded illustrations.
    Hybrid {
        /// Pixels darker than this are always foreground (prevents hollowing).
        fixed_cutoff: u8,
        /// Upper intensity bound for adaptive strokes (ignores light shading).
        max_intensity: u8,
        /// Adaptive window side length in pixels (`0` = auto).
        window: u32,
        /// Adaptive sensitivity `t` (% below local mean).
        t: f64,
    },
}

impl Threshold {
    /// Bradley–Roth adaptive thresholding with the paper's defaults
    /// (auto window, `t = 15`).
    pub const fn adaptive() -> Self {
        Threshold::Adaptive {
            window: 0,
            t: 15.0,
        }
    }
}

impl Default for Threshold {
    fn default() -> Self {
        Threshold::Fixed(128)
    }
}

/// Binary (black/white) frontend: threshold the image then cluster the
/// foreground. Every region is painted black.
///
/// The [`Threshold`] chooses how foreground is separated from background — a
/// fixed global cutoff ([`Threshold::Fixed`]) or Bradley–Roth adaptive
/// thresholding ([`Threshold::Adaptive`]) for scans and photos with uneven
/// lighting.
///
/// Speckle removal drops clusters smaller than `min_area` px as the clusters
/// are collected, matching the pre-1.0 binary path (`cluster.size() >= area`).
#[derive(Debug, Clone)]
pub struct BinaryFrontend {
    /// How foreground pixels are selected (see [`Threshold`]).
    pub threshold: Threshold,
    /// Whether to connect clusters diagonally.
    pub diagonal: bool,
    /// Discard clusters smaller than this many pixels (0 = keep all).
    pub min_area: usize,
}

impl Default for BinaryFrontend {
    fn default() -> Self {
        Self {
            threshold: Threshold::default(),
            diagonal: false,
            min_area: 0,
        }
    }
}

impl BinaryFrontend {
    /// Binarize `img` into a foreground mask according to [`Self::threshold`].
    fn binarize(&self, img: &ColorImage) -> BinaryImage {
        match self.threshold {
            Threshold::Fixed(value) => {
                let value = value as u32;
                img.to_binary_image(|c| c.a > 0 && intensity(c) < value)
            }
            Threshold::Adaptive { window, t } => adaptive_bradley_roth(img, window, t, 0, 255),
            Threshold::Hybrid {
                fixed_cutoff,
                max_intensity,
                window,
                t,
            } => adaptive_bradley_roth(img, window, t, fixed_cutoff, max_intensity),
        }
    }
}

/// Bradley–Roth adaptive thresholding via a summed-area table.
///
/// When `fixed_cutoff > 0`, any opaque pixel darker than `fixed_cutoff` is
/// unconditionally foreground (preventing thick dark regions from hollowing
/// out), and adaptive candidates are capped at `max_intensity` (ignoring light
/// colored shading).
fn adaptive_bradley_roth(
    img: &ColorImage,
    window: u32,
    t: f64,
    fixed_cutoff: u8,
    max_intensity: u8,
) -> BinaryImage {
    let (w, h) = (img.width, img.height);
    let has_alpha = img.pixels.chunks_exact(4).any(|px| px[3] < 255);
    let composited;
    let src = if has_alpha {
        composited = composite_on_white(img);
        &composited
    } else {
        img
    };
    let sat = SummedAreaTable::from_color_image(src);

    // Window: 0 => auto (~1/8 of the shorter side, per the paper), min 1.
    let side = if window == 0 {
        (w.min(h) / 8).max(1)
    } else {
        window as usize
    };
    let half = side / 2;
    let factor = 1.0 - t.clamp(0.0, 100.0) / 100.0;

    let mut out = BinaryImage::new_w_h(w, h);
    for y in 0..h {
        let y0 = y.saturating_sub(half);
        let y1 = (y + half).min(h - 1);
        for x in 0..w {
            if img.get_pixel(x, y).a == 0 {
                continue;
            }
            let px = src.get_pixel(x, y);
            let value_u = intensity(px);
            if fixed_cutoff > 0
                && (value_u < 35 || (value_u < fixed_cutoff as u32 && chroma(px) <= 65))
            {
                out.set_pixel(x, y, true);
                continue;
            }
            if max_intensity < 255 && (value_u >= max_intensity as u32 || chroma(px) > 50) {
                continue;
            }

            let x0 = x.saturating_sub(half);
            let x1 = (x + half).min(w - 1);

            let count = ((x1 - x0 + 1) * (y1 - y0 + 1)) as f64;
            let sum = sat.get_region_sum_x_y_w_h(x0, y0, x1 - x0 + 1, y1 - y0 + 1) as f64;
            let value = value_u as f64;

            // value <= mean * factor  ⇔  value * count <= sum * factor
            out.set_pixel(x, y, value * count <= sum * factor);
        }
    }
    out
}

impl Frontend for BinaryFrontend {
    fn segment(&self, img: &ColorImage) -> Result<Segmentation, Error> {
        if img.width == 0 || img.height == 0 {
            return Err(Error::EmptyImage);
        }

        let width = img.width;
        let height = img.height;
        let binary = self.binarize(img);
        let clusters = binary.to_clusters(self.diagonal);

        let mut seg = Segmentation::new(width as u32, height as u32);
        let black = Color::new(0, 0, 0);
        for i in 0..clusters.len() {
            let cluster = clusters.get_cluster(i);
            if cluster.size() < self.min_area {
                continue;
            }
            let mask = RegionMask::new(
                cluster.to_binary_image(),
                PointI32 {
                    x: cluster.rect.left,
                    y: cluster.rect.top,
                },
            );
            seg.layers.push(Layer {
                paint: Paint::Solid(black),
                mask,
            });
        }

        Ok(seg)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_transparent_with_black_box() -> ColorImage {
        let (w, h) = (8, 8);
        let mut pixels = vec![0u8; w * h * 4];
        // Draw a 4x4 black outline box at (2..6, 2..6) on a (0,0,0,0) transparent background.
        for y in 2..6 {
            for x in 2..6 {
                if x == 2 || x == 5 || y == 2 || y == 5 {
                    let idx = (y * w + x) * 4;
                    pixels[idx + 3] = 255; // opaque black
                }
            }
        }
        ColorImage {
            pixels,
            width: w,
            height: h,
        }
    }

    #[test]
    fn fixed_threshold_ignores_transparent_background() {
        let img = make_transparent_with_black_box();
        let frontend = BinaryFrontend {
            threshold: Threshold::Fixed(132),
            ..Default::default()
        };
        let binary = frontend.binarize(&img);
        assert!(!binary.get_pixel(0, 0), "transparent corner must not be black");
        assert!(binary.get_pixel(2, 2), "opaque black outline must be foreground");
        assert!(!binary.get_pixel(3, 3), "transparent interior must not be black");
    }

    #[test]
    fn adaptive_threshold_ignores_transparent_background() {
        let img = make_transparent_with_black_box();
        let frontend = BinaryFrontend {
            threshold: Threshold::adaptive(),
            ..Default::default()
        };
        let binary = frontend.binarize(&img);
        assert!(!binary.get_pixel(0, 0), "transparent corner must not be black");
        assert!(binary.get_pixel(2, 2), "opaque black outline must be foreground");
        assert!(!binary.get_pixel(3, 3), "transparent interior must not be black");
    }
}
