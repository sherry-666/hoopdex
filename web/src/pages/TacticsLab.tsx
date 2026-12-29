import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { usePlaybook, useTacticFits } from "../api";
import { Failed, Loading } from "../components/comic";
import { useLang, usePageTitle } from "../i18n";
import {
  COURT, dots, duration, FIVE, frames, HEIGHT, isDefense, Play, Playbook, Point, px, Scene, scene, signedScore, squares, Tactic, timeline, variantPlay, versus, weakSpot, WIDTH,
} from "../tacticsLab";
import { playerName } from "../teams";
import ComingSoon from "./ComingSoon";
import "./tacticslab.css";

const STAY = { stay: true };                      // App.tsx: do not scroll to the top
const SHOWN = 4;                                  // opponents listed on each side of a tactic's page
const vs = (offense: string, defense: string) => `/tactics/counters?o=${offense}&d=${defense}`;

/** A name that never breaks inside "1-3-1". */
const Name = ({ of }: { of: string }) => <>{of.split(/(\d+(?:-\d+)+)/).map((s, i) => (i % 2 ? <span key={i} className="tl-whole">{s}</span> : s))}</>;

/** The Tactics Lab: ten offenses and ten defenses, each at /tactics/<id>, and the table of what beats what. */
export default function TacticsLab() {
  const { lang, t } = useLang();
  const { slug } = useParams();
  const navigate = useNavigate();
  const { data: book, error } = usePlaybook(lang);
  const tactic = book && [...book.offense, ...book.defense].find((x) => x.id === (slug ?? book.offense[0].id));
  const counters = slug === "counters";
  const seen = useRef<Record<string, string>>({});               // the last tactic looked at on each side
  if (tactic) seen.current[tactic.side] = tactic.id;
  usePageTitle(counters ? t("克制关系") : slug && tactic ? tactic.name : t("战术实验室"));
  if (book && !tactic && !counters) return <ComingSoon title={t("走错片场了")} line={t("这一页不存在。回首页看看其他球员吧。")} />;

  const side = counters ? "counters" : tactic?.side;
  const open = (s: "offense" | "defense" | "counters") =>
    navigate(`/tactics/${s === "counters" ? s : seen.current[s] ?? book?.[s][0].id ?? ""}`, { state: STAY });
  return (
    <>
      <section className="panel halftone tl-title">
        <h1>{t("战术实验室")}</h1>
        <p>{t("20 套攻防体系：怎么跑，每个位置干什么、要什么本事，谁克谁。")}</p>
      </section>
      <div className="seg seg-lg tl-tabs" role="group" aria-label={t("选择内容")}>
        <button type="button" aria-pressed={side === "offense"} onClick={() => open("offense")}>{t("进攻战术")}</button>
        <button type="button" aria-pressed={side === "defense"} onClick={() => open("defense")}>{t("防守战术")}</button>
        <button type="button" aria-pressed={counters} onClick={() => open("counters")}>{t("克制关系")}</button>
      </div>
      {error ? <Failed error={error} /> : !book ? <Loading what="战术" />
        : counters ? <Counters book={book} />
        : tactic && <>
          <Picker list={book[tactic.side]} picked={tactic.id} />
          <Detail key={tactic.id} book={book} tactic={tactic} />
        </>}
    </>
  );
}

function Picker({ list, picked }: { list: Tactic[]; picked: string }) {
  const { t } = useLang();
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    // On a phone the cards scroll sideways: bring the picked one into view.
    const el = box.current, card = el?.querySelector<HTMLElement>("[aria-current]");
    if (!el || !card || el.scrollWidth <= el.clientWidth) return;
    const left = card.offsetLeft - el.offsetLeft;
    if (left < el.scrollLeft || left + card.offsetWidth > el.scrollLeft + el.clientWidth)
      el.scrollLeft = left - (el.clientWidth - card.offsetWidth) / 2;
  }, [picked]);
  return (
    <nav className="tl-pick" ref={box} aria-label={t("选择战术")}>
      {list.map((x) => (
        <Link key={x.id} to={`/tactics/${x.id}`} state={STAY} aria-current={x.id === picked ? "page" : undefined}>
          <svg className="tl-court" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} aria-hidden="true">
            <path className="tl-lines" d={COURT} strokeWidth="7" />
            <path className={x.defenders ? "tl-def" : "tl-off"} strokeWidth="7" d={x.defenders ? squares(x.defenders, 22) : dots(x.players, 25)} />
          </svg>
          <span><b><Name of={x.name} /></b><small>{x.kind}</small></span>
        </Link>
      ))}
    </nav>
  );
}

function Detail({ book, tactic: x }: { book: Playbook; tactic: Tactic }) {
  const { lang, t } = useLang();
  const fits = useTacticFits().data;
  const [role, setRole] = useState<string | null>(null);         // the position singled out on the court
  const [playing, setPlaying] = useState<string | null>(null);   // one diagram moves at a time, and none until asked
  const toggle = (id: string) => () => setPlaying(playing === id ? null : id);
  const defense = x.side === "defense";
  const chips = (keys: string[], className: string) => keys.map((k) => (
    <span key={k} className={`tag ${className}`} title={book.attributes[k].tip}>{book.attributes[k].name}</span>
  ));
  const used = [...new Set(x.roles.flatMap((r) => [...r.must, ...r.plus]))];
  return (
    <>
      <div className="tl-two">
        <section className="panel">
          <h3 className="caption">{t("跑位图")}</h3>
          <Animation play={x} name={x.name} playing={playing === x.id} onToggle={toggle(x.id)} role={role} />
          <Legend defense={defense} />
        </section>
        <section className="tl-about">
          <div className="tl-name"><h2>{x.name}</h2><span className="tag">{x.kind}</span></div>
          {lang === "zh" && <p className="tl-en">{x.name_en}</p>}
          <p className="tl-tag">{x.tag}</p>
          <p className="tl-intro">{x.intro}</p>
          <dl>
            <dt>{t("适合")}</dt><dd>{x.good}</dd>
            <dt>{t("怕")}</dt><dd>{x.bad}</dd>
            <dt>{t("代表")}</dt><dd>{x.rep}</dd>
          </dl>
        </section>
      </div>

      <section className="tl-roles" aria-labelledby="tl-variants">
        <div className="tl-head"><h2 id="tl-variants">{t("变种")}</h2></div>
        <div className="tl-variants">
          {x.variants.map((v) => (
            <article key={v.name_en}>
              <Animation play={variantPlay(x, v)} name={v.name} playing={playing === v.name_en} onToggle={toggle(v.name_en)}>
                <h3>{v.name}</h3>
                {lang === "zh" && <small>{v.name_en}</small>}
              </Animation>
              <p>{v.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="tl-roles" aria-labelledby="tl-roles">
        <div className="tl-head">
          <h2 id="tl-roles">{t("五个位置")}</h2>
          <p className="note"><span className="tl-wide">{t("点号码，在图上只看这个人。")}</span>
            {fits?.fits[x.id] && t("“数据里最像”按 {season} 赛季数据和必备属性选出。", { season: fits.season })}</p>
        </div>
        <div className="tl-five">
          {x.roles.map((r, i) => {
            const k = FIVE[i], like = fits?.fits[x.id]?.[i] ?? [];
            return (
              <article key={k} data-on={role === k || undefined}>
                <button type="button" aria-pressed={role === k} onClick={() => setRole(role === k ? null : k)}>
                  <span className="tl-no" data-side={x.side}>{k}</span><h3>{r.title}</h3>
                </button>
                <p>{r.job}</p>
                <div><h4>{t("必备")}</h4><div className="tl-chips">{chips(r.must, "tl-must")}</div></div>
                <div><h4>{t("加分")}</h4><div className="tl-chips">{chips(r.plus, "")}</div></div>
                {like.length > 0 && <div className="tl-like"><h4>{t("数据里最像")}</h4>
                  {like.map((p) => <Link key={p.player_id} to={`/players/${p.player_id}`}>{playerName(p.name, lang)}</Link>)}</div>}
              </article>
            );
          })}
        </div>
        <details className="tl-attrs">
          <summary><span className="tri">▶</span>{t("每项能力看的是什么数据")}</summary>
          <dl>{used.map((k) => <div key={k}><dt>{book.attributes[k].name}</dt><dd>{book.attributes[k].tip}</dd></div>)}</dl>
        </details>
      </section>

      <div className="tl-half">
        <Rivals book={book} tactic={x} good title={defense ? t("克得住这些进攻") : t("打得动这些防守")} none={t("没有明显占便宜的对手，全看执行。")} />
        <Rivals book={book} tactic={x} title={defense ? t("碰到这些进攻要小心") : t("碰到这些防守要小心")} none={t("没有明显吃亏的对手，全看执行。")} />
      </div>
    </>
  );
}

function Legend({ defense }: { defense: boolean }) {
  const { t } = useLang();
  return (
    <ul className="tl-legend">
      <Key text={t("跑动")}><path d="M0 7H26" /><path className="tl-tip" d="M34 7L25 2V12Z" /></Key>
      <Key text={t("运球")}><path d="M0 7q3-7 6.5 0t6.5 0t6.5 0t6.5 0" /><path className="tl-tip" d="M34 7L25 2V12Z" /></Key>
      <Key text={t("传球")}><path d="M0 7H25" strokeDasharray="5 4" /><path className="tl-tip" d="M34 7L25 2V12Z" /></Key>
      <Key text={t("掩护")}><path d="M0 7H28M28 0V14" /></Key>
      {defense && <Key text={t("让出来的地方")} width={16}><circle className="tl-weak" cx="8" cy="7" r="6" strokeDasharray="3 2" /></Key>}
    </ul>
  );
}
const Key = ({ text, width = 34, children }: { text: string; width?: number; children: ReactNode }) =>
  <li><svg width={width} height="14" viewBox={`0 0 ${width} 14`} aria-hidden="true">{children}</svg>{text}</li>;

/** A play that runs in a loop once started. It stops where it is and goes on from there. Beside the button: `children`, or what is going on. */
function Animation({ play, name, playing, onToggle, role, children }: {
  play: Play | Tactic; name: string; playing: boolean; onToggle: () => void; role?: string | null; children?: ReactNode;
}) {
  const { t } = useLang();
  const beats = useMemo(() => timeline(play), [play.steps]);     // eslint-disable-line react-hooks/exhaustive-deps
  const [time, setTime] = useState(0);
  useEffect(() => {
    if (!playing) return;
    const total = duration(beats);
    let last = performance.now();
    let request = requestAnimationFrame(function tick(now) {
      const passed = Math.min(100, Math.max(0, now - last));     // no jump after a while in another tab
      last = now;
      setTime((v) => (v + passed) % total);
      request = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(request);
  }, [playing, beats]);

  const s = scene(beats, time), texts = beats.map((b) => b.after.text);
  const word = playing ? t("暂停") : t("播放");
  const said = play.opening && time < beats[0].lead ? -1 : s.step;
  return (
    <>
      {/* A click anywhere on the court does the same; the button is what a keyboard and a screen reader find. */}
      <div className="tl-screen" onClick={onToggle}>
        <Court scene={s} play={play} role={role} label={[name, play.opening, ...texts].filter(Boolean).join(": ")} />
      </div>
      <div className="tl-bar">
        <button type="button" className="tl-play" aria-label={`${word}: ${name}`} onClick={onToggle}>
          <svg viewBox="0 0 12 12" aria-hidden="true"><path d={playing ? "M2 1h3v10H2zM7 1h3v10H7z" : "M2.5 .5L11 6L2.5 11.5Z"} /></svg>
          {!children && word}
        </button>
        {children ? <div>{children}</div> : <p className="tl-step">
          {play.opening && <span data-on={said < 0 || undefined}>{play.opening}</span>}
          {texts.map((text, i) => <span key={i} data-on={said === i || undefined}>{text}</span>)}
        </p>}
      </div>
    </>
  );
}

function Court({ scene: s, play, role, label }: { scene: Scene; play: Play | Tactic; role?: string | null; label: string }) {
  const at = (p: Point) => { const [x, y] = px(p); return `translate(${x.toFixed(1)} ${y.toFixed(1)})`; };
  const defense = isDefense(s.defenders);
  const spots = "weak" in play ? play.weak?.map(weakSpot) ?? [] : [], f = s.frame;
  const dim = (k: string) => (role != null && role !== k ? 0.32 : 1);
  return (
    <svg className="tl-court tl-big" viewBox={`-8 -8 ${WIDTH + 16} ${HEIGHT + 16}`} role="img" aria-label={label}>
      <path className="tl-lines" d={COURT} strokeWidth="3.5" />
      <path d="M220 40H280" stroke="#111" strokeWidth="5" />
      <circle className="tl-rim" cx="250" cy="52.5" r="8" />
      {spots.map((w) => <circle key={w.label} className="tl-weak" cx={w.x} cy={w.y} r={w.r} strokeDasharray="6 5" />)}
      <g opacity={s.fade}>
        <path className="tl-star" d={s.star} />
        <path className="tl-shift" d={f.shift} /><path className="tl-shift-tip" d={f.shiftHeads} />
        <g className="tl-paths"><path d={f.run} /><path d={f.dribble} /><path d={f.screen} strokeWidth="5" /><path d={f.pass} strokeDasharray="9 7" /></g>
        <path d={f.heads} />
        {FIVE.map((k) => (
          <g key={k} transform={at(s.players[k])} opacity={defense ? 1 : dim(k)}>
            <circle className={defense ? "tl-ghost" : "tl-off"} r="17" strokeWidth="3" /><text y="7">{k}</text>
          </g>
        ))}
        {Object.entries(s.defenders).map(([k, p]) => (
          <g key={k} transform={at(p)} opacity={defense ? dim(k) : 1}>
            <rect className={defense ? "tl-def" : "tl-ghost"} x="-16" y="-16" width="32" height="32" strokeWidth="3" /><text y="7">{k}</text>
          </g>
        ))}
        <circle className="tl-ball" cx={s.ball[0]} cy={s.ball[1]} r={8 + 4 * s.air} />
      </g>
      {spots.map((w) => <text key={w.label} className="tl-spot" x={w.labelX} y={w.labelY}>{w.label}</text>)}
    </svg>
  );
}

/** The opponents a tactic has the better of (good), or the ones that have the better of it. */
function Rivals({ book, tactic: x, good, title, none }: { book: Playbook; tactic: Tactic; good?: boolean; title: string; none: string }) {
  const { t } = useLang();
  const rows = versus(book, x).filter((r) => (good ? r.edge > 0 : r.edge < 0));
  const shown = rows.length > SHOWN + 1 ? rows.slice(0, SHOWN) : rows;      // one more is no reason for a link
  const to = (other: string) => (x.side === "offense" ? vs(x.id, other) : vs(other, x.id));
  return (
    <section className="panel tl-rivals">
      <h2 className="caption">{title}</h2>
      {rows.length === 0 && <p>{none}</p>}
      {shown.map((r) => (
        <Link key={r.other.id} to={to(r.other.id)}>
          <span className="tl-word" data-score={r.score}>{Math.abs(r.edge) > 1 ? t("大优") : t("小优")}</span>
          <b>{r.other.name}</b><span>{r.why}</span>
        </Link>
      ))}
      {rows.length > shown.length && <Link className="tl-rest" to={to(rows[shown.length].other.id)}>
        {t("还有 {n} 个，看完整的克制表", { n: rows.length - shown.length })}</Link>}
    </section>
  );
}

function Counters({ book }: { book: Playbook }) {
  const { t } = useLang();
  const [params, setParams] = useSearchParams();
  const find = (list: Tactic[], id: string | null, or: string) => list.find((x) => x.id === id) ?? list.find((x) => x.id === or) ?? list[0];
  const off = find(book.offense, params.get("o"), "delay"), def = find(book.defense, params.get("d"), "drop-coverage");
  const cell = book.counters[off.id][def.id];
  const pick = (o: string, d: string) => setParams((p) => {
    p.set("o", o); p.set("d", d);
    return p;
  }, { replace: true, state: STAY });
  return (
    <div className="tl-vs">
      <section className="panel tl-duel" aria-live="polite">
        <h2 className="caption">{t("这一格怎么看")}</h2>
        <div className="tl-pair">
          {[off, def].map((x) => (
            <div key={x.id}>
              <Mini tactic={x} />
              <h3><Name of={x.name} /></h3>
              <Link to={`/tactics/${x.id}`}>{x.side === "offense" ? t("看进攻跑位") : t("看防守站位")}</Link>
            </div>
          ))}
        </div>
        <p className="tl-verdict" data-score={cell.score}><b>{signedScore(cell.score)}</b>{book.verdicts[cell.score]}</p>
        <p>{cell.why}</p>
      </section>
      <section className="panel">
        <h2 className="caption">{t("克制表")}</h2>
        <ul className="tl-scale">{[2, 1, 0, -1, -2].map((v) => <li key={v}><i data-score={v} />{book.verdicts[v]}</li>)}</ul>
        <div className="tl-scroll">
          <table>
            <thead><tr><th scope="col">{t("进攻 \\ 防守")}</th>
              {book.defense.map((d) => <th key={d.id} scope="col" data-on={d === def || undefined}><Name of={d.name} /></th>)}</tr></thead>
            <tbody>
              {book.offense.map((o) => (
                <tr key={o.id}>
                  <th scope="row" data-on={o === off || undefined}><Name of={o.name} /></th>
                  {book.defense.map((d) => {
                    const v = book.counters[o.id][d.id].score;
                    return (
                      <td key={d.id}><button type="button" data-score={v} aria-pressed={o === off && d === def} onClick={() => pick(o.id, d.id)}
                        aria-label={t("{offense} 对 {defense}：{verdict}", { offense: o.name, defense: d.name, verdict: book.verdicts[v] })}>{signedScore(v)}</button></td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="note">{book.note}</p>
      </section>
    </div>
  );
}

/** A tactic's last picture, small: an offense with its lines, a defense with the offense as white circles. */
function Mini({ tactic: x }: { tactic: Tactic }) {
  const f = useMemo(() => frames(x).at(-1)!, [x]);
  return (
    <svg className="tl-court" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} aria-hidden="true">
      <path className="tl-lines" d={COURT} strokeWidth="5" />
      {f.defenders ? <>
        <path className="tl-ghost" strokeWidth="4" d={dots(f.players, 12)} /><path className="tl-def" strokeWidth="5" d={squares(f.defenders, 16)} />
      </> : <>
        <g className="tl-paths" style={{ strokeWidth: 6 }}><path d={f.run + f.dribble + f.screen} /><path d={f.pass} strokeDasharray="14 10" /></g>
        <path d={f.heads} stroke="#111" strokeWidth="5" /><path className="tl-off" strokeWidth="5" d={dots(f.players, 17)} />
      </>}
    </svg>
  );
}
