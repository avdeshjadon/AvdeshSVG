export type CornerKind = 'sharp' | 'right' | 'tight' | 'wide';

export interface DetectedCorner {
  id: string;
  x: number;
  y: number;
  kind: CornerKind;
  angleDeg: number; // turning angle in degrees (0..180)
  radiusPx: number | null; // estimated curve radius for curved corners
}

export interface CornerSummary {
  corners: DetectedCorner[];
  counts: Record<CornerKind, number>;
  viewBox: { minX: number; minY: number; width: number; height: number };
}

interface Pt {
  x: number;
  y: number;
}

type Seg =
  | { type: 'L'; p0: Pt; p1: Pt }
  | { type: 'C'; p0: Pt; p1: Pt; p2: Pt; p3: Pt };

function dist(a: Pt, b: Pt): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

function norm(v: Pt): Pt | null {
  const len = Math.hypot(v.x, v.y);
  if (len < 1e-4) return null;
  return { x: v.x / len, y: v.y / len };
}

function segStartTangent(seg: Seg): Pt | null {
  if (seg.type === 'L') {
    return norm({ x: seg.p1.x - seg.p0.x, y: seg.p1.y - seg.p0.y });
  }
  return (
    norm({ x: seg.p1.x - seg.p0.x, y: seg.p1.y - seg.p0.y }) ||
    norm({ x: seg.p2.x - seg.p0.x, y: seg.p2.y - seg.p0.y }) ||
    norm({ x: seg.p3.x - seg.p0.x, y: seg.p3.y - seg.p0.y })
  );
}

function segEndTangent(seg: Seg): Pt | null {
  if (seg.type === 'L') {
    return norm({ x: seg.p1.x - seg.p0.x, y: seg.p1.y - seg.p0.y });
  }
  return (
    norm({ x: seg.p3.x - seg.p2.x, y: seg.p3.y - seg.p2.y }) ||
    norm({ x: seg.p3.x - seg.p1.x, y: seg.p3.y - seg.p1.y }) ||
    norm({ x: seg.p3.x - seg.p0.x, y: seg.p3.y - seg.p0.y })
  );
}

function cubicAt(seg: Extract<Seg, { type: 'C' }>, t: number): Pt {
  const mt = 1 - t;
  const mt2 = mt * mt;
  const t2 = t * t;
  return {
    x:
      mt2 * mt * seg.p0.x +
      3 * mt2 * t * seg.p1.x +
      3 * mt * t2 * seg.p2.x +
      t2 * t * seg.p3.x,
    y:
      mt2 * mt * seg.p0.y +
      3 * mt2 * t * seg.p1.y +
      3 * mt * t2 * seg.p2.y +
      t2 * t * seg.p3.y,
  };
}

function cubicRadiusAt(seg: Extract<Seg, { type: 'C' }>, t: number): number | null {
  const mt = 1 - t;
  // First derivative
  const dx =
    3 * mt * mt * (seg.p1.x - seg.p0.x) +
    6 * mt * t * (seg.p2.x - seg.p1.x) +
    3 * t * t * (seg.p3.x - seg.p2.x);
  const dy =
    3 * mt * mt * (seg.p1.y - seg.p0.y) +
    6 * mt * t * (seg.p2.y - seg.p1.y) +
    3 * t * t * (seg.p3.y - seg.p2.y);

  // Second derivative
  const ddx =
    6 * mt * (seg.p2.x - 2 * seg.p1.x + seg.p0.x) +
    6 * t * (seg.p3.x - 2 * seg.p2.x + seg.p1.x);
  const ddy =
    6 * mt * (seg.p2.y - 2 * seg.p1.y + seg.p0.y) +
    6 * t * (seg.p3.y - 2 * seg.p2.y + seg.p1.y);

  const speed2 = dx * dx + dy * dy;
  if (speed2 < 1e-4) return null;
  const cross = Math.abs(dx * ddy - dy * ddx);
  if (cross < 1e-4) return null;
  const kappa = cross / Math.pow(speed2, 1.5);
  if (kappa < 1e-4) return null;
  return 1 / kappa;
}

const CMD_REGEX = /([a-zA-Z])|([-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?)/g;

function parsePathSubpaths(d: string): { segs: Seg[]; closed: boolean }[] {
  const tokens: string[] = [];
  let m: RegExpExecArray | null;
  CMD_REGEX.lastIndex = 0;
  while ((m = CMD_REGEX.exec(d)) !== null) {
    tokens.push(m[0]);
  }

  const subpaths: { segs: Seg[]; closed: boolean }[] = [];
  let currentSegs: Seg[] = [];
  let closed = false;

  let i = 0;
  let cmd = '';
  let cx = 0;
  let cy = 0;
  let sx = 0;
  let sy = 0;
  let lastCp: Pt | null = null;

  const nextNum = (): number => {
    const val = parseFloat(tokens[i++]);
    return Number.isFinite(val) ? val : 0;
  };
  const hasMoreNums = (): boolean =>
    i < tokens.length && !/^[a-zA-Z]$/.test(tokens[i]);

  const flushSubpath = () => {
    if (currentSegs.length > 0) {
      subpaths.push({ segs: currentSegs, closed });
    }
    currentSegs = [];
    closed = false;
  };

  while (i < tokens.length) {
    if (/^[a-zA-Z]$/.test(tokens[i])) {
      cmd = tokens[i++];
    }

    if (cmd === 'M' || cmd === 'm') {
      flushSubpath();
      const x = nextNum() + (cmd === 'm' ? cx : 0);
      const y = nextNum() + (cmd === 'm' ? cy : 0);
      cx = x;
      cy = y;
      sx = x;
      sy = y;
      lastCp = null;
      const lineCmd = cmd === 'm' ? 'l' : 'L';
      while (hasMoreNums()) {
        const nx = nextNum() + (lineCmd === 'l' ? cx : 0);
        const ny = nextNum() + (lineCmd === 'l' ? cy : 0);
        if (dist({ x: cx, y: cy }, { x: nx, y: ny }) > 0.05) {
          currentSegs.push({ type: 'L', p0: { x: cx, y: cy }, p1: { x: nx, y: ny } });
        }
        cx = nx;
        cy = ny;
      }
      cmd = lineCmd;
    } else if (cmd === 'L' || cmd === 'l') {
      while (hasMoreNums()) {
        const nx = nextNum() + (cmd === 'l' ? cx : 0);
        const ny = nextNum() + (cmd === 'l' ? cy : 0);
        if (dist({ x: cx, y: cy }, { x: nx, y: ny }) > 0.05) {
          currentSegs.push({ type: 'L', p0: { x: cx, y: cy }, p1: { x: nx, y: ny } });
        }
        cx = nx;
        cy = ny;
        lastCp = null;
      }
    } else if (cmd === 'H' || cmd === 'h') {
      while (hasMoreNums()) {
        const nx = nextNum() + (cmd === 'h' ? cx : 0);
        if (Math.abs(nx - cx) > 0.05) {
          currentSegs.push({ type: 'L', p0: { x: cx, y: cy }, p1: { x: nx, y: cy } });
        }
        cx = nx;
        lastCp = null;
      }
    } else if (cmd === 'V' || cmd === 'v') {
      while (hasMoreNums()) {
        const ny = nextNum() + (cmd === 'v' ? cy : 0);
        if (Math.abs(ny - cy) > 0.05) {
          currentSegs.push({ type: 'L', p0: { x: cx, y: cy }, p1: { x: cx, y: ny } });
        }
        cy = ny;
        lastCp = null;
      }
    } else if (cmd === 'C' || cmd === 'c') {
      while (hasMoreNums()) {
        const rel = cmd === 'c';
        const x1 = nextNum() + (rel ? cx : 0);
        const y1 = nextNum() + (rel ? cy : 0);
        const x2 = nextNum() + (rel ? cx : 0);
        const y2 = nextNum() + (rel ? cy : 0);
        const x = nextNum() + (rel ? cx : 0);
        const y = nextNum() + (rel ? cy : 0);
        currentSegs.push({
          type: 'C',
          p0: { x: cx, y: cy },
          p1: { x: x1, y: y1 },
          p2: { x: x2, y: y2 },
          p3: { x: x, y: y },
        });
        lastCp = { x: x2, y: y2 };
        cx = x;
        cy = y;
      }
    } else if (cmd === 'S' || cmd === 's') {
      while (hasMoreNums()) {
        const rel = cmd === 's';
        const x1 = lastCp ? 2 * cx - lastCp.x : cx;
        const y1 = lastCp ? 2 * cy - lastCp.y : cy;
        const x2 = nextNum() + (rel ? cx : 0);
        const y2 = nextNum() + (rel ? cy : 0);
        const x = nextNum() + (rel ? cx : 0);
        const y = nextNum() + (rel ? cy : 0);
        currentSegs.push({
          type: 'C',
          p0: { x: cx, y: cy },
          p1: { x: x1, y: y1 },
          p2: { x: x2, y: y2 },
          p3: { x: x, y: y },
        });
        lastCp = { x: x2, y: y2 };
        cx = x;
        cy = y;
      }
    } else if (cmd === 'Q' || cmd === 'q') {
      while (hasMoreNums()) {
        const rel = cmd === 'q';
        const qx = nextNum() + (rel ? cx : 0);
        const qy = nextNum() + (rel ? cy : 0);
        const x = nextNum() + (rel ? cx : 0);
        const y = nextNum() + (rel ? cy : 0);
        // Elevate quadratic to cubic
        currentSegs.push({
          type: 'C',
          p0: { x: cx, y: cy },
          p1: { x: cx + (2 / 3) * (qx - cx), y: cy + (2 / 3) * (qy - cy) },
          p2: { x: x + (2 / 3) * (qx - x), y: y + (2 / 3) * (qy - y) },
          p3: { x: x, y: y },
        });
        lastCp = { x: qx, y: qy };
        cx = x;
        cy = y;
      }
    } else if (cmd === 'Z' || cmd === 'z') {
      if (dist({ x: cx, y: cy }, { x: sx, y: sy }) > 0.05) {
        currentSegs.push({ type: 'L', p0: { x: cx, y: cy }, p1: { x: sx, y: sy } });
      }
      closed = true;
      cx = sx;
      cy = sy;
      lastCp = null;
      flushSubpath();
    } else {
      // Skip unsupported command args safely
      while (hasMoreNums()) nextNum();
    }
  }
  flushSubpath();
  return subpaths;
}

/**
 * Analyzes an SVG string and extracts geometric corners:
 * - `right`: ~90° corners (80°–100°)
 * - `sharp`: pointed / acute / obtuse sharp corners
 * - `tight`: curved corners with small radius (< 8px)
 * - `wide`: smooth curved corners with larger radius (>= 8px)
 */
export function detectSvgCorners(svgString: string | null): CornerSummary {
  const emptyCounts: Record<CornerKind, number> = {
    sharp: 0,
    right: 0,
    tight: 0,
    wide: 0,
  };
  const defaultViewBox = { minX: 0, minY: 0, width: 600, height: 600 };

  if (!svgString || typeof DOMParser === 'undefined') {
    return { corners: [], counts: emptyCounts, viewBox: defaultViewBox };
  }

  const doc = new DOMParser().parseFromString(svgString, 'image/svg+xml');
  const svgEl = doc.querySelector('svg');
  if (!svgEl) {
    return { corners: [], counts: emptyCounts, viewBox: defaultViewBox };
  }

  const vbAttr = svgEl.getAttribute('viewBox');
  let viewBox = defaultViewBox;
  if (vbAttr) {
    const parts = vbAttr.trim().split(/[\s,]+/).map(Number);
    if (parts.length === 4 && parts.every((n) => Number.isFinite(n))) {
      viewBox = { minX: parts[0], minY: parts[1], width: parts[2], height: parts[3] };
    }
  } else {
    const w = parseFloat(svgEl.getAttribute('width') ?? '') || 600;
    const h = parseFloat(svgEl.getAttribute('height') ?? '') || 600;
    viewBox = { minX: 0, minY: 0, width: w, height: h };
  }

  const rawCorners: Omit<DetectedCorner, 'id'>[] = [];
  const paths = svgEl.querySelectorAll('path');

  paths.forEach((p) => {
    const d = p.getAttribute('d');
    if (!d) return;
    const subpaths = parsePathSubpaths(d);

    for (const sp of subpaths) {
      const { segs, closed } = sp;
      if (segs.length === 0) continue;

      // 1. Check vertices between adjacent segments
      const count = closed ? segs.length : segs.length - 1;
      for (let idx = 0; idx < count; idx++) {
        const s1 = segs[idx];
        const s2 = segs[(idx + 1) % segs.length];
        const t1 = segEndTangent(s1);
        const t2 = segStartTangent(s2);
        if (!t1 || !t2) continue;

        const dot = Math.max(-1, Math.min(1, t1.x * t2.x + t1.y * t2.y));
        const angleDeg = Math.round((Math.acos(dot) * 180) / Math.PI);

        // Smooth G1 continuation (< 16 deg) is not a corner vertex
        if (angleDeg < 16) continue;

        const pt = s1.type === 'L' ? s1.p1 : s1.p3;
        let kind: CornerKind;
        if (angleDeg >= 80 && angleDeg <= 100) {
          kind = 'right';
        } else if (angleDeg >= 36 || (s1.type === 'L' && s2.type === 'L')) {
          kind = 'sharp';
        } else {
          kind = 'tight';
        }

        rawCorners.push({
          x: pt.x,
          y: pt.y,
          kind,
          angleDeg,
          radiusPx: null,
        });
      }

      // 2. Check curved Bézier bends (rounded fillets)
      for (const seg of segs) {
        if (seg.type !== 'C') continue;
        const chord = dist(seg.p0, seg.p3);
        if (chord < 2.5) continue;

        const tStart = segStartTangent(seg);
        const tEnd = segEndTangent(seg);
        if (!tStart || !tEnd) continue;

        const dot = Math.max(-1, Math.min(1, tStart.x * tEnd.x + tStart.y * tEnd.y));
        const bendDeg = Math.round((Math.acos(dot) * 180) / Math.PI);
        if (bendDeg < 22) continue;

        // Sample curvature at t=0.5 to find peak bend radius
        const rMid = cubicRadiusAt(seg, 0.5);
        const rQ1 = cubicRadiusAt(seg, 0.25);
        const rQ3 = cubicRadiusAt(seg, 0.75);
        const candidates = [rMid, rQ1, rQ3].filter(
          (r): r is number => r !== null && r > 0.2 && r < 200
        );
        if (candidates.length === 0) continue;
        const minR = Math.min(...candidates);

        // Only mark localized curved corners (skip huge flat arcs)
        if (minR > 42) continue;

        const midPt = cubicAt(seg, 0.5);
        const kind: CornerKind = minR < 8 ? 'tight' : 'wide';
        rawCorners.push({
          x: midPt.x,
          y: midPt.y,
          kind,
          angleDeg: bendDeg,
          radiusPx: Number(minR.toFixed(1)),
        });
      }
    }
  });

  // Spatial deduplication (within 2.2px) keeping the sharpest/highest priority corner
  const priority: Record<CornerKind, number> = {
    right: 4,
    sharp: 3,
    tight: 2,
    wide: 1,
  };
  const deduped: DetectedCorner[] = [];
  const minDistSq = 2.2 * 2.2;

  for (const c of rawCorners) {
    const existingIdx = deduped.findIndex(
      (d) => (d.x - c.x) * (d.x - c.x) + (d.y - c.y) * (d.y - c.y) < minDistSq
    );
    if (existingIdx >= 0) {
      if (priority[c.kind] > priority[deduped[existingIdx].kind]) {
        deduped[existingIdx] = { ...c, id: deduped[existingIdx].id };
      }
    } else {
      deduped.push({ ...c, id: `c-${deduped.length}` });
    }
  }

  // Cap at 450 corners for crisp UI performance on ultra-dense photos
  const capped = deduped.slice(0, 450);
  const counts: Record<CornerKind, number> = {
    sharp: 0,
    right: 0,
    tight: 0,
    wide: 0,
  };
  for (const c of capped) {
    counts[c.kind]++;
  }

  return { corners: capped, counts, viewBox };
}

function fmt(n: number): string {
  return Number(n.toFixed(2)).toString();
}

function serializeSubpaths(subpaths: { segs: Seg[]; closed: boolean }[]): string {
  const parts: string[] = [];
  for (const sp of subpaths) {
    if (sp.segs.length === 0) continue;
    const first = sp.segs[0];
    const startPt = first.p0;
    parts.push(`M${fmt(startPt.x)} ${fmt(startPt.y)}`);
    for (const seg of sp.segs) {
      if (seg.type === 'L') {
        parts.push(`L${fmt(seg.p1.x)} ${fmt(seg.p1.y)}`);
      } else {
        parts.push(
          `C${fmt(seg.p1.x)} ${fmt(seg.p1.y)} ${fmt(seg.p2.x)} ${fmt(seg.p2.y)} ${fmt(seg.p3.x)} ${fmt(seg.p3.y)}`
        );
      }
    }
    if (sp.closed) {
      parts.push('Z');
    }
  }
  return parts.join('');
}

function segEndPoint(seg: Seg): Pt {
  return seg.type === 'L' ? seg.p1 : seg.p3;
}

function segLength(seg: Seg): number {
  if (seg.type === 'L') return dist(seg.p0, seg.p1);
  return dist(seg.p0, seg.p3);
}

/**
 * Adjusts corner radius (0 = sharpen curves, >0 = round/fillet vertices)
 * on the targeted corners in an SVG document and returns the updated SVG string.
 */
export function applyCornerRadiusToSvg(
  svgString: string,
  targets: DetectedCorner[],
  radiusPx: number
): string {
  if (!svgString || targets.length === 0 || typeof DOMParser === 'undefined') {
    return svgString;
  }

  const doc = new DOMParser().parseFromString(svgString, 'image/svg+xml');
  const svgEl = doc.querySelector('svg');
  if (!svgEl) return svgString;

  const matchRadiusSq = 2.6 * 2.6;
  const isNearTarget = (pt: Pt) =>
    targets.some(
      (t) => (t.x - pt.x) * (t.x - pt.x) + (t.y - pt.y) * (t.y - pt.y) <= matchRadiusSq
    );

  const paths = svgEl.querySelectorAll('path');
  paths.forEach((p) => {
    const d = p.getAttribute('d');
    if (!d) return;
    const subpaths = parsePathSubpaths(d);
    let modified = false;

    const nextSubpaths = subpaths.map((sp) => {
      let segs = [...sp.segs];
      if (segs.length === 0) return sp;

      if (radiusPx <= 0.25) {
        // Sharpen curved fillets near target corners into crisp lines
        segs = segs.map((seg) => {
          if (seg.type !== 'C') return seg;
          const mid = cubicAt(seg, 0.5);
          if (isNearTarget(mid)) {
            modified = true;
            return { type: 'L', p0: seg.p0, p1: seg.p3 };
          }
          return seg;
        });
        return { segs, closed: sp.closed };
      }

      // Round vertices near target corners by inserting a smooth cubic Bézier fillet
      const outSegs: Seg[] = [];
      const n = segs.length;
      const limit = sp.closed ? n : n - 1;

      // Track trimmed start points if previous vertex modified next segment's start
      const startOverrides = new Map<number, Pt>();
      const endOverrides = new Map<number, Pt>();
      const insertedArcs = new Map<number, Seg>();

      for (let i = 0; i < limit; i++) {
        const s1 = segs[i];
        const nextIdx = (i + 1) % n;
        const s2 = segs[nextIdx];
        const vertex = segEndPoint(s1);

        if (!isNearTarget(vertex)) continue;

        const t1 = segEndTangent(s1);
        const t2 = segStartTangent(s2);
        if (!t1 || !t2) continue;

        const dot = Math.max(-1, Math.min(1, t1.x * t2.x + t1.y * t2.y));
        const angleDeg = (Math.acos(dot) * 180) / Math.PI;
        if (angleDeg < 16) continue;

        const l1 = segLength(s1);
        const l2 = segLength(s2);
        const r = Math.min(radiusPx, l1 * 0.42, l2 * 0.42);
        if (r < 0.4) continue;

        const a: Pt = { x: vertex.x - t1.x * r, y: vertex.y - t1.y * r };
        const b: Pt = { x: vertex.x + t2.x * r, y: vertex.y + t2.y * r };
        const k = 0.55228;
        const c1: Pt = { x: a.x + (vertex.x - a.x) * k, y: a.y + (vertex.y - a.y) * k };
        const c2: Pt = { x: b.x + (vertex.x - b.x) * k, y: b.y + (vertex.y - b.y) * k };

        endOverrides.set(i, a);
        startOverrides.set(nextIdx, b);
        insertedArcs.set(i, { type: 'C', p0: a, p1: c1, p2: c2, p3: b });
        modified = true;
      }

      for (let i = 0; i < n; i++) {
        const orig = segs[i];
        const newP0 = startOverrides.get(i) ?? orig.p0;
        const newEnd = endOverrides.get(i) ?? segEndPoint(orig);

        if (orig.type === 'L') {
          if (dist(newP0, newEnd) > 0.05) {
            outSegs.push({ type: 'L', p0: newP0, p1: newEnd });
          }
        } else {
          outSegs.push({
            type: 'C',
            p0: newP0,
            p1: orig.p1,
            p2: orig.p2,
            p3: newEnd,
          });
        }

        const arc = insertedArcs.get(i);
        if (arc) {
          outSegs.push(arc);
        }
      }

      return { segs: outSegs, closed: sp.closed };
    });

    if (modified) {
      p.setAttribute('d', serializeSubpaths(nextSubpaths));
    }
  });

  return new XMLSerializer().serializeToString(svgEl);
}
