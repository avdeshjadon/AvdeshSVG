'use client';

import React, { useMemo, useState } from 'react';

export interface ColorStat {
  color: string;
  count: number;
  weight: number;
}

interface ColorGroup {
  primary: string;
  totalWeight: number;
  totalCount: number;
  children: ColorStat[];
}

interface PackedCircle<T> {
  item: T;
  x: number;
  y: number;
  r: number;
}

type SelectedItem =
  | { type: 'group'; primary: string }
  | { type: 'shade'; primary: string; hex: string }
  | null;

function parseRgb(hex: string): [number, number, number] {
  const clean = hex.replace('#', '');
  if (clean.length === 3) {
    return [
      parseInt(clean[0] + clean[0], 16) || 0,
      parseInt(clean[1] + clean[1], 16) || 0,
      parseInt(clean[2] + clean[2], 16) || 0,
    ];
  }
  if (clean.length !== 6) return [128, 128, 128];
  return [
    parseInt(clean.slice(0, 2), 16) || 0,
    parseInt(clean.slice(2, 4), 16) || 0,
    parseInt(clean.slice(4, 6), 16) || 0,
  ];
}

function colorDist(a: string, b: string): number {
  const [r1, g1, b1] = parseRgb(a);
  const [r2, g2, b2] = parseRgb(b);
  return Math.hypot(r1 - r2, g1 - g2, b1 - b2);
}

function isLightColor(hex: string): boolean {
  const [r, g, b] = parseRgb(hex);
  return (r * 299 + g * 587 + b * 114) / 1000 > 155;
}

export function groupColors(stats: ColorStat[]): ColorGroup[] {
  const sorted = [...stats].sort((a, b) => b.weight - a.weight);
  const groups: ColorGroup[] = [];

  for (const stat of sorted) {
    let bestGroup: ColorGroup | null = null;
    let bestDist = 62;
    for (const g of groups) {
      const d = colorDist(g.primary, stat.color);
      if (d < bestDist) {
        bestDist = d;
        bestGroup = g;
      }
    }
    if (bestGroup) {
      bestGroup.totalWeight += stat.weight;
      bestGroup.totalCount += stat.count;
      bestGroup.children.push(stat);
    } else {
      groups.push({
        primary: stat.color,
        totalWeight: stat.weight,
        totalCount: stat.count,
        children: [stat],
      });
    }
  }

  return groups.sort((a, b) => b.totalWeight - a.totalWeight).slice(0, 12);
}

export const MAX_SUB_SHADES = 20;

export function countVisibleCircles(stats: ColorStat[]): number {
  return groupColors(stats).reduce(
    (sum, g) => sum + 1 + Math.min(Math.max(0, g.children.length - 1), MAX_SUB_SHADES),
    0
  );
}

function packCircles<T>(
  items: { item: T; r: number }[],
  padding = 4
): PackedCircle<T>[] {
  const placed: PackedCircle<T>[] = [];
  for (const { item, r } of items) {
    if (placed.length === 0) {
      placed.push({ item, x: 0, y: 0, r });
      continue;
    }
    let bestX = 0;
    let bestY = 0;
    let bestDist2 = Infinity;

    for (let step = 0; step < 360; step++) {
      const angle = step * 0.45;
      const dist = 2 + step * 0.75;
      const cx = Math.cos(angle) * dist;
      const cy = Math.sin(angle) * dist;

      let overlaps = false;
      for (const p of placed) {
        const minD = p.r + r + padding;
        const dx = cx - p.x;
        const dy = cy - p.y;
        if (dx * dx + dy * dy < minD * minD) {
          overlaps = true;
          break;
        }
      }
      if (!overlaps) {
        const d2 = cx * cx + cy * cy;
        if (d2 < bestDist2) {
          bestDist2 = d2;
          bestX = cx;
          bestY = cy;
          break;
        }
      }
    }
    placed.push({ item, x: bestX, y: bestY, r });
  }
  return placed;
}

interface ColorBubblesProps {
  colorStats: ColorStat[];
  onReplaceColor: (oldColor: string, newColor: string) => void;
}

export default function ColorBubbles({
  colorStats,
  onReplaceColor,
}: ColorBubblesProps) {
  const [selected, setSelected] = useState<SelectedItem>(null);
  const [hovered, setHovered] = useState<{
    hex: string;
    pct: string;
    shades: number;
  } | null>(null);

  const totalWeight = useMemo(
    () => colorStats.reduce((sum, c) => sum + c.weight, 0) || 1,
    [colorStats]
  );

  const layout = useMemo(() => {
    const groups = groupColors(colorStats);
    if (groups.length === 0) return null;

    const maxW = groups[0].totalWeight || 1;
    const minW = groups[groups.length - 1].totalWeight || 1;

    const sized = groups.map((g) => {
      const norm =
        maxW === minW
          ? 0.7
          : Math.sqrt((g.totalWeight - minW) / (maxW - minW));
      const r = 20 + norm * 30;
      return { item: g, r };
    });

    const packed = packCircles(sized, 5);

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const p of packed) {
      minX = Math.min(minX, p.x - p.r);
      maxX = Math.max(maxX, p.x + p.r);
      minY = Math.min(minY, p.y - p.r);
      maxY = Math.max(maxY, p.y + p.r);
    }
    const pad = 8;
    return {
      groups,
      packed,
      groupsCount: groups.length,
      viewBox: `${minX - pad} ${minY - pad} ${maxX - minX + pad * 2} ${maxY - minY + pad * 2}`,
    };
  }, [colorStats]);

  if (!layout) return null;

  const selectedGroup = selected
    ? layout.groups.find((g) => g.primary === selected.primary) ?? null
    : null;

  const selectedShade =
    selected?.type === 'shade' && selectedGroup
      ? selectedGroup.children.find((c) => c.color === selected.hex) ?? null
      : null;

  return (
    <div className="bubble-wrap">
      <div className="bubble-stage">
        <svg viewBox={layout.viewBox} className="bubble-svg">
          {layout.packed.map((node, idx) => {
            const g = node.item;
            const pct = ((g.totalWeight / totalWeight) * 100).toFixed(1);
            const subShades = g.children.slice(1, 1 + MAX_SUB_SHADES);
            const light = isLightColor(g.primary);
            const isGroupSelected =
              selected?.type === 'group' && selected.primary === g.primary;

            const subPacked =
              subShades.length > 0
                ? packCircles(
                    subShades.map((s) => ({
                      item: s,
                      r: Math.max(
                        2.8,
                        Math.min(
                          node.r * 0.22,
                          2.8 + (s.weight / g.totalWeight) * node.r * 0.42
                        )
                      ),
                    })),
                    1.5
                  )
                : [];

            let subMaxDist = 0;
            for (const sp of subPacked) {
              subMaxDist = Math.max(subMaxDist, Math.hypot(sp.x, sp.y) + sp.r);
            }
            const subScale =
              subMaxDist > node.r * 0.68
                ? (node.r * 0.68) / subMaxDist
                : 1;

            return (
              <g
                key={`${g.primary}-${idx}`}
                className="bubble-node"
                style={{
                  transformOrigin: `${node.x}px ${node.y}px`,
                  animationDelay: `${idx * 35}ms`,
                }}
                onMouseEnter={() =>
                  setHovered({
                    hex: g.primary,
                    pct,
                    shades: g.children.length,
                  })
                }
                onMouseLeave={() => setHovered(null)}
                onClick={() =>
                  setSelected((prev) =>
                    prev?.type === 'group' && prev.primary === g.primary
                      ? null
                      : { type: 'group', primary: g.primary }
                  )
                }
              >
                <circle
                  cx={node.x}
                  cy={node.y}
                  r={node.r}
                  fill={g.primary}
                  stroke={isGroupSelected ? '#6d4bd8' : '#101828'}
                  strokeWidth={isGroupSelected ? 3.2 : 2}
                />
                <circle
                  cx={node.x}
                  cy={node.y}
                  r={Math.max(1, node.r - 2.4)}
                  fill="none"
                  stroke={
                    light ? 'rgba(16,24,40,0.12)' : 'rgba(255,255,255,0.28)'
                  }
                  strokeWidth={1.2}
                  pointerEvents="none"
                />

                {subPacked.map((sp, sIdx) => {
                  const isShadeSelected =
                    selected?.type === 'shade' &&
                    selected.hex === sp.item.color;
                  return (
                    <circle
                      key={`${sp.item.color}-${sIdx}`}
                      className="sub-bubble"
                      cx={node.x + sp.x * subScale}
                      cy={node.y + sp.y * subScale}
                      r={Math.max(2.8, sp.r * subScale)}
                      fill={sp.item.color}
                      stroke={
                        isShadeSelected
                          ? '#f8df88'
                          : light
                            ? 'rgba(16,24,40,0.55)'
                            : 'rgba(255,255,255,0.8)'
                      }
                      strokeWidth={isShadeSelected ? 2.2 : 1}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelected({
                          type: 'shade',
                          primary: g.primary,
                          hex: sp.item.color,
                        });
                      }}
                      onMouseEnter={(e) => {
                        e.stopPropagation();
                        setHovered({
                          hex: sp.item.color,
                          pct: (
                            (sp.item.weight / totalWeight) *
                            100
                          ).toFixed(1),
                          shades: 1,
                        });
                      }}
                    />
                  );
                })}

                {node.r >= 26 && subPacked.length === 0 && (
                  <text
                    x={node.x}
                    y={node.y + 3.5}
                    textAnchor="middle"
                    fontSize={9}
                    fontWeight={800}
                    fill={light ? '#101828' : '#ffffff'}
                    pointerEvents="none"
                  >
                    {pct}%
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>

      {/* Hover / Summary Bar */}
      <div className="bubble-footer">
        {hovered ? (
          <div
            className="inline-row"
            style={{ justifyContent: 'space-between', width: '100%' }}
          >
            <span className="inline-row">
              <span
                className="swatch"
                style={{
                  width: 14,
                  height: 14,
                  borderRadius: 4,
                  backgroundColor: hovered.hex,
                }}
              />
              <strong
                style={{
                  fontFamily: 'ui-monospace, monospace',
                  fontSize: 11,
                }}
              >
                {hovered.hex}
              </strong>
            </span>
            <span style={{ fontSize: 11, color: 'var(--muted)' }}>
              {hovered.pct}%
              {hovered.shades > 1 ? ` • ${hovered.shades} shades` : ''}
            </span>
          </div>
        ) : (
          <span style={{ fontSize: 11, color: 'var(--muted)' }}>
            {layout.groupsCount} groups • {colorStats.length} shades (click any
            ball)
          </span>
        )}
      </div>

      {/* Drill-down Detail Div for Clicked Big Ball or Small Ball */}
      {selected?.type === 'group' && selectedGroup && (
        <div className="bubble-detail-box">
          <div className="detail-head">
            <span className="inline-row">
              <span
                className="swatch"
                style={{
                  width: 18,
                  height: 18,
                  borderRadius: 6,
                  backgroundColor: selectedGroup.primary,
                }}
              />
              <strong style={{ fontSize: 12 }}>
                {selectedGroup.children.length}{' '}
                {selectedGroup.children.length === 1 ? 'Color' : 'Shades'}
              </strong>
            </span>
            <button
              type="button"
              className="detail-close"
              onClick={() => setSelected(null)}
              title="Close"
            >
              ×
            </button>
          </div>
          <div className="detail-shades">
            {selectedGroup.children.map((shade, i) => (
              <label
                key={`${shade.color}-${i}`}
                className="shade-chip"
                title={`Click to recolor ${shade.color} (${shade.count} paths)`}
              >
                <span
                  className="swatch"
                  style={{
                    width: 12,
                    height: 12,
                    borderRadius: 4,
                    backgroundColor: shade.color,
                  }}
                />
                <span>{shade.color}</span>
                <input
                  type="color"
                  value={
                    /^#[0-9a-fA-F]{6}$/.test(shade.color)
                      ? shade.color
                      : '#000000'
                  }
                  onChange={(e) => {
                    const next = e.target.value;
                    onReplaceColor(shade.color, next);
                    if (shade.color === selectedGroup.primary) {
                      setSelected({ type: 'group', primary: next });
                    }
                  }}
                />
              </label>
            ))}
          </div>
        </div>
      )}

      {selected?.type === 'shade' && selectedShade && (
        <div className="bubble-detail-box">
          <div className="detail-head">
            <span className="inline-row">
              <span
                className="swatch"
                style={{
                  width: 18,
                  height: 18,
                  borderRadius: 6,
                  backgroundColor: selectedShade.color,
                }}
              />
              <strong
                style={{
                  fontSize: 12,
                  fontFamily: 'ui-monospace, monospace',
                }}
              >
                {selectedShade.color}
              </strong>
            </span>
            <button
              type="button"
              className="detail-close"
              onClick={() => setSelected(null)}
              title="Close"
            >
              ×
            </button>
          </div>
          <div
            className="inline-row"
            style={{ justifyContent: 'space-between', fontSize: 11 }}
          >
            <span style={{ color: 'var(--muted)' }}>
              {((selectedShade.weight / totalWeight) * 100).toFixed(1)}% •{' '}
              {selectedShade.count}{' '}
              {selectedShade.count === 1 ? 'path' : 'paths'}
            </span>
            <div className="inline-row">
              <label className="shade-chip">
                <span>Change Color</span>
                <input
                  type="color"
                  value={
                    /^#[0-9a-fA-F]{6}$/.test(selectedShade.color)
                      ? selectedShade.color
                      : '#000000'
                  }
                  onChange={(e) => {
                    const next = e.target.value;
                    onReplaceColor(selectedShade.color, next);
                    setSelected({
                      type: 'shade',
                      primary: selected.primary,
                      hex: next,
                    });
                  }}
                />
              </label>
              <button
                type="button"
                className="btn small ghost"
                style={{ padding: '3px 7px', fontSize: 10 }}
                onClick={() =>
                  setSelected({ type: 'group', primary: selected.primary })
                }
              >
                All Shades
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
