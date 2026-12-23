import { useLayoutEffect, useRef, useState } from "react";
import { Vote } from "../api";
import { useLang } from "../i18n";
import { gameColors } from "../teamColors";
import { nickname } from "../teams";
import { standApart, tally } from "../votes";
import { TeamLogo } from "./comic";
import { Icon, variants } from "./ModelIcon";
import "./picks.css";

/** The AI models on a basketball court, each standing at the win probability it gives: the left basket is a sure away
 *  win, the halfway line 50%, the right basket a sure home win. Only the height is free, so that models which say about
 *  the same do not hide each other. A model can be picked to read its name and number. */
export function PickCourt({ votes, away, home, winner }: { votes: Vote[]; away: string; home: string; winner?: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const court = useRef<HTMLDivElement>(null);
  const [W, setWidth] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const count = tally(votes, away, home);
  useLayoutEffect(() => {
    const el = court.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const models = votes.filter((v) => v.winner && v.home_win_prob != null).sort((x, y) => x.home_win_prob! - y.home_win_prob!);
  const wide = W >= 640;
  const size = wide ? 36 : 25, H = wide ? 250 : 200;
  const xs = models.map((v) => size / 2 + v.home_win_prob! * (W - size));      // the ends stay inside the court
  const ys = standApart(xs, size + 1, H - 10).map((y) => y + 4);     // room for the letter on the lowest icon
  const [ca, ch] = gameColors(away, home);
  const text = (v: Vote) => `${v.name} · ${nickname(v.winner!, lang)} ${Math.round((v.winner === home ? v.home_win_prob! : 1 - v.home_win_prob!) * 100)}%`;
  const chosen = models.find((v) => v.model === picked);
  const m = H / 2, key = wide ? 150 : 62, half = wide ? 50 : 34, arc = m - 12, bend = wide ? 90 : 24;
  const lost = winner && (winner === home ? away : home);
  const side = (team: string, n: number) => (
    <span data-won={winner === team || undefined}>{winner === team && "✓ "}{nickname(team, lang)} <b>{n}</b>{zh ? " 票" : n === 1 ? " vote" : " votes"}</span>
  );
  return (
    <div className="pc">
      <div className="pc-row">{side(away, count.away)}{side(home, count.home)}</div>
      <div ref={court} className="pc-court" style={{ height: H }} role="group" aria-label={zh ? "各 AI 模型给出的胜率" : "Win probability by AI model"}>
        {W > 0 && <svg width={W} height={H} aria-hidden="true">
          <rect y={m - half} width={key} height={2 * half} fill={ca} />
          <rect x={W - key} y={m - half} width={key} height={2 * half} fill={ch} />
          <circle cx={key} cy={m} r={half * 0.7} />
          <circle cx={W - key} cy={m} r={half * 0.7} />
          <path d={`M0 12H${bend}A${arc} ${arc} 0 0 1 ${bend} ${H - 12}H0M${W} 12H${W - bend}A${arc} ${arc} 0 0 0 ${W - bend} ${H - 12}H${W}`} />
          <path d={`M${W / 2} 0V${H}`} />
          <circle cx={W / 2} cy={m} r={half * 0.8} />
          {lost && <rect className="pc-lost" x={lost === home ? W / 2 : 0} width={W / 2} height={H} />}
        </svg>}
        {[away, home].map((team) => <span key={team} className="pc-logo"><TeamLogo team={team} size={wide ? 74 : 42} /></span>)}
        {W > 0 && models.map((v, i) => (
          <button key={v.model} type="button" className="pc-model" title={text(v)} aria-label={text(v)} aria-pressed={v.model === picked}
            style={{ left: xs[i], top: ys[i], width: size, height: size }} onClick={() => setPicked(v.model === picked ? null : v.model)}>
            <Icon id={v.model} />
            {variants[v.model] && <small aria-hidden="true">{variants[v.model]}</small>}
          </button>
        ))}
      </div>
      <div className="pc-row pc-axis" aria-hidden="true"><span>100%</span><span>75%</span><span>50%</span><span>75%</span><span>100%</span></div>
      <output className="pc-picked">{chosen ? <><Icon id={chosen.model} /><b>{text(chosen)}</b></>
        : <span className="note">{zh ? "点一个图标，看是哪个 AI、给多少胜率" : "Tap an icon to see the model and its number"}</span>}</output>
    </div>
  );
}
