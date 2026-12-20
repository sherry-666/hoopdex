import { useState } from "react";
import { Link } from "react-router-dom";
import { LiveScore, ScheduledGame, useSchedule, useScores } from "../api";
import { Failed, Loading } from "../components/comic";
import { GameHero } from "../components/Predictions";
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

function Game({ g, live }: { g: ScheduledGame; live?: LiveScore }) {
  const { t, lang } = useLang();
  const time = new Date(g.tipoff).toLocaleTimeString(lang === "zh" ? "zh-CN" : "en-US", {
    hour: "2-digit",
    minute: "2-digit",
  });
  const playing = live != null && live.state !== "pre"; // the scoreboard is fresher than the hourly schedule
  const done = playing ? live.state === "post" : g.completed;
  const awayScore = playing ? live.away.score : g.completed ? g.away_score : null;
  const homeScore = playing ? live.home.score : g.completed ? g.home_score : null;
  const status = done ? t("已结束") : playing ? live.detail : new Date(g.tipoff) < new Date() ? t("进行中") : time;
  const winner =
    done && homeScore != null && awayScore != null && homeScore !== awayScore
      ? homeScore > awayScore
        ? g.home_team
        : g.away_team
      : undefined;
  return (
    <GameHero
      votes={g.ai ?? []}
      away={g.away_team}
      home={g.home_team}
      probability={g.has_snapshot ? (g.snap_win ?? g.home_win) : playing || done ? undefined : g.home_win}
      scores={[awayScore, homeScore]}
      ratings={[g.away_ovr, g.home_ovr]}
      winner={winner}
      status={status + (g.season_type === 3 ? " · " + t("季后赛") : "")}
      url={g.has_snapshot ? `/predict/${g.game_id}` : `/predict/${g.away_team}/${g.home_team}?date=${g.game_date}`}
    />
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
          </Link>{" "}
          ·{" "}
          <Link to="/predict/ai" style={{ color: "inherit", fontWeight: 700 }}>
            {t("AI 预测擂台")} →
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
