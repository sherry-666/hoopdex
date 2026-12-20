import { useState } from "react";
import { Link } from "react-router-dom";
import { ArenaGame, ArenaLine, GamePrediction, Vote, useAiPicks, useArenaRecord } from "../api";
import { useLang } from "../i18n";
import { teamName } from "../teams";
import { TeamLogo, Loading, Failed } from "./comic";
import "./predictions.css";

const icons: Record<string, string> = {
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
const pct = (n: number) => (n * 100).toFixed(1) + "%";
function Icon({ id }: { id: string }) {
  const file = icons[id.split("/")[0]];
  return file ? (
    <img alt="" src={`/models/${file}.svg`} />
  ) : (
    <b>{id === "hoopedia" ? "H!" : id === "consensus" ? "Σ" : id[0].toUpperCase()}</b>
  );
}
function average(values: number[]) {
  return values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
}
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
type Duo = { away: string; home: string };
interface HeroProps extends Duo {
  votes: Vote[];
  probability?: number;
  status: string;
  url?: string;
  scores?: (number | null)[];
  ratings?: (number | null)[];
  winner?: string;
}
export function GameHero({ away, home, votes, probability, status, url, scores, ratings, winner }: HeroProps) {
  const { lang, t } = useLang();
  const [hint, setHint] = useState("");
  const valid = votes.filter((v) => v.winner && v.home_win_prob != null);
  const mean = average(valid.map((v) => v.home_win_prob!));
  const l = palettes[away] ?? "#b0d6ff",
    r = palettes[home] ?? "#ffb9a9";
  const metric = (p: number | null | undefined) => {
    if (p == null) return "—";
    const team = p >= 0.5 ? home : away;
    return `${winner ? (winner === team ? "✓ " : "× ") : ""}${teamName(team, lang)} ${pct(Math.max(p, 1 - p))}`;
  };
  return (
    <article className="panel hp-card">
      {url && (
        <Link
          className="hp-open"
          to={url}
          aria-label={`${teamName(away, lang, true)} @ ${teamName(home, lang, true)}`}
        />
      )}
      <div
        className="hp-arena"
        style={{
          background: `linear-gradient(103deg,${l} 49.7%,#111 49.8% 50.3%,${l === r ? "#ffe093" : r} 50.4%)`,
        }}
      >
        <div className="hp-top">
          <strong>{status}</strong>
          {valid.length > 0 && (
            <output>{hint || (lang === "zh" ? "点图标查看预测" : "Tap a model for its pick")}</output>
          )}
        </div>
        <div className="hp-duel">
          {[away, home].map((team, i) => {
            const title = (
              <>
                <TeamLogo team={team} size={96} />
                <strong>
                  {teamName(team, lang, true)} {ratings?.[i] != null && <small>{ratings[i]}</small>}
                </strong>
              </>
            );
            return (
              <div key={team} className="hp-side">
                {url ? <div>{title}</div> : <Link to={`/teams/${team}`}>{title}</Link>}
                {scores?.[i] != null && <b className="num">{scores[i]}</b>}
                {valid.length > 0 && (
                  <div className="hp-icons">
                    {valid
                      .filter((v) => v.winner === team)
                      .map((v) => {
                        const label = `${v.name} · ${teamName(team, lang)} ${pct(i ? v.home_win_prob! : 1 - v.home_win_prob!)}`;
                        return (
                          <button
                            type="button"
                            key={v.model}
                            aria-label={label}
                            onClick={() => setHint(label)}
                            onFocus={() => setHint(label)}
                            onMouseEnter={() => setHint(label)}
                          >
                            <Icon id={v.model} />
                          </button>
                        );
                      })}
                  </div>
                )}
              </div>
            );
          })}
          <b className="hp-vs">VS</b>
        </div>
      </div>
      <div className="hp-metrics">
        {[probability, mean].map((p, i) => (
          <div key={i}>
            <small>{i ? t("AI 合议") : "Hoopedia"}</small>
            <strong>{metric(p)}</strong>
          </div>
        ))}
        {url ? (
          <b>→</b>
        ) : (
          valid.length > 0 && (
            <div>
              <small>{lang === "zh" ? "AI 票数 · 客 / 主" : "AI votes · Away / Home"}</small>
              <strong>
                {[away, home].map((team) => valid.filter((v) => v.winner === team).length).join(" : ")}
              </strong>
            </div>
          )
        )}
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
export function MatchHero({ p }: { p: GamePrediction }) {
  const ai = useAiPicks(p.game_id);
  return (
    <GameHero away={p.away} home={p.home} votes={ai.data?.picks ?? []} probability={p.home_win} status={p.date} />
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
export function PickTable({ p }: { p: GamePrediction }) {
  const { lang, t } = useLang(),
    zh = lang === "zh";
  const [period, set] = useState<Period>("season");
  const ai = useAiPicks(p.game_id),
    arena = useArenaRecord();
  const board = arena.data?.boards[period];
  const game = arena.data?.games.find((g) => g.game_id === p.game_id);
  if (ai.error) return <Failed error={ai.error} />;
  if (!ai.data?.picks.length) return null;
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
    ...ai.data.picks,
  ];
  return (
    <section className="panel hp-table">
      <div className="panel-head">
        <h2>{zh ? "赛前预测对比" : "Pregame picks"}</h2>
        <PeriodSwitch value={period} set={set} />
        <Link to="/predict/record">{t("预测战绩")} →</Link>
      </div>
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
      <small>
        {zh
          ? "蓝色为客队，红色为主队。合议取有效预测的主队胜率平均值。命中率只统计共同完赛场次。"
          : "Blue = away, red = home. Consensus averages valid home probabilities. Accuracy uses shared final games."}
      </small>
    </section>
  );
}

export function ModelRecord() {
  const { lang, t } = useLang(),
    zh = lang === "zh";
  const [common, setCommon] = useState(true);
  const arena = useArenaRecord(common);
  const [period, set] = useState<Period>("season");
  const [model, select] = useState("hoopedia"),
    [match, choose] = useState(""),
    [limit, more] = useState(6);
  if (arena.error) return <Failed error={arena.error} />;
  const data = arena.data;
  if (!data) return <Loading what={t("预测战绩")} />;
  const b = data.boards[period],
    games = data.games.slice(0, b.home.games);
  const rows = [
    { id: "hoopedia", name: "Hoopedia", line: b.hoopedia },
    { id: "consensus", name: t("AI 合议"), line: b.consensus },
    ...data.models.map((m) => ({ ...m, line: b.models[m.id] })),
  ].sort((a, b) => (b.line.hit_rate ?? -1) - (a.line.hit_rate ?? -1) || (a.line.brier ?? 9) - (b.line.brier ?? 9));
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
            {zh ? "模型命中率" : "Model accuracy"} · {games.length}
          </h2>
          <PeriodSwitch
            value={period}
            set={(x) => {
              set(x);
              more(6);
            }}
          />
        </div>
        <div className="seg">
          {[true,false].map(shared => <button key={String(shared)} aria-pressed={common===shared}
            onClick={()=>{setCommon(shared);more(6);choose("")}}>
            {shared ? (zh?"共同场次":"Shared games") : (zh?"全部 AI 场次":"All AI games")}
          </button>)}
        </div>
        {!games.length && <p>{zh ? "所选范围暂无已结算比赛。" : "No final scores in this selection yet."}</p>}
        <div className="hp-row hp-rank">
          <b>{zh ? "模型" : "Model"}</b>
          <b>{t("命中率")}</b>
          <b>Brier ↓</b>
          <b>{zh ? "近 10 场" : "Last 10"}</b>
        </div>
        {rows.map((r) => (
          <div className="hp-row hp-rank" key={r.id}>
            <strong>
              <Icon id={r.id} />
              {r.name}
            </strong>
            <div><Rate line={r.line} />{r.line.abstained>0 && <small> · {t("弃权 {n}",{n:r.line.abstained})}</small>}</div>
            <span>{r.line.brier?.toFixed(4) ?? "—"}</span>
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
        {games.length>0 && <p>{t("按战绩押（胜率高的一方）")} <Rate line={b.standings}/> · {t("永远猜主队")} <Rate line={b.home}/></p>}
        <p className="note">{common
          ? zh ? "仅比较所有模型均有记录、Hoopedia 有快照且 AI 合议有效的比赛。" : "Only games with all model entries, a Hoopedia snapshot and a valid consensus count."
          : zh ? "统计有 AI 记录的比赛，每个模型只计算自己有记录的场次。" : "Includes games with AI entries. Each model is scored on its own entries."}</p>
        <details>
          <summary>{zh ? "预测规则与 API 花费" : "Prediction rules and API spend"}</summary>
          <p>Hoopedia · {t("每小时用最新伤病名单更新比赛预测，开赛即锁定，打完后对照比分。")}</p>
          <p>{t("每天第一场比赛开赛前，9 个大模型拿到同一份资料（两队战绩、近 10 场、主客场、背靠背、攻防效率、主力球员数据、本季交手记录、伤病名单），各自预测当天每场比赛并说明理由。开赛后不能再改，赛后自动判分。")}</p>
          <p>{zh?"AI 合议取有效预测的主队胜率平均值。弃权计未中，按 50% 计算 Brier。Brier 越低越好。":"Consensus averages valid home probabilities. Abstentions count as misses with 50% probability for Brier. Lower Brier is better."}</p>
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
                onChange={(e) => {
                  select(e.target.value);
                  more(6);
                }}
              >
                {rows.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </div>
            {games.slice(0, limit).map((g) => (
              <Link className="hp-game" key={g.game_id} to={`/predict/${g.game_id}`}>
                {score(g)} <small>{tally(g)}</small> {verdict(g, model)}
              </Link>
            ))}
            {limit < games.length && (
              <button className="caption" onClick={() => more(limit + 10)}>
                {zh ? "查看更多" : "Show more"}
              </button>
            )}
          </section>
        </>
      )}
    </>
  );
}
