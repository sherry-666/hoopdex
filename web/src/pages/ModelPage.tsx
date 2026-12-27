import { CSSProperties, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ModelCall, ModelPageData, useModelPage } from "../api";
import { Failed, Loading, TeamLogo } from "../components/comic";
import { Icon } from "../components/ModelIcon";
import { useLang, usePageTitle } from "../i18n";
import { logPosition, modelPath, money } from "../models";
import { teamName } from "../teams";
import "../components/predictions.css";
import "../components/model.css";

const pct = (v: number, digits = 0) => `${(v * 100).toFixed(digits)}%`;

function useWords() {
  const { lang } = useLang();
  const zh = lang === "zh";
  return { lang, zh, w: (a: string, b: string) => (zh ? a : b) };
}

function Hero({ d }: { d: ModelPageData }) {
  const { lang, zh, w } = useWords();
  const m = d.model;
  const released = m.released.length === 4 ? m.released : new Intl.DateTimeFormat(zh ? "zh-CN" : "en-US", { year: "numeric", month: "short", timeZone: "UTC" }).format(new Date(m.released + "-01"));
  const facts = [
    [w("开发者", "Made by"), m.maker[lang]],
    [w("发布", "Released"), released],
    ...(m.open_weights == null ? [] : [[w("权重", "Weights"), m.open_weights ? w("开放下载", "Open") : w("不公开", "Closed")]]),
    ...(m.context == null ? [] : [[w("上下文", "Context"), m.context >= 1e6 ? w("100 万 token", "1M tokens") : w(`${m.context / 1e4} 万 token`, `${m.context / 1e3}K tokens`)]]),
    [w("预测时思考", "Thinks first"), m.thinking ? w("是", "Yes") : w("否", "No")],
  ];
  return (
    <section className="panel halftone mp-hero">
      <span className="mp-face"><Icon id={m.id} /></span>
      <div className="mp-who">
        <h1>{m.name}</h1>
        <p>{m.about[lang]}</p>
      </div>
      <div className="mp-rank">
        {d.place ? <><small>{w("排行榜", "Rank")}</small><b>{d.place}</b><small>{w(`${d.ranked} 个 AI 中`, `of ${d.ranked} AIs`)}</small></>
          : <small>{w("场数不足，未排名", "Not ranked yet")}</small>}
      </div>
      <dl>{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    </section>
  );
}

function Results({ d }: { d: ModelPageData }) {
  const { w } = useWords();
  const { line, hoopedia: h, ranked_line: r } = d;
  const last = d.games.slice(0, 10).reverse();
  if (!line.games) return <section className="panel"><h2>{w("预测战绩", "Record")}</h2><p>{w("还没有打完的预测。", "No finished games yet.")}</p></section>;
  return (
    <section className="panel mp-results">
      <div className="mp-main">
        <h2>{w("预测战绩", "Record")}</h2>
        <b className="mp-big">{pct(line.hit_rate!, 1)}</b>
        <span>{w(`${line.games} 场猜对 ${line.correct} 场`, `${line.correct} of ${line.games} right`)}
          {line.abstained > 0 && w(`，弃权 ${line.abstained} 场（算错）`, `, ${line.abstained} abstained (count as misses)`)}</span>
      </div>
      <ul>
        {last.length > 0 && <li><span>{w("最近 10 场", "Last 10")}</span><span className="hp-form">{last.map(g => {
          const ok = g.pick === g.winner;
          return <i key={g.game_id} data-win={ok}>{ok ? "✓" : "×"}</i>;
        })}</span></li>}
        {r && d.shared && <li><span>{w("上榜模型都预测过的比赛", "Games every ranked model picked")}</span><b>{r.correct}/{r.games}</b></li>}
        {h.games > 0 && <li><span>{w("Hoopedia 在它预测过的比赛里", "Hoopedia on this model's games")}</span><b>{h.correct}/{h.games}</b></li>}
        {line.brier != null && <li><span>{w("Brier 分数（越低越好，瞎猜是 0.25）", "Brier score (lower is better, a coin flip is 0.25)")}</span><b>{line.brier.toFixed(3)}</b></li>}
      </ul>
    </section>
  );
}

/** Every model by what a prediction costs and how often it is right, this one with its icon. */
function CostMap({ d }: { d: ModelPageData }) {
  const { w } = useWords();
  const points = d.field.filter(f => f.cost && f.hit_rate != null) as (ModelPageData["field"][number] & { cost: number; hit_rate: number })[];
  if (points.length < 3) return null;
  const costs = points.map(p => p.cost), rates = points.map(p => p.hit_rate);
  const lo = Math.min(...costs) / 1.35, hi = Math.max(...costs) * 1.35;
  const bottom = Math.floor(Math.min(...rates) * 10 - 0.3) / 10, top = Math.ceil(Math.max(...rates) * 10 + 0.3) / 10;
  const x = (v: number) => pct(logPosition(v, lo, hi), 2), y = (v: number) => pct((v - bottom) / (top - bottom), 2);
  const xs = [0.0005, 0.001, 0.003, 0.01, 0.03, 0.1].filter(v => v > lo && v < hi);
  const ys = Array.from({ length: Math.round((top - bottom) * 10) + 1 }, (_, i) => bottom + i / 10);
  const me = points.find(p => p.id === d.model.id);
  const place = (p: { cost: number; hit_rate: number }): CSSProperties => ({ left: x(p.cost), bottom: y(p.hit_rate) });
  return (
    <figure className="mp-map">
      <figcaption>{w("越靠左越便宜，越靠上猜得越准。点一个圆点看别的模型。", "Further left is cheaper, higher up is right more often. Pick a dot to see another model.")}</figcaption>
      <div className="mp-plot">
        {ys.map(v => <span className="mp-y" key={v} style={{ bottom: y(v) }}>{pct(v)}</span>)}
        {ys.map(v => <span className="mp-line" key={v} style={{ bottom: y(v) }} />)}
        {xs.map(v => <span className="mp-x" key={v} style={{ left: x(v) }}>{money(v)}</span>)}
        {points.filter(p => p !== me).map(p => {
          const label = `${p.name}: ${money(p.cost)}, ${pct(p.hit_rate)}`;
          return <Link className="mp-dot" key={p.id} to={modelPath(p.name)} style={place(p)} title={label} aria-label={label} />;
        })}
        {me && <span className="mp-me" style={place(me)}><Icon id={me.id} /></span>}
      </div>
      <small>{w("横轴：一次预测的平均花费。纵轴：排行榜命中率。", "Across: average cost of one prediction. Up: hit rate on the leaderboard.")}</small>
    </figure>
  );
}

function Cost({ d }: { d: ModelPageData }) {
  const { w } = useWords();
  const c = d.cost, m = d.model;
  if (!c?.each) return null;
  const right = d.line.correct;
  return (
    <section className="panel">
      <h2>{w("花费", "Cost")}</h2>
      <div className="mp-cost">
        <div>
          <b className="mp-big">{money(c.each)}</b>
          <span>{w("一次预测的平均花费", "for one prediction, on average")}</span>
          <ul>
            <li><span>{w("便宜程度", "Cheapest first")}</span><b>{w(`第 ${c.place} / ${c.priced}`, `${c.place} of ${c.priced}`)}</b></li>
            <li><span>{w(`${c.paid} 次预测共花`, `${c.paid} predictions`)}</span><b>{money(c.usd)}</b></li>
            {right > 0 && <li><span>{w("每 1 美元能预测", "One dollar buys")}</span><b>{w(`约 ${Math.round(1 / c.each)} 次`, `about ${Math.round(1 / c.each)}`)}</b></li>}
            <li><span>{w("每百万 token 单价（输入 / 输出）", "Price per million tokens (in / out)")}</span><b>{money(m.price_in)} / {money(m.price_out)}</b></li>
          </ul>
        </div>
        <CostMap d={d} />
      </div>
    </section>
  );
}

function Score({ g }: { g: ModelCall }) {
  const { lang } = useWords();
  return <Link className="mp-score" to={`/predict/${g.game_id}`}>
    <TeamLogo team={g.away} size={24} />{teamName(g.away, lang)} {g.away_score} : {g.home_score} {teamName(g.home, lang)}<TeamLogo team={g.home} size={24} />
  </Link>;
}

function Review({ d }: { d: ModelPageData }) {
  const { lang, zh, w } = useWords();
  const r = d.review;
  if (!r.named) return null;
  const hit = r.right / r.named, gap = r.sure == null ? 0 : r.sure - hit;
  const card = (g: ModelCall, good: boolean) => (
    <article className="mp-call" data-good={good}>
      <h3>{good ? w("最漂亮的一次", "Best call") : w("最惨的一次", "Worst miss")}</h3>
      <Score g={g} />
      <p>{zh ? `押${teamName(g.pick!, lang)} ${pct(g.prob!)}，${g.n} 个模型里${g.right_n ? ` ${g.right_n} 个猜对` : "没有一个猜对"}。`
        : `Picked ${teamName(g.pick!, lang)} at ${pct(g.prob!)}. ${g.right_n ? `${g.right_n} of ${g.n} models got it right.` : `None of the ${g.n} models got it right.`}`}</p>
      {g.reason && <blockquote lang="en">{g.reason}</blockquote>}
    </article>
  );
  const habits: [string, string][] = [
    [w("自信", "Confidence"), zh
      ? `平均说 ${pct(r.sure!)} 会赢，实际猜对 ${pct(hit)}，${gap > 0.05 ? "偏自信" : gap < -0.05 ? "偏保守" : "说得挺准"}。`
      : `Says ${pct(r.sure!)} on average and is right ${pct(hit)} of the time: ${gap > 0.05 ? "too sure of itself" : gap < -0.05 ? "too modest" : "about as good as it says"}.`],
    [w("主场", "Home teams"), zh ? `${r.named} 场里 ${r.home} 场押主队，主队实际赢了 ${r.home_won} 场。`
      : `Took the home team in ${r.home} of ${r.named} games. The home team won ${r.home_won}.`],
    [w("冷门", "Going alone"), r.upsets ? w(`${r.upsets} 次在多数模型猜错时猜对。`, `Right ${r.upsets} time${r.upsets > 1 ? "s" : ""} when most models were wrong.`)
      : w("还没有在多数模型猜错时猜对过。", "Has not yet been right when most models were wrong.")],
    [w("改判", "Changing its mind"), r.flips ? w(`临场改判 ${r.flips} 次，改对 ${r.flips_right} 次。`, `Switched teams before tipoff ${r.flips} time${r.flips > 1 ? "s" : ""}, and ${r.flips_right} of those ended up right.`)
      : w("临场没有改过判。", "Has never switched teams before tipoff.")],
  ];
  return (
    <section className="panel">
      <h2>{w("回顾", "Looking back")}</h2>
      {(r.best || r.worst) && <div className="mp-calls">{r.best && card(r.best, true)}{r.worst && card(r.worst, false)}</div>}
      <dl className="mp-habits">{habits.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {zh && <small>引文是模型赛前写的原话。</small>}
    </section>
  );
}

function Upcoming({ d }: { d: ModelPageData }) {
  const { lang, zh, w } = useWords();
  if (!d.upcoming.length) return null;
  const when = (t: string) => new Date(t).toLocaleString(zh ? "zh-CN" : "en-US", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
  return (
    <section className="panel">
      <h2>{w("接下来的预测", "Upcoming picks")}</h2>
      {d.upcoming.map(g => (
        <div className="mp-row" key={g.game_id}>
          <Link to={`/predict/${g.game_id}`}>{teamName(g.away, lang)} @ {teamName(g.home, lang)}</Link>
          <small>{when(g.tipoff)}</small>
          <b>{teamName(g.pick, lang)} {pct(g.prob)}</b>
          {g.reason && <details><summary>{w("预测依据", "Reason")}</summary><p lang="en">{g.reason}</p></details>}
        </div>
      ))}
    </section>
  );
}

const STEP = 12;
function History({ d }: { d: ModelPageData }) {
  const { lang, w } = useWords();
  const [only, setOnly] = useState<"all" | "right" | "wrong">("all");
  const [n, setN] = useState(STEP);
  const rows = d.games.filter(g => only === "all" || (g.pick === g.winner) === (only === "right"));
  if (!d.games.length) return null;
  const right = d.games.filter(g => g.pick === g.winner).length;
  const tabs = [["all", w("全部", "All"), d.games.length], ["right", w("猜对", "Right"), right], ["wrong", w("猜错", "Wrong"), d.games.length - right]] as const;
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{w("每场预测", "Every pick")}</h2>
        <div className="seg">{tabs.map(([k, label, count]) => (
          <button key={k} type="button" aria-pressed={only === k} onClick={() => { setOnly(k); setN(STEP); }}>{label} {count}</button>
        ))}</div>
      </div>
      <div className="mp-list">{rows.slice(0, n).map(g => {
        const ok = g.pick === g.winner;
        return (
          <Link className="mp-past" key={g.game_id} to={`/predict/${g.game_id}`}>
            <i data-win={ok}>{ok ? "✓" : "×"}</i>
            <span>{teamName(g.away, lang)} {g.away_score} : {g.home_score} {teamName(g.home, lang)}<small>{g.game_date.slice(5)}</small></span>
            <span><b>{g.pick ? `${teamName(g.pick, lang)} ${pct(g.prob!)}` : w("弃权", "Abstained")}</b>
              <small>{g.first ? w(`首轮押${teamName(g.first, lang)}`, `First took ${teamName(g.first, lang)}`) : w(`${g.right_n}/${g.n} 个模型猜对`, `${g.right_n} of ${g.n} right`)}</small></span>
          </Link>
        );
      })}</div>
      {rows.length > n && <button type="button" className="hp-more" onClick={() => setN(n + 24)}>{w("再看一些", "Show more")}</button>}
    </section>
  );
}

function Others({ d }: { d: ModelPageData }) {
  const { w } = useWords();
  const order = [...d.field].sort((a, b) => (a.place ?? 99) - (b.place ?? 99));
  return (
    <section className="panel">
      <div className="panel-head"><h2>{w("其他 AI 模型", "Other AI models")}</h2><Link to="/ai-ranking">{w("完整 AI 排行榜", "Full AI leaderboard")}</Link></div>
      <nav className="mp-others" aria-label={w("其他 AI 模型", "Other AI models")}>
        {order.filter(f => f.id !== d.model.id).map(f => (
          <Link key={f.id} to={modelPath(f.name)}><Icon id={f.id} /><span>{f.name}</span>{f.place && <small>#{f.place}</small>}</Link>
        ))}
      </nav>
    </section>
  );
}

export default function ModelPage() {
  const { slug = "" } = useParams();
  const { w } = useWords();
  const { data: d, error } = useModelPage(slug);
  usePageTitle(d && w(`${d.model.name} 预测 NBA 的战绩和花费`, `${d.model.name} NBA predictions`));
  if (error) return <Failed error={error} />;
  if (!d) return <Loading what={w("模型", "the model")} />;
  return (
    <div className="mp" key={slug}>
      <Hero d={d} />
      <Results d={d} />
      <Review d={d} />
      <Cost d={d} />
      <Upcoming d={d} />
      <History d={d} />
      <Others d={d} />
    </div>
  );
}
