import assert from "node:assert/strict";
import test from "node:test";
import { BANDS, extremes, heat, ZONES } from "../src/court.ts";

const area = (zone, made, att, league) => ({ zone, made, att, league });
const corners = (path) => path.slice(1, -1).split("L").map((p) => p.split(" ").map(Number));
/** Whether a point is inside an outline. */
function inside([x, y], path) {
  const p = corners(path);
  let odd = false;
  for (let i = 0, j = p.length - 1; i < p.length; j = i++)
    if (p[i][1] > y !== p[j][1] > y && x < ((p[j][0] - p[i][0]) * (y - p[i][1])) / (p[j][1] - p[i][1]) + p[i][0]) odd = !odd;
  return odd;
}
const at = (areas, point) => areas.filter((a) => inside(point, a.path)).at(-1)?.id;   // the last one drawn covers the others

test("every number stands in the area it belongs to", () => {
  for (const areas of [ZONES, BANDS]) for (const a of areas) assert.equal(at(areas, a.at), a.id);
});

test("shots land in the area the NBA counts them in", () => {
  const shots = { rim: [0, 3.5], paint: [-7, 12], mid_l: [-18, 0], mid_rc: [12, 12], mid_c: [2, 20], corner_r: [23, 5], arc_lc: [-20, 16], arc_c: [0, 25] };
  for (const [zone, point] of Object.entries(shots)) assert.equal(at(ZONES, point), zone);
  assert.deepEqual([[0, 5], [8, 5], [0, 15], [0, 25], [23, 0]].map((p) => at(BANDS, p)), ["ft6", "ft10", "two", "three", "three"]);
});

test("an area is as hot as his percentage is above the league's, muted by few attempts", () => {
  assert.equal(heat(area("rim", 80, 100, 0.65)), 3);
  assert.equal(heat(area("rim", 66, 100, 0.65)), 0);
  assert.equal(heat(area("arc_c", 20, 100, 0.35)), -3);
  assert.ok(heat(area("rim", 4, 5, 0.65)) < heat(area("rim", 80, 100, 0.65)));   // the same 80%, on five shots
  assert.equal(heat(area("rim", 0, 0, 0.65)), 0);
});

test("the hottest and the coldest area are named only when they stand out", () => {
  const areas = [area("rim", 66, 100, 0.65), area("arc_c", 50, 100, 0.35), area("mid_c", 10, 50, 0.42)];
  assert.deepEqual([extremes(areas).hot.zone, extremes(areas).cold.zone], ["arc_c", "mid_c"]);
  assert.deepEqual(extremes([area("rim", 66, 100, 0.65)]), { hot: undefined, cold: undefined });
  assert.deepEqual(extremes([]), { hot: undefined, cold: undefined });
});
