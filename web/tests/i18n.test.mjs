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

test("Polymarket is only for the game page: the server and the AI models never get it", () => {
  const may = new Set(["market.ts", "components/MarketPanel.tsx"]);
  for (const f of files) assert.doesNotMatch(read(f), may.has(f) ? /sportsbook|kalshi/i : /polymarket\.com|sportsbook|kalshi|"\/api\/odds/i, f);
  const server = new URL("../../ballstats/", import.meta.url);
  for (const f of readdirSync(server, { recursive: true }).filter((f) => /\.(py|sql|md|txt|json)$/.test(f)))
    // the privacy policy has to name Polymarket, as visitors' browsers contact it; it may not link to it
    assert.doesNotMatch(readFileSync(new URL(f, server), "utf8"), f === "privacy.py" ? /polymarket\.com|kalshi/i : /polymarket|kalshi/i, f);
  assert.doesNotMatch(read("market.ts"), /POST|\/api\//);      // read from Polymarket, sent nowhere
});
