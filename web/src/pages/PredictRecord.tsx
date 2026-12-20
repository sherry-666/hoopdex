import { PagedGames } from "../components/PagedGames";
import { ModelRecord } from "../components/Predictions";
import { Link } from "react-router-dom";
import { RecordGame, useRecord } from "../api";
import { Failed, Loading, TeamLogo } from "../components/comic";
import { useLang, usePageTitle } from "../i18n";
import { teamName } from "../teams";

const pct = (v: number | null, digits = 0) => (v == null ? "–" : `${(v * 100).toFixed(digits)}%`);

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="panel" style={{ margin: 0, textAlign: "center", padding: "12px 10px" }}>
      <div style={{ fontFamily: "var(--font-display)", fontSize: 32 }} className="num">{value}</div>
      <div>{label}</div>
      {sub && <small>{sub}</small>}
    </div>
  );
}

function Row({ g }: { g: RecordGame }) {
  const { lang } = useLang();
  const side = (team: string, score: number, right: boolean) => (
    <span className="row" style={{ alignItems: "center", gap: 8, justifyContent: right ? "flex-start" : "flex-end" }}>
      {!right && <strong>{teamName(team, lang, true)}</strong>}
      <TeamLogo team={team} size={28} />
      {right && <strong>{teamName(team, lang, true)}</strong>}
      <span className="num" style={{ fontWeight: g.winner === team ? 700 : 400 }}>{score}</span>
    </span>
  );
  return (
    <Link to={`/predict/${g.game_id}`} className="panel"
      style={{ display: "grid", gridTemplateColumns: "1fr auto 1fr auto", alignItems: "center", gap: 14, padding: "8px 14px", textDecoration: "none", color: "inherit", margin: 0 }}>
      {side(g.away, g.away_score, false)}
      <b>VS</b>
      {side(g.home, g.home_score, true)}
      <span className="tag num" style={{ background: g.correct ? "var(--pop-yellow)" : "transparent", color: g.correct ? "var(--on-yellow)" : "inherit", fontWeight: 700, minWidth: 92, textAlign: "center" }}>
        {g.correct ? "✓" : "✗"} {teamName(g.pick, lang, true)} {Math.round(g.pick_win * 100)}%
      </span>
    </Link>
  );
}

export default function PredictRecord() {
  const { t, lang } = useLang();
  usePageTitle(t("预测战绩"));
  const rec = useRecord();
  const days = new Map<string, RecordGame[]>();
  for (const g of rec.data?.games ?? []) days.set(g.game_date, [...(days.get(g.game_date) ?? []), g]);
  const dayLabel = (iso: string) => {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(lang === "zh" ? "zh-CN" : "en-US", { month: "long", day: "numeric", weekday: "long" });
  };
  return (
    <>
      <section className="panel halftone" style={{ background: "var(--pop-red)", color: "#fff", borderColor: "#111" }}>
        <h1 style={{ fontSize: "var(--size-h1)" }}>{t("预测战绩")}</h1>
        <p style={{ margin: "6px 0 0" }}>
          {lang === "zh" ? "查看 Hoopedia 和各 AI 模型的赛前预测与完赛结果。" : "Compare Hoopedia and AI picks with final scores."} <Link to="/predict" style={{ color: "inherit", fontWeight: 700 }}>← {t("比赛预测")}</Link>
        </p>
      </section>
      {rec.isLoading ? <Loading what={t("预测战绩")} /> : rec.error ? <Failed error={rec.error} /> : !rec.data || rec.data.all.games === 0 ? (
        <p>{t("还没有打完的预测。")}</p>
      ) : (
        <>
          <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10 }}>
            <Tile label={`Hoopedia · ${t("命中率")}`} value={pct(rec.data.all.correct / rec.data.all.games, 1)} sub={t("{c} / {n} 场", { c: rec.data.all.correct, n: rec.data.all.games })} />
            <Tile label={t("近 7 天")} value={rec.data.last7.games ? pct(rec.data.last7.correct / rec.data.last7.games, 1) : "–"} sub={t("{c} / {n} 场", { c: rec.data.last7.correct, n: rec.data.last7.games })} />
            <Tile label="Brier" value={rec.data.all.brier?.toFixed(3) ?? "–"} sub={t("越低越好；总猜 50% 是 0.250")} />
          </section>
        </>
      )}
      <ModelRecord />
      {rec.data && rec.data.all.games > 0 && (
        <>
          <h2>{lang === "zh" ? "Hoopedia 全部预测" : "All Hoopedia predictions"}</h2>
          <section className="panel" style={{ margin: 0 }}>
            <h2>{t("基准对比")}</h2>
            <p style={{ margin: "0 0 8px" }}><small>{t("同样这些比赛：永远选主队，或选赛前战绩排名更靠前的球队（胜率相同选主队）。")}</small></p>
            <table className="num" style={{ width: "100%" }}>
              <thead><tr><th style={{ textAlign: "left" }}>{t("猜法")}</th><th>{t("全部")}</th><th>{t("近 7 天")}</th></tr></thead>
              <tbody>
                {([[t("预测模型"), "correct"], [t("基准 2：选排名更高的球队"), "rank_correct"], [t("基准 1：永远选主队"), "home_correct"]] as const).map(([label, k]) => (
                  <tr key={k} style={{ textAlign: "center", fontWeight: k === "correct" ? 700 : 400 }}>
                    <td style={{ textAlign: "left" }}>{label}</td>
                    <td>{pct(rec.data.all[k] / rec.data.all.games, 1)} <small>{rec.data.all[k]} / {rec.data.all.games}</small></td>
                    <td>{rec.data.last7.games ? pct(rec.data.last7[k] / rec.data.last7.games, 1) : "–"} <small>{rec.data.last7[k]} / {rec.data.last7.games}</small></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section className="panel" style={{ margin: 0 }}>
            <h2>{t("胜率校准")}</h2>
            <p style={{ margin: "0 0 8px" }}><small>{t("把预测会赢的一方按胜率分档，看实际赢了多少。实际赢的比例应落在该档范围内。")}</small></p>
            <table className="num" style={{ width: "100%" }}>
              <thead><tr><th style={{ textAlign: "left" }}>{t("预测胜率")}</th><th>{t("场数")}</th><th>{t("实际赢")}</th></tr></thead>
              <tbody>
                {rec.data.calibration.map((b) => (
                  <tr key={b.lo} style={{ textAlign: "center" }}>
                    <td style={{ textAlign: "left" }}>{Math.round(b.lo * 100)}%–{Math.round(b.hi * 100)}%</td>
                    <td>{b.games}</td><td>{pct(b.actual)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <PagedGames games={rec.data.games} size={10}>
            {visible => visible.map((g, i) => {
              const day = days.get(g.game_date)!;
              return (
                <div key={g.game_id}>
                  {visible[i - 1]?.game_date !== g.game_date && (
                    <h2 style={{ margin: "12px 0 8px" }}>{dayLabel(g.game_date)} <small>
                      {t("{c} / {n} 场命中", { c: day.filter(x => x.correct).length, n: day.length })}
                    </small></h2>
                  )}
                  <Row g={g} />
                </div>
              );
            })}
          </PagedGames>
        </>
      )}
    </>
  );
}
