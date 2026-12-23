import assert from "node:assert/strict";
import test from "node:test";
import { ASK_AFTER_S, due, MAX_ASKS, recall, remember, SNOOZE_DAYS, snooze, snoozed } from "../src/pushPrompt.ts";

const DAY = 86_400_000;

test("the invitation waits for a while of use", () => {
  assert.equal(due({ seconds: 0, asks: 0, until: 0 }, 1), false);
  assert.equal(due({ seconds: ASK_AFTER_S - 1, asks: 0, until: 0 }, 1), false);
  assert.equal(due({ seconds: ASK_AFTER_S, asks: 0, until: 0 }, 1), true);
});

test("Not now puts it off, and it stops for good after a few times", () => {
  let m = { seconds: ASK_AFTER_S, asks: 0, until: 0 }, now = 1000;
  for (let i = 0; i < MAX_ASKS; i++) {
    assert.equal(due(m, now), true);
    m = snoozed(m, now);
    assert.equal(due(m, now + (SNOOZE_DAYS - 1) * DAY), false);
    now += SNOOZE_DAYS * DAY;
  }
  assert.equal(due(m, now + 999 * DAY), false);
});

test("it works, and remembers within the visit, when storage is blocked", () => {
  assert.deepEqual(recall(), { seconds: 0, asks: 0, until: 0 });
  remember({ seconds: 99, asks: 0, until: 0 });
  assert.equal(due(recall(), Date.now()), true);
  snooze();
  assert.equal(due(recall(), Date.now()), false);
});
