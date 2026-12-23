import { ReactNode } from "react";
import { Link } from "react-router-dom";
import { GamePrediction, useRecent } from "../api";
import { useLang } from "../i18n";
import { nickname, playerName } from "../teams";
import { TeamLogo } from "./comic";
import "./gamecard.css";

const KEY_SHOWN = 3;   // per team, as in ballstats/recent.py
const day = (iso: string) => iso.slice(5).replace("-", "/");

/** How both teams and their key players come into the game: last five results, season series, recent box scores. */
export function RecentPanel({ p }: { p: GamePrediction }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const keys = (team: string) => (p.key_players[team] ?? []).slice(0, KEY_SHOWN).map((x) => x.player_id);
  const teamOf = new Map([p.away, p.home].flatMap((team) => keys(team).map((id) => [id, team] as const)));
  const { data } = useRecent(p.away, p.home, p.date, [...teamOf.keys()]);
  if (!data || (!data.results[p.away].length && !data.results[p.home].length)) return null;
  const { games: met, wins } = data.head_to_head;
  const page = (g: { game_id: string; has_page: boolean }, children: ReactNode) =>
    g.has_page ? <Link to={`/predict/${g.game_id}`}>{children}</Link> : <span>{children}</span>;
  return (
    <section className="panel rf">
      <span className="caption" style={{ fontSize: 20 }}>{zh ? "近期状态" : "Recent form"}</span>
      <div className="gc-grid">
        {[p.away, p.home].map((team) => {
          const rows = data.results[team];
          const won = rows.filter((g) => g.won).length;
          return (
            <div key={team}>
              <h3><TeamLogo team={team} size={26} /> {nickname(team, lang)} <small className="note">
                {zh ? `最近 ${rows.length} 场 ${won} 胜 ${rows.length - won} 负` : `${won}-${rows.length - won} in the last ${rows.length}`}</small></h3>
              <ol>
                {rows.map((g) => (
                  <li key={g.game_id}>
                    <b className="gc-mark" data-ok={g.won}>{g.won ? (zh ? "胜" : "W") : zh ? "负" : "L"}</b>
                    <span>{g.home ? (zh ? "主" : "vs") : zh ? "客" : "@"} {nickname(g.opp, lang)}</span>
                    {page(g, <span className="num">{g.score}–{g.opp_score}</span>)}
                    <small className="note num">{day(g.date)}</small>
                  </li>
                ))}
              </ol>
            </div>
          );
        })}
      </div>
      <h3>{zh ? "本季交手" : "Season series"} <small className="note">
        {met.length ? `${nickname(p.away, lang)} ${wins[p.away]} : ${wins[p.home]} ${nickname(p.home, lang)}` : zh ? "还没有交手" : "First meeting this season"}</small></h3>
      {met.length > 0 && (
        <ul className="rf-met">
          {met.map((g) => (
            <li key={g.game_id}>
              <small className="note num">{day(g.date)}</small>{" "}
              {page(g, <span className="num">{nickname(p.away, lang)} {g.away_score}–{g.home_score} {nickname(p.home, lang)}</span>)}{" "}
              <small className="note">{zh ? `${nickname(g.at, lang)}主场` : `at ${nickname(g.at, lang)}`}</small>
            </li>
          ))}
        </ul>
      )}
      {data.players.length > 0 && <>
        <h3>{zh ? "关键球员最近 5 场场均" : "Key players, last 5 games played"}</h3>
        <div className="rf-row rf-head">
          <span>{zh ? "球员" : "Player"}</span>
          {(zh ? ["得分", "篮板", "助攻", "分钟"] : ["PTS", "REB", "AST", "MIN"]).map((h) => <span key={h}>{h}</span>)}
        </div>
        {data.players.map((x) => (
          <details key={x.player_id}>
            <summary className="rf-row">
              <span><b>{playerName(x.name, lang)}</b> <small className="note">{teamOf.get(x.player_id)}{x.games < 5 ? (zh ? ` · ${x.games} 场` : ` · ${x.games} gm`) : ""}</small></span>
              <b>{x.pts.toFixed(1)}</b><span>{x.reb.toFixed(1)}</span><span>{x.ast.toFixed(1)}</span><span>{x.min.toFixed(1)}</span>
            </summary>
            {x.log.map((g) => (
              <div className="rf-row rf-log" key={g.date}>
                <span>{day(g.date)} {g.home ? (zh ? "主" : "vs") : zh ? "客" : "@"} {nickname(g.opp, lang)}</span>
                <b>{g.pts}</b><span>{g.reb}</span><span>{g.ast}</span><span>{g.min}</span>
              </div>
            ))}
          </details>
        ))}
        <p className="note">{zh ? "点球员看每场数据。只统计这场比赛之前的比赛，没出场的不算。" : "Tap a player for each game. Only games played before this one count."}</p>
      </>}
    </section>
  );
}
