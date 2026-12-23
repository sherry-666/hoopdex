import assert from "node:assert/strict";
import test from "node:test";
import { DIVISIONS } from "../src/teams.ts";
import { colorGap, gameColors } from "../src/teamColors.ts";

const teams = DIVISIONS.flatMap(([, , ts]) => ts);
const light = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16) / 255)
  .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);

test("in every matchup the two colors differ and white text reads on both", () => {
  assert.equal(teams.length, 30);
  for (const a of teams) for (const h of teams) {
    if (a === h) continue;
    const pair = gameColors(a, h);
    assert.ok(colorGap(...pair) >= 90, `${a} @ ${h}: ${pair}`);
    for (const c of pair) assert.ok(1.05 / (light(c) + 0.05) >= 4.5, `${a} @ ${h}: ${c}`);
  }
});
