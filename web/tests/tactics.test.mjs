import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { dots, frames, HEIGHT, versus, weakSpot, WIDTH } from "../src/tacticsLab.ts";

const raw = JSON.parse(readFileSync(new URL("../../ballstats/playbook.json", import.meta.url), "utf8"));
const book = { ...raw, ...Object.fromEntries(["offense", "defense"].map((side) => [side, raw[side].map((t) => ({ ...t, side }))])) };
const all = [...book.offense, ...book.defense];

test("every tactic draws a picture for the start and each step", () => {
  for (const t of all) {
    const pictures = frames(t);
    assert.equal(pictures.length, t.steps.length + 1, t.id);
    for (const [i, f] of pictures.entries()) {
      const lines = [f.run, f.dribble, f.screen, f.pass, f.heads, f.shift, f.shiftHeads, f.shot].join("");
      assert.doesNotMatch(lines + dots(f.players, 17), /NaN|undefined|Infinity/, `${t.id} ${i}`);
      assert.equal(!!f.defenders, t.side === "defense", t.id);
      // Something moves in every step.
      if (i) assert.ok(lines || JSON.stringify(f.defenders) !== JSON.stringify(pictures[i - 1].defenders), `${t.id} ${i}`);
    }
    const passes = t.steps.flatMap((s) => s.passes ?? []);
    assert.equal(pictures.at(-1).ball, passes.length ? passes.at(-1)[1] : t.ball, t.id);
  }
});

test("a step's players are where its moves and the steps before put them", () => {
  const horns = book.offense.find((t) => t.id === "horns"), [start, one, two] = frames(horns);
  assert.deepEqual(start.players["4"], [-8, 15]);
  assert.deepEqual(one.players["4"], [-4, 25]);
  assert.deepEqual(two.players["4"], [-9, 26]);
  assert.deepEqual(two.players["2"], start.players["2"]);
  assert.ok(one.screen && !one.run && two.dribble && two.run);
});

test("the names of the open spots stay inside the picture in both languages", () => {
  for (const t of book.defense) for (const w of t.weak) for (const lang of ["zh", "en"]) {
    const s = weakSpot({ ...w, label: w.label[lang] });
    const half = [...s.label].reduce((n, c) => n + (c > "\u2e80" ? 15 : 8.2), 0) / 2;
    assert.ok(s.labelX - half >= 0 && s.labelX + half <= WIDTH && s.labelY < HEIGHT, `${t.id} ${s.label}`);
  }
});

test("both sides of a matchup agree on who has the edge", () => {
  for (const o of book.offense) for (const row of versus(book, o)) {
    const back = versus(book, row.other).find((r) => r.other.id === o.id);
    assert.equal(back.edge + row.edge, 0);
    assert.equal(back.score, row.score);
  }
  const edges = versus(book, book.defense[0]).map((r) => Math.abs(r.edge));
  assert.deepEqual(edges, [...edges].sort((a, b) => b - a));
});
