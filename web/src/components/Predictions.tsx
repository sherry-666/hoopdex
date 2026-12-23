import { PagedGames } from "./PagedGames";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Rounds, ArenaPick, ArenaGame, ArenaLine, ArenaRanking, FeaturedStars, ScheduledGame, LiveScore, GamePrediction, Vote, usePredictionSummary, useAiPicks, useArenaRecord } from "../api";
import { useLang } from "../i18n";
import { teamName } from "../teams";
import { TeamLogo, Loading, Failed } from "./comic";
import { VoteBar } from "./GameCard";
import { disagrees, hoopediaWin, tally } from "../votes";
import "./predictions.css";

const icons: Record<string, string> = {
  thinkingmachines: "inkling",
  liquid: "liquid",
  minimax: "minimax-color",
  mistralai: "mistral-color",
  baidu: "baidu-color",
  tencent: "hunyuan-color",
  "bytedance-seed": "bytedance-color",
  nvidia: "nvidia-color",
  "prime-intellect": "intellect",
  deepseek: "deepseek-color",
  qwen: "qwen-color",
  anthropic: "claude-color",
  google: "gemini-color",
  "z-ai": "zhipu-color",
  openai: "openai",
  "x-ai": "grok",
  moonshotai: "kimi-color",
  "meta-llama": "meta-color",
};
const variants: Record<string, string> = {
  "deepseek/deepseek-v4-pro-0813": "P",
  "deepseek/deepseek-v4.1-flash-1214": "F",
  "google/gemini-3.8-flash": "F",
  "google/gemini-4-hydrogen": "H",
  "openai/gpt-6-luna": "L",
  "openai/gpt-6.2-sol": "S",
  "anthropic/claude-haiku-5.5": "H",
  "anthropic/claude-sonnet-5.5": "S",
};
const pct = (n: number) => (n * 100).toFixed(1) + "%";
export function Icon({ id }: { id: string }) {
  const file = id.startsWith("google/gemma-") ? "gemma-color" : icons[id.split("/")[0]];
  return file ? (
    <img alt="" src={`/models/${file}.svg`} />
  ) : (
    <b>{id === "hoopedia" ? "H!" : id === "consensus" ? "Σ" : id[0].toUpperCase()}</b>
  );
}
const average = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null);
const palettes: Record<string, string> = {
  POR: "#ffb8ac",
  CHA: "#99e1df",
  ORL: "#a6d6ff",
  ATL: "#ffbbab",
  CHI: "#ffb2b6",
  DAL: "#aad5f9",
  LAL: "#dcc2ff",
  DEN: "#ffdd83",
  BOS: "#ace6cb",
  MIL: "#a6d5b8",
  PHX: "#ffbf98",
  UTA: "#dfc8ff",
  GSW: "#ffe79a",
  OKC: "#92dcff",
  MIA: "#ff94a8",
  SAC: "#d7beff",
  HOU: "#ff9d9d",
  NYK: "#ffc497",
};
export function Game({ g, live, stars }: { g: ScheduledGame; live?: LiveScore; stars?: FeaturedStars }) {
  const { t, lang } = useLang();
  const time = new Date(g.tipoff).toLocaleTimeString(lang === "zh" ? "zh-CN" : "en-US", {
    hour: "2-digit",
    minute: "2-digit",
  });
  const playing = live != null && live.state !== "pre"; // the scoreboard is fresher than the hourly schedule
  const done = playing ? live.state === "post" : g.completed;
  const awayScore = playing ? live.away.score : g.completed ? g.away_score : null;
  const homeScore = playing ? live.home.score : g.completed ? g.home_score : null;
  const status = done ? t("已结束") : playing ? live.detail : new Date(g.tipoff) < new Date() ? t("进行中") : time;
  const winner =
    done && homeScore != null && awayScore != null && homeScore !== awayScore
      ? homeScore > awayScore
        ? g.home_team
        : g.away_team
      : undefined;
  return (
    <GameHero
      stars={stars}
      votes={g.ai ?? []}
      away={g.away_team}
      home={g.home_team}
      probability={hoopediaWin(g, playing || done)}
      scores={[awayScore, homeScore]}
      ratings={[g.away_ovr, g.home_ovr]}
      winner={winner}
      status={status + (g.season_type === 3 ? " · " + t("季后赛") : "")}
      url={g.has_snapshot ? `/predict/${g.game_id}` : `/predict/${g.away_team}/${g.home_team}?date=${g.game_date}`}
    />
  );
}

type Duo = { away: string; home: string };
interface HeroProps extends Duo {
  stars?: FeaturedStars;
  votes: Vote[];
  probability?: number;
  status: string;
  url: string;
  scores?: (number | null)[];
  ratings?: (number | null)[];
  winner?: string;
}
function PlayerPoster({ star, team, color }: { star: FeaturedStars[string]; team: string; color: string }) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="hp-poster">
      {star && (star.jersey || failed ? (
        <div className="hp-player hp-jersey" style={{ backgroundColor: color }} aria-hidden="true">
          <svg viewBox="0 0 100 120">
            <path d="M15 12 36 5Q50 29 64 5L85 12Q80 37 95 45L91 113H9L5 45Q20 37 15 12Z"
              fill="#171922" stroke="#111" strokeWidth="4" />
            <path d="M19 13Q24 37 9 46M81 13Q76 37 91 46M32 8Q50 38 68 8M10 98H90M10 105H90"
              stroke={color} strokeWidth="4" fill="none" />
            <text x="50" y="46" fill={color} textAnchor="middle" fontSize="18">{team}</text>
            <text x="50" y="87" fill="white" textAnchor="middle" fontSize="46">
              {star.name.trim().split(/\s+/).slice(0, 2).map(n => n[0]).join("")}
            </text>
          </svg>
        </div>
      ) : (
        <img className="hp-player" src={`/portraits/${star.player_id}.webp`}
          alt={star.name} onError={() => setFailed(true)} />
      ))}
      <TeamLogo team={team} size={110} />
      {star && <span>{star.name}</span>}
    </div>
  );
}

/** Marks a game where Hoopedia and most AI models pick different teams. */
function SplitTag() {
  const zh = useLang().lang === "zh";
  return <mark className="hp-split" title={zh ? "Hoopedia 和多数 AI 模型押的队不同" : "Hoopedia and most AI models pick different teams"}>{zh ? "分歧" : "Split"}</mark>;
}

function GameHero({ stars, away, home, votes, probability, status, url, scores, ratings, winner }: HeroProps) {
  const { lang, t } = useLang();
  const [hint, setHint] = useState("");
  const zh = lang === "zh";
  const { n, away: a, home: h, majority, mean } = tally(votes, away, home);
  const split = disagrees(probability, votes, away, home);
  // The models on the smaller side; the larger one is only counted.
  const minority = majority ? votes.filter((v) => v.winner && v.home_win_prob != null && v.winner !== majority) : [];
  const l = palettes[away] ?? "#b0d6ff",
    r = palettes[home] ?? "#ffb9a9";
  const metric = (p: number | null | undefined) => {
    if (p == null) return "—";
    const team = p >= 0.5 ? home : away;
    return `${winner ? (winner === team ? "✓ " : "× ") : ""}${teamName(team, lang)} ${pct(Math.max(p, 1 - p))}`;
  };
  return (
    <article className={stars ? "panel hp-card hp-feature" : "panel hp-card"} data-split={split || undefined}>
      <Link
        className="hp-open"
        to={url}
        aria-label={`${teamName(away, lang, true)} @ ${teamName(home, lang, true)}`}
      />
      {stars && <div className="hp-banner">
        <h2>{lang === "zh" ? "焦点之战" : "Game of the Day"}</h2>
        <span>{lang === "zh" ? "比赛详情" : "Game details"} →</span>
      </div>}
      <div
        className="hp-arena"
        style={{
          background: `linear-gradient(103deg,${l} 49.7%,#111 49.8% 50.3%,${l === r ? "#ffe093" : r} 50.4%)`,
        }}
      >
        <div className="hp-top">
          <strong>{status}</strong>
          {split && <SplitTag />}
        </div>
        <div className="hp-duel">
          {[away, home].map((team, i) => {
            const star = stars?.[team];
            const title = (
              <>
                {stars ? (
                  <PlayerPoster key={star?.player_id} star={star ?? null} team={team} color={i ? r : l} />
                ) : <TeamLogo team={team} size={96} />}
                <strong>
                  {teamName(team, lang, true)} {ratings?.[i] != null && <small>{ratings[i]}</small>}
                </strong>
              </>
            );
            return (
              <div key={team} className="hp-side">
                <div>{title}</div>
                {scores?.[i] != null && <b className="num">{scores[i]}</b>}
              </div>
            );
          })}
          <b className="hp-vs">VS</b>
        </div>
      </div>
      {n > 0 && (
        <div className="hp-votes">
          <div className="hp-tally">
            {[[away, a], [home, h]].map(([team, count]) => (
              <span key={team}>{teamName(String(team), lang)} <b>{count}</b>{zh ? " 票" : count === 1 ? " vote" : " votes"}</span>
            ))}
          </div>
          <VoteBar away={away} home={home} a={a} h={h} />
          {minority.length > 0 && (
            <div className="hp-icons">
              <small>{zh ? "少数派" : "Minority"}</small>
              {minority.map((v) => {
                const label = `${v.name} · ${teamName(v.winner!, lang)} ${pct(v.winner === home ? v.home_win_prob! : 1 - v.home_win_prob!)}`;
                return (
                  <button type="button" key={v.model} aria-label={label} title={label}
                    onClick={() => setHint(label)} onFocus={() => setHint(label)} onMouseEnter={() => setHint(label)}>
                    <Icon id={v.model} />
                    {variants[v.model] && <span aria-hidden="true" className="hp-variant">{variants[v.model]}</span>}
                  </button>
                );
              })}
              {hint && <output>{hint}</output>}
            </div>
          )}
        </div>
      )}
      <div className="hp-metrics">
        {[probability, mean].map((p, i) => (
          <div key={i}>
            <small>{i ? t("AI 合议") : "Hoopedia"}</small>
            <strong>{metric(p)}</strong>
          </div>
        ))}
        <b>→</b>
      </div>
    </article>
  );
}
type Period = "season" | "last7";
function PeriodSwitch({ value, set }: { value: Period; set: (x: Period) => void }) {
  const { lang, t } = useLang();
  return (
    <div className="seg">
      {(["season", "last7"] as const).map((x) => (
        <button key={x} aria-pressed={value === x} onClick={() => set(x)}>
          {x === "season" ? (lang === "zh" ? "本赛季" : "Season") : t("近 7 天")}
        </button>
      ))}
    </div>
  );
}
function Rate({ line }: { line?: ArenaLine }) {
  const { lang } = useLang();
  return line?.hit_rate != null ? (
    <span>
      <b>{pct(line.hit_rate)}</b>{" "}
      <small>
        {line.correct}/{line.games}
      </small>
    </span>
  ) : (
    <small>{lang === "zh" ? "待结算" : "Pending"}</small>
  );
}
function gamePick(g: ArenaGame, id: string) {
  const p =
    id === "hoopedia"
      ? g.hoopedia
      : id === "consensus"
        ? average(Object.values(g.picks).flatMap((v) => (v ? [v.prob] : [])))
        : g.picks[id]?.prob;
  if (p == null) return null;
  const home = g.picks[id]?.home ?? p >= 0.5;
  return { team: home ? g.home : g.away, prob: home ? p : 1 - p };
}
function PendingFinals({ count }: { count?: number }) {
  const { lang } = useLang();
  if (!count) return null;
  return <p className="caption">{lang === "zh"
    ? `已按 ESPN 终场比分临时计入 ${count} 场，等待后台同步。`
    : `Includes ${count} ESPN final(s) pending sync.`}</p>;
}

function RoundTable({p, rounds, won}: {p:GamePrediction;rounds:Rounds;won?:string|null}) {
  const zh=useLang().lang==="zh";
  const {early,final}=rounds;
  const labels=[zh?"首轮":"Early",zh?"临场":"Final"];
  const stamp=(x:string)=>new Date(x).toLocaleString(zh?"zh-CN":"en-US",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"});
  const forecast=(prob:number|null)=>prob==null?undefined:{winner:prob>=.5?p.home:p.away,home_win_prob:prob};
  const cell=(v?:Pick<ArenaPick,"winner"|"home_win_prob">)=>!v?"—":v.home_win_prob==null?(zh?"弃权":"Pass"):
    <span>{won?(v.winner===won?"✓ ":"× "):""}{v.winner}<br/><b>{pct(v.winner===p.home?v.home_win_prob:1-v.home_win_prob)}</b></span>;
  const {shown:ids,more}=useFold([...new Set([...early.picks,...final.picks].map(x=>x.model))]);
  const delta=(a?:number|null,b?:number|null)=>a==null||b==null?"—":((b>a?"+":"")+((b-a)*100).toFixed(1));
  return <section className="panel hp-table hp-round">
    <div className="panel-head"><h2>{zh?"两轮盲测":"Blind predictions"}</h2>
      <span className="tag">{final.picks.length?(zh?"临场已锁定":"Final locked"):(zh?"等待临场":"Awaiting final")}</span>
      <Link to="/predict/record">{zh?"预测战绩":"Results"} →</Link></div>
    <div className="round-cards">{[early,final].map((r,i)=><div key={i}>
      <b>{labels[i]} · {i?"T−60m":"T−24h"}</b>
      <strong>{r.consensus==null?"—":p.home+" "+pct(r.consensus)}</strong>
      <small>{r.picks.length?stamp(r.picks.map(x=>x.predicted_at).sort()[0])+" · "+r.picks.filter(x=>!x.abstained).length+(zh?" 票":" picks"):(zh?"尚未预测":"Pending")}</small>
    </div>)}</div>
    <p className="note">{zh?"两轮独立预测，显示本地实际提交时间。变化为主队胜率的百分点差。":"Independent rounds. Local submission times. Change is in home win percentage points."}</p>
    <div className="hp-row"><b>{zh?"模型":"Model"}</b><b>{labels[0]}</b><b>{labels[1]}</b><b>Δ {p.home}</b></div>
    <div className="hp-row"><strong>{zh?"AI 合议":"Consensus"}</strong>{cell(forecast(early.consensus))}<span>{cell(forecast(final.consensus))}</span><b>{delta(early.consensus,final.consensus)}</b></div>
    {ids.map(id=>{
      const a=early.picks.find(x=>x.model===id), b=final.picks.find(x=>x.model===id);
      return <div className="hp-row" key={id}>
        <strong><Icon id={id}/>{(a??b)?.name}</strong><span>{cell(a)}</span><span>{cell(b)}</span>
        <b>{delta(a?.home_win_prob,b?.home_win_prob)}{a?.winner && b?.winner && a.winner!==b.winner && <small>{zh?"改判":"Flip"}</small>}</b>
        {(a?.reason||b?.reason)&&<details><summary>{zh?"预测依据":"Reasons"}</summary>{[a,b].map((v,i)=>v?.reason&&<p key={i}><b>{labels[i]} · {stamp(v.predicted_at)}</b><br/>{v.reason}</p>)}</details>}
      </div>
    })}
    {more}
    <p>{zh?"数值模型":"Hoopedia"} · {cell(forecast(p.home_win))}</p>
  </section>;
}

const MODELS_SHOWN = 5;
/** The first few models of a long table, and the button that opens the rest. */
function useFold<T>(rows: T[]) {
  const zh = useLang().lang === "zh";
  const [open, setOpen] = useState(false);
  const rest = rows.length - MODELS_SHOWN;
  return {
    shown: open || rest <= 0 ? rows : rows.slice(0, MODELS_SHOWN),
    more: rest > 0 && <button type="button" className="hp-more" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? (zh ? "收起" : "Show fewer") : zh ? `展开其余 ${rest} 个模型` : `Show ${rest} more models`}
    </button>,
  };
}

export function PickTable({ p }: { p: GamePrediction }) {
  const { lang, t } = useLang(),
    zh = lang === "zh";
  const [period, set] = useState<Period>("season");
  const ai = useAiPicks(p.game_id),
    arena = useArenaRecord();
  const board = arena.data?.boards[period];
  const game = arena.data?.games.find((g) => g.game_id === p.game_id);
  const { shown, more } = useFold(ai.data?.picks ?? []);
  if (ai.error) return <Failed error={ai.error} />;
  if (!ai.data?.picks.length) return null;
  if(ai.data.rounds) return <RoundTable p={p} rounds={ai.data.rounds} won={game?.winner}/>;
  const base = (model: string, name: string, prob: number | null) => ({
    model,
    name,
    home_win_prob: prob,
    winner: prob == null ? null : prob >= 0.5 ? p.home : p.away,
    reason: null,
  });
  const rows = [
    base("hoopedia", "Hoopedia", p.home_win),
    base("consensus", t("AI 合议"), ai.data.consensus),
    ...shown,
  ];
  return (
    <section className="panel hp-table">
      <div className="panel-head">
        <h2>{zh ? "赛前预测对比" : "Pregame picks"}</h2>
        <PeriodSwitch value={period} set={set} />
        <Link to="/predict/record">{t("预测战绩")} →</Link>
      </div>
      <PendingFinals count={arena.data?.provisional} />
      <div className="hp-row">
        <b>{zh ? "模型" : "Model"}</b>
        <b>{zh ? "本场预测" : "Pick"}</b>
        <b>{t("命中率")}</b>
      </div>
      {rows.map((v) => {
        const prob = v.home_win_prob;
        const line =
          v.model === "hoopedia"
            ? board?.hoopedia
            : v.model === "consensus"
              ? board?.consensus
              : board?.models[v.model];
        return (
          <div key={v.model} className="hp-row">
            <strong>
              <Icon id={v.model} />
              {v.name}
            </strong>
            <span>
              {prob == null || !v.winner ? (
                t("弃权")
              ) : (
                <>
                  {game && (v.winner === game.winner ? "✓ " : "× ")}
                  {teamName(v.winner, lang)} {pct(v.winner === p.home ? prob : 1 - prob)}
                  <span className="hp-bar">
                    <i style={{ width: pct(1 - prob) }} />
                  </span>
                </>
              )}
            </span>
            <Rate line={line} />
            {v.reason && (
              <details>
                <summary>{zh ? "预测依据" : "Reason"}</summary>
                <p lang="en">{v.reason}</p>
              </details>
            )}
          </div>
        );
      })}
      {more}
      <small>
        {zh
          ? "蓝色为客队，红色为主队。合议取有效预测的主队胜率平均值。命中率按各模型有记录的完赛场次计算。"
          : "Blue = away, red = home. Consensus averages valid home probabilities. Accuracy uses each model’s recorded finals."}
      </small>
    </section>
  );
}

/** How the leaderboard is ranked, in a sentence or two. */
function RankRule({ r }: { r: ArenaRanking }) {
  const zh = useLang().lang === "zh";
  return <span>{zh
    ? `按 Brier 分数排名，越低越好。${r.shared ? `上榜的都用同一批 ${r.games} 场比赛来比` : "共同预测过的比赛还不够，暂时各按自己预测过的场次计算"}，至少预测过 ${r.min_games} 场才上榜。`
    : `Ranked by Brier score, lower is better. ${r.shared ? `Everyone ranked is compared on the same ${r.games} games` : "There are too few shared games yet, so each is scored on its own games"}; at least ${r.min_games} games to be ranked.`}</span>;
}

export function ModelRecord() {
  const { lang, t } = useLang(),
    zh = lang === "zh";
  const arena = useArenaRecord();
  const [period, set] = useState<Period>("season");
  const [model, select] = useState("hoopedia"),
    [match, choose] = useState("");
  if (arena.error) return <Failed error={arena.error} />;
  const data = arena.data;
  if (!data) return <Loading what={t("预测战绩")} />;
  const b = data.boards[period],
    games = data.games.slice(0, b.home.games);
  const rank = b.ranking;
  const named = [{ id: "hoopedia", name: "Hoopedia" }, { id: "consensus", name: t("AI 合议") }, ...data.models];
  const ranked = rank.order.map((id) => ({ ...named.find((n) => n.id === id)!, line: rank.lines[id] }));
  const few = named.filter((n) => !(n.id in rank.lines)).map((n) => ({
    ...n, line: n.id === "hoopedia" ? b.hoopedia : n.id === "consensus" ? b.consensus : b.models[n.id],
  }));
  const rows = [...ranked, ...few];
  const current = games.find((g) => g.game_id === match) ?? games[0];
  const score = (g: ArenaGame) =>
    `${g.game_date.slice(5)}　${teamName(g.away, lang)} ${g.away_score} – ${g.home_score} ${teamName(g.home, lang)}`;
  function tally(g: ArenaGame) {
    const picks = Object.values(g.picks);
    const right = picks.filter(v => v && (v.home ? g.home : g.away) === g.winner).length;
    return t("{c} / {n} 个模型猜对", { c: right, n: picks.length });
  }
  function verdict(g: ArenaGame, id: string) {
    const v = gamePick(g, id);
    return v ? (
      <b>
        {teamName(v.team, lang)} {pct(v.prob)} {v.team === g.winner ? "✓" : "×"}
      </b>
    ) : (
      <b>{g.picks[id] === null ? t("弃权") : "—"}</b>
    );
  }
  return (
    <>
      <section className="panel hp-table">
        <div className="panel-head">
          <h2>
            {zh ? "模型排行" : "Model ranking"}
          </h2>
          <PeriodSwitch
            value={period}
            set={set}
          />
        </div>
        <PendingFinals count={data.provisional} />
        {!games.length && <p>{zh ? "所选范围暂无已结算比赛。" : "No final scores in this selection yet."}</p>}
        {games.length > 0 && <RankRule r={rank} />}
        {ranked.length > 0 && <div className="hp-row hp-rank">
          <b>{zh ? "模型" : "Model"}</b>
          <b>Brier ↓</b>
          <b>{t("命中率")}</b>
          <b title={zh ? "大多数 AI 模型押另一队，自己猜对的次数" : "Right picks when most AI models took the other team"}>{zh ? "逆多数猜对" : "Beat the majority"}</b>
          <b>{zh ? "近 10 场" : "Last 10"}</b>
        </div>}
        {ranked.map((r, i) => (
          <div className="hp-row hp-rank" key={r.id}>
            <strong>
              <span className="hp-place">{i + 1}</span>
              <Icon id={r.id} />
              {r.name}
            </strong>
            <b>{r.line.brier?.toFixed(3) ?? "—"}</b>
            <div><Rate line={r.line} />{r.line.abstained>0 && <small> · {t("弃权 {n}",{n:r.line.abstained})}</small>}</div>
            <span>{r.line.upsets ?? "—"}</span>
            <span className="hp-form">
              {games
                .filter(g => r.id==="hoopedia" ? g.hoopedia!=null : r.id==="consensus" ? gamePick(g,r.id)!=null : r.id in g.picks)
                .slice(0, 10)
                .reverse()
                .map((g) => {
                  const ok = gamePick(g, r.id)?.team === g.winner;
                  return (
                    <i key={g.game_id} title={score(g)} data-win={ok}>
                      {ok ? "✓" : "×"}
                    </i>
                  );
                })}
            </span>
          </div>
        ))}
        {games.length>0 && <p>{t("按战绩押（胜率高的一方）")} <Rate line={rank.standings}/> · {t("永远猜主队")} <Rate line={rank.home}/></p>}
        {games.length > 0 && few.length > 0 && <div className="hp-few">
          <h3>{zh ? "场数不足" : "Not enough games"} <small>{zh ? `不满 ${rank.min_games} 场，不参与排名` : `under ${rank.min_games} games, not ranked`}</small></h3>
          <div className="hp-grid">{few.map((r) => (
            <div key={r.id}><strong><Icon id={r.id} />{r.name}</strong><span>{r.line.games ? <Rate line={r.line} /> : (zh ? "0 场" : "0 games")}</span></div>
          ))}</div>
        </div>}
        <p className="note">{zh ? "每个模型每场只计最后一次预测。没有临场记录时，沿用首轮。" : "Only the latest pick per model and game counts. Missing final picks fall back to early picks."}</p>
        <details>
          <summary>{zh ? "预测规则与 API 花费" : "Prediction rules and API spend"}</summary>
          <p>Hoopedia · {t("每小时用最新伤病名单更新比赛预测，开赛即锁定，打完后对照比分。")}</p>
          <p>{zh?"每场比赛在开赛前约 24 小时和 60 分钟独立盲测。两次预测和理由均可在比赛页查看。":"Independent blind rounds target 24 hours and 60 minutes before tipoff. Both picks and reasons are available on the game page."}</p>
          <p>{zh?"AI 合议取有效预测的主队胜率平均值。接口不可用时不计分。弃权计未中，按 50% 计算 Brier。Brier 越低越好。":"Consensus averages valid home probabilities. API failures are excluded. Abstentions count as misses with 50% probability for Brier. Lower Brier is better."}</p>
          {data.spend.length>0 && <small>{t("近几天 API 花费：")}{data.spend.map(s=>`${s.day.slice(5)} $${s.usd.toFixed(3)}`).join(" · ")}</small>}
        </details>
      </section>
      {current && (
        <>
          <section className="panel hp-table">
            <div className="panel-head">
              <h2>{zh ? "同场对照" : "Head to head"}</h2>
              <select
                aria-label={zh ? "选择比赛" : "Game"}
                value={current.game_id}
                onChange={(e) => choose(e.target.value)}
              >
                {games.map((g) => (
                  <option key={g.game_id} value={g.game_id}>
                    {score(g)}
                  </option>
                ))}
              </select>
            </div>
            <p>{tally(current)}</p>
            <div className="hp-grid">
              {rows.map((r) => (
                <div key={r.id}>
                  <strong>
                    <Icon id={r.id} />
                    {r.name}
                  </strong>
                  {verdict(current, r.id)}
                </div>
              ))}
            </div>
            <Link to={`/predict/${current.game_id}`}>{zh ? "查看比赛" : "View game"} →</Link>
          </section>
          <section className="panel hp-table">
            <div className="panel-head">
              <h2>{zh ? "逐场结果" : "Pick history"}</h2>
              <select
                aria-label={zh ? "选择模型" : "Model"}
                value={model}
                onChange={e => select(e.target.value)}
              >
                {rows.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
            <PagedGames key={period} games={games}>
              {visible => visible.map(g => (
                <Link className="hp-game" key={g.game_id} to={`/predict/${g.game_id}`}>
                  {score(g)} <small>{tally(g)}</small> {verdict(g, model)}
                </Link>
              ))}
            </PagedGames>
          </section>
        </>
      )}
    </>
  );
}

export function PredictionSummary() {
  const { lang, t } = useLang();
  const zh = lang === "zh";
  const [period, setPeriod] = useState<Period>("season");
  const { data } = usePredictionSummary();
  if (!data) return null;
  const board = data.boards[period];
  const rank = board.ranking;
  const ranked = rank.order.flatMap(id => {
    const model = data.models.find(m => m.id === id);
    return model ? [{ ...model, line: rank.lines[id] }] : [];
  });
  const few = data.models.length - ranked.length;
  return (
    <section className="hp-summary">
      <div className="panel hp-accuracy">
        <h2>{zh ? "Hoopedia 预测命中率" : "Hoopedia accuracy"}</h2>
        <div className="hp-totals">
          {(["all", "last7"] as const).map(key => {
            const { games, correct } = data[key];
            return (
              <div key={key}>
                <span>{key === "all" ? (zh ? "累计" : "All time") : t("近 7 天")}</span>
                <b>{games ? pct(correct / games) : "—"}</b>
                <small>{t("{c} / {n} 场命中", { c: correct, n: games })}</small>
              </div>
            );
          })}
        </div>
        <Link className="caption" to="/predict/record">{t("预测战绩")} →</Link>
      </div>
      <div className="panel hp-leaders hp-table">
        <div className="panel-head">
          <h2>{zh ? "AI 预测排行榜" : "AI leaderboard"}</h2>
          <PeriodSwitch value={period} set={setPeriod} />
        </div>
        <PendingFinals count={data.provisional} />
        <ol>
          {ranked.map(({ id, name, line }, i) => (
            <li key={id}>
              <span className="hp-place">#{i + 1}</span>
              <strong><Icon id={id} />{name}</strong>
              <span><b>{line.brier?.toFixed(3)}</b> <small>{line.correct}/{line.games}</small></span>
            </li>
          ))}
        </ol>
        <div className="hp-consensus">
          <b>{t("AI 合议")}　<Rate line={rank.lines.consensus ?? board.consensus} /></b>
          <small><RankRule r={rank} />{few > 0 && (zh ? ` ${few} 个模型场数不足。` : ` Short of games: ${few}.`)}</small>
        </div>
      </div>
    </section>
  );
}
