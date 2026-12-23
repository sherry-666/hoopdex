import assert from "node:assert/strict";
import test from "node:test";
import { disagrees, hoopediaWin, standApart, tally } from "../src/votes.ts";

const vote = (winner, home_win_prob) => ({ model: "m", name: "M", winner, home_win_prob });
const three = [vote("LAL", 0.4), vote("LAL", 0.3), vote("DAL", 0.8), vote(null, null)];   // away, home, abstained

test("votes are counted per team and abstentions left out", () => {
  const t = tally(three, "LAL", "DAL");
  assert.deepEqual([t.n, t.away, t.home, t.majority], [3, 2, 1, "LAL"]);
  assert.ok(Math.abs(t.mean - 0.5) < 1e-9);
  assert.equal(tally([], "LAL", "DAL").mean, null);
});

test("a game is split only when Hoopedia picks against a clear majority", () => {
  assert.equal(disagrees(0.6, three, "LAL", "DAL"), true);
  assert.equal(disagrees(0.4, three, "LAL", "DAL"), false);
  assert.equal(disagrees(0.6, [vote("LAL", 0.4), vote("DAL", 0.6)], "LAL", "DAL"), false);   // tied
  assert.equal(disagrees(undefined, three, "LAL", "DAL"), false);
  assert.equal(disagrees(0.6, [], "LAL", "DAL"), false);
});

test("a started game uses the locked snapshot, never a later prediction", () => {
  assert.equal(hoopediaWin({ has_snapshot: true, snap_win: 0.3, home_win: 0.7 }, true), 0.3);
  assert.equal(hoopediaWin({ has_snapshot: false, snap_win: null, home_win: 0.7 }, true), undefined);
  assert.equal(hoopediaWin({ has_snapshot: false, snap_win: null, home_win: 0.7 }, false), 0.7);
});

test("icons on the court stay inside and none hides another", () => {
  const xs = [68, 68, 68, 69, 69, 70, 70, 72, 72, 72, 72, 72, 72, 72, 72, 73, 74, 76, 78, 82].map((p) => p * 3.2);   // a real, crowded game
  const ys = standApart(xs, 24, 170);
  assert.ok(ys.every((y) => y >= 12 && y <= 158));
  for (let i = 0; i < xs.length; i++) for (let k = 0; k < i; k++) assert.ok(Math.hypot(xs[i] - xs[k], ys[i] - ys[k]) > 7, `${i} and ${k}`);
  assert.deepEqual(standApart([], 24, 170), []);
  assert.equal(standApart([50], 24, 170).length, 1);
});
