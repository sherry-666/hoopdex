// The moving diagrams of the Tactics Lab: where the ten stand after each step, the lines that led there and everyone's
// place at any moment in between. The tactics come from ballstats/playbook.json, in feet from the hoop as in court.ts;
// here a foot is ten units and (0, 0) is a corner.

export type Point = [number, number];
type Five<T> = Record<string, T>;                 // by position, "1" to "5"
type Move = ["dribble" | "cut" | "screen", number, number];

export interface Step { text?: string; moves?: Five<Move>; passes?: [number, number][]; shot?: number; defenders?: Five<Point> }
/** What it takes to draw one: every tactic is a play, and so is each of its variants. */
export interface Play { players: Five<Point>; ball: number; defenders?: Five<Point>; opening?: string; steps: Step[] }
/** A variant starts from its tactic's spots unless it has its own. For an offense `defenders` are the few who matter. */
export interface Variant extends Partial<Play> { name: string; name_en: string; text: string; steps: Step[] }
export interface TacticRole { title: string; job: string; must: string[]; plus: string[] }
export interface WeakSpot { at: Point; r: number; label: string; above?: boolean }
export interface Tactic extends Play {
  id: string; side: "offense" | "defense"; name: string; name_en: string; kind: string; tag: string; intro: string;
  good: string; bad: string; rep: string; variants: Variant[]; roles: TacticRole[]; weak?: WeakSpot[];
}
export interface Cell { score: number; why: string }
export interface Playbook {
  attributes: Record<string, { name: string; tip: string }>;
  offense: Tactic[]; defense: Tactic[];
  verdicts: Record<string, string>; note: string;
  counters: Record<string, Record<string, Cell>>;
}

export const FIVE = ["1", "2", "3", "4", "5"];
export const WIDTH = 500, HEIGHT = 382;
export const COURT = "M0 390V0H500V390M170 0V190H330V0M190 190a60 60 0 0 0 120 0M210 52.5a40 40 0 0 0 80 0"
  + "M30 0V142A237.5 237.5 0 0 0 470 142V0";

export const px = ([x, y]: Point): Point => [x * 10 + WIDTH / 2, y * 10 + 52.5];
const at = (p: Point) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`;

/** The part of a line that stays clear of the markers at both ends, and its direction. */
function between(a: Point, b: Point, start: number, end: number): [Point, Point, Point] {
  const dx = b[0] - a[0], dy = b[1] - a[1], n = Math.hypot(dx, dy) || 1, u: Point = [dx / n, dy / n];
  if (n < start + end + 4) start = end = n * 0.2;
  return [[a[0] + u[0] * start, a[1] + u[1] * start], [b[0] - u[0] * end, b[1] - u[1] * end], u];
}
const line = (a: Point, b: Point) => `M${at(a)}L${at(b)}`;
const arrow = (tip: Point, u: Point, k = 11) => {
  const back: Point = [tip[0] - u[0] * k, tip[1] - u[1] * k], w = k * 0.6;
  return `M${at(tip)}L${at([back[0] - u[1] * w, back[1] + u[0] * w])}L${at([back[0] + u[1] * w, back[1] - u[0] * w])}Z`;
};
/** A dribble is drawn as a wave, straight again just before the arrow. */
function wave(a: Point, b: Point) {
  const n = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, u: Point = [(b[0] - a[0]) / n, (b[1] - a[1]) / n];
  const parts = Math.max(12, Math.round(n / 3));
  let d = `M${at(a)}`;
  for (let i = 1; i <= parts; i++) {
    const s = i / parts, off = s > 0.92 ? 0 : Math.sin((s * n) / 5.2) * (n < 70 ? 3 : 6);
    d += `L${at([a[0] + u[0] * n * s - u[1] * off, a[1] + u[1] * n * s + u[0] * off])}`;
  }
  return d;
}
const star = (c: Point, r: number) => Array.from({ length: 20 }, (_, i) => {
  const a = (i * Math.PI) / 10 - 0.2, q = i % 2 ? r * 0.68 : r;
  return (i ? "L" : "M") + at([c[0] + q * Math.cos(a), c[1] + q * Math.sin(a)]);
}).join("") + "Z";

/** Circles or squares for the five of a small diagram. */
export const dots = (five: Five<Point>, r: number) => FIVE.map((k) => {
  const [x, y] = px(five[k]);
  return `M${at([x - r, y])}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;
}).join("");
export const squares = (five: Five<Point>, r: number) => FIVE.map((k) => {
  const [x, y] = px(five[k]);
  return `M${at([x - r, y - r])}h${2 * r}v${2 * r}h${-2 * r}Z`;
}).join("");

export interface Frame {
  text: string | null;
  players: Five<Point>; defenders: Five<Point> | null; ball: number;
  run: string; dribble: string; screen: string; pass: string; heads: string; shift: string; shiftHeads: string; shot: string;
}

/** A diagram about a defense shows all five of them; one about an offense at most the few defenders who matter. */
export const isDefense = (defenders?: Five<Point> | null) => Object.keys(defenders ?? {}).length === FIVE.length;

export const variantPlay = (t: Tactic, v: Variant): Play =>
  ({ players: v.players ?? t.players, ball: v.ball ?? t.ball, defenders: v.defenders ?? t.defenders, steps: v.steps });

/** Every picture of a play: the starting spots, then one per step. */
export function frames(t: Play): Frame[] {
  let players = t.players, defenders = t.defenders ?? null, ball = t.ball;
  const none = { run: "", dribble: "", screen: "", pass: "", heads: "", shift: "", shiftHeads: "", shot: "" };
  const out: Frame[] = [{ ...none, text: t.opening ?? null, players, defenders, ball }];
  for (const step of t.steps) {
    const f = { ...none }, moves = step.moves ?? {}, next = { ...players };
    for (const [k, [kind, x, y]] of Object.entries(moves)) {
      next[k] = [x, y];
      const [a, b, u] = between(px(players[k]), px(next[k]), 17, kind === "screen" ? 19 : 21);
      if (kind === "screen") {
        f.screen += line(a, b) + line([b[0] - u[1] * 14, b[1] + u[0] * 14], [b[0] + u[1] * 14, b[1] - u[0] * 14]);
        continue;
      }
      if (kind === "dribble") f.dribble += wave(a, b); else f.run += line(a, b);
      f.heads += arrow(b, u);
    }
    for (const [from, to] of step.passes ?? []) {
      // Off the dribble the pass leaves from where the drive ended, otherwise from where the passer stood.
      const source = moves[from]?.[0] === "dribble" ? next[from] : players[from];
      const [a, b, u] = between(px(source), px(next[to]), 20, 24);
      f.pass += line(a, b);
      f.heads += arrow(b, u);
      ball = to;
    }
    if (defenders && step.defenders) {
      for (const [k, to] of Object.entries(step.defenders)) {
        const p = px(defenders[k]), q = px(to);
        if (Math.hypot(p[0] - q[0], p[1] - q[1]) <= 55) continue;     // a step or two needs no arrow
        const [a, b, u] = between(p, q, 17, 21);
        f.shift += line(a, b);
        f.shiftHeads += arrow(b, u);
      }
      defenders = { ...defenders, ...step.defenders };
    }
    if (step.shot) f.shot = star(px(next[step.shot]), 34);
    players = next;
    out.push({ ...f, text: step.text ?? null, players, defenders, ball });
  }
  return out;
}

// ---------- a play in motion: times in ms ----------
const LEAD = 250, START = 900;                    // a step's lines show this long before anyone moves, the first one's longer...
const HOLD = 350, END = 1300;                     // ...and its last picture stays this long, the play's last one longer
const FADE = 200, SHOT = 650;

interface Flight { from: string; to: string; start: number; end: number }
/** One step on the clock. Everything but `start` counts from the start of the step. */
export interface Beat { before: Frame; after: Frame; start: number; lead: number; move: number; passes: Flight[]; shot: number | null; length: number }

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const feet = (a: Point, b: Point) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const mix = (a: Point, b: Point, s: number): Point => [a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s];
const ease = (s: number) => (s < 0.5 ? 2 * s * s : 1 - 2 * (1 - s) ** 2);
/** Long enough to read a step's words once; the play comes round again. */
const reading = (text: string | null) => (text ? clamp([...text].reduce((n, c) => n + (c > "\u2e80" ? 100 : 38), 0), 1700, 3200) : 0);

/** The steps of a play one after the other: the players run, the ball follows its passes, then the shot. */
export function timeline(p: Play): Beat[] {
  const all = frames(p);
  let start = 0;
  return p.steps.map((step, i) => {
    const before = all[i], after = all[i + 1], moves = step.moves ?? {};
    const far = Math.max(0, ...FIVE.map((k) => feet(before.players[k], after.players[k])),
      ...Object.keys(before.defenders ?? {}).map((k) => feet(before.defenders![k], after.defenders![k])));
    const lead = i ? LEAD : START;
    const move = far ? clamp(far * 65, 550, 1500) : 0;
    let clock = 0;
    const passes = (step.passes ?? []).map(([a, b]): Flight => {
      const from = String(a), to = String(b), time = clamp(feet(before.players[from], after.players[to]) * 30, 280, 750);
      // A driver passes once he has stopped; a cutter gets the ball where his cut ends.
      const leaves = Math.max(clock, moves[from]?.[0] === "dribble" ? move : 0, moves[to] ? move - time : 0);
      clock = leaves + time;
      return { from, to, start: lead + leaves, end: lead + clock };
    });
    const done = lead + Math.max(move, clock), shot = step.shot ? done + 250 : null;
    const length = Math.max((shot == null ? done : shot + SHOT) + HOLD, reading(after.text)) + (i === p.steps.length - 1 ? END : 0);
    const beat = { before, after, start, lead, move, passes, shot, length };
    start += length;
    return beat;
  });
}
export const duration = (beats: Beat[]) => beats.reduce((n, b) => n + b.length, 0);

export interface Scene { step: number; frame: Frame; players: Five<Point>; defenders: Five<Point>; ball: Point; air: number; star: string; fade: number }

/** Everyone's place at a moment of the play. `air`: how high a shot is, 0 to 1. `fade`: how visible it all is at the cut back to the start. */
export function scene(beats: Beat[], time: number): Scene {
  const total = duration(beats), now = time % total;
  let step = beats.length - 1;
  while (step > 0 && beats[step].start > now) step--;
  const beat = beats[step], t = now - beat.start, { before, after } = beat;
  const ran = (at: number) => (beat.move ? ease(clamp((at - beat.lead) / beat.move, 0, 1)) : 1);
  const spot = (k: string, at: number) => mix(before.players[k], after.players[k], ran(at));
  const place = (from: Five<Point>, to: Five<Point>) => Object.fromEntries(Object.keys(from).map((k) => [k, mix(from[k], to[k], ran(t))]));

  // The ball sits beside its holder, on the side away from the diagram's own marks, and travels straight.
  const beside = ([x, y]: Point): Point => [x + 15, y + (isDefense(before.defenders) ? 15 : -15)];
  const held = (k: string, at: number) => beside(px(spot(k, at)));
  let ball = held(String(before.ball), t), air = 0;
  for (const p of beat.passes) {
    if (t < p.start) break;
    ball = t < p.end ? mix(held(p.from, p.start), held(p.to, p.end), (t - p.start) / (p.end - p.start)) : held(p.to, t);
  }
  if (beat.shot != null && t >= beat.shot) {
    const s = Math.min(1, (t - beat.shot) / SHOT);
    ball = mix(ball, px([0, 0]), s);
    air = Math.sin(s * Math.PI);
  }
  return { step, frame: after, players: place(before.players, after.players), defenders: before.defenders ? place(before.defenders, after.defenders!) : {},
    ball, air, star: beat.shot != null && t >= beat.shot - 250 ? after.shot : "", fade: Math.min(1, (total - now) / FADE) };
}

/** The circle of a spot a defense leaves open, with its name below (or above) it and inside the picture. */
export function weakSpot({ at: point, r, label, above }: WeakSpot) {
  const [x, y] = px(point), half = [...label].reduce((w, c) => w + (c > "\u2e80" ? 15 : 8.2), 0) / 2 + 4;
  return { x, y, r: r * 10, label, labelX: Math.min(Math.max(x, half), WIDTH - half), labelY: above ? y - r * 10 - 6 : y + r * 10 + 15 };
}

/** A tactic's opponents, the clearest first. `edge` is from this tactic's side: above 0 it has the better of it. */
export function versus(book: Playbook, t: Tactic) {
  const offense = t.side === "offense";
  return book[offense ? "defense" : "offense"].map((other) => {
    const cell = offense ? book.counters[t.id][other.id] : book.counters[other.id][t.id];
    return { other, why: cell.why, score: cell.score, edge: offense ? cell.score : -cell.score };
  }).sort((a, b) => Math.abs(b.edge) - Math.abs(a.edge));
}
export const signedScore = (v: number) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v);
