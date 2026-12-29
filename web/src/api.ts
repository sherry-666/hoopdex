import { useQueries, useQuery } from "@tanstack/react-query";
import type { Playbook } from "./tacticsLab";

export type Side = "offense" | "defense";
export const SIDE_LABEL: Record<Side, string> = { offense: "进攻", defense: "防守" };

export interface RoleType {
  level: "family" | "archetype";
  type_id: number;
  name: string;
  n_fit: number;
  profile: Record<string, number>;
}
export interface Axis { method: "factor" | "lda"; axis: string; name: string; high: string; low: string }
export interface RolePlayer {
  player_id: number; name: string; team: string; minutes: number; in_fit: boolean;
  family_id: number; family_name: string; top_archetype_id: number; top_weight: number;
  style_label: string; weights: Record<string, number>;
  x: number; y: number; f1: number; f2: number; f3: number; l1: number; l2: number; l3: number;
}
export interface RoleView { families: RoleType[]; archetypes: RoleType[]; axes: Axis[]; players: RolePlayer[] }

export interface PlayerRow {
  player_id: number; name: string; team: string; gp: number; minutes: number; in_fit: boolean;
  pts_36: number | null; ts_pct: number | null; usg_pct: number | null;
  off_family: string | null; off_style: string | null; off_top: number | null;
  def_family: string | null; def_style: string | null; def_top: number | null;
  off_top_name: string | null; def_top_name: string | null;
  ovr: number | null; off: number | null; def: number | null;
}
export interface Power {
  side: Side; feature: string; name: string; description: string; grade: "S" | "A" | "B"; z: number; value: number | null;
}
export interface SideRole {
  family: string; style: string; top_weight: number; in_fit: boolean;
  mix: { id: number; name: string; weight: number }[];
  similar: { player_id: number; name: string; team: string; style_label: string; similarity: number }[];
  blend_weight: number | null; prior_season: string | null;
}
export interface PlayerDetail {
  player_id: number; name: string; team: string; gp: number; minutes: number; in_fit: boolean;
  stats: Record<string, number | null>; percentiles: Record<string, number>; compare_season: string;
  rating: SeasonRating | null; career_rating: CareerRating | null;
  roles: Partial<Record<Side, SideRole>>; powers: Power[];
  injury: Injury | null;
  shots: PlayerShots | null;
}
/** Made and attempted per area of the court with the league's percentage there; defense counts shots with him as the closest defender. */
export interface ShotArea { zone: string; made: number; att: number; league: number }
export interface PlayerShots { offense: ShotArea[]; defense: ShotArea[] }
export interface Injury {
  /** ESPN's (Out, Day-To-Day, Suspension) or, with `game`, the NBA's (Out, Doubtful, Questionable, Probable). */
  status: string; body_part: string | null; detail: string | null; side: string | null;
  reason?: string | null;
  /** From the NBA's official report: the game it is about (the team's next one) and when it was published. */
  game?: { date: string; opp: string; home: boolean; published_at: string } | null;
  return_date: string | null; short_comment: string | null; long_comment: string | null;
  reported_at: string | null; updated_at: string;
}
export interface RecentGame {
  game_id: string; game_date: string; team: string; opp: string; home: boolean; team_score: number | null; opp_score: number | null;
  started: boolean | null; dnp_reason: string | null; min: number | null; pts: number | null; reb: number | null; ast: number | null;
  stl: number | null; blk: number | null; tov: number | null; fgm: number | null; fga: number | null; fg3m: number | null;
  fg3a: number | null; ftm: number | null; fta: number | null; plus_minus: number | null;
}

export async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export interface SeasonRating {
  ovr: number; off: number; def: number; z: number; qualified: boolean; baseline_season: string; minutes: number; gp: number; model_version: string;
  detail: { form_from?: string; contribution: number; offense: number; defense: number; reliability: number;
    pie: number; ts: number; usg: number; net: number; league_ts: number;
    blend?: { weight: number; own_ovr: number; own_off: number; own_def: number; prior_ovr: number; prior_off: number; prior_def: number };
    blend_prior?: string;
    form?: { minutes: number; gp: number; evidence: number;
      recent_ovr: number; recent_off: number; recent_def: number;
      adj_ovr: number; adj_off: number; adj_def: number; base_ovr: number; base_off: number; base_def: number };
    off: { scoring: number; playmaking: number; off_rebounding: number; on_court: number;
      ortg: number; league_ortg: number; ast_pct: number; tov_pct: number; oreb_pct: number };
    def: { steals: number; blocks: number; def_rebounding: number; on_court: number;
      contest?: number; d_fga?: number; d_pm?: number; charges?: number; charges_36?: number;   // from 2015-16: opponents' FG% against him vs their norm
      drtg: number; league_drtg: number; stl_36: number; blk_36: number; dreb_pct: number } };
}
export interface CareerRating {
  peak: number; peak_from: string; peak_to: string; avg_ovr: number; career: number;
  off_career: number | null; off_peak: number | null; def_career: number | null; def_peak: number | null; seasons: number; qualified_seasons: number;
}
export interface SeasonInfo { season: string; players: number; qualified: number; has_views: boolean; has_teams: boolean; in_progress: boolean }
export interface CareerLine {
  season?: string; team?: string; age?: number | null;
  gp: number; gs: number | null; min: number | null; fgm: number; fga: number; fg3m: number; fg3a: number;
  ftm: number; fta: number; oreb: number | null; dreb: number | null; reb: number; ast: number; stl: number | null;
  blk: number | null; tov: number | null; pf: number; pts: number;
  ovr?: number | null; off?: number | null; def?: number | null; ovr_qualified?: boolean | null;
}
export interface Career {
  player: { name: string; first_season: string | null; last_season: string | null } | null;
  regular: CareerLine[]; playoffs: CareerLine[];
  career: Partial<Record<"regular" | "playoffs", CareerLine>>;
  rating: CareerRating | null;
}

export interface TeamStyle { style_id: number; name: string | null; description: string | null; centroid: Record<string, number> }
export interface TeamProfile {
  team: string; style_id: number; defense_tag: string; off_mix: Record<string, number>; def_mix: Record<string, number>;
  off_z: Record<string, number>; avg_ovr: number | null; rotation_minutes: number;
  ovr: number | null; off: number | null; def: number | null; ortg: number | null; drtg: number | null;
  system: Record<string, number> | null; blend_weight: number | null;
  core: { player_id: number; name: string; minutes: number; style: string | null; ovr: number | null; off?: number | null; def?: number | null }[];
}
export interface TeamView { styles: TeamStyle[]; teams: TeamProfile[]; archetypes: Record<Side, string[]> }
export const useTeams = (season: string | undefined) =>
  useQuery({ queryKey: ["teams", season], queryFn: () => get<TeamView>(`/api/teams/${season}`), enabled: !!season });

export const useSeasons = () => useQuery({ queryKey: ["seasons"], queryFn: () => get<SeasonInfo[]>("/api/seasons") });
export const usePlayerSeasons = (id: number) =>
  useQuery({ queryKey: ["player-seasons", id], queryFn: () => get<string[]>(`/api/player/${id}/seasons`) });
export const usePlayerUp = (id: number) =>
  useQuery({ queryKey: ["player-up", id], queryFn: () => get<{ ups: number }>(`/api/player/${id}/up`) });
export async function postPlayerUp(id: number): Promise<number> {
  const res = await fetch(`/api/player/${id}/up`, { method: "POST" });
  if (!res.ok) throw new Error(String(res.status));
  return (await res.json()).ups;
}
export const useCareer = (id: number) =>
  useQuery({ queryKey: ["career", id], queryFn: () => get<Career>(`/api/player/${id}/career`) });
export interface Standing {
  team: string; conf: "East" | "West"; rank: number; wins: number; losses: number; win_pct: number | null;
  games_behind: number | null; home: string | null; road: string | null; conf_record: string | null;
  last10: string | null; streak: string | null; pts_for: number | null; pts_against: number | null; clincher: string | null;
}
export interface RankedPlayer { player_id: number; name: string; team: string | null; gp: number; minutes: number; ovr: number; off: number | null; def: number | null; page: boolean;
  adj_ovr: number | null; adj_off: number | null; adj_def: number | null }   // recent-form adjustment in rating points
export interface Leader { player_id: number; name: string; team: string | null; gp: number; value: number; page: boolean; adj?: number | null }
export interface Rankings {
  season: string; updated_at: string; team_games: number; leaders: Record<string, Leader[]>; east: Standing[]; west: Standing[]; players: RankedPlayer[]; players_early: boolean;
}
export const useRankingSeasons = () =>
  useQuery({ queryKey: ["ranking-seasons"], queryFn: () => get<string[]>("/api/rankings/seasons") });
export const useRankings = (season: string | undefined) =>
  useQuery({ queryKey: ["rankings", season], queryFn: () => get<Rankings>(`/api/rankings/${season}`), enabled: !!season });
export const useRecentGames = (id: number) =>
  useQuery({ queryKey: ["recent", id], queryFn: () => get<RecentGame[]>(`/api/player/${id}/recent`) });
export const useRoleView = (season: string | undefined, side: Side) =>
  useQuery({ queryKey: ["roles", season, side], queryFn: () => get<RoleView>(`/api/roles/${season}/${side}`), enabled: !!season });
export const usePlayers = (season: string | undefined) =>
  useQuery({ queryKey: ["players", season], queryFn: () => get<PlayerRow[]>(`/api/players/${season}`), enabled: !!season });
export const useCareerTop = (by: "career" | "peak") =>
  useQuery({ queryKey: ["career-top", by], queryFn: () => get<PlayerRow[]>(`/api/career-top?by=${by}`) });
export type HallRow = PlayerRow & { titles: number; mvps: number; all_stars: number };
export const useHallOfFame = () =>
  useQuery({ queryKey: ["hall-of-fame"], queryFn: () => get<HallRow[]>("/api/hall-of-fame") });
export const usePlayer = (season: string | undefined, id: number) =>
  useQuery({ queryKey: ["player", season, id], queryFn: () => get<PlayerDetail>(`/api/players/${season}/${id}`), enabled: !!season });

/** The default season for the role explorer: the newest complete one with explorer views. */
/** The default season for the role explorer: the newest one with views, even while in progress. */
export function useSeason(): string | undefined {
  return useSeasons().data?.find((s) => s.has_views)?.season;
}
export const CAREER = "career";

/** The default season for lists and player pages: the newest one, even while in progress.
 *  Early in a season its ratings and roles blend with last season (ballstats/blend.py). */
export function useDefaultSeason(): string | undefined {
  return useSeasons().data?.[0]?.season;
}

export const seriesColor = (i: number) => `var(--series-${(i % 7) + 1})`;
export const pct = (v: number | null | undefined, digits = 0) => (v == null ? "—" : `${(v * 100).toFixed(digits)}%`);
export const num = (v: number | null | undefined, digits = 1) => (v == null ? "—" : v.toFixed(digits));

export interface TeamGame {
  game_id: string; season_type: number; opp: string; home: boolean; tipoff: string; game_date: string;
  completed: boolean; team_score: number | null; opp_score: number | null;
}
export interface TeamRosterRow {
  player_id: number; name: string | null /* no table has a name for him */; gp: number; minutes: number; ts_pct: number | null; pts_36: number | null;
  off_style: string | null; def_style: string | null; ovr: number | null; off: number | null; def: number | null;
  form_adj?: number | null;
  pts: number | null; reb: number | null; ast: number | null;
  injury: Pick<Injury, "status" | "body_part" | "detail" | "side" | "return_date" | "short_comment" | "reason" | "game"> | null;
  departed: boolean;   // played for the team, then was traded away
  avail: number;   // how much he counts toward the team's rating: 0 = left out, 1 = fully
}
export interface TeamPageData {
  team: string; season: string; seasons: string[]; games: TeamGame[]; roster: TeamRosterRow[];
  standing: { conf: "East" | "West"; rank: number; wins: number; losses: number; win_pct: number | null; home: string | null; road: string | null;
    last10: string | null; streak: string | null; pts_for: number | null; pts_against: number | null } | null;
  profile: { style_id: number; style_name: string | null; defense_tag: string; ovr: number | null; off: number | null; def: number | null;
    ortg: number | null; drtg: number | null };
}
export const useTeamSeasons = (team: string) =>
  useQuery({ queryKey: ["team-seasons", team], queryFn: () => get<string[]>(`/api/team/${team}/seasons`) });
export const useTeamPage = (team: string, season: string | undefined) =>
  useQuery({ queryKey: ["team-page", team, season], queryFn: () => get<TeamPageData>(`/api/team/${team}/${season}`), enabled: !!season });

interface Finish { kind: string; poss: number; share: number; ppp: number | null }
export interface Teammate { player_id: number; name: string }
export interface TeamFinish extends Finish {
  rank: number; of: number; league_ppp: number | null; leaders: (Teammate & { poss: number })[];
}
export interface Partner extends Teammate { passes: number; assists: number | null }
export interface PlayerTactics {
  team: string; plays: (Finish & { team_share: number; team_rank: number })[];
  sent: Partner[]; received: Partner[];
}
export const useTeamTactics = (team: string, season: string) =>
  useQuery({ queryKey: ["team-tactics", team, season],
    queryFn: () => get<{ team: string; plays: TeamFinish[] } | null>(`/api/team/${team}/${season}/tactics`) });
export const usePlayerTactics = (id: number, season: string) =>
  useQuery({ queryKey: ["player-tactics", id, season],
    queryFn: () => get<PlayerTactics[]>(`/api/player/${id}/tactics?season=${season}`) });

export interface RoleMatchupView {
  cells: { season: string; off_type: number; def_type: number; effect: number; spread: number | null }[];
  meta: { season: string; n_pairs: number; n_poss: number; mean_ppp: number; p_value: number | null; season_corr: number | null }[];
  offense: { type_id: number; name: string | null }[]; defense: { type_id: number; name: string | null }[];
}
// The Tactics Lab (ballstats/playbook.py): its text and diagrams, and the players who fit each position.
export const usePlaybook = (lang: "zh" | "en") =>
  useQuery({ queryKey: ["tactics", lang], queryFn: () => get<Playbook>(`/api/tactics?lang=${lang}`), staleTime: Infinity });
export interface TacticFits { season: string; fits: Record<string, { player_id: number; name: string }[][]> }
export const useTacticFits = () => useQuery({ queryKey: ["tactic-fits"], queryFn: () => get<TacticFits>("/api/tactics/fits") });

export const useRoleMatchups = () => useQuery({ queryKey: ["role-matchups"], queryFn: () => get<RoleMatchupView>("/api/roles/matchups") });

export interface RoleSynergyView {
  cells: { type_a: number; type_b: number; effect: number; se: number }[];
  meta: { n_pairs: number; n_poss: number; cv_gain: number; seasons: string[] } | null;
  types: { type_id: number; name: string | null }[];
}
export const useRoleSynergy = (side: Side) =>
  useQuery({ queryKey: ["role-synergy", side], queryFn: () => get<RoleSynergyView>(`/api/roles/synergy/${side}`) });

export interface PlayerHonor { award: string; team: string | null; n: number; seasons: string[] }
export interface TeamHonorRow { year: number | null; opponent: string | null; player_id: number | null; player: string | null; jersey: string | null; seasons: string | null }
export interface TeamHonors { champion: TeamHonorRow[]; conference: TeamHonorRow[]; division: TeamHonorRow[]; retired: TeamHonorRow[]; hof: TeamHonorRow[] }
export const usePlayerHonors = (id: number) =>
  useQuery({ queryKey: ["honors", id], queryFn: () => get<PlayerHonor[]>(`/api/player/${id}/honors`) });
export const useTeamHonors = (team: string) =>
  useQuery({ queryKey: ["team-honors", team], queryFn: () => get<TeamHonors>(`/api/team/${team}/honors`) });

export type Vote = Pick<ArenaPick, "model" | "name" | "winner" | "home_win_prob">;
export interface ScheduledGame {
  ai?: Vote[];
  snap_win?: number | null;
  game_id: string; game_date: string; tipoff: string; home_team: string; away_team: string; season_type: number;
  completed: boolean; home_score: number | null; away_score: number | null;
  home_win?: number;   // predicted home win probability, games still to play only
  home_ovr: number | null; away_ovr: number | null;   // team ratings
  has_snapshot: boolean;   // a stored prediction exists, so the game has a /predict/<game_id> page
}
/** Games from yesterday through the next two days (yesterday's may still be running when the new day starts). */
export const useSchedule = () => useQuery({ queryKey: ["schedule"], refetchInterval: 120000, queryFn: () => get<ScheduledGame[]>("/api/schedule?days=3&back=1") });

export interface RecordGame {
  game_id: string; game_date: string; away: string; home: string; home_win: number; margin: number;
  home_score: number; away_score: number; pick: string; pick_win: number; winner: string; correct: boolean;
}
export interface RecordStats { games: number; correct: number; home_correct: number; rank_correct: number; brier: number | null }
export interface PredictionRecord {
  all: RecordStats; last7: RecordStats;
  calibration: { lo: number; hi: number; games: number; predicted: number | null; actual: number | null }[];
  games: RecordGame[];
}
export const useRecord = () => useQuery({ queryKey: ["record"], queryFn: () => get<PredictionRecord>("/api/record") });

export interface GamePrediction {
  season: string; date: string; away: string; home: string;
  tipoff?: string | null;
  game_id?: string; snapshot_at?: string;   // set when the prediction is the stored snapshot
  /** The injury report the prediction was made with (players who could not play in full that day). */
  injuries?: { team: string; player_id: number; name: string; status: string; return_date: string | null; available: number; ovr: number | null; min: number | null }[];
  /** When the NBA's official report behind each team's list was published; null while the list is ESPN's. */
  injury_report?: Record<string, string | null>;
  home_edge: number; roster: number; form?: number; team_rating?: number; injury_hit: Record<string, number>; rest: number; altitude?: number; back_to_back: Record<string, boolean>; fit: number; matchup: number; margin: number; home_win: number;
  fit_items: Record<string, FitItem[]>; matchup_items: Record<string, MatchupItem[]>; component_cap: number;
  key_players: Record<string, { player_id: number; name: string; ovr: number }[]>;   // the five that count in fit and matchup
  best_player: Record<string, number | null>;   // highest-rated player who can play in full that day
}
export interface TeamSplit { games: number; ppg: number; opp_ppg: number; ortg: number; drtg: number; pace: number }
export interface TeamBody { height_cm: number | null; age: number | null; height_cm_healthy: number | null; age_healthy: number | null; missing: string[] }
export interface TeamCompare {
  date: string; season: string;
  body: Record<string, TeamBody>;   // rotation height / age counting only players able to play that day
  splits: Record<string, { home?: TeamSplit; road?: TeamSplit }>;   // per 100 possessions, games before that day
}
export const useCompare = (away: string, home: string, date: string | undefined) =>
  useQuery({ queryKey: ["compare", away, home, date], queryFn: () => get<TeamCompare>(`/api/compare/${away}/${home}?date=${date}`), enabled: !!date });
/** One game on ESPN's scoreboard: pre = not started, in = playing, post = final. */
export interface LiveScore {
  final?: boolean;
  state: "pre" | "in" | "post"; detail: string; period: number;
  home: { team: string; score: number; periods: number[] }; away: { team: string; score: number; periods: number[] };
}
/* Read straight from the browser: ESPN's public API allows cross-origin requests. */
const ESPN_ABBR: Record<string, string> = { NJ: "NJN", UTAH: "UTA", NO: "NOP", NY: "NYK", SA: "SAS", GS: "GSW", WSH: "WAS" };

/** Scores of the current game day by game id (ESPN scoreboard), refreshed every 20 s while the tab is open. */
export const useScores = () =>
  useQuery({
    queryKey: ["scores"], refetchInterval: 20_000, retry: false,
    queryFn: () => fetchScores(),
  });

async function fetchScores(day?: string) {
  const res = await fetch("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard" + (day ? "?dates=" + day.replaceAll("-", "") : ""));
  if (!res.ok) throw new Error(`ESPN ${res.status}`);
  const out: Record<string, LiveScore> = {};
  for (const e of (await res.json()).events ?? []) {
    const side: Record<string, LiveScore["home"]> = {};
    for (const c of e.competitions[0].competitors) {
      const ab: string = c.team.abbreviation;
      side[c.homeAway] = { team: ESPN_ABBR[ab] ?? ab, score: Number(c.score) || 0, periods: (c.linescores ?? []).map((p: { value: number }) => Math.round(p.value)) };
    }
    out[e.id] = {
      final: e.status.type.completed === true && e.status.type.name === "STATUS_FINAL",
      state: e.status.type.state, detail: e.status.type.shortDetail, period: e.status.period, home: side.home, away: side.away };
  }
  return out;
}

/** Form going into a game (ballstats/recent.py); only games before its date. */
export interface RecentResult { game_id: string; date: string; opp: string; home: boolean; score: number; opp_score: number; won: boolean; has_page: boolean }
type BoxLine = { min: number; pts: number; reb: number; ast: number };
export interface RecentForm {
  away: string; home: string; results: Record<string, RecentResult[]>;
  head_to_head: { games: { game_id: string; date: string; at: string; away_score: number; home_score: number; winner: string; has_page: boolean }[]; wins: Record<string, number> };
  players: (BoxLine & { player_id: number; name: string | null; games: number; log: (BoxLine & { date: string; opp: string; home: boolean })[] })[];
}
export const useRecent = (away: string, home: string, date: string, players: number[]) =>
  useQuery({ queryKey: ["recent", away, home, date, players.join()],
    queryFn: () => get<RecentForm>(`/api/recent/${away}/${home}?date=${date}&players=${players.join()}`) });
/** A finished game next to its locked prediction (ballstats/review.py). */
export interface ShotLine { made: number; att: number; pct: number | null; season: number | null }
export interface GameReview {
  game_id: string; home: string; away: string; home_score: number; away_score: number; winner: string;
  pick: string; pick_win: number; correct: boolean; expected_margin: number;
  box: boolean;   // box scores are in; without them only the verdict is known
  why?: Record<"zh" | "en", string[]>;
  shooting: Record<string, { fg: ShotLine; three: ShotLine }>;
  injuries: { team: string; player_id: number; name: string | null; status: string; expected: "out" | "doubt"; played: boolean; min: number }[];
  minutes: { team: string; player_id: number; name: string | null; expected: number; actual: number }[];
  scorers: Record<string, { player_id: number; name: string | null; min: number; pts: number; reb: number; ast: number }[]>;
}
export const useReview = (gameId: string | undefined, started: boolean) =>
  useQuery({ queryKey: ["review", gameId], enabled: !!gameId && started, queryFn: () => get<GameReview | null>(`/api/review/${gameId}`),
    refetchInterval: (query) => (query.state.data?.box ? false : 120_000) });
export const usePredictionById = (gameId: string) =>
  useQuery({ queryKey: ["predict-game", gameId], queryFn: () => get<GamePrediction>(`/api/predict/game/${gameId}`) });
export const usePrediction = (away: string, home: string, date: string | null) =>
  useQuery({ queryKey: ["predict", away, home, date], queryFn: () => get<GamePrediction>(`/api/predict/${away}/${home}${date ? `?date=${date}` : ""}`) });

/** Two key players of one team and what their kinds do together, in points per 100 possessions and points per game. */
export interface FitItem { team: string; side: Side; effect: number; points: number; a: { name: string; type: string | null }; b: { name: string; type: string | null } }
/** One team's key player on offence against the other's on defence. */
export interface MatchupItem { team: string; effect: number; points: number; off: { name: string; type: string | null }; def: { name: string; type: string | null } }

/* AI arena (ballstats/ai_arena.py): language models' picks through OpenRouter, graded against the final scores. */
export interface ArenaLine { error_sum: number | null; games: number; correct: number; hit_rate: number | null; abstained: number; brier: number | null }
/** The leaderboard (ballstats/arena_rank.py): predictors with enough games, best hit rate first, ties by Brier. `shared`: all compared on
 *  the same `games`; false while too few such games exist and each is scored on its own. */
export interface ArenaRanking { min_games: number; shared: boolean; games: number; order: string[]; lines: Record<string, ArenaLine>; home: ArenaLine; standings: ArenaLine }
export interface ArenaBoard { ranking: ArenaRanking; models: Record<string, ArenaLine>; consensus: ArenaLine; hoopedia: ArenaLine; home: ArenaLine; standings: ArenaLine }
export interface ArenaGame {
  game_id: string; game_date: string; home: string; away: string; home_score: number; away_score: number; winner: string;
  picks: Record<string, { home: boolean; prob: number } | null>; hoopedia: number | null;
}
type PendingGame = Omit<ArenaGame, "winner" | "home_score" | "away_score"> & { rank_home: boolean };
export interface AiArena {
  pending?: PendingGame[]; provisional?: number;
  season: string | null; models: { id: string; name: string }[];
  boards: { season: ArenaBoard; last7: ArenaBoard }; spend: { day: string; usd: number }[]; games: ArenaGame[];
}
export interface ArenaPick { model: string; name: string; winner: string | null; home_win_prob: number | null; reason: string | null; abstained: boolean; predicted_at: string; kept?: boolean }
export type Rounds = Record<"early"|"final",{picks:ArenaPick[];consensus:number|null}>;
export const useAiPicks = (gameId: string | undefined) =>
  useQuery({ queryKey: ["ai-picks", gameId], refetchInterval:60000, enabled: !!gameId,
    queryFn: () => get<{ rounds?:Rounds; game_id: string; picks: ArenaPick[]; consensus: number | null }>(`/api/ai-arena/game/${gameId}`) });

export const useArenaRecord = () => useFinals(useQuery({
  queryKey: ["ai-arena", "all"], refetchInterval: 60_000,
  queryFn: () => get<AiArena>("/api/ai-arena?full=true"),
}));

export interface ModelCall {
  game_id: string; game_date: string; home: string; away: string; home_score: number; away_score: number; winner: string;
  /** null: the model abstained */
  pick: string | null; prob: number | null; right_n: number; n: number;
  /** the first pick, when the last one names the other team */
  first?: string | null; reason?: string | null;
}
export interface ModelPageData {
  model: { id: string; name: string; maker: Record<"en" | "zh", string>; about: Record<"en" | "zh", string>; released: string;
    open_weights: boolean | null; context: number | null; thinking: boolean; price_in: number; price_out: number };
  place: number | null; ranked: number; shared: boolean; ranked_line: ArenaLine | null; line: ArenaLine; hoopedia: ArenaLine;
  cost: { usd: number; paid: number; each: number | null; since: string; tokens_in: number | null; tokens_out: number | null; place: number | null; priced: number } | null;
  field: { id: string; name: string; cost: number | null; hit_rate: number | null; place: number | null }[];
  review: { best: ModelCall | null; worst: ModelCall | null; named: number; right: number; sure: number | null; home: number; home_won: number;
    upsets: number; flips: number; flips_right: number };
  upcoming: { game_id: string; game_date: string; tipoff: string; home: string; away: string; pick: string; prob: number; reason: string | null }[];
  games: ModelCall[];
}
export const useModelPage = (slug: string) =>
  useQuery({ queryKey: ["ai-model", slug], retry: false, refetchInterval: 300_000, queryFn: () => get<ModelPageData>(`/api/ai-model/${slug}`) });

export type FeaturedStars = Record<string, (GamePrediction["key_players"][string][number] & { jersey?: boolean }) | null>;
export type FeaturedGame = ScheduledGame & { stars: FeaturedStars };
export const useFeaturedGame = (day: string) => useQuery({
  queryKey: ["featured-game", day], queryFn: () => get<FeaturedGame | null>("/api/featured-game"),
  refetchInterval: 600_000, retry: false,
});

type PredictionSummary = Pick<PredictionRecord, "all" | "last7"> & Pick<AiArena, "models" | "boards" | "pending" | "provisional">;
export const usePredictionSummary = () => useFinals(useQuery({
  queryKey: ["prediction-summary"], refetchInterval: 60_000,
  queryFn: () => get<PredictionSummary>("/api/prediction-summary"),
}));

type WithBoards = Pick<AiArena, "boards" | "pending"> & { games?: ArenaGame[] };

function useFinals<T extends WithBoards>(query: import("@tanstack/react-query").UseQueryResult<T>) {
  const current = useScores();
  // The undated scoreboard rolls over before a delayed import may have finished.
  const missing = (query.data?.pending ?? []).filter(g => !current.data?.[g.game_id]);
  const days = [...new Set(missing.map(g => g.game_date))];
  const older = useQueries({ queries: days.map(day => ({
    queryKey: ["scores", day], queryFn: () => fetchScores(day), retry: false,
    refetchInterval: 60_000, staleTime: 50_000,
  })) });
  const scores = Object.assign({}, ...older.map(q => q.data), current.data);
  return { ...query, data: query.data && withFinals(query.data, scores) };
}

type AddLine = (line: ArenaLine, home: boolean | null, prob?: number) => void;
/** Adds one more final to the ranking. Who is ranked, and on which kind of sample, stays as the server decided. */
function rankFinal(r: ArenaRanking, g: PendingGame, add: AddLine) {
  const picks: Record<string, { home: boolean; prob: number } | null> = { ...g.picks };
  const probs = Object.values(g.picks).flatMap((v) => (v ? [v.prob] : []));
  if (probs.length) {
    const prob = probs.reduce((x, y) => x + y) / probs.length;
    picks.consensus = { home: prob >= 0.5, prob };
  }
  if (g.hoopedia != null) picks.hoopedia = { home: g.hoopedia >= 0.5, prob: g.hoopedia };
  if (r.shared && r.order.some((id) => !(id in picks))) return;
  r.games++;
  for (const id of r.order) {
    if (!(id in picks)) continue;
    add(r.lines[id], picks[id]?.home ?? null, picks[id]?.prob);
  }
  add(r.home, true);
  add(r.standings, g.rank_home);
  r.order.sort((x, y) => (r.lines[y].hit_rate ?? 0) - (r.lines[x].hit_rate ?? 0) || (r.lines[x].brier ?? 9) - (r.lines[y].brier ?? 9));
}

// Mirror arena_rank.line on a copy. No score supplied by a browser is persisted.
export function withFinals<T extends WithBoards>(base: T, scores: Record<string, LiveScore>) {
  const seen = new Set(base.games?.map(g => g.game_id));
  const finals: ArenaGame[] = [];
  let boards = base.boards;
  for (const g of base.pending ?? []) {
    const s = scores[g.game_id];
    if (seen.has(g.game_id) || !s?.final || s.state !== "post" ||
        s.home?.team !== g.home || s.away?.team !== g.away) continue;
    const h = s.home.score, a = s.away.score;
    if (!Number.isInteger(h) || !Number.isInteger(a) || h <= 0 || a <= 0 || h === a) continue;
    if (!finals.length) boards = structuredClone(base.boards);
    seen.add(g.game_id);
    const won = h > a;
    finals.push({ ...g, home_score: h, away_score: a, winner: won ? g.home : g.away });
    function add(line: ArenaLine, home: boolean | null, prob = 0.5) {
      line.games++;
      if (home === null) line.abstained++;
      if (home === won) line.correct++;
      line.hit_rate = +(line.correct / line.games).toFixed(4);
      if (line.error_sum != null) {
        line.error_sum += (prob - Number(won)) ** 2;
        line.brier = +(line.error_sum / line.games).toFixed(4);
      }
    }
    // Pending games are limited to this season and the last three game days.
    for (const b of [boards.season, boards.last7]) {
      const probs: number[] = [];
      for (const [id, pick] of Object.entries(g.picks)) {
        if (pick) probs.push(pick.prob);
        if (b.models[id]) add(b.models[id], pick?.home ?? null, pick?.prob);
      }
      if (probs.length) {
        const p = probs.reduce((x, y) => x + y) / probs.length;
        add(b.consensus, p >= 0.5, p);
      }
      if (g.hoopedia != null) add(b.hoopedia, g.hoopedia >= 0.5, g.hoopedia);
      add(b.home, true);
      add(b.standings, g.rank_home);
      rankFinal(b.ranking, g, add);
    }
  }
  if (!finals.length) return base;
  const games = base.games && [...finals, ...base.games].sort((x, y) =>
    y.game_date.localeCompare(x.game_date) || y.game_id.localeCompare(x.game_id));
  return { ...base, boards, games, provisional: finals.length };
}

export type DaiDimension = 'speed' | 'burst' | 'vertical' | 'agility' | 'motor';
export interface DaiPoint {
  season: string; score: number | null; retention: number | null; games: number; minutes: number; date: string;
  parts: Partial<Record<DaiDimension,number>>; retained: Partial<Record<DaiDimension,number>>;
  changes?: Record<string,number>;
}
interface Athleticism {
  history: DaiPoint[];
  recovery: { out:string; before:number|null; baseline:number; returned:number; after:Record<string,number> } | null;
}
export const useAthleticism = (season:string,id:number) => useQuery({
  queryKey: ["athleticism",season,id],
  queryFn: () => get<Athleticism>(`/api/player/${id}/athleticism?season=${season}`),
  staleTime: 300000,
});
