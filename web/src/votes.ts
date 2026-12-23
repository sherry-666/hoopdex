import type { ScheduledGame } from "./api";

type VoteLike = { winner: string | null; home_win_prob: number | null };

/** How the models split on one game: abstentions are left out, the average is of their home win probabilities. */
export function tally(votes: VoteLike[], away: string, home: string) {
  const valid = votes.filter((v) => v.winner && v.home_win_prob != null);
  const count = (team: string) => valid.filter((v) => v.winner === team).length;
  const a = count(away), h = count(home);
  return {
    n: valid.length, away: a, home: h, majority: a === h ? null : a > h ? away : home,
    mean: valid.length ? valid.reduce((s, v) => s + v.home_win_prob!, 0) / valid.length : null,
  };
}

/** Hoopedia's home win probability for a schedule row: the locked snapshot, or before tipoff the current prediction. */
export function hoopediaWin(g: Pick<ScheduledGame, "has_snapshot" | "snap_win" | "home_win">, started: boolean) {
  return g.has_snapshot ? (g.snap_win ?? g.home_win) : started ? undefined : g.home_win;
}

/** Whether Hoopedia picks one team and most AI models the other. A tied vote is no majority, so no disagreement. */
export function disagrees(homeWin: number | null | undefined, votes: VoteLike[], away: string, home: string) {
  const { majority } = tally(votes, away, home);
  return homeWin != null && majority != null && (homeWin >= 0.5 ? home : away) !== majority;
}

/** Heights for icons whose places across are fixed: those that would cover each other move up or down, as far apart as
 *  a box of this height allows. xs must be sorted. The same input always gives the same picture. */
export function standApart(xs: number[], size: number, height: number): number[] {
  const lo = size / 2, hi = height - size / 2;
  // Start spread out in an order that puts neighbours far from each other, then push the ones that touch apart.
  const ys = xs.map((_, i) => lo + ((0.5 + i * 0.618034) % 1) * (hi - lo));
  for (let round = 0; round < 300; round++) {
    const push = xs.map(() => 0);
    for (let i = 0; i < xs.length; i++)
      for (let k = i + 1; k < xs.length && xs[k] - xs[i] < size; k++) {
        const dy = ys[k] - ys[i], near = size - Math.hypot(xs[k] - xs[i], dy);
        if (near <= 0) continue;
        const step = (dy < 0 ? -1 : 1) * near * 0.25;
        push[i] -= step;
        push[k] += step;
      }
    push.forEach((d, i) => { ys[i] = Math.min(hi, Math.max(lo, ys[i] + d)); });
  }
  return ys;
}
