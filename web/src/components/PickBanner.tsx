import { useLayoutEffect, useRef, useState } from "react";
import { Vote } from "../api";
import { useLang } from "../i18n";
import { nickname } from "../teams";
import { spread, tally } from "../votes";
import { Icon, variants } from "./ModelIcon";
import "./pickbanner.css";

/** Every AI model as a point on one band, at the win probability it gives: the left end is a sure away win, the middle
 *  50%, the right end a sure home win. The models' icons stand above and below, a line leading each to its point, so
 *  the band stays low when many agree. On a game page (not compact) an icon can be picked to read its name and number;
 *  a card is a link as a whole, so there the icons only show. */
export function PickBanner({ votes, away, home, winner, compact = false }: { votes: Vote[]; away: string; home: string; winner?: string; compact?: boolean }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const band = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const { away: a, home: h, mean } = tally(votes, away, home);
  useLayoutEffect(() => {
    const el = band.current;
    if (!el) return;
    setWidth(el.clientWidth);
    const watch = new ResizeObserver(() => setWidth(el.clientWidth));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const dots = votes.filter((v) => v.winner && v.home_win_prob != null).sort((x, y) => x.home_win_prob! - y.home_win_prob!);
  // An icon needs room for its half of the models; on a phone that is 10 of them.
  const lane = Math.ceil(dots.length / 2) || 1;
  const size = Math.min(compact ? 22 : 34, Math.max(16, Math.floor(width / Math.max(lane, compact ? 14 : 13))));
  const [bar, lead] = compact ? [16, 12] : [24, 18];
  const at = (p: number) => 6 + p * (width - 12);                 // the points at the ends stay inside the band
  const rows = [0, 1].map((r) => spread(dots.filter((_, i) => i % 2 === r).map((v) => at(v.home_win_prob!)), size, size / 2, width - size / 2));
  const marks = dots.map((v, i) => ({ v, up: i % 2 === 0, x: at(v.home_win_prob!), icon: rows[i % 2][i >> 1] }));
  const top = size + lead, height = 2 * top + bar;
  const text = (v: Vote) => `${v.name} · ${nickname(v.winner!, lang)} ${Math.round((v.winner === home ? v.home_win_prob! : 1 - v.home_win_prob!) * 100)}%`;
  const chosen = dots.find((v) => v.model === picked);
  const side = (team: string, n: number) => (
    <span data-won={winner === team || undefined}>{winner === team && "✓ "}{nickname(team, lang)} <b>{n}</b>{zh ? " 票" : n === 1 ? " vote" : " votes"}</span>
  );
  return (
    <div className="pb" data-compact={compact || undefined}>
      <div className="pb-sides">{side(away, a)}{side(home, h)}</div>
      <div ref={band} className="pb-plot" style={{ height }} role={compact ? "img" : "group"}
        aria-label={`${zh ? "各 AI 模型的胜率：" : "Win probability by AI model: "}${nickname(away, lang)} ${a}, ${nickname(home, lang)} ${h}`}>
        <div className="pb-band" style={{ top, height: bar }} data-lost={winner ? (winner === home ? "away" : "home") : undefined} />
        {width > 0 && <svg width={width} height={height} aria-hidden="true">
          {marks.map(({ v, up, x, icon }) => (
            <line key={v.model} data-on={v.model === picked || undefined} x1={icon} y1={up ? size - 1 : height - size + 1} x2={x} y2={top + bar / 2} />))}
          {mean != null && <rect className="pb-mean" x={at(mean) - 2} y={top - 3} width={4} height={bar + 6} />}
          {marks.map(({ v, x }) => <circle key={v.model} data-on={v.model === picked || undefined} cx={x} cy={top + bar / 2} r={compact ? 3.5 : 5} />)}
        </svg>}
        {width > 0 && marks.map(({ v, up, icon }) => {
          const style = { left: icon, top: up ? 0 : height - size + 2, width: size - 2, height: size - 2 };
          const inside = <><Icon id={v.model} />{!compact && variants[v.model] && <small aria-hidden="true">{variants[v.model]}</small>}</>;
          return compact ? <span key={v.model} className="pb-icon" style={style}>{inside}</span> : (
            <button key={v.model} type="button" className="pb-icon" style={style} title={text(v)} aria-label={text(v)}
              aria-pressed={v.model === picked} onClick={() => setPicked(v.model === picked ? null : v.model)}>{inside}</button>
          );
        })}
      </div>
      <div className="pb-axis" aria-hidden="true">{["100%", "75%", "50%", "75%", "100%"].map((x, i) => <span key={i}>{x}</span>)}</div>
      {!compact && <output className="pb-picked">{chosen ? <><Icon id={chosen.model} /><b>{text(chosen)}</b></>
        : <span className="note">{zh ? "点一个图标，看是哪个 AI、给多少胜率" : "Tap an icon to see the model and its number"}</span>}</output>}
    </div>
  );
}
