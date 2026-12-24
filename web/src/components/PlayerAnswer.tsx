import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { CareerLine, num, PlayerDetail, RecentGame, seriesColor, useSchedule } from "../api";
import { useLang } from "../i18n";
import { label } from "../labels";
import { lastGames, nextGame, played, standout } from "../playerCard";
import { nickname } from "../teams";
import { Portrait, TeamLink, TeamLogo } from "./comic";
import { FormTag, OffDef, OvrBadge } from "./rating";
import "./player.css";

/** Who he is, how good, what he averages and when he plays next: the first screen of a player page. */
export function PlayerAnswer({ p, season, current, line, games, cheer, injury }: {
  p: PlayerDetail; season: string; current: boolean; line?: CareerLine; games: RecentGame[]; cheer: ReactNode; injury: ReactNode;
}) {
  const { t, name, lang } = useLang();
  const off = p.roles.offense;
  const best = p.in_fit ? standout(p.percentiles) : null;
  const last = current ? lastGames(games) : null;
  const avg = (v: number) => (v / line!.gp).toFixed(1);
  const stat = best ? label(best.key, lang) : "";
  const what = stat.endsWith(" / 36") ? t("每 36 分钟{what}", { what: stat.slice(0, -5) }) : stat;
  return (
    <section className="panel pa">
      <div className="pa-top">
        <div className="pa-face"><Portrait id={p.player_id} name={p.name} archetype={off?.mix[0]?.id} play="view" /></div>
        <div className="pa-who">
          <h1 className="hero-name">{p.name}</h1>
          <div className="row pa-tags">
            <span className="tag"><TeamLink team={p.team} season={season} long /></span>
            {off && <span className="tag" style={{ background: seriesColor(off.mix[0].id), color: "#fff" }}>{name(off.style)}</span>}
          </div>
          <div className="row pa-ovr">
            <OvrBadge ovr={p.rating?.ovr} size={48} />
            <OffDef off={p.rating?.off} def={p.rating?.def} size={14} />
            <FormTag adj={p.rating?.detail.form?.adj_ovr} full />
          </div>
          {cheer}
        </div>
      </div>
      <p className="pa-say">
        {line && line.gp > 0 && <>{current ? t("本季 {n} 场，场均", { n: line.gp }) : t("{season} 赛季 {n} 场，场均", { season, n: line.gp })} <b>{t("{n} 分", { n: avg(line.pts) })}</b>{t("。")}</>}
        {best && <>{best.pct === 100 ? t("{what}全联盟最高。", { what }) : t("{what}超过全联盟 {p}% 的球员。", { what, p: best.pct })}</>}
        {last && <>{t("最近 {n} 场场均", { n: last.n })} <b>{t("{n} 分", { n: last.pts.toFixed(1) })}</b>{t("，球队 {w} 胜 {l} 负。", { w: last.won, l: last.lost })}</>}
      </p>
      {injury && <div className="pa-note">{injury}</div>}
      {line && line.gp > 0 && (
        <dl className="pa-stats">
          {([["得分", avg(line.pts)], ["篮板", avg(line.reb)], ["助攻", avg(line.ast)],
            ["真实命中%", p.stats.ts_pct == null ? "—" : num(p.stats.ts_pct * 100, 1)]] as const).map(([k, v]) => (
            <div key={k}><dt>{t(k)}</dt><dd>{v}</dd></div>
          ))}
        </dl>
      )}
      {current && <NextGame team={p.team} />}
    </section>
  );
}

function NextGame({ team }: { team: string }) {
  const { t, lang } = useLang();
  const q = useSchedule();
  const g = nextGame(q.data ?? [], team);
  if (!g) return q.isLoading ? <div className="pa-next" aria-hidden="true" /> : null;   // holds the row, so nothing jumps
  const at = new Date(g.tipoff), now = new Date(), tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  const loc = lang === "zh" ? "zh-CN" : "en-US";
  const day = at.toDateString() === now.toDateString() ? t("今天") : at.toDateString() === tomorrow.toDateString() ? t("明天")
    : at.toLocaleDateString(loc, { month: "short", day: "numeric" });
  const when = at <= now ? t("进行中") : `${day} ${at.toLocaleTimeString(loc, { hour: "numeric", minute: "2-digit" })}`;
  return (
    <Link className="pa-next" to={g.has_snapshot ? `/predict/${g.game_id}` : `/predict/${g.away_team}/${g.home_team}?date=${g.game_date}`}>
      <TeamLogo team={g.home_team === team ? g.away_team : g.home_team} size={26} />
      <span>{when} · {nickname(g.away_team, lang)} @ {nickname(g.home_team, lang)}</span>
      <b>{t("看预测")} →</b>
    </Link>
  );
}

/** His points in the last ten games he played, oldest on the left. */
export function PointsBars({ games }: { games: RecentGame[] }) {
  const { t, lang } = useLang();
  const g = played(games).slice(0, 10).reverse();
  if (g.length < 2) return null;
  const top = Math.max(10, ...g.map((x) => x.pts!));
  return (
    <section className="panel">
      <span className="caption">{t("近 {n} 场得分", { n: g.length })}</span>
      <ol className="pa-bars">
        {g.map((x) => {
          const won = (x.team_score ?? 0) > (x.opp_score ?? 0);
          return (
            <li key={x.game_id} title={`${x.game_date.slice(5)} ${x.home ? "vs" : "@"} ${nickname(x.opp, lang)} · ${won ? t("胜") : t("负")} ${x.team_score}-${x.opp_score}`}>
              <b>{x.pts}</b>
              <i data-won={won} style={{ height: Math.max(3, (x.pts! / top) * 96) }} />
              <TeamLogo team={x.opp} size={20} />
            </li>
          );
        })}
      </ol>
      <p className="note">{t("柱高是得分；黄色赢球，灰色输球。")}</p>
    </section>
  );
}
