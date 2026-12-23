import { Vote } from "../api";
import { useLang } from "../i18n";
import { gameColors } from "../teamColors";
import { teamName } from "../teams";
import { tally } from "../votes";
import { Icon } from "./ModelIcon";
import "./picks.css";

const EDGE = 16;   // the narrower side keeps this much of the poster, in %, or its number would not fit

/** The AI models' average in two team colors, with a stroke for each model at the win probability it gives below it. */
export function PickPoster({ votes, away, home, winner }: { votes: Vote[]; away: string; home: string; winner?: string }) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const { mean, away: a, home: h } = tally(votes, away, home);
  if (mean == null) return null;
  const models = votes.filter((v) => v.winner && v.home_win_prob != null).sort((x, y) => x.home_win_prob! - y.home_win_prob!);
  const fav = mean >= 0.5 ? home : away;
  const top = Math.round(Math.max(mean, 1 - mean) * 100);
  const [ca, ch] = gameColors(away, home);
  const cut = Math.min(100 - EDGE, Math.max(EDGE, 100 * (1 - mean)));
  const short = (team: string) => teamName(team, lang);
  const says = (v: Vote) => `${short(v.winner!)} ${Math.round((v.winner === home ? v.home_win_prob! : 1 - v.home_win_prob!) * 100)}%`;
  const side = (team: string) => (
    <span className="pp-side" data-fav={team === fav || undefined}>
      <small>{short(team)}{winner && team === fav && (team === winner ? " ✓" : " ×")}</small>
      <b>{team === fav ? top : 100 - top}%</b>
    </span>
  );
  const first = models[0], last = models[models.length - 1];
  return (
    <div className="pp">
      <div className="pp-band" style={{ background: `linear-gradient(100deg, ${ca} calc(${cut}% - 2px), #111 0 calc(${cut}% + 2px), ${ch} 0)` }}>
        {side(away)}<em>{zh ? "AI 平均" : "AI average"}</em>{side(home)}
      </div>
      <div className="pp-strip" aria-hidden="true">
        {models.map((v) => <i key={v.model} title={`${v.name} · ${says(v)}`} style={{ left: `${1 + v.home_win_prob! * 98}%`, background: v.winner === home ? ch : ca }} />)}
      </div>
      <div className="pp-ends">
        <span title={first.name}><Icon id={first.model} />{says(first)}</span>
        <span>{zh ? `${a} 票 : ${h} 票` : `Votes ${a} : ${h}`}</span>
        <span title={last.name}><Icon id={last.model} />{says(last)}</span>
      </div>
    </div>
  );
}
