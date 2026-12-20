import { useState } from "react";
import { Link } from "react-router-dom";
import { useSchedule, useScores } from "../api";
import { Failed, Loading } from "../components/comic";
import { Game } from "../components/Predictions";
import { useLang, usePageTitle } from "../i18n";

/** "2026-10-28" as a weekday and date; parsed as a calendar date so the time zone cannot shift it. */
function dayLabel(iso: string, lang: "zh" | "en") {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(lang === "zh" ? "zh-CN" : "en-US", {
    month: "long",
    day: "numeric",
    weekday: "long",
  });
}

/** US Eastern dates from `back` days ago through the next `ahead` days after today, as "YYYY-MM-DD" (the API groups games by Eastern date). */
function nearbyDays(back: number, ahead: number): string[] {
  const [y, m, d] = new Date()
    .toLocaleDateString("en-CA", { timeZone: "America/New_York" })
    .split("-")
    .map(Number);
  return Array.from({ length: back + 1 + ahead }, (_, i) =>
    new Date(Date.UTC(y, m - 1, d - back + i)).toISOString().slice(0, 10),
  );
}

export default function Predict() {
  const { t, lang } = useLang();
  usePageTitle(t("比赛预测"));
  const sched = useSchedule();
  const scores = useScores().data;
  const days = nearbyDays(1, 2);
  const today = days[1];
  const [pick, setPick] = useState(today);
  const games = (sched.data ?? []).filter((g) => g.game_date === pick);
  return (
    <>
      <section
        className="panel halftone"
        style={{ background: "var(--pop-red)", color: "#fff", borderColor: "#111" }}
      >
        <h1 style={{ fontSize: "var(--size-h1)" }}>{t("比赛预测")}</h1>
        <p style={{ margin: "6px 0 0" }}>
          {lang === "zh"
            ? "模型图标在各自看好的球队下方，点击查看预测胜率。"
            : "Tap a model under its pick to see its win probability."}{" "}
          <Link to="/predict/record" style={{ color: "inherit", fontWeight: 700 }}>
            {t("预测战绩")} →
          </Link>
        </p>
      </section>
      <div className="seg seg-lg hp-days" role="group" aria-label={t("日期")}>
        {days.map((d) => (
          <button key={d} type="button" aria-pressed={pick === d} onClick={() => setPick(d)}>
            {dayLabel(d, lang)}
            {d === today ? ` · ${t("今天")}` : d < today ? ` · ${t("昨天")}` : ""}
          </button>
        ))}
      </div>
      {sched.isLoading ? (
        <Loading what={t("赛程")} />
      ) : sched.error ? (
        <Failed error={sched.error} />
      ) : games.length === 0 ? (
        <p>{t("这一天没有比赛。")}</p>
      ) : (
        <section style={{ display: "grid", gap: 10 }}>
          <h2>
            <small>{t("{n} 场", { n: games.length })}</small>
          </h2>
          <div className="hp-cards">
            {games.map((g) => (
              <Game key={g.game_id} g={g} live={scores?.[g.game_id]} />
            ))}
          </div>
        </section>
      )}
    </>
  );
}
