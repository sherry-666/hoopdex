import { useId, useState } from "react";
import { PlayerShots, ShotArea } from "../api";
import { BANDS, BASELINE, DEPTH, extremes, heat, LINES, SIDELINE, ZONES } from "../court";
import { useLang } from "../i18n";
import "./hotzones.css";

const NAME: Record<string, string> = {
  rim: "篮下", paint: "油漆区", mid_l: "左侧底线中投", mid_lc: "左侧 45° 中投", mid_c: "正面中投", mid_rc: "右侧 45° 中投", mid_r: "右侧底线中投",
  corner_l: "左侧底角三分", arc_lc: "左侧 45° 三分", arc_c: "弧顶三分", arc_rc: "右侧 45° 三分", corner_r: "右侧底角三分",
  ft6: "篮下 6 英尺内", ft10: "6–10 英尺", two: "10 英尺到三分线", three: "三分线外",
};
const W = 2 * SIDELINE, H = DEPTH - BASELINE;
const FEW = 10;   // fewer attempts than this show as made/attempted, not as a percentage
const pct = (v: number, digits = 0) => `${(v * 100).toFixed(digits)}%`;

/** Where he shoots well and how opponents shoot in front of him: two half courts, each area colored by its shooting
 *  percentage against the league's from the same place. */
export function HotZones({ shots, join }: { shots: PlayerShots; join?: boolean }) {
  const { t } = useLang();
  return (
    <section className="panel hz" data-join={join || undefined}>
      <span className="caption">{t("投篮与防守热区")}</span>
      <p className="hz-scale note">
        {t("冷")}<span className="hz-steps" aria-hidden="true">{[-3, -2, -1, 0, 1, 2, 3].map((s) => <i key={s} data-heat={s} />)}</span>{t("热")}
        <span>{t("和联盟在同一位置的平均命中率比；出手少的地方颜色更淡。")}</span>
      </p>
      <div className="hz-grid hz-courts">
        <Court title={t("进攻：红色是他的热区")} areas={shots.offense} shapes={ZONES} />
        <Court title={t("防守：蓝色是他防得好的距离")} areas={shots.defense} shapes={BANDS} defense />
      </div>
      <details>
        <summary>{t("全部数字和说明")}</summary>
        <div className="hz-grid">
          <Numbers title={t("他的出手")} areas={shots.offense} />
          <Numbers title={t("对手在他面前的出手")} areas={shots.defense} />
        </div>
        <p>{t("防守只算他是最近防守人的出手，NBA 只公布距离，不分左右。对手三分进不进有很大运气成分。数据来自 NBA 官网，每天更新。")}</p>
      </details>
    </section>
  );
}

function Court({ title, areas, shapes, defense }: { title: string; areas: ShotArea[]; shapes: typeof ZONES; defense?: boolean }) {
  const { t } = useLang();
  const tone = useId();
  const [picked, setPicked] = useState<string | null>(null);
  const by = Object.fromEntries(areas.map((a) => [a.zone, a]));
  const drawn = shapes.filter((s) => by[s.id]);
  const { hot, cold } = extremes(areas);
  const sign = (a: ShotArea) => (defense ? (a === cold ? "🔒" : "") : a === hot ? "🔥" : a === cold ? "🧊" : "");
  const say = (a: ShotArea) => t(defense ? "{zone}：对手 {att} 投 {made} 中，命中率 {pct}，联盟平均 {league}。" : "{zone}：{att} 投 {made} 中，命中率 {pct}，联盟平均 {league}。",
    { zone: t(NAME[a.zone]), att: a.att, made: a.made, pct: a.att ? pct(a.made / a.att, 1) : "—", league: pct(a.league, 1) });
  const inline = (s: string) => s[0].toLowerCase() + s.slice(1);   // an area's name inside an English sentence
  const brief = (a: ShotArea) => ({ zone: inline(t(NAME[a.zone])), pct: pct(a.made / a.att), league: pct(a.league) });
  const on = (id: string) => ({ onClick: () => setPicked(id), onPointerEnter: (e: React.PointerEvent) => e.pointerType === "mouse" && setPicked(id) });
  const chosen = drawn.find((s) => s.id === picked);
  return (
    <div className="hz-half" data-end={defense ? "own" : "their"}>
      <h3>{title}</h3>
      <div className="hz-court" style={{ aspectRatio: `${W} / ${H}` }} onPointerLeave={(e) => e.pointerType === "mouse" && setPicked(null)}>
        <svg viewBox={`${-SIDELINE} ${BASELINE} ${W} ${H}`} aria-hidden="true">
          <pattern id={tone} width="1.5" height="1.5" patternUnits="userSpaceOnUse"><circle cx=".4" cy=".4" r=".28" /><circle cx="1.15" cy="1.15" r=".28" /></pattern>
          {drawn.map((s) => {
            const h = heat(by[s.id]);
            return <g key={s.id} {...on(s.id)}><path d={s.path} data-heat={h} />{Math.abs(h) === 3 && <path d={s.path} fill={`url(#${tone})`} />}</g>;
          })}
          {LINES.map((d) => <path key={d} className="hz-line" d={d} />)}
          {chosen && <path className="hz-on" d={chosen.path} />}
        </svg>
        {drawn.map((s) => {
          const a = by[s.id];
          return (
            <button key={s.id} type="button" className="hz-label" aria-label={say(a)} aria-pressed={s.id === picked} {...on(s.id)}
              data-narrow={s.id.startsWith("corner") || undefined} style={{ "--x": (s.at[0] + SIDELINE) / W, "--y": (s.at[1] - BASELINE) / H } as React.CSSProperties}>
              <b>{sign(a) && <i>{sign(a)}</i>}{a.att >= FEW ? pct(a.made / a.att) : `${a.made}/${a.att}`}</b>
              {a.att >= FEW && <small>{a.made}/{a.att}</small>}
            </button>
          );
        })}
      </div>
      <output className="hz-say">
        {chosen ? say(by[chosen.id]) : <>
          {!hot && !cold && t("每个区域都接近联盟平均。")}
          {defense ? <>{cold && t("防得最好：{zone}，对手 {pct}（联盟 {league}）。", brief(cold))}{hot && t("最吃力：{zone}，对手 {pct}（联盟 {league}）。", brief(hot))}</>
            : <>{hot && t("最热：{zone} {pct}（联盟 {league}）。", brief(hot))}{cold && t("最冷：{zone} {pct}（联盟 {league}）。", brief(cold))}</>}
        </>}
      </output>
    </div>
  );
}

function Numbers({ title, areas }: { title: string; areas: ShotArea[] }) {
  const { t } = useLang();
  const total = areas.reduce((s, a) => s + a.att, 0);
  return (
    <table className="data">
      <thead><tr><th>{title}</th><th className="num-col">{t("投中/出手")}</th><th className="num-col">{t("投篮命中率")}</th><th className="num-col">{t("联盟")}</th><th className="num-col">{t("占比")}</th></tr></thead>
      <tbody>
        {[...areas].sort((x, y) => y.att - x.att).map((a) => (
          <tr key={a.zone}><td>{t(NAME[a.zone])}</td><td className="num-col">{a.made}/{a.att}</td><td className="num-col">{a.att ? pct(a.made / a.att, 1) : "—"}</td>
            <td className="num-col">{pct(a.league, 1)}</td><td className="num-col">{total ? pct(a.att / total) : "—"}</td></tr>
        ))}
      </tbody>
    </table>
  );
}
