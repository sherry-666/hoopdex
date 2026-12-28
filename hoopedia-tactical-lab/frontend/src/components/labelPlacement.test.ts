import { describe, expect, it } from 'vitest';
import { type Box, placeName } from './labelPlacement';

describe('court labels', () => {
  it('keeps a cluster of names off the other markers, the footer and one another', () => {
    const centers = [[18, 220], [43, 210], [83, 210], [307, 200]];
    const occupied: Box[] = centers.map(([x, y]) => [x - 16, y - 16, x + 16, y + 16]);
    for (const [x, y] of centers) {
      const box = placeName(x, y, 82, 320, 240, occupied)!;
      expect(box).not.toBeNull();
      expect(box[0]).toBeGreaterThanOrEqual(4);
      expect(box[2]).toBeLessThanOrEqual(316);
      expect(box[3]).toBeLessThanOrEqual(220);
      expect(occupied.every(([l,t,r,b]) => l > box[2] || r < box[0] || t > box[3] || b < box[1])).toBe(true);
      occupied.push(box);
    }
  });

  it('does not paint over jerseys when there is no space', () => {
    expect(placeName(50, 50, 60, 120, 120, [[0, 0, 120, 120]])).toBeNull();
  });
});
