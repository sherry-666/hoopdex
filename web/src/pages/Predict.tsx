import { useState } from "react";
import { Link } from "react-router-dom";
import { useSchedule, useScores } from "../api";
import { Failed, Loading } from "../components/comic";
import { Game } from "../components/Predictions";
import { PushToggle } from "../components/PushToggle";
import { disagrees, hoopediaWin } from "../votes";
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
  usePageTitle(lang === "zh" ? "今日 NBA AI 预测" : "NBA AI predictions today");
  const sched = useSchedule();
  const scores = useScores().data;
  const days = nearbyDays(1, 2);
  const today = days[1];
  const [pick, setPick] = useState(today);
  const [onlySplit, setOnlySplit] = useState(false);
  const all = (sched.data ?? []).filter((g) => g.game_date === pick);
  const split = all.filter((g) =>
    disagrees(hoopediaWin(g, g.completed || new Date(g.tipoff) < new Date()), g.ai ?? [], g.away_team, g.home_team));
  const games = onlySplit ? split : all;
  return (
    <>
      <section
        className="panel halftone"
        style={{ background: "var(--pop-red)", color: "#fff", borderColor: "#111" }}
      >
        <h1 style={{ fontSize: "var(--size-h1)" }}>
          {lang === "zh" ? "今日 NBA AI 预测" : "NBA AI predictions today"}
          <small style={{ display: "block", fontSize: "0.45em" }}>{dayLabel(today, lang)}</small>
        </h1>
        <p style={{ margin: "6px 0 0" }}>
          {lang === "zh"
            ? "每场比赛的 AI 推荐：Hoopedia 模型的预测和 AI 模型的票数。两边押的队不同时标“分歧”。"
            : "AI picks for every NBA game: Hoopedia's prediction and the AI models' vote. “Split” marks the games where they differ."}{" "}
          <Link to="/ai-ranking" style={{ color: "inherit", fontWeight: 700 }}>
            {lang === "zh" ? "AI 排行榜" : "AI leaderboard"} →
          </Link>{" "}
          <Link to="/predict/record" style={{ color: "inherit", fontWeight: 700 }}>
            {t("预测战绩")} →
          </Link>
        </p>
      </section>
      <PushToggle />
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
      ) : all.length === 0 ? (
        <p>{t("这一天没有比赛。")}</p>
      ) : (
        <section style={{ display: "grid", gap: 10 }}>
          <div className="seg hp-filter" role="group" aria-label={lang === "zh" ? "筛选" : "Filter"}>
            <button type="button" aria-pressed={!onlySplit} onClick={() => setOnlySplit(false)}>
              {lang === "zh" ? "全部" : "All"} {all.length}
            </button>
            <button type="button" aria-pressed={onlySplit} onClick={() => setOnlySplit(true)}>
              {lang === "zh" ? "只看分歧" : "Split only"} {split.length}
            </button>
          </div>
          {games.length === 0 && (
            <p>{lang === "zh" ? "这一天 Hoopedia 和多数 AI 模型的看法一致。" : "Hoopedia and most AI models agree on every game this day."}</p>
          )}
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
