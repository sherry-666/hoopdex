import assert from "node:assert/strict";
import test from "node:test";
import { lastGames, nextGame, standout } from "../src/playerCard.ts";

const game = (pts, won = true, more = {}) => ({ pts, min: 30, dnp_reason: null, team_score: won ? 110 : 90, opp_score: 100, ...more });

test("the headline is what he stands out in most, and only a true leader is called one", () => {
  assert.deepEqual(standout({ pts_36: 0.995, usg_pct: 1, reb_36: 0.6 }), { key: "usg_pct", pct: 100 });
  assert.deepEqual(standout({ pts_36: 0.9999 }), { key: "pts_36", pct: 99 });
  assert.equal(standout({ pts_36: 0.89, ast_36: null }), null);
});

test("recent form counts only games he played", () => {
  const out = game(null, true, { min: null, dnp_reason: "Injury" });
  assert.deepEqual(lastGames([out, game(39), game(42), game(42), game(27, false), game(45), game(2)]), { n: 5, pts: 39, won: 4, lost: 1 });
  assert.equal(lastGames([out, game(39), game(42)]), null);
});

test("the next game is the team's earliest one not over", () => {
  const g = (id, away, home, tipoff, completed = false) => ({ game_id: id, away_team: away, home_team: home, tipoff, completed });
  const all = [g("3", "LAL", "PHI", "2026-12-26T01:00Z"), g("1", "LAL", "IND", "2026-12-22T01:00Z", true), g("2", "DEN", "LAL", "2026-12-24T03:00Z")];
  assert.equal(nextGame(all, "LAL").game_id, "2");
  assert.equal(nextGame(all, "BOS"), null);
});
