import test from "node:test";
import assert from "node:assert/strict";
import { logPosition, modelPath, money } from "../src/models.ts";

test("a model's address comes from its name", () => {
  assert.equal(modelPath("Qwen3.7 Plus"), "/ai/qwen3-7-plus");
  assert.equal(modelPath("ERNIE 5.5 Flash Preview"), "/ai/ernie-5-5-flash-preview");
});
test("small prices keep two digits", () => {
  assert.deepEqual([12.345, 0.0346, 0.0042, 0.00053, 0].map(money), ["$12.35", "$0.035", "$0.0042", "$0.00053", "$0"]);
});
test("a log scale puts the geometric middle in the middle", () => {
  assert.ok(Math.abs(logPosition(0.01, 0.001, 0.1) - 0.5) < 1e-9);
});
