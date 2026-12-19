import { useState } from "react";
import { Link } from "react-router-dom";
import { ArenaLine, useAiArena } from "../api";
import { Failed, Loading, TeamLogo } from "../components/comic";
import { useLang, usePageTitle } from "../i18n";
import { teamName } from "../teams";

const pct = (v: number | null | undefined, digits = 1) => (v == null ? "–" : `${(v * 100).toFixed(digits)}%`);

type Row = { key: string; label: string; line: ArenaLine; kind: "model" | "consensus" | "baseline" };

/** /predict/ai: the language models' leaderboard, with Hoopedia's model, the AI consensus and two simple benchmarks. */
export default function AiArena() {
  const { t, lang } = useLang();
  usePageTitle(t("AI 预测擂台"));
  const arena = useAiArena();
  const [win, setWin] = useState<"season" | "last7">("season");
  const d = arena.data;
  const board = d?.boards[win];
  const rows: Row[] = board ? [
    ...d!.models.map((m) => ({ key: m.id, label: m.name, line: board.models[m.id], kind: "model" as const })).filter((r) => r.line?.games),
    { key: "consensus", label: t("AI 合议（9 个模型概率平均）"), line: board.consensus, kind: "consensus" },
    { key: "hoopedia", label: t("Hoopedia 预测模型"), line: board.hoopedia, kind: "baseline" },
    { key: "standings", label: t("按战绩押（胜率高的一方）"), line: board.standings, kind: "baseline" },
    { key: "home", label: t("永远猜主队"), line: board.home, kind: "baseline" },
  ] : [];
  rows.sort((a, b) => (b.line.hit_rate ?? -1) - (a.line.hit_rate ?? -1) || (a.line.brier ?? 9) - (b.line.brier ?? 9));
  const names = new Map((d?.models ?? []).map((m) => [m.id, m.name]));
  return (
    <>
      <section className="panel halftone" style={{ background: "var(--pop-red)", color: "#fff", borderColor: "#111" }}>
        <h1 style={{ fontSize: "var(--size-h1)" }}>{t("AI 预测擂台")}</h1>
        <p style={{ margin: "6px 0 0" }}>
          {t("每天第一场比赛开赛前，9 个大模型拿到同一份资料（两队战绩、近 10 场、主客场、背靠背、攻防效率、主力球员数据、本季交手记录、伤病名单），各自预测当天每场比赛并说明理由。开赛后不能再改，赛后自动判分。")}{" "}
          <Link to="/predict" style={{ color: "inherit", fontWeight: 700 }}>← {t("比赛预测")}</Link>
        </p>
      </section>
      {arena.isLoading ? <Loading what={t("AI 预测擂台")} /> : arena.error ? <Failed error={arena.error} /> : !d || !d.boards.season.home.games ? (
        <p>{t("还没有打完的比赛可以判分。")}</p>
      ) : (
        <>
          <section className="panel" style={{ margin: 0 }}>
            <div className="row" style={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
              <h2>{t("排行榜")}</h2>
              <div className="lang-switch" role="group" aria-label={t("时间范围")}>
                <button type="button" aria-pressed={win === "season"} onClick={() => setWin("season")}>{t("本赛季")}</button>
                <button type="button" aria-pressed={win === "last7"} onClick={() => setWin("last7")}>{t("近 7 天")}</button>
              </div>
            </div>
            <table className="num" style={{ width: "100%", marginTop: 8 }}>
              <thead><tr><th style={{ textAlign: "left" }}>#</th><th style={{ textAlign: "left" }}>{t("猜法")}</th><th>{t("命中率")}</th><th>{t("场数")}</th><th>Brier</th></tr></thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.key} style={{ textAlign: "center", fontStyle: r.kind === "baseline" ? "italic" : "normal", fontWeight: r.kind === "consensus" ? 700 : 400 }}>
                    <td style={{ textAlign: "left" }}>{i + 1}</td>
                    <td style={{ textAlign: "left" }}>{r.label}{r.line.abstained > 0 && <small> · {t("弃权 {n}", { n: r.line.abstained })}</small>}</td>
                    <td>{pct(r.line.hit_rate)} <small>{r.line.correct} / {r.line.games}</small></td>
                    <td>{r.line.games}</td>
                    <td>{r.line.brier?.toFixed(3) ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p style={{ margin: "8px 0 0" }}><small>{t("斜体是对照线。Brier 越低越好，总猜 50% 是 0.250；弃权算猜错、按 50% 计 Brier。对照线只算这些模型预测过的比赛。")}</small></p>
          </section>
          {d.spend.length > 0 && (
            <p className="note" style={{ margin: 0 }}>{t("近几天 API 花费：")}{d.spend.map((s) => `${s.day.slice(5)} $${s.usd.toFixed(3)}`).join(" · ")}</p>
          )}
          <section style={{ display: "grid", gap: 10 }}>
            <h2>{t("最近的比赛")}</h2>
            {d.games.map((g) => {
              const picks = Object.entries(g.picks);
              const right = picks.filter(([, p]) => p && (p.home ? g.home : g.away) === g.winner).length;
              const probs = picks.flatMap(([, p]) => (p ? [p.prob] : []));
              const cons = probs.length ? probs.reduce((a, b) => a + b, 0) / probs.length : null;
              return (
                <Link key={g.game_id} to={`/predict/${g.game_id}`} className="panel"
                  style={{ display: "grid", gridTemplateColumns: "auto 1fr auto", alignItems: "center", gap: 14, padding: "8px 14px", textDecoration: "none", color: "inherit", margin: 0 }}>
                  <span className="note num">{g.game_date.slice(5)}</span>
                  <span className="row" style={{ alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <TeamLogo team={g.away} size={24} /><strong>{teamName(g.away, lang, true)}</strong>
                    <span className="num" style={{ fontWeight: g.winner === g.away ? 700 : 400 }}>{g.away_score}</span>
                    <b>@</b>
                    <TeamLogo team={g.home} size={24} /><strong>{teamName(g.home, lang, true)}</strong>
                    <span className="num" style={{ fontWeight: g.winner === g.home ? 700 : 400 }}>{g.home_score}</span>
                  </span>
                  <span className="tag num" title={picks.map(([m, p]) => `${names.get(m) ?? m}: ${p ? `${p.home ? g.home : g.away} ${Math.round(p.prob * 100)}%` : t("弃权")}`).join("\n")}>
                    {t("{c} / {n} 个模型猜对", { c: right, n: picks.length })}{cons != null && ` · ${t("合议")} ${teamName(cons >= 0.5 ? g.home : g.away, lang, true)} ${(cons >= 0.5) === (g.winner === g.home) ? "✓" : "✗"}`}
                  </span>
                </Link>
              );
            })}
          </section>
        </>
      )}
    </>
  );
}
