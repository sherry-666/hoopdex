import type { RecentGame, ScheduledGame } from "./api";

/* What the answer card on a player page says, worked out from the data the page already loads. */

const HEADLINE = ["pts_36", "usg_pct", "ast_36", "reb_36", "ts_pct", "blk_36", "stl_36", "fg3a_36"];

/** What he stands out in most among the league's regulars (at least the top tenth), as whole percent; 100 is the leader. */
export function standout(pcts: Record<string, number>): { key: string; pct: number } | null {
  let best: { key: string; pct: number } | null = null;
  for (const key of HEADLINE) {
    const v = pcts[key];
    if (v == null || v < 0.9) continue;
    const pct = v >= 1 ? 100 : Math.min(99, Math.floor(v * 100));
    if (!best || pct > best.pct) best = { key, pct };
  }
  return best;
}

export const played = (games: RecentGame[]) => games.filter((g) => !g.dnp_reason && !!g.min && g.pts != null);

/** Points per game and his team's record over the last `n` games he played; `games` is newest first. */
export function lastGames(games: RecentGame[], n = 5): { n: number; pts: number; won: number; lost: number } | null {
  const last = played(games).slice(0, n);
  if (last.length < 3) return null;
  const won = last.filter((g) => (g.team_score ?? 0) > (g.opp_score ?? 0)).length;
  return { n: last.length, pts: last.reduce((s, g) => s + g.pts!, 0) / last.length, won, lost: last.length - won };
}

/** His team's next game that is not over yet. */
export function nextGame(games: ScheduledGame[], team: string): ScheduledGame | null {
  return games.filter((g) => !g.completed && (g.home_team === team || g.away_team === team))
    .sort((a, b) => a.tipoff.localeCompare(b.tipoff))[0] ?? null;
}

export type PlayerTab = "overview" | "tactics" | "ability" | "games" | "career";
