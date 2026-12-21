import { useState } from "react";
import { DaiDimension, DaiPoint, useAthleticism } from "../api";
import { useLang } from "../i18n";
import "./athleticism.css";

const axes: [DaiDimension,string,string][] = [
  ["speed","移动速度","Speed"], ["burst","爆发力","Burst"], ["vertical","弹跳表现","Vertical play"],
  ["agility","敏捷表现","Agility"], ["motor","运动负荷","Work rate"],
];
type Metric = DaiDimension | "score";
const value = (p:DaiPoint,k:Metric) => k==="score" ? p.score : p.parts[k];
const peak = (p:DaiPoint,k:Metric) => k==="score" ? p.retention : p.retained[k];

export function Athleticism({season,id}:{season:string;id:number}) {
  const zh = useLang().lang === "zh";
  const {data, isLoading, error} = useAthleticism(season,id);
  const [metric,choose] = useState<Metric>("score");
  const [focus,select] = useState(season);
  if (isLoading) return <div className="note">{zh?"正在加载运动表现…":"Loading athleticism…"}</div>;
  if (!data || error) return <div className="note">{zh?"运动表现暂时无法加载":"Athleticism unavailable"}</div>;
  const {history,recovery:r} = data;
  const p = history.find(x=>x.season===focus);
  const marks = history.map((x,i)=>({ ...x, y:value(x,metric), x:history.length===1?50:5+90*i/(history.length-1) }));
  const name = metric==="score"?"DAI":axes.find(([key])=>key===metric)?.[zh?1:2];
  const changes = Object.entries(p?.changes??{});
  return <section className="panel dai">
    <div className="row"><span className="caption">DAI / 01</span>
      <h2>{zh?"动态运动能力":"Dynamic athleticism"}</h2></div>
    {p ? <div className="dai-grid">
      <div>
        <div className="dai-head"><b>{focus}</b><span>{p.games} {zh?"场":"GP"} · {p.minutes} MIN</span></div>
        <button className="dai-total" aria-pressed={metric==="score"} onClick={()=>choose("score")}>
          <span><small>{zh?"综合指数":"Overall index"}</small><strong>{p.score??"—"}</strong></span>
          <span><small>{zh?"个人巅峰保持率":"Peak retention"}</small><strong>{p.retention==null?"—":p.retention+"%"}</strong></span>
        </button>
        {axes.map(([key,cn,en])=><button className="dai-bar" key={key} aria-pressed={metric===key} onClick={()=>choose(key)}>
          <span>{zh?cn:en}</span><span className="dai-track"><i style={{width:(p.parts[key]??0)+"%"}}/></span>
          <b>{p.parts[key]??"—"}</b><span>{p.retained[key]!=null?p.retained[key]+"%":"—"}</span>
        </button>)}
        <div className="note">{zh?"相近身高与打法 · 指数 / 保持率":"Similar size & roles · Index / retention"}</div>
        {p.minutes<500&&<div className="note">{zh?"不足 500 分钟，分数向 50 收缩。":"Below 500 minutes. Scores are pulled toward 50."}</div>}
      </div>
      <div>
        <div className="dai-head"><b>{name} · {zh?"赛季变化":"History"}</b><b>{value(p,metric)??"—"} / 100</b></div>
        <div className="dai-chart">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            <path d="M0 50 H100" stroke="var(--muted)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke"/>
            {marks.slice(1).map((m,i)=>{
              const prev=marks[i];
              return m.y!=null && prev.y!=null && parseInt(m.season)===parseInt(prev.season)+1
                ? <line key={m.season} x1={prev.x} y1={100-prev.y} x2={m.x} y2={100-m.y} vectorEffect="non-scaling-stroke" strokeWidth={3} stroke="var(--pop-blue)"/>:null;
            })}
          </svg>
          {marks.map(m=>m.y!=null&&<button key={m.season} className="dai-dot" aria-pressed={focus===m.season}
            onClick={()=>select(m.season)} style={{left:m.x+"%",top:100-m.y+"%"}} title={m.season+" · "+m.y} aria-label={m.season+" · "+m.y}/>)}
        </div>
        <div className="dai-head"><small>{history[0].season}</small>
          <select value={focus} aria-label={zh?"运动表现赛季":"Athleticism season"} onChange={e=>select(e.target.value)}>
            {history.map(x=><option key={x.season}>{x.season}</option>)}
          </select><small>{history.at(-1)?.season}</small></div>
        <p className="note">{zh?"点击分项或赛季圆点查看历史。":"Select a metric or season dot to explore."} {name} {zh?"保持率":"retention"} {peak(p,metric)==null?"—":peak(p,metric)+"%"}</p>
        {changes.length>0&&<p>{zh?"DAI 较此前场次的变化":"DAI change over appearances"} · {changes.map(([n,v])=>n+(zh?" 场 ":" GP ")+(v>0?"+":"")+v).join(" / ")}</p>}
      </div>
    </div>:<p className="note">{zh?"本赛季没有足够的追踪数据。至少需要 10 场、250 分钟和 20 名可比球员。":"Insufficient tracking. Requires 10 games, 250 minutes and 20 peers."}</p>}
    {p && (p.score==null||p.retention==null)&&<p className="note">{zh?"缺少分项时不算总分。保持率需至少三个各满 500 分钟的赛季。":"All five metrics are required for DAI. Retention needs three seasons of 500+ minutes each."}</p>}
    <div className="dai-return"><b>{season} · {zh?"复出负荷":"Return workload"}</b>
      {r?<span>{zh?"列为缺阵":"Listed out"} {r.out} · {zh?"此前":"Prior"} {r.baseline} {zh?"场":"GP"} {r.before??"—"} MPG · {zh?"此后出场":"Games since"} {r.returned}
        {Object.entries(r.after).map(([n,v])=><span key={n}> · {zh?"前":"First "}{n} {zh?"场":"GP"} {v} MPG</span>)}</span>
        :<span>{zh?"暂无可核对的缺阵与复出记录":"No verified absence and return record"}</span>}</div>
    <details><summary>{zh?"计算方法与数据限制":"Method & limitations"}</summary>
      <p>{zh?"用同赛季身高、攻防角色、使用率和触球量相近的最多 60 人作比较。速度看攻防移动，爆发力看突破、篮下占比和扣篮尝试，弹跳表现看盖帽、争抢篮板与扣篮尝试，敏捷表现看防守移动与干扰，运动负荷看每场和每 36 分钟跑动距离。计数和距离按节奏调整。":"Up to 60 peers by height, roles, usage and touches. Speed uses offensive and defensive movement. Burst uses drives, rim share and dunk attempts. Vertical play uses blocks, contested boards and dunk attempts. Agility uses defensive movement and disruptions. Work rate uses distance per game and per 36. Counts and distances adjust for pace."}</p>
      <p>{zh?"五项权重比 20∶20∶15∶20∶15。指数越高，相关比赛活动越多。各项保持率以赛季相对联盟均值的表现，对照截至所选年份个人最佳三季均值，可超过 100%。不等同于实测弹跳、横移速度或健康评估。复出负荷单列，不计分。":"Weights 20 / 20 / 15 / 20 / 15. Retention compares league-normalized activity with each metric’s best three eligible seasons to date and can exceed 100%. Proxies only. No direct jump, lateral speed or medical assessment. Return workload is unscored."}</p>
    </details>
  </section>;
}
