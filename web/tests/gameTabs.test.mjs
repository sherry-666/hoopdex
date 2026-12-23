import assert from "node:assert/strict";
import test from "node:test";
import { gameTabs, openTab } from "../src/gameTabs.ts";

test("a finished game opens on its review, one still to play on the analysis", () => {
  assert.equal(openTab(null, gameTabs(true, true)), "review");
  assert.equal(openTab(null, gameTabs(true, false)), "analysis");
  assert.deepEqual(gameTabs(false, false), ["form", "teams"]);
});

test("a linked tab opens when the game has it, else the first one", () => {
  assert.equal(openTab("ai", gameTabs(true, true)), "ai");
  assert.equal(openTab("review", gameTabs(true, false)), "analysis");
  assert.equal(openTab("nonsense", gameTabs(true, false)), "analysis");
});
