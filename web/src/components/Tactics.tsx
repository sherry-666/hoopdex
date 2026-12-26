import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Partner, PlayerDetail, Teammate, TeamFinish, pct, usePlayerTactics, useTeamTactics } from "../api";
import { useLang } from "../i18n";
import { label } from "../labels";
import { teamFeature } from "../teamFeatures";
import { playerName, teamName } from "../teams";
import { TeamLogo } from "./comic";
import "./tactics.css";

// What the player did at the end of a possession. Synergy doesn't identify the
// other players in that action, or the set called at the start of the play.
const roles: Record<string, [string, string]> = {
  PRBallHandler: ["持球借掩护进攻", "Attack off a ball screen"],
  PRRollman: ["掩护后顺下或外弹", "Roll or pop after screening"],
  Postup: ["低位背身单打", "Work from the post"],
  Isolation: ["持球一对一", "Create one on one"],
  Handoff: ["接手递手传球进攻", "Attack off a handoff"],
  Cut: ["无球切入接应", "Cut to receive the ball"],
  Spotup: ["定点接球投篮或突破", "Shoot or drive off the catch"],
  OffScreen: ["绕无球掩护接球", "Come off an off-ball screen"],
  OffRebound: ["抢下前场篮板再攻", "Finish off an offensive board"],
  Transition: ["快攻终结", "Finish in transition"],
};

function Availability({ pending, error }: { pending: boolean; error: boolean }) {
  const zh = useLang().lang === "zh";
  return <p className="note" role="status">{pending ? (zh ? "正在读取战术数据…" : "Loading tactics…")
    : error ? (zh ? "战术数据暂时无法加载。" : "Could not load tactics.")
    : (zh ? "这个赛季暂无可用的战术数据。" : "No play-type data available for this season.")}</p>;
}

function PlayerLink({ who, team, season }: { who: Teammate; team: string; season: string }) {
  const { lang } = useLang();
  return <Link to={`/players/${who.player_id}?season=${season}&tab=tactics&team=${team}`}>{playerName(who.name, lang)}</Link>;
}

function Share({ value, max }: { value: number; max: number }) {
  return <span className="tx-share">
    <span aria-hidden="true"><i style={{ width: pct(value / max, 2) }} /></span>
    <b>{pct(value, 1)}</b>
  </span>;
}

function TeamPlay({ play, max, team, season }: { play: TeamFinish; max: number; team: string; season: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const [open, setOpen] = useState(play.share === max);
  return <div>
    <button className="tx-row" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      <strong><span aria-hidden="true">{open ? "−" : "+"}</span>{teamFeature("pt_" + play.kind, lang)}</strong>
      <Share value={play.share} max={max} />
      <span>{play.poss}</span><span>{play.ppp?.toFixed(2) ?? "—"}</span>
      <b>#{play.rank}<small>/{play.of}</small></b>
    </button>
    {open && <div className="tx-detail">
      {play.league_ppp != null && <p>
        {zh ? "同类进攻每回合得分" : "Points per possession on this play"} · {team} <b>{play.ppp?.toFixed(2) ?? "—"}</b>
        {" / "}{zh ? "联盟" : "NBA"} <b>{play.league_ppp.toFixed(2)}</b>
      </p>}
      <b>{zh ? "主要终结者" : "Top finishers"} · {roles[play.kind][zh ? 0 : 1]}</b>
      <div className="row">
        {play.leaders.map(p => <span key={p.player_id}>
          <PlayerLink who={p} team={team} season={season} /> <b>{p.poss}</b> {zh ? "回合" : "poss."}
        </span>)}
        {!play.leaders.length && <span>{zh ? "暂无球员明细" : "No player breakdown"}</span>}
      </div>
    </div>}
  </div>;
}

export function TeamDNA({ team, season }: { team: string; season: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const q = useTeamTactics(team, season);
  const plays = q.data?.plays;
  return <section className="panel tactics">
    <h2 className="caption">{zh ? "球队战术 DNA" : "Team play DNA"}</h2>
    {!plays?.length ? <Availability pending={q.isPending} error={q.isError} /> : <>
      <p className="note">{zh ? "按常规赛进攻终结方式排序。点击任一行查看承担这类进攻最多的球员。"
        : "Regular-season finishes by frequency. Select a row to see who takes those possessions."}</p>
      <div className="tx-row tx-head">
        <span>{zh ? "进攻类型" : "Play type"}</span><span>{zh ? "球队占比" : "Mix"}</span>
        <span>{zh ? "回合" : "Poss."}</span><span>PPP</span><span>{zh ? "占比排名" : "Mix rank"}</span>
      </div>
      {plays.map(p => <TeamPlay key={p.kind} play={p} max={plays[0].share} team={team} season={season} />)}
      <p className="note">{zh
        ? "NBA Synergy · 占比以十类已归类回合为分母，排名比较当季有该类记录的球队。PPP 为每回合得分。这里只统计回合如何结束，无法识别整套战术。"
        : "NBA Synergy · Shares exclude miscellaneous plays. Rank compares frequency across teams with that play type. PPP is points per possession. The data describes how possessions end."}</p>
    </>}
  </section>;
}

function Partners({ list, title, season, team }: { list: Partner[]; title: string; season: string; team: string }) {
  const zh = useLang().lang === "zh";
  if (!list.length) return null;
  return <div>
    <div className="tx-pass tx-head"><span>{title}</span><span>{zh ? "传球" : "Passes"}</span><span>{zh ? "助攻" : "AST"}</span></div>
    {list.map(p => <div key={p.player_id} className="tx-pass">
      <PlayerLink who={p} team={team} season={season} /><b>{p.passes}</b><span>{p.assists ?? "—"}</span>
    </div>)}
  </div>;
}

export function TacticalRoles({ player, season }: { player: PlayerDetail; season: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const [params, setParams] = useSearchParams();
  const q = usePlayerTactics(player.player_id, season);
  const stints = q.data ?? [];
  const selected = stints.find(s => s.team === params.get("team")) ?? stints.find(s => s.team === player.team) ?? stints[0];
  const main = selected?.plays[0];
  const metrics = ["touches_36", "ast_36", "screen_ast_36"].filter(k => player.stats[k] != null);
  return <section className="panel tactics">
    <h2 className="caption">{zh ? "球员战术角色" : "Offensive roles"}</h2>
    {!selected ? <Availability pending={q.isPending} error={q.isError} /> : <>
      <div className="row">
        {stints.length > 1 && stints.map(s => <button className="chip" key={s.team} type="button" aria-pressed={s === selected}
          onClick={() => setParams(old => { const next = new URLSearchParams(old); next.set("team", s.team); return next; },
            { replace: true, preventScrollReset: true })}>{teamName(s.team, lang)}</button>)}
        <Link to={`/teams/${selected.team}?season=${season}`}><TeamLogo team={selected.team} size={24} />
          {teamName(selected.team, lang)} · {zh ? "球队战术 DNA" : "Team play DNA"} →</Link>
      </div>
      {main && main.share > (selected.plays[1]?.share ?? 0) && <p className="tx-summary">
        {zh ? <>他在{teamName(selected.team, lang)}最常用的终结方式是<b>{teamFeature("pt_" + main.kind, lang)}</b>，共 {main.poss} 回合，占队内这类终结的 <b>{pct(main.team_share, 1)}</b>。</>
          : <>His most frequent finish for {selected.team} was <b>{teamFeature("pt_" + main.kind, lang).toLowerCase()}</b> with {main.poss} possessions, <b>{pct(main.team_share, 1)}</b> of the team's total for this play.</>}
      </p>}
      <p className="note">{zh
        ? "个人占比看他在这支球队如何终结进攻。队内占比看全队球员同类终结记录中有多少由他完成，# 为队内回合数排名。"
        : "Mix is his share of finishes by type for this team. Team share and # show his portion and rank among teammates for that type."}</p>
      <div className="tx-row tx-player tx-head">
        <span>{zh ? "终结角色" : "Role"}</span><span>{zh ? "个人占比" : "Mix"}</span>
        <span>{zh ? "回合" : "Poss."}</span><span>PPP</span><span>{zh ? "队内占比" : "Team share"}</span>
      </div>
      {selected.plays.map(p => <div key={p.kind} className="tx-row tx-player">
        <strong>{roles[p.kind][zh ? 0 : 1]}</strong><Share value={p.share} max={selected.plays[0].share} />
        <span>{p.poss}</span><span>{p.ppp?.toFixed(2) ?? "—"}</span>
        <span>{pct(p.team_share, 1)} <small>#{p.team_rank}</small></span>
      </div>)}
      <p className="note">{zh
        ? "NBA Synergy · 常规赛，排除杂项。PPP 为每回合得分。角色按终结方式归纳，不含未终结的掩护和跑位。"
        : "NBA Synergy · Regular season, excluding miscellaneous plays. PPP is points per possession. Roles describe finishes only. Other screens and off-ball movement are not counted."}</p>
      <h3>{zh ? "传球搭档" : "Passing partners"}</h3>
      {selected.sent.length + selected.received.length ? <>
        <div className="grid">
          <Partners title={zh ? "他传给谁" : "He passes to"} list={selected.sent} season={season} team={selected.team} />
          <Partners title={zh ? "谁传给他" : "He receives from"} list={selected.received} season={season} team={selected.team} />
        </div>
        <p className="note">{zh ? "NBA Tracking · 在该队常规赛传球次数最多的三位搭档。助攻归传球方，传球数据无法关联到具体战术。"
          : "NBA Tracking · Top three partners per direction for this team. Assists go to the passer. Season totals cannot be linked to a specific play type."}</p>
      </> : <p className="note">{zh ? "该队暂无这名球员的传球记录。" : "No passing data for this stint."}</p>}
      {!!metrics.length && <>
        <h3>{zh ? "组织与掩护 · 全赛季（跨队合计）" : "Creation and screening · Full season, all teams"}</h3>
        <div className="row tx-stats">{metrics.map(k => <span key={k}>{label(k, lang)} <b>{player.stats[k]!.toFixed(1)}</b></span>)}</div>
      </>}
    </>}
  </section>;
}
