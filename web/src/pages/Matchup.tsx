import { Rotation } from "../components/Opportunity";
import { RecentPanel } from "../components/Recent";
import { AnswerCard, ReviewPanel } from "../components/GameCard";
import { MarketPanel } from "../components/MarketPanel";
import { PickTable } from "../components/Predictions";
import { PushToggle } from "../components/PushToggle";
import { ReactNode } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { GamePrediction, LiveScore, MatchupItem, TeamCompare, TeamPageData, TeamRosterRow, useCompare, useDefaultSeason, useScores, usePrediction, usePredictionById, useReview, useTeamPage } from "../api";
import { Failed, Loading, Portrait, TeamLogo } from "../components/comic";
import { OffDef, OvrBadge } from "../components/rating";
import { useLang, usePageTitle } from "../i18n";
import { GameTab, gameTabs, openTab } from "../gameTabs";
import { playerName, teamName } from "../teams";
import { InjuryMark } from "./TeamPage";

const ROSTER_SHOWN = 10;

/** A long section that starts open on a desktop and folded on a phone, so the page there stays short. */
const TAB_LABELS: Record<GameTab, [string, string]> = {
  review: ["复盘", "Review"], analysis: ["分析", "Analysis"], form: ["近况", "Form"], teams: ["阵容", "Teams"], ai: ["AI", "AI picks"],
};

/** The sections of a game page under the answer card, one at a time. The open one is in the address (?tab=), and the
 *  others stay mounted, so what was opened or ticked in them is kept. */
function GameTabs({ sections }: { sections: Partial<Record<GameTab, ReactNode>> }) {
  const { lang } = useLang();
  const [params, setParams] = useSearchParams();
  const tabs = gameTabs(!!sections.analysis, !!sections.review);
  const open = openTab(params.get("tab"), tabs);
  const pick = (tab: GameTab) => setParams((old) => { const next = new URLSearchParams(old); next.set("tab", tab); return next; },
    { replace: true, preventScrollReset: true });
  return (
    <>
      <div className="seg seg-lg gc-tabs" role="group" aria-label={lang === "zh" ? "比赛内容" : "Game sections"}>
        {tabs.map((tab) => (
          <button key={tab} type="button" aria-pressed={tab === open} onClick={() => pick(tab)}>{TAB_LABELS[tab][lang === "zh" ? 0 : 1]}</button>
        ))}
      </div>
      {tabs.map((tab) => <div key={tab} className="gc-tab" hidden={tab !== open}>{sections[tab]}</div>)}
    </>
  );
}

function Head({ data, team, align }: { data: TeamPageData; team: string; align: "left" | "right" }) {
  const { t, name, lang } = useLang();
  const p = data.profile, st = data.standing;
  return (
    <div style={{ textAlign: align }}>
      <h2 style={{ fontSize: "var(--size-h2)" }}>
        <Link to={`/teams/${team}`} style={{ color: "inherit" }}><TeamLogo team={team} size={44} />{teamName(team, lang, true)}</Link>
      </h2>
      <div className="row" style={{ gap: 6, marginTop: 6, justifyContent: align === "left" ? "flex-start" : "flex-end", flexWrap: "wrap" }}>
        {p.style_name && <span className="tag" style={{ background: "var(--pop-yellow)", color: "var(--on-yellow)" }}>{t("攻")} · {name(p.style_name)}</span>}
        <span className="tag" style={{ color: "var(--ink)" }}>{t("守")} · {name(p.defense_tag)}</span>
      </div>
      {st && <p className="note" style={{ margin: "6px 0 0" }}>{st.wins}-{st.losses} · {st.conf === "East" ? t("东部") : t("西部")} #{st.rank}</p>}
    </div>
  );
}

/** One comparison line: left value, label in the middle, right value; the better side is bold. */
function Line({ label, a, b, higherIsBetter = true, digits = 1, neutral = false, note }: { label: string; a: number | string | null | undefined; b: number | string | null | undefined; higherIsBetter?: boolean; digits?: number; neutral?: boolean; note?: string }) {
  const fmt = (v: number | string | null | undefined) => (v == null ? "—" : typeof v === "string" ? v : v.toFixed(digits));
  const better = neutral || typeof a !== "number" || typeof b !== "number" || a === b ? 0 : (a > b) === higherIsBetter ? -1 : 1;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr auto 1fr", gap: 12, padding: "6px 0", borderBottom: "1px dashed var(--ink)" }}>
      <span className="num" style={{ textAlign: "right", fontWeight: better === -1 ? 800 : 400 }}>{fmt(a)}</span>
      <span className="note" style={{ minWidth: 96, textAlign: "center" }}>{label}{note && <><br /><small>{note}</small></>}</span>
      <span className="num" style={{ fontWeight: better === 1 ? 800 : 400 }}>{fmt(b)}</span>
    </div>
  );
}

/** Height, age, venue splits and the table's records: what the rating does not spell out. Away is the left column. */
function MoreCompare({ cmp, away, home, sa, sh }: { cmp: TeamCompare; away: string; home: string; sa: TeamPageData["standing"]; sh: TeamPageData["standing"] }) {
  const { t, lang } = useLang();
  const ba = cmp.body[away], bh = cmp.body[home];
  const ra = cmp.splits[away]?.road, rh = cmp.splits[home]?.home;   // each team in the venue of this game
  const missing = (tm: string, b: TeamCompare["body"][string]) => b.missing.length > 0 && (
    <div className="note" style={{ margin: "2px 0" }}>{teamName(tm, lang, true)} · {t("轮换缺阵")}{lang === "zh" ? "：" : ": "}{b.missing.join(lang === "zh" ? "、" : ", ")}</div>);
  const cm = (v: number | null) => (v == null ? null : Math.round(v * 10) / 10);
  const games = (r?: { games: number }) => (r ? r.games : 0);
  return (
    <details style={{ marginTop: 10 }}>
      <summary style={{ cursor: "pointer", listStyle: "none" }}><span className="tri" aria-hidden="true">▸</span><span className="note">{t("更多信息")}</span></summary>
      <p className="note" style={{ margin: "6px 0 2px" }}>{t("轮换 = 能出战球员中出场时间最多的 9 人，按出场时间加权；伤停球员已剔除。")}</p>
      <Line label={t("轮换平均身高（cm）")} a={cm(ba.height_cm)} b={cm(bh.height_cm)} neutral />
      <Line label={t("轮换平均年龄")} a={ba.age} b={bh.age} neutral />
      {missing(away, ba)}{missing(home, bh)}
      <p className="note" style={{ margin: "12px 0 2px" }}>{t("本场场地表现（客队客场 / 主队主场，每 100 回合，本场之前）")}</p>
      <Line label={t("百回合得分")} a={ra?.ortg} b={rh?.ortg} />
      <Line label={t("百回合失分")} a={ra?.drtg} b={rh?.drtg} higherIsBetter={false} />
      <Line label={t("净效率")} a={ra && ra.ortg - ra.drtg} b={rh && rh.ortg - rh.drtg} />
      <Line label={t("节奏（回合 / 场）")} a={ra?.pace} b={rh?.pace} neutral />
      <Line label={t("样本场数")} a={games(ra)} b={games(rh)} digits={0} neutral />
      {Math.min(games(ra), games(rh)) < LOW_SAMPLE && <p className="note" style={{ margin: "2px 0" }}>{t("场数还少，数字波动大，仅供参考。")}</p>}
      {(sa || sh) && <p className="note" style={{ margin: "12px 0 2px" }}>{t("战绩")}</p>}
      <Line label={t("客场 / 主场战绩")} a={sa?.road} b={sh?.home} />
      <Line label={t("近 10 场")} a={sa?.last10} b={sh?.last10} />
      <Line label={t("连胜 / 连败")} a={sa?.streak} b={sh?.streak} />
    </details>
  );
}

const signed = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}`;

const SHOWN = 4;
const LOW_SAMPLE = 10;   // venue games below which the per-100 numbers swing too much to read

/** A row of the prediction table that opens to the pairs behind it, the biggest few per team. */
function Detail({ label, total, lines, cap }: { label: string; total: number; lines: Record<string, { points: number; text: string }[]>; cap: number }) {
  const { t, lang } = useLang();
  const teams = Object.keys(lines);
  const raw = (tm: string) => lines[tm].reduce((a, l) => a + l.points, 0);
  const capped = teams.some((tm) => Math.abs(raw(tm)) > cap);
  return (
    <details style={{ borderBottom: "1px dashed var(--ink)" }}>
      <summary style={{ display: "flex", justifyContent: "space-between", padding: "4px 0", cursor: "pointer", listStyle: "none" }}>
        <span><span className="tri" aria-hidden="true">▸</span>{label}</span><span className="num">{signed(total)}</span>
      </summary>
      <div style={{ padding: "4px 0 10px 12px", display: "grid", gap: 10 }}>
        {teams.map((tm) => (
          <div key={tm}>
            <b>{teamName(tm, lang, true)}</b> <span className="note">{t("合计 {v} 分", { v: signed(raw(tm)) })}</span>
            {lines[tm].slice(0, SHOWN).map((l, i) => (
              <div key={i} className="note" style={{ margin: "2px 0" }}>{l.text}</div>
            ))}
            {lines[tm].length > SHOWN && <div className="note">{t("另有 {n} 对影响较小", { n: lines[tm].length - SHOWN })}</div>}
          </div>
        ))}
        {capped && <div className="note">{t("单队合计超过上限 ±{cap} 分，按上限计。", { cap })}</div>}
      </div>
    </details>
  );
}

/** The score by quarter while the game is on or after it has finished; nothing before tipoff. */
function Scoreboard({ gameId }: { gameId: string | undefined }) {
  const { t, lang } = useLang();
  const live = useScores().data?.[gameId ?? ""];
  if (!live || live.state === "pre") return null;
  const n = Math.max(live.home.periods.length, live.away.periods.length, 4);
  const label = (i: number) => (i < 4 ? `Q${i + 1}` : i === 4 ? "OT" : `${i - 3}OT`);
  const row = (s: LiveScore["home"]) => (
    <tr key={s.team}>
      <td><b>{teamName(s.team, lang, true)}</b></td>
      {Array.from({ length: n }, (_, i) => <td key={i} className="num-col">{s.periods[i] ?? "—"}</td>)}
      <td className="num-col"><b className="num" style={{ fontSize: 20 }}>{s.score}</b></td>
    </tr>
  );
  return (
    <section className="panel">
      <span className="caption" style={{ fontSize: 20 }}>{live.state === "in" ? t("实时比分") : t("比分")}</span>
      <p className="note" style={{ marginTop: 12 }}>{live.state === "in" ? live.detail : t("已结束")}</p>
      <div className="table-box" style={{ marginTop: 8 }}>
        <table className="data">
          <thead><tr><th style={{ textAlign: "left" }}></th>{Array.from({ length: n }, (_, i) => <th key={i} className="num-col">{label(i)}</th>)}<th className="num-col">{t("总分")}</th></tr></thead>
          <tbody>{row(live.away)}{row(live.home)}</tbody>
        </table>
      </div>
    </section>
  );
}

function Prediction({ p }: { p: GamePrediction }) {
  const { t, lang, name } = useLang();
  const zh = lang === "zh", colon = zh ? "：" : ": ";
  const withType = (x: { name: string; type: string | null }) => (x.type ? `${x.name} (${name(x.type)})` : x.name);
  const row = (label: string, v: number) => (
    <div style={{ display: "flex", justifyContent: "space-between", padding: "4px 0", borderBottom: "1px dashed var(--ink)" }}>
      <span>{label}</span><span className="num">{signed(v)}</span>
    </div>
  );
  return (
    <section className="panel">
      <span className="caption" style={{ fontSize: 20 }}>{zh ? "影响预测的因素" : "What drives the prediction"}</span>
      <p className="note" style={{ margin: "12px 0 6px" }}>{zh
        ? `单位是分：正数对主队${teamName(p.home, lang, true)}有利，负数对客队${teamName(p.away, lang, true)}有利。`
        : `In points: plus favors the ${teamName(p.home, lang, true)} (home), minus the ${teamName(p.away, lang, true)} (away).`}</p>
      <div style={{ maxWidth: 640 }}>
        {row(t("主场"), p.home_edge)}
        {row(t("阵容评分差（按当天能出战的球员）"), p.roster)}
        {Object.entries(p.injury_hit).some(([, v]) => v < -0.05) && (
          <div className="note" style={{ padding: "2px 0 4px 12px" }}>
            {t("其中伤病影响")}{colon}{[p.away, p.home].map((tm) => `${teamName(tm, lang, true)} ${signed(p.injury_hit[tm])}`).join(" · ")}
          </div>
        )}
        {(p.injuries ?? []).some((i) => i.available < 1) && (
          <div className="note" style={{ padding: "0 0 4px 12px" }}>
            {t("预测时的伤病报告")}{colon}{[p.away, p.home].map((tm) => {
              const hurt = (p.injuries ?? []).filter((i) => i.team === tm && i.available < 1);
              return hurt.length ? `${teamName(tm, lang, true)} ${hurt.map((i) => `${playerName(i.name, lang)}${zh ? "（" : " ("}${i.available === 0 ? t("伤停") : t("出战成疑")}${zh ? "）" : ")"}`).join(zh ? "、" : ", ")}` : null;
            }).filter(Boolean).join(" · ")}
          </div>
        )}
        {p.team_rating != null ? row(t("球队评分（按对手和主客场修正的战绩）"), p.team_rating) : row(t("近期状态（最近 20 场平均分差）"), p.form ?? 0)}
        {row(t("背靠背{who}", { who: [p.away, p.home].filter((tm) => p.back_to_back[tm]).map((tm) => ` · ${teamName(tm, lang, true)}${t("昨天也打了")}`).join("") }), p.rest)}
        {!!p.altitude && row(t("高原主场（丹佛、犹他）"), p.altitude)}
        <Detail label={t("主力克制（两队各前 5 名可出战球员）")} total={p.matchup} cap={p.component_cap}
          lines={Object.fromEntries(Object.entries(p.matchup_items).map(([tm, items]) => [tm, items.map((i: MatchupItem) => ({
            points: i.points,
            text: `${withType(i.off)} ${t("进攻")} ${teamName(tm === p.home ? p.away : p.home, lang, true)} ${withType(i.def)}${colon}${signed(i.effect)}/100 ${t("回合")} → ${signed(i.points)} ${t("分")}`,
          }))]))} />
        {row(t("合计（主队减客队）"), p.margin)}
      </div>
    </section>
  );
}

/** The team's highest-rated player who can play in full. Once the game has started the stored prediction's pick stands
 *  (it is what the game was predicted with); before that the pick follows today's injury report, which the stored
 *  hourly snapshot can be behind (a star who has since been cleared, or one who has since been hurt). */
const bestPlayer = (d: TeamPageData, team: string, pred: GamePrediction | undefined, started: boolean) => {
  const rated = d.roster.filter((r) => !r.departed && r.ovr != null).sort((x, y) => (y.ovr ?? 0) - (x.ovr ?? 0));
  const id = started ? pred?.best_player[team] : undefined;
  return (id != null ? rated.find((r) => r.player_id === id) : undefined) ?? rated.find((r) => r.avail >= 1);
};

function Star({ r, season, team }: { r: TeamRosterRow; season: string; team: string }) {
  const { t, name, lang } = useLang();
  return (
    <div className="panel" style={{ margin: 0, display: "flex", flexDirection: "column", gap: 10, alignItems: "center", textAlign: "center" }}>
      <div style={{ width: "min(100%, 220px)" }}><Portrait id={r.player_id} name={playerName(r.name, lang)} /></div>
      <div className="note">{teamName(team, lang, true)}</div>
      <h3><Link to={`/players/${r.player_id}?season=${season}`} style={{ color: "inherit" }}>{playerName(r.name, lang)}</Link>{r.injury && <InjuryMark injury={r.injury} avail={r.avail} />}</h3>
      <OvrBadge ovr={r.ovr} size={56} />
      <OffDef off={r.off} def={r.def} size={20} />
      <div className="row" style={{ gap: 6, justifyContent: "center", flexWrap: "wrap" }}>
        {[r.off_style, r.def_style].filter(Boolean).map((x) => <span key={x} className="tag">{name(x as string)}</span>)}
      </div>
      <div><span className="num" style={{ fontSize: 28 }}>{r.pts_36 == null ? "—" : r.pts_36.toFixed(1)}</span> <span className="note">{t("得分 / 36")}</span></div>
    </div>
  );
}

function Roster({ data }: { data: TeamPageData }) {
  const { t, name, lang } = useLang();
  // Minutes per game, not season totals: a player traded in has few games here, and a total would keep him off the list.
  const mpg = (r: TeamRosterRow) => (r.gp ? r.minutes / r.gp : 0);
  const rows = data.roster.filter((r: TeamRosterRow) => !r.departed).sort((a, b) => mpg(b) - mpg(a)).slice(0, ROSTER_SHOWN);
  return (
    <div className="table-box">
      <table className="data">
        <thead><tr><th style={{ textAlign: "left" }}>{t("球员")}</th><th className="num-col">{t("综合")}</th><th className="hide-narrow" style={{ textAlign: "left" }}>{t("打法")}</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.player_id}>
              <td><Link to={`/players/${r.player_id}?season=${data.season}`}>{playerName(r.name, lang)}</Link>{r.injury && <InjuryMark injury={r.injury} avail={r.avail} />}</td>
              <td className="num-col"><OvrBadge ovr={r.ovr} size={28} /></td>
              <td className="hide-narrow">{[r.off_style, r.def_style].filter(Boolean).map((s) => name(s as string)).join(" · ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** /predict/<game id>: the stored prediction, which names the two teams. */
function MatchupById({ gameId }: { gameId: string }) {
  const pred = usePredictionById(gameId);
  if (pred.isLoading) return <Loading what="球队" />;
  if (pred.error || !pred.data) return <Failed error={pred.error} />;
  return <MatchupView away={pred.data.away} home={pred.data.home} pred={pred} />;
}

/** /predict/<away>/<home>?date=: moves to the game-id address once the game has a stored prediction. */
function MatchupByTeams({ away, home }: { away: string; home: string }) {
  const [qs] = useSearchParams();
  const pred = usePrediction(away, home, qs.get("date"));
  if (pred.data?.game_id) return <Navigate to={`/predict/${pred.data.game_id}`} replace />;
  return <MatchupView away={away} home={home} pred={pred} />;
}

export default function Matchup() {
  const params = useParams();
  if (params.gameId) return <MatchupById gameId={params.gameId} />;
  return <MatchupByTeams away={(params.away ?? "").toUpperCase()} home={(params.home ?? "").toUpperCase()} />;
}

function MatchupView({ away, home, pred }: { away: string; home: string; pred: ReturnType<typeof usePrediction> }) {
  const { t, lang } = useLang();
  const season = useDefaultSeason();
  const a = useTeamPage(away, season), h = useTeamPage(home, season);
  const cmp = useCompare(away, home, pred.data?.date).data;
  const live = useScores().data?.[pred.data?.game_id ?? ""];
  // Game day is over or the game is on: a stored final may exist (or arrive while the page is open).
  const tipped = !!pred.data?.tipoff && new Date(pred.data.tipoff) < new Date();
  const review = useReview(pred.data?.game_id, tipped).data;
  usePageTitle(`${teamName(away, lang, true)} @ ${teamName(home, lang, true)}`);
  if (!season || a.isLoading || h.isLoading || pred.isLoading) return <Loading what="球队" />;
  if (a.error || h.error || !a.data || !h.data) return <Failed error={a.error ?? h.error} />;
  const started = tipped || (!!live && live.state !== "pre");
  const best = { away: bestPlayer(a.data, away, pred.data, started), home: bestPlayer(h.data, home, pred.data, started) };
  const pa = a.data.profile, ph = h.data.profile, sa = a.data.standing, sh = h.data.standing;
  return (
    <>
      <p><Link to="/predict">← {t("比赛预测")}</Link></p>
      {pred.data && <AnswerCard p={pred.data} live={live} review={review} />}
      <Scoreboard gameId={pred.data?.game_id} />
      <PushToggle />
      <GameTabs sections={{
        review: review && <ReviewPanel r={review} />,
        analysis: pred.data && <>
          <Prediction p={pred.data} />
          <MarketPanel p={pred.data} />
          <Rotation key={away+home+pred.data.date} p={pred.data} />
        </>,
        form: <>
          {pred.data && <RecentPanel p={pred.data} />}
          {(best.away || best.home) && (
            <section style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <span className="caption" style={{ fontSize: 20, alignSelf: "flex-start" }}>{t("最强球员")}</span>
              <div className="gc-stars">
                {best.away && <Star r={best.away} season={season} team={away} />}
                {best.home && <Star r={best.home} season={season} team={home} />}
              </div>
            </section>
          )}
        </>,
        teams: <>
          <section className="panel">
            <h2>{t("球队对比")}</h2>
            <div style={{ display: "grid", gridTemplateColumns: "1fr auto 1fr", gap: 16, alignItems: "center" }}>
              <Head data={a.data} team={away} align="left" />
              <span className="caption">@</span>
              <Head data={h.data} team={home} align="right" />
            </div>
            <div className="gc-ratings">
              <span style={{ textAlign: "right" }}><OvrBadge ovr={pa.ovr} size={44} /></span>
              <span className="note" style={{ textAlign: "center", alignSelf: "center" }}>{t("综合")}</span>
              <span><OvrBadge ovr={ph.ovr} size={44} /></span>
              <span style={{ textAlign: "right" }}><OffDef off={pa.off} def={pa.def} /></span>
              <span className="note" style={{ textAlign: "center" }}>{t("攻 / 守")}</span>
              <span><OffDef off={ph.off} def={ph.def} /></span>
            </div>
            <Line label={t("进攻效率")} a={pa.ortg} b={ph.ortg} />
            <Line label={t("防守效率")} a={pa.drtg} b={ph.drtg} higherIsBetter={false} />
            {sa && sh && <Line label={t("场均得分")} a={sa.pts_for} b={sh.pts_for} />}
            {sa && sh && <Line label={t("场均失分")} a={sa.pts_against} b={sh.pts_against} higherIsBetter={false} />}
            {sa && sh && <Line label={t("胜率")} a={sa.win_pct == null ? null : sa.win_pct * 100} b={sh.win_pct == null ? null : sh.win_pct * 100} digits={0} />}
            {cmp && <MoreCompare cmp={cmp} away={away} home={home} sa={sa} sh={sh} />}
          </section>

          <section className="panel">
            <h2>{t("阵容")}</h2>
            <div style={{ display: "grid", gap: 20, gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 360px), 1fr))" }}>
              {[a.data, h.data].map((d) => (
                <section key={d.team} style={{ minWidth: 0 }}>
                  <h3 style={{ marginBottom: 6 }}>{teamName(d.team, lang, true)}</h3>
                  <Roster data={d} />
                </section>
              ))}
            </div>
          </section>
        </>,
        ai: pred.data && <PickTable p={pred.data} />,
      }} />
    </>
  );
}
