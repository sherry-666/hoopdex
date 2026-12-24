import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { GamePrediction, GameReview, LiveScore, ShotLine, useAiPicks } from "../api";
import { useLang } from "../i18n";
import { injuryStatus } from "../labels";
import { tally } from "../votes";
import { nickname, playerName } from "../teams";
import { TeamLogo } from "./comic";
import { PickCourt } from "./PickCourt";
import "./gamecard.css";

const pct = (p: number) => `${Math.round(p * 100)}%`;
const INJURIES_SHOWN = 3;

function Side({ team, score }: { team: string; score?: number | null }) {
  const { lang } = useLang();
  return (
    <span className="gc-side">
      <TeamLogo team={team} size={44} />
      <span>{nickname(team, lang)}</span>
      {score != null && <b className="num">{score}</b>}
    </span>
  );
}

function Row({ label, wide, children }: { label: string; wide?: boolean; children: ReactNode }) {
  return <div className="gc-row" data-wide={wide}><dt>{label}</dt><dd>{children}</dd></div>;
}

/** Where the two injury lists come from: the NBA's official report, or ESPN for a team that has not filed it yet. */
export function InjurySource({ p }: { p: GamePrediction }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  if (!p.injury_report) return null;
  const times = [p.away, p.home].map((team) => p.injury_report![team]).filter((x): x is string => !!x);
  const waiting = [p.away, p.home].filter((team) => !p.injury_report![team]);
  const at = times.length && new Date(Math.max(...times.map((x) => +new Date(x)))).toLocaleString(zh ? "zh-CN" : "en-US",
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const who = waiting.map((team) => nickname(team, lang)).join(zh ? "和" : " and ");
  return (
    <small className="note">
      {at && (zh ? `NBA 官方伤病报告，${at} 发布。` : `NBA official injury report, ${at}. `)}
      {who && (zh ? `${who}还没交官方报告，先用 ESPN 名单。` : `${who}: ESPN’s list until the team files its official report.`)}
    </small>
  );
}

function Injuries({ p, team }: { p: GamePrediction; team: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  // The best players first; the ones who will probably play come last.
  const hurt = (p.injuries ?? []).filter((i) => i.team === team && i.available < 1)
    .sort((x, y) => Number(x.status === "Probable") - Number(y.status === "Probable") || (y.ovr ?? 0) - (x.ovr ?? 0));
  return (
    <div>
      <b>{nickname(team, lang)}</b>{zh ? "：" : ": "}
      {hurt.length === 0 ? (zh ? "无" : "none") : hurt.slice(0, INJURIES_SHOWN)
        .map((i) => `${playerName(i.name, lang)}${zh ? "（" : " ("}${injuryStatus(i.status, lang)}${zh ? "）" : ")"}`)
        .join(zh ? "、" : ", ")}
      {hurt.length > INJURIES_SHOWN && (zh ? ` 等 ${hurt.length} 人` : ` +${hurt.length - INJURIES_SHOWN} more`)}
    </div>
  );
}

/** The top of a game page. Before the game: when it starts, who wins and by how much, what the AI models say, who is
 *  hurt. After it: the final score and whether Hoopedia and the AI models had it right. */
export function AnswerCard({ p, live, review }: { p: GamePrediction; live?: LiveScore; review?: GameReview | null }) {
  const { t, lang } = useLang();
  const zh = lang === "zh";
  const ai = useAiPicks(p.game_id);
  const votes = tally(ai.data?.picks ?? [], p.away, p.home);
  const playing = live && live.state !== "pre";
  // The stored final once the import has run, the scoreboard's until then.
  const score = review ? { away: review.away_score, home: review.home_score }
    : playing ? { away: live.away.score, home: live.home.score } : null;
  const over = !!score && score.away !== score.home && (!!review || live?.state === "post");
  const winner = over ? (score.home > score.away ? p.home : p.away) : null;
  const mark = (right: boolean) => <b className="gc-mark" data-ok={right}>{right ? "✓" : "×"}</b>;
  const fav = p.home_win >= 0.5 ? p.home : p.away;
  const lead = votes.majority ?? p.home;
  const mean = votes.mean;
  // The visitor's own time zone; the server-rendered text says US Eastern.
  const tip = p.tipoff
    ? new Date(p.tipoff).toLocaleString(zh ? "zh-CN" : "en-US", {
        month: "short", day: "numeric", weekday: "short", hour: "numeric", minute: "2-digit", timeZoneName: "short" })
    : p.date;
  return (
    <section className="panel gc">
      <div className="gc-head">
        <Side team={p.away} score={score?.away} />
        <span className="gc-at">@</span>
        <Side team={p.home} score={score?.home} />
      </div>
      <p className="gc-time">{over ? `${t("已结束")} · ${tip}` : playing ? live.detail : tip}</p>
      {winner ? (
        <h1 className="gc-answer">
          {mark(winner === fav)} {zh ? `Hoopedia 猜${winner === fav ? "对" : "错"}了` : `Hoopedia was ${winner === fav ? "right" : "wrong"}`}
          <small>{zh
            ? `赛前预测${nickname(fav, lang)}胜率 ${pct(Math.max(p.home_win, 1 - p.home_win))}，赢 ${Math.abs(p.margin).toFixed(1)} 分；实际${nickname(winner, lang)}赢 ${Math.abs(score!.home - score!.away)} 分`
            : `Pregame pick: ${nickname(fav, lang)} ${pct(Math.max(p.home_win, 1 - p.home_win))}, by ${Math.abs(p.margin).toFixed(1)}. The ${nickname(winner, lang)} won by ${Math.abs(score!.home - score!.away)}.`}</small>
        </h1>
      ) : (
        <h1 className="gc-answer">
          {zh ? <>{nickname(fav, lang)}胜率 <b>{pct(Math.max(p.home_win, 1 - p.home_win))}</b></>
            : <>{nickname(fav, lang)} <b>{pct(Math.max(p.home_win, 1 - p.home_win))}</b> to win</>}
          <small>{zh ? `Hoopedia 预测，预计赢 ${Math.abs(p.margin).toFixed(1)} 分` : `Hoopedia’s pick, by about ${Math.abs(p.margin).toFixed(1)} points`}</small>
        </h1>
      )}
      <dl>
        {mean != null && (
          <Row label={t("AI 合议")} wide>
            {winner && <>{mark((mean >= 0.5 ? p.home : p.away) === winner)} {(mean >= 0.5 ? p.home : p.away) === winner ? (zh ? "猜对" : "Right") : (zh ? "猜错" : "Wrong")}</>}
            <PickCourt votes={ai.data?.picks ?? []} away={p.away} home={p.home} winner={winner ?? undefined} />
            {votes.majority
              ? zh ? `${votes.n} 个模型里 ${Math.max(votes.away, votes.home)} 个押${nickname(lead, lang)}`
                : `${Math.max(votes.away, votes.home)} of ${votes.n} models pick the ${nickname(lead, lang)}`
              : zh ? `${votes.n} 个模型两队各半` : `${votes.n} models, evenly split`}
            {zh ? "，平均胜率 " : ", average "}{nickname(mean >= 0.5 ? p.home : p.away, lang)} {pct(Math.max(mean, 1 - mean))}
          </Row>
        )}
        {!winner && <Row label={zh ? "关键伤病" : "Key injuries"}>
          <Injuries p={p} team={p.away} />
          <Injuries p={p} team={p.home} />
          <InjurySource p={p} />
        </Row>}
      </dl>
    </section>
  );
}

/** Why the pick was right or wrong: the facts in sentences, then the numbers behind them. */
export function ReviewPanel({ r }: { r: GameReview }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const who = (x: { player_id: number; name: string | null; team: string }) => (
    <td><Link to={`/players/${x.player_id}`}>{playerName(x.name, lang)}</Link> <small className="note">{x.team}</small></td>
  );
  const share = (s: ShotLine) => (
    <td className="num-col">
      <b>{s.pct == null ? "—" : `${(s.pct * 100).toFixed(1)}%`}</b>
      {s.pct != null && s.season != null && (
        <small className="note"> {zh ? "季均" : "avg"} {(s.season * 100).toFixed(1)}%</small>
      )}
    </td>
  );
  return (
    <section className="panel gc-review">
      <span className="caption" style={{ fontSize: 20 }}>{zh ? `为什么猜${r.correct ? "对" : "错"}了` : `Why the pick was ${r.correct ? "right" : "wrong"}`}</span>
      {!r.why ? <p style={{ marginTop: 14 }}>{zh ? "技术统计还没同步，稍后会自动补上。" : "Box scores are not in yet. This fills in on its own."}</p> : <>
        <ul>{r.why[lang].map((s) => <li key={s}>{s}</li>)}</ul>
        <div className="gc-grid">
          <div>
            <h3>{zh ? "命中率，对比赛前本季平均" : "Shooting vs season average"}</h3>
            <table className="data"><thead><tr><th /><th className="num-col">{zh ? "投篮" : "FG"}</th><th className="num-col">{zh ? "三分" : "3PT"}</th></tr></thead>
              <tbody>{[r.away, r.home].map((team) => <tr key={team}><td>{nickname(team, lang)}</td>{share(r.shooting[team].fg)}{share(r.shooting[team].three)}</tr>)}</tbody>
            </table>
          </div>
          {r.minutes.length > 0 && <div>
            <h3>{zh ? "上场时间，预计和实际" : "Minutes, projected vs played"}</h3>
            <table className="data"><thead><tr><th>{zh ? "球员" : "Player"}</th><th className="num-col">{zh ? "预计" : "Proj."}</th><th className="num-col">{zh ? "实际" : "Played"}</th></tr></thead>
              <tbody>{r.minutes.map((m) => <tr key={m.player_id}>{who(m)}<td className="num-col">{m.expected.toFixed(0)}</td><td className="num-col"><b>{m.actual}</b></td></tr>)}</tbody>
            </table>
          </div>}
          {r.injuries.length > 0 && <div>
            <h3>{zh ? "赛前伤病和实际出场" : "Injury report vs who played"}</h3>
            <table className="data"><thead><tr><th>{zh ? "球员" : "Player"}</th><th>{zh ? "赛前" : "Before"}</th><th>{zh ? "实际" : "Game"}</th></tr></thead>
              <tbody>{r.injuries.map((i) => <tr key={i.player_id}>{who(i)}
                <td>{injuryStatus(i.status, lang)}</td>
                <td>{i.played ? (zh ? `出场 ${i.min} 分钟` : `${i.min} min`) : zh ? "未出场" : "Did not play"}</td></tr>)}</tbody>
            </table>
          </div>}
          <div>
            <h3>{zh ? "得分最高的球员" : "Top scorers"}</h3>
            <table className="data"><thead><tr><th>{zh ? "球员" : "Player"}</th><th className="num-col">{zh ? "得分" : "PTS"}</th><th className="num-col">{zh ? "篮板" : "REB"}</th><th className="num-col">{zh ? "助攻" : "AST"}</th></tr></thead>
              <tbody>{[r.away, r.home].flatMap((team) => r.scorers[team].map((x) => <tr key={x.player_id}>{who({ ...x, team })}
                <td className="num-col"><b>{x.pts}</b></td><td className="num-col">{x.reb}</td><td className="num-col">{x.ast}</td></tr>))}</tbody>
            </table>
          </div>
        </div>
        <p className="note">{zh ? "预测数据来自开赛前锁定的快照，这里只列实际和赛前预期的差别。" : "The prediction is the snapshot locked at tipoff. This lists how the game differed from it."}</p>
      </>}
    </section>
  );
}
