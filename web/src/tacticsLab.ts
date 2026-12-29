// The diagrams of the Tactics Lab: where the ten stand after each step and the lines that led there. The tactics come
// from ballstats/playbook.json, in feet from the hoop as in court.ts; here a foot is ten units and (0, 0) is a corner.

export type Point = [number, number];
type Five<T> = Record<string, T>;                 // by position, "1" to "5"
type Move = ["dribble" | "cut" | "screen", number, number];

export interface Step { text: string; moves?: Five<Move>; passes?: [number, number][]; shot?: number; defenders?: Five<Point> }
export interface TacticRole { title: string; job: string; must: string[]; plus: string[] }
export interface WeakSpot { at: Point; r: number; label: string; above?: boolean }
export interface Tactic {
  id: string; side: "offense" | "defense"; name: string; name_en: string; kind: string; tag: string; intro: string;
  good: string; bad: string; rep: string; variants: { name: string; name_en: string; text: string }[]; roles: TacticRole[];
  players: Five<Point>; ball: number; defenders?: Five<Point>; weak?: WeakSpot[];
  opening?: string; steps: Step[];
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
  text: string | null;                            // null: the starting spots, when the tactic has no words of its own for them
  players: Five<Point>; defenders: Five<Point> | null; ball: number;
  run: string; dribble: string; screen: string; pass: string; heads: string; shift: string; shiftHeads: string; shot: string;
}

/** Every picture of a tactic: the starting spots, then one per step. */
export function frames(t: Tactic): Frame[] {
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
      for (const k of FIVE) {
        const p = px(defenders[k]), q = px(step.defenders[k]);
        if (Math.hypot(p[0] - q[0], p[1] - q[1]) <= 55) continue;     // a step or two needs no arrow
        const [a, b, u] = between(p, q, 17, 21);
        f.shift += line(a, b);
        f.shiftHeads += arrow(b, u);
      }
      defenders = step.defenders;
    }
    if (step.shot) f.shot = star(px(next[step.shot]), 34);
    players = next;
    out.push({ ...f, text: step.text, players, defenders, ball });
  }
  return out;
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
