import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { get, GamePrediction } from "../api";
import { useLang } from "../i18n";
import { playerName } from "../teams";
import "./opportunity.css";

type Box = Record<"n"|"min"|"pts"|"reb"|"ast"|"stl"|"blk"|"load"|"tov",number> & {ts:number|null};
type Player = {id:number;name:string|null};
type Split = Player & {out:Box;active:Box};
type Profile = {team:string;base:Box;threshold:number;mates:Split[];score:number|null;motor:number|null;
  pairs:Record<string,(Box|null)[]>;comparisons:number};
type Row = Player & {min:number;baseline:number;score:number|null;evidence:Split|null;
  projected:Pick<Box,"pts"|"ast"|"reb"|"stl"|"blk">};
type Plan = {out:(string|null)[];options:Player[];rows:Row[]};
const ROWS_SHOWN = 5;   // the starters; the rest open on a tap
const fmt = (v:number) => v.toFixed(1);

export function Opportunity({id,season}:{id:number;season:string}) {
  const {lang} = useLang();
  const zh = lang==="zh";
  const [view,setView] = useState("minutes");
  const [mate,choose] = useState(0);
  const {data:d,error} = useQuery({queryKey:["opportunity",id,season],
    queryFn:()=>get<Profile|null>(`/api/player/${id}/opportunity?season=${season}`)});
  if(error) return <p className="note">{zh?"机会评分暂时无法加载":"Opportunity unavailable"}</p>;
  if(!d) return null;
  const m = d.mates[mate];
  const tabs = [
    ["minutes",zh?"时间":"Minutes",`≥ ${d.threshold} min`,`< ${d.threshold} min`],
    ["usage",zh?"球权":"Usage",zh?"高球权":"Higher",zh?"其他":"Other"],
    ["start",zh?"首发":"Starts",zh?"首发":"Starter",zh?"替补":"Bench"],
    ...(m?[["out",zh?"队友缺阵":"Absences",zh?"未出场":"Without",zh?"有出场":"With"]]:[])
  ];
  const tab = tabs.find(t=>t[0]===view) ?? tabs[0];
  const boxes = tab[0]==="out"?[m.out,m.active]:d.pairs[tab[0]];
  const labels = zh?["场次","分钟","得分","篮板","助攻","抢断","盖帽","失误","真实命中率","球权 / 36"]:["Games","Minutes","Points","Rebounds","Assists","Steals","Blocks","Turnovers","True shooting","Usage / 36"];
  return <section className="panel opp">
    <div className="opp-head"><div><span className="caption">{d.team} · {season}</span>
      <h2>{zh?"机会评分":"Opportunity"}</h2></div>
      <div className="opp-score">{d.score??"—"} <small>/ 100</small></div></div>
    <p className="note">{d.score==null?(zh?"对照样本不足，暂不评分。":"Insufficient comparable games.") :
      (zh?"50 为中性。分数越高，角色扩大时每分钟贡献提升越明显。":"50 is neutral. Higher scores indicate better per-minute production in larger roles.")}</p>
    <div className="opp-tabs">{tabs.map(([key,text])=><button key={key} aria-pressed={tab[0]===key} onClick={()=>setView(key)}>{text}</button>)}</div>
    {view==="out" && <select aria-label={zh?"选择队友":"Teammate"} value={mate} onChange={e=>choose(Number(e.target.value))}>
      {d.mates.map((x,i)=><option key={x.id} value={i}>{playerName(x.name,lang)}</option>)}</select>}
    <div className="opp-table">
      <div><b>{zh?"场均":"Per game"}</b><b>{tab[2]}</b><b>{tab[3]}</b><b>{zh?"赛季":"Season"}</b></div>
      {(["n","min","pts","reb","ast","stl","blk","tov","ts","load"] as const).map((k,i)=>
        <div key={k}><span>{labels[i]}</span>{[...boxes,d.base].map((x,j)=><span key={j}>{x?.[k]==null?"—":k==="n"?x.n:fmt(x[k])+(k==="ts"?"%":"")}</span>)}</div>)}
    </div>
    <p className="note">{view==="out"?(zh?"仅比较两人同队期间本人出场的比赛。未出场原因不限。":"Teammate splits include all reasons for missed games during their overlapping stint."):
      (zh?"分组限出场至少 8 分钟、终场分差不超过 20 分的比赛。赛季列含本队全部出场。":"Splits require 8+ minutes and a final margin within 20. Season includes all appearances for this team.")}</p>
    <details><summary>{zh?"怎么算？":"Method"}</summary>
      <p>{zh?"球权按每 36 分钟出手、0.44 倍罚球和失误之和估算，超过赛季基准至少 2 次算高球权。比较得分扣除出手成本、篮板、助攻、抢断、盖帽和失误的每分钟贡献。样本越少越接近 50，分组差异不能证明因果。":"Usage counts FGA + 0.44 × FTA + turnovers per 36. Higher means at least 2 above average. We compare scoring after shooting costs, rebounds, assists, steals, blocks and turnovers per minute. Small samples shrink toward 50. Differences are observational."}</p>
      {zh?"可用对照组数":"Comparisons"} {d.comparisons} · {zh?"DAI 运动负荷修正":"DAI work rate adjustment"} {d.motor==null?"—":fmt((d.motor-50)*.08)}
    </details>
  </section>;
}

export function Rotation({p}:{p:GamePrediction}) {
  const {lang} = useLang();
  const zh = lang==="zh";
  const [team,setTeam] = useState(p.home);
  const [out,toggle] = useState<number[]>([]);
  const [all,showAll] = useState(false);
  const {data,error,isFetching} = useQuery({queryKey:["rotation",p.away,p.home,p.date,p.snapshot_at,out],
    queryFn:()=>get<Record<string,Plan>>(`/api/opportunity/${p.away}/${p.home}?date=${p.date}&extra=${out.join(",")}`),
    placeholderData:prev=>prev});
  if(error) return <p className="note">{zh?"轮换模拟暂时无法加载":"Rotation unavailable"}</p>;
  if(!data) return null;
  const plan = data[team];
  return <section className="panel opp rotation" aria-busy={isFetching}>
    <div className="opp-head"><h2>{zh?"轮换模拟":"Rotation forecast"}</h2>
      <div className="opp-tabs">{[p.away,p.home].map(t=><button key={t} aria-pressed={team===t} onClick={()=>setTeam(t)}>{t}</button>)}</div></div>
    <p>{zh?"预计缺阵 · ":"Out · "}{plan.out.map(n=>playerName(n,lang)).join(", ") || (zh?"暂无":"None")}</p>
    {!!plan.options.length && <fieldset disabled={isFetching}><legend>{zh?"出战成疑，勾选模拟缺阵":"Uncertain · check to sit out"}</legend>
      {plan.options.map(o=><label key={o.id}><input type="checkbox" checked={out.includes(o.id)}
        onChange={e=>toggle(e.target.checked?[...out,o.id]:out.filter(i=>i!==o.id))}/>{playerName(o.name,lang)}</label>)}</fieldset>}
    {!plan.rows.length?<p>{zh?"可用轮换样本不足":"Insufficient rotation history"}</p>:<>
      <div className="opp-line"><b>{zh?"球员 · 机会分":"Player · Score"}</b><b>{zh?"基准 → 分钟":"Base → MIN"}</b><b>Δ</b></div>
      {(all?plan.rows:plan.rows.slice(0,ROWS_SHOWN)).map(r=>{
        const delta = r.min-r.baseline, m=r.evidence, b=r.projected;
        return <details key={r.id}><summary className="opp-line"><span>▸ {playerName(r.name,lang)} <small>{r.score??"—"}</small></span>
          <span>{fmt(r.baseline)} → <b>{fmt(r.min)}</b></span><b>{delta>.04?"+":""}{fmt(delta)}</b></summary>
          <p>{zh?"预计得分 / 篮板 / 助攻 / 抢断 / 盖帽":"Est. PTS / REB / AST / STL / BLK"}<br/><b>{[b.pts,b.reb,b.ast,b.stl,b.blk].map(fmt).join(" / ")}</b></p>
          {m && <p>{playerName(m.name,lang)} {zh?"未出场时":"absent"} · {m.out.n} GP · {m.out.min} MIN · {m.out.pts} PTS · {m.out.ast} AST</p>}
          <Link to={`/players/${r.id}?season=${p.season}`}>{zh?"查看球员":"View player"} →</Link>
        </details>})}
      {plan.rows.length>ROWS_SHOWN && <button type="button" className="hp-more" aria-expanded={all} onClick={()=>showAll(!all)}>
        {all?(zh?"收起":"Show fewer"):zh?`展开其余 ${plan.rows.length-ROWS_SHOWN} 人`:`Show ${plan.rows.length-ROWS_SHOWN} more players`}</button>}
      <div className="opp-head"><b>{zh?"合计":"Total"}</b><b>240 MIN</b></div>
      <p className="note">{zh?"按赛前近 10 场轮换和复出情况估算基准。点击球员展开数据。情景评分使用本次缺阵名单，模拟不会改写赛前预测。":"Baseline uses the previous 10 team games and recent returns. Expand for projections. Scores reflect this absence scenario. Saved picks stay unchanged."}</p>
    </>}
  </section>;
}
