import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

const src = new URL("../src/", import.meta.url);
const read = f => readFileSync(new URL(f, src), "utf8");
const strings = s => [...s.matchAll(/"((?:[^"\\\n]|\\.)*)"/g)].map(m => JSON.parse(`"${m[1]}"`));
const files = readdirSync(src, { recursive: true }).filter(f => /\.tsx?$/.test(f) && f !== "i18n.tsx");
const known = new Set([...read("i18n.tsx").matchAll(/"((?:[^"\\\n]|\\.)*)"\s*:/g)].map(m => JSON.parse(`"${m[1]}"`)));

test("every literal passed to t() or <Loading what> has English text", () => {
  const missing = [];
  for (const f of files) {
    const s = read(f);
    // The first argument of t(...): one string, or a ternary between strings.
    for (const m of s.matchAll(/\bt\(((?:[^"(){}]*"(?:[^"\\\n]|\\.)*")+)/g))
      for (const k of strings(m[1])) if (/[\u4e00-\u9fff]/.test(k) && !known.has(k)) missing.push(`${f}: ${k}`);
    for (const m of s.matchAll(/what="([^"]*)"/g)) if (!known.has(m[1])) missing.push(`${f}: ${m[1]}`);
  }
  assert.deepEqual(missing, []);
});

test("a nameless player is never shown as his id", async () => {
  const { playerName } = await import("../src/teams.ts");
  for (const v of [null, undefined, "", "1643721"]) {
    assert.equal(playerName(v, "en"), "Unknown player");
    assert.equal(playerName(v, "zh"), "未知球员");
  }
  assert.equal(playerName("LeBron James", "en"), "LeBron James");
});

test("no betting or prediction-market feed is read", () => {
  for (const f of files) assert.doesNotMatch(read(f), /polymarket|sportsbook|kalshi|"\/api\/odds/i, f);
});
