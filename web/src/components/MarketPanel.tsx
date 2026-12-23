import { GamePrediction } from "../api";
import { useLang } from "../i18n";
import { useMarket } from "../market";
import { teamName } from "../teams";
import { MarketChart } from "./charts";
import { TeamLogo } from "./comic";

/** Polymarket's win probability for the game next to Hoopedia's: now, or once it is over where it stood at tipoff, and
 *  how it moved. Without a market or a price there is no block at all. */
export function MarketPanel({ p }: { p: GamePrediction }) {
  const { t, lang } = useLang();
  const m = useMarket(p.away, p.home, p.date).data;
  const shown = m && (m.closed ? m.pregame : m.current);   // a settled market sits at 0 / 100%
  if (!m || shown == null) return null;
  const homeFav = shown >= 0.5, fav = homeFav ? p.home : p.away, win = homeFav ? shown : 1 - shown;
  const playing = !m.closed && m.start * 1000 < Date.now();   // the price follows the score then: nothing to compare
  const gap = Math.round((homeFav ? 1 : -1) * (shown - p.home_win) * 100);
  return (
    <section className="panel">
      <span className="caption" style={{ fontSize: 20 }}>{t("预测市场")}</span>
      <div style={{ display: "flex", alignItems: "center", gap: 14, padding: "12px 0" }}>
        <TeamLogo team={fav} size={48} />
        <div style={{ minWidth: 0 }}>
          <div className="num" style={{ fontSize: "clamp(22px, 6vw, 32px)" }}>{teamName(fav, lang, true)} {Math.round(win * 100)}%</div>
          <div className="note">
            {m.closed ? t("开赛前的市场胜率") : t("市场当前胜率")}
            {!playing && gap !== 0 && <> · {t("Hoopedia {dir}市场 {pts} 个百分点", { dir: gap > 0 ? t("低于") : t("高于"), pts: Math.abs(gap) })}</>}
          </div>
        </div>
      </div>
      {m.history.length >= 2 && <MarketChart history={m.history} start={m.start} model={p.home_win} home={p.home} away={p.away} />}
      <p className="note" style={{ margin: "8px 0 0" }}>
        {t("来自 Polymarket，成交价即胜率。不参与 Hoopedia 的预测，AI 模型也看不到。")}
        {m.history.length >= 2 && <> {t("线是主队胜率，红色虚线是 Hoopedia。")}</>} <a href={m.url} target="_blank" rel="noreferrer">Polymarket ↗</a>
      </p>
    </section>
  );
}
