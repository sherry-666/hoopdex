import { ReactNode } from "react";
import { GamePrediction, LiveScore, useAiPicks } from "../api";
import { useLang } from "../i18n";
import { nickname, playerName } from "../teams";
import { TeamLogo } from "./comic";
import "./gamecard.css";

const pct = (p: number) => `${Math.round(p * 100)}%`;
const INJURIES_SHOWN = 3;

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

/** Votes for the away team on the left, for the home team on the right. */
export function VoteBar({ away, home, a, h }: { away: string; home: string; a: number; h: number }) {
  const { lang } = useLang();
  const label = (team: string, n: number) => `${nickname(team, lang)} ${n}${lang === "zh" ? " 票" : ""}`;
  return (
    <span className="gc-votes" role="img" aria-label={`${label(away, a)} · ${label(home, h)}`}>
      {a > 0 && <i style={{ flexGrow: a }}>{a}</i>}
      {h > 0 && <i data-home style={{ flexGrow: h }}>{h}</i>}
    </span>
  );
}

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

function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div className="gc-row"><dt>{label}</dt><dd>{children}</dd></div>;
}

function Injuries({ p, team }: { p: GamePrediction; team: string }) {
  const { t, lang } = useLang();
  const zh = lang === "zh";
  const hurt = (p.injuries ?? []).filter((i) => i.team === team && i.available < 1)
    .sort((x, y) => (y.ovr ?? 0) - (x.ovr ?? 0));
  return (
    <div>
      <b>{nickname(team, lang)}</b>{zh ? "：" : ": "}
      {hurt.length === 0 ? (zh ? "无" : "none") : hurt.slice(0, INJURIES_SHOWN)
        .map((i) => `${playerName(i.name, lang)}${zh ? "（" : " ("}${i.available === 0 ? t("伤停") : t("出战成疑")}${zh ? "）" : ")"}`)
        .join(zh ? "、" : ", ")}
      {hurt.length > INJURIES_SHOWN && (zh ? ` 等 ${hurt.length} 人` : ` +${hurt.length - INJURIES_SHOWN} more`)}
    </div>
  );
}

/** The top of a game page: when it starts, who wins and by how much, what the AI models say, who is hurt. */
export function AnswerCard({ p, live }: { p: GamePrediction; live?: LiveScore }) {
  const { t, lang } = useLang();
  const zh = lang === "zh";
  const ai = useAiPicks(p.game_id);
  const votes = tally(ai.data?.picks ?? [], p.away, p.home);
  const playing = live && live.state !== "pre";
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
        <Side team={p.away} score={playing ? live.away.score : null} />
        <span className="gc-at">@</span>
        <Side team={p.home} score={playing ? live.home.score : null} />
      </div>
      <p className="gc-time">{playing ? (live.state === "post" ? t("已结束") : live.detail) : tip}</p>
      <h1 className="gc-answer">
        {zh ? <>{nickname(fav, lang)}胜率 <b>{pct(Math.max(p.home_win, 1 - p.home_win))}</b></>
          : <>{nickname(fav, lang)} <b>{pct(Math.max(p.home_win, 1 - p.home_win))}</b> to win</>}
        <small>{zh ? `Hoopedia 预测，预计赢 ${Math.abs(p.margin).toFixed(1)} 分` : `Hoopedia’s pick, by about ${Math.abs(p.margin).toFixed(1)} points`}</small>
      </h1>
      <dl>
        {mean != null && (
          <Row label={t("AI 合议")}>
            <VoteBar away={p.away} home={p.home} a={votes.away} h={votes.home} />
            {votes.majority
              ? zh ? `${votes.n} 个模型里 ${Math.max(votes.away, votes.home)} 个押${nickname(lead, lang)}`
                : `${Math.max(votes.away, votes.home)} of ${votes.n} models pick the ${nickname(lead, lang)}`
              : zh ? `${votes.n} 个模型两队各半` : `${votes.n} models, evenly split`}
            {zh ? "，平均胜率 " : ", average "}{nickname(mean >= 0.5 ? p.home : p.away, lang)} {pct(Math.max(mean, 1 - mean))}
          </Row>
        )}
        <Row label={zh ? "关键伤病" : "Key injuries"}>
          <Injuries p={p} team={p.away} />
          <Injuries p={p} team={p.home} />
        </Row>
      </dl>
    </section>
  );
}
