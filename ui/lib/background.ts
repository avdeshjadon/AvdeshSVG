/**
 * Removes a solid/near-solid outer background using edge-connected flood fill (BFS),
 * keeping interior colors (like white headlights or windows) completely intact.
 */
export async function removeEdgeBackground(
  imageUrl: string,
  tolerance = 36
): Promise<{ bytes: Uint8Array; url: string }> {
  const img = new Image();
  img.src = imageUrl;
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve();
    img.onerror = () => reject(new Error('Failed to load image for background removal'));
  });

  const w = img.naturalWidth;
  const h = img.naturalHeight;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('Canvas 2D context unavailable');

  ctx.drawImage(img, 0, 0);
  const imgData = ctx.getImageData(0, 0, w, h);
  const data = imgData.data;

  // Sample average color of the 4 corners as the reference background color.
  const corners = [
    0,
    (w - 1) * 4,
    (h - 1) * w * 4,
    ((h - 1) * w + (w - 1)) * 4,
  ];
  let refR = 0;
  let refG = 0;
  let refB = 0;
  for (const idx of corners) {
    refR += data[idx];
    refG += data[idx + 1];
    refB += data[idx + 2];
  }
  refR /= 4;
  refG /= 4;
  refB /= 4;

  const tol2 = tolerance * tolerance * 3;
  const visited = new Uint8Array(w * h);
  const queue = new Int32Array(w * h);
  let head = 0;
  let tail = 0;

  const matchesBg = (pIdx: number) => {
    const i = pIdx * 4;
    if (data[i + 3] < 128) return true;
    const dr = data[i] - refR;
    const dg = data[i + 1] - refG;
    const db = data[i + 2] - refB;
    return dr * dr + dg * dg + db * db <= tol2;
  };

  const enqueue = (x: number, y: number) => {
    const pIdx = y * w + x;
    if (visited[pIdx]) return;
    if (!matchesBg(pIdx)) return;
    visited[pIdx] = 1;
    queue[tail++] = pIdx;
  };

  // Seed flood-fill from all 4 edges.
  for (let x = 0; x < w; x++) {
    enqueue(x, 0);
    enqueue(x, h - 1);
  }
  for (let y = 1; y < h - 1; y++) {
    enqueue(0, y);
    enqueue(w - 1, y);
  }

  while (head < tail) {
    const pIdx = queue[head++];
    const x = pIdx % w;
    const y = (pIdx - x) / w;
    data[pIdx * 4 + 3] = 0;

    if (x > 0) enqueue(x - 1, y);
    if (x + 1 < w) enqueue(x + 1, y);
    if (y > 0) enqueue(x, y - 1);
    if (y + 1 < h) enqueue(x, y + 1);
  }

  ctx.putImageData(imgData, 0, 0);

  const blob = await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error('Failed to encode PNG'))),
      'image/png'
    );
  });

  const bytes = new Uint8Array(await blob.arrayBuffer());
  const url = URL.createObjectURL(blob);
  return { bytes, url };
}
