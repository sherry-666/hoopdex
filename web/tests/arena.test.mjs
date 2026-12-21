import assert from "node:assert/strict";
import test from "node:test";
import { withFinals } from "../src/api.ts";

const line = () => ({games:0, correct:0, abstained:0, error_sum:0, brier:null, hit_rate:null});
const board = () => ({home:line(), standings:line(), consensus:line(), hoopedia:line(),
  models:{pass:line(), submitted:line(), missing:line()}});
const game = {game_id:"1", game_date:"2026-12-20", home:"CLE", away:"UTA", rank_home:true,
  hoopedia:0.7, picks:{pass:null, submitted:{home:false, prob:0.6}}};
const base = {pending:[game,game], boards:{season:board(), last7:board()}, games:[]};
const score = {state:"post", final:true, home:{team:"CLE",score:101}, away:{team:"UTA",score:98}};

test("ignore live, incomplete, mismatched, tied and already graded games", () => {
  for (const change of [{state:"in"}, {final:false}, {home:{team:"BOS",score:101}},
      {home:{team:"CLE",score:98}}, {home:{team:"CLE",score:0}}])
    assert.equal(withFinals(base,{1:{...score,...change}}),base);
  const graded = {...base, games:[game]};
  assert.equal(withFinals(graded,{1:score}),graded);
});

test("one final in both windows, preserving abstentions and explicit winner", () => {
  const result = withFinals(base,{1:score});
  assert.equal(result.provisional,1);
  assert.equal(result.games[0].winner,"CLE");
  for (const b of Object.values(result.boards)) {
    assert.equal(b.models.pass.abstained,1);
    assert.equal(b.models.pass.brier,0.25);
    assert.equal(b.models.missing.games,0);
    assert.equal(b.models.submitted.correct,0);
    assert.equal(b.models.submitted.brier,0.16);
    assert.equal(b.consensus.correct,1);
    assert.equal(b.hoopedia.correct,1);
    assert.equal(b.standings.correct,1);
  }
  assert.equal(base.boards.season.home.games,0);
  assert.equal(withFinals({...base,games:undefined},{1:score}).boards.season.home.games,1);
});
