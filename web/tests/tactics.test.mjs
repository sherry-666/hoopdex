import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { dots, duration, FIVE, frames, HEIGHT, isDefense, px, scene, timeline, variantPlay, versus, weakSpot, WIDTH } from "../src/tacticsLab.ts";

const raw = JSON.parse(readFileSync(new URL("../../ballstats/playbook.json", import.meta.url), "utf8"));
const book = { ...raw, ...Object.fromEntries(["offense", "defense"].map((side) => [side, raw[side].map((t) => ({ ...t, side }))])) };
const all = [...book.offense, ...book.defense];
// Every diagram in both languages, as the app gets them: the words decide how long a step stays.
const plays = ["zh", "en"].flatMap((lang) => all.flatMap((t) => {
  const say = (p) => ({ ...p, opening: p.opening?.[lang], steps: p.steps.map((s) => ({ ...s, text: s.text?.[lang] })) });
  return [[`${t.id} (${lang})`, t, say(t)], ...t.variants.map((v) => [`${t.id} / ${v.name.en} (${lang})`, t, say(variantPlay(t, v))])];
}));
const near = (a, b, most) => Math.hypot(a[0] - b[0], a[1] - b[1]) <= most;

test("every tactic and variant draws a picture for the start and each step", () => {
  for (const [name, t, play] of plays) {
    const pictures = frames(play);
    assert.equal(pictures.length, play.steps.length + 1, name);
    for (const [i, f] of pictures.entries()) {
      const lines = [f.run, f.dribble, f.screen, f.pass, f.heads, f.shift, f.shiftHeads, f.shot].join("");
      assert.doesNotMatch(lines + dots(f.players, 17), /NaN|undefined|Infinity/, `${name} ${i}`);
      assert.equal(isDefense(f.defenders), t.side === "defense", name);
      // Something moves in every step.
      if (i) assert.ok(lines || JSON.stringify(f.defenders) !== JSON.stringify(pictures[i - 1].defenders), `${name} ${i}`);
    }
    const passes = play.steps.flatMap((s) => s.passes ?? []);
    assert.equal(pictures.at(-1).ball, passes.length ? passes.at(-1)[1] : play.ball, name);
  }
});

test("a play in motion goes from its first picture to its last and starts over", () => {
  for (const [name, , play] of plays) {
    const beats = timeline(play), pictures = frames(play), total = duration(beats), first = scene(beats, 0), last = scene(beats, total - 1);
    assert.ok(total > 3000 && total < 13000, `${name}: ${total}`);
    assert.deepEqual(first.players, play.players, name);
    assert.deepEqual(first.defenders, play.defenders ?? {}, name);
    for (const [i, beat] of beats.entries()) for (const k of FIVE)      // everyone is there when a step ends
      assert.ok(near(scene(beats, beat.start + beat.length - 1).players[k], pictures[i + 1].players[k], 1e-6), `${name} ${i} ${k}`);
    assert.ok(first.fade === 1 && last.fade < 0.01, name);
    assert.deepEqual(scene(beats, total), first, name);
  }
});

test("nobody jumps, runs through a teammate or loses the ball", () => {
  for (const [name, , play] of plays) {
    const beats = timeline(play), total = duration(beats);
    let before = scene(beats, 0);
    for (let time = 20; time < total; time += 20) {
      const now = scene(beats, time), where = `${name} at ${time}`;
      for (const side of ["players", "defenders"]) for (const [k, p] of Object.entries(now[side])) {
        assert.ok(near(p, before[side][k], 1.2), `${where}: ${side} ${k} jumps`);
        for (const [other, q] of Object.entries(now[side])) assert.ok(other === k || !near(p, q, 0.8), `${where}: ${k} and ${other} in one place`);
      }
      assert.ok(near(now.ball, before.ball, 30), `${where}: the ball jumps`);
      assert.ok(now.star || FIVE.some((k) => near(now.ball, px(now.players[k]), 25)) || beats[now.step].passes.length, `${where}: nobody has the ball`);
      before = now;
    }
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
