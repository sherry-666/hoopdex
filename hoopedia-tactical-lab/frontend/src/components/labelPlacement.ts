export type Box = [number, number, number, number];

// Reserve the score strip and footer, then search around the marker before
// moving to the next row. Never cover another jersey number with a name.
export function placeName(
  x: number, y: number, textWidth: number, width: number, height: number, occupied: Box[],
): Box | null {
  const w = Math.ceil(textWidth) + 6;
  const center = x - w / 2;
  const sides = [x + 19, x - w - 19].sort((a, b) => Math.abs(a - width / 2) - Math.abs(b - width / 2));
  for (const offset of [18, -32, -7, 34, -48, 50, -64, 66, -80]) {
    const top = y + offset;
    if (top < 23 || top + 14 > height - 20) continue;
    for (const left of [center, ...sides]) {
      const l = Math.max(4, Math.min(width - w - 4, left));
      const r = l + w;
      if (r > width - 4) continue;
      if (occupied.every(([x1, y1, x2, y2]) => r + 1 < x1 || l > x2 + 1 || top + 15 < y1 || top > y2 + 1)) {
        return [l, top, r, top + 14];
      }
    }
  }
  return null;
}
