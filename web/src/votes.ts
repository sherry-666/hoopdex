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

/** Moves sorted positions apart until neighbours are `gap` away, each as little as possible, and all within lo–hi. */
export function spread(xs: number[], gap: number, lo: number, hi: number): number[] {
  // With i * gap taken off, "far enough apart" is "not falling": neighbours that fall share their average.
  const groups: { sum: number; n: number }[] = [];
  xs.forEach((x, i) => {
    groups.push({ sum: x - i * gap, n: 1 });
    for (let k = groups.length - 1; k > 0 && groups[k - 1].sum / groups[k - 1].n > groups[k].sum / groups[k].n; k--) {
      const g = groups.pop()!;
      groups[k - 1] = { sum: groups[k - 1].sum + g.sum, n: groups[k - 1].n + g.n };
    }
  });
  const top = Math.max(lo, hi - (xs.length - 1) * gap);
  return groups.flatMap((g) => new Array<number>(g.n).fill(Math.min(top, Math.max(lo, g.sum / g.n)))).map((x, i) => x + i * gap);
}
