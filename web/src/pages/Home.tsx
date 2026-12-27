import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { LiveScore, ScheduledGame, useSchedule, useFeaturedGame, useScores, HallRow, useCareerTop, useDefaultSeason, useHallOfFame, usePlayers } from "../api";
import { Failed, Loading, PlayerCard, TeamLogo, Portrait } from "../components/comic";
import { useLang, usePageTitle } from "../i18n";

import { Game, PredictionSummary } from "../components/Predictions";
import { AdSlot } from "../components/AdSlot";

function Slate({ games, scores }: { games: ScheduledGame[]; scores?: Record<string, LiveScore> }) {
  const { lang, t } = useLang();
  const zh = lang === "zh";
  const priority = (g: ScheduledGame) => {
    const state = scores?.[g.game_id]?.state;
    return state === "in" ? 0 : state === "post" || g.completed ? 2 : 1;
  };
  const visible = [...games].sort((a,b) => priority(a) - priority(b)).slice(0, 5);
  return <section className="panel slate">
    <h2>{zh ? "今日赛程" : "Today’s games"} <small>{zh ? "当地时间" : "Local time"}</small></h2>
    {visible.map(g => {
      const live = scores?.[g.game_id];
      const started = live && live.state !== "pre";
      const score = started ? [live.away.score, live.home.score] : [g.away_score, g.home_score];
      const status = started ? live.state === "post" ? t("已结束") : live.detail
        : g.completed ? t("已结束") : new Date(g.tipoff).toLocaleTimeString(zh ? "zh-CN" : "en-US", {hour:"2-digit", minute:"2-digit"});
      return <Link className="slate-row" key={g.game_id} to={g.has_snapshot ? "/predict/" + g.game_id : `/predict/${g.away_team}/${g.home_team}?date=${g.game_date}`}>
        <span><TeamLogo team={g.away_team} size={24} />{g.away_team}</span>
        <strong>{(started || g.completed) && score.every(n => n != null) ? score.join("–") : "@"}</strong>
        <span><TeamLogo team={g.home_team} size={24} />{g.home_team}</span>
        <small>{status}</small>
      </Link>;
    })}
    <Link className="slate-all" to="/predict">{zh ? "全部赛程与预测" : "Full schedule & picks"} →</Link>
  </section>;
}

const easternDay = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" });

// One row of cards: as many as fit the width (matches the auto-fill grid below).
function OneRow({ children }: { children: React.ReactNode[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const [cols, setCols] = useState(children.length);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setCols(Math.max(1, Math.floor((el.clientWidth + 20) / (170 + 20))));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return (
    <div ref={ref} style={{ display: "grid", gap: 20, gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))" }}>
      {children.slice(0, cols)}
    </div>
  );
}

function Honors({ p }: { p: HallRow }) {
  const { t } = useLang();
  return (
    <div className="row" style={{ gap: 6, fontSize: 13 }}>
      <span className="tag">{t("冠军")} {p.titles}</span>
      <span className="tag">MVP {p.mvps}</span>
      <span className="tag">{t("全明星")} {p.all_stars}</span>
    </div>
  );
}

export default function Home() {
  const [day, setDay] = useState(easternDay);
  useEffect(() => {
    const refresh = () => setDay(easternDay());
    const timer = window.setInterval(refresh, 30000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  const feature = useFeaturedGame(day);
  const schedule = useSchedule();
  const games = (schedule.data ?? []).filter(g => g.game_date === day);
  const featured = feature.data?.game_date === day ? feature.data : null;
  const game = featured ?? games[0];
  const scores = useScores().data;
  const offDay = schedule.isSuccess && !game;
  const { hash } = useLocation();
  const season = useDefaultSeason();
  const players = usePlayers(season);
  const careerTop = useCareerTop("career");
  const hof = useHallOfFame();
  const { t, lang } = useLang();
  const zh = lang === "zh";
  usePageTitle();

  // Regular players only: 500+ minutes, or early in a season 40% of the minutes leader's.
  const sections = useMemo(() => {
    const all = players.data ?? [];
    const floor = Math.min(500, 0.4 * Math.max(0, ...all.map((p) => p.minutes)));
    const regular = all.filter((p) => p.minutes >= floor);
    const top = (key: "ovr" | "off" | "def") =>
      regular.filter((p) => p[key] != null).sort((a, b) => (b[key] ?? 0) - (a[key] ?? 0)).slice(0, 6);
    return [
      { title: "生涯最强球员", note: "（生涯总评）", list: careerTop.data ?? [], career: true },
      { title: "名人堂", note: "（荣誉与能力 · 生涯总评）", list: hof.data ?? [], career: true },
      { title: "赛季最佳球员", note: "（{season} · 总评）", list: top("ovr") },
      { title: "赛季最佳进攻球员", note: "（{season} · 进攻评分）", list: top("off") },
      { title: "赛季最佳防守球员", note: "（{season} · 防守评分）", list: top("def") },
    ];
  }, [players.data, careerTop.data, hof.data]);

  const leaders = sections[2].list.slice(0, 2);
  const stars = featured && [featured.away_team, featured.home_team].map(team => featured.stars[team]);
  const spotlights = stars?.every(p => p != null) ? stars : leaders;
  useEffect(() => {
    if (hash === "#hall" && hof.data && !players.isLoading && !careerTop.isLoading && !schedule.isLoading && !feature.isLoading)
      document.getElementById("hall")?.scrollIntoView();
  }, [hash, hof.data, players.isLoading, careerTop.isLoading, schedule.isLoading, feature.isLoading]);

  return (
    <>
      <div className="front-heading">
        <h1>{game ? (zh ? "今日 NBA AI 预测" : "NBA AI predictions today") : (zh ? "球员专题" : "Player spotlight")}</h1>
        <span>{new Date(day + "T12:00:00Z").toLocaleDateString(zh ? "zh-CN" : "en-US", {
          timeZone: "America/New_York", month: "short", day: "numeric", weekday: "short"
        })} · ET</span>
      </div>
      {game ? <div className="front-cover">
        <Game key={game.game_id} g={game} live={scores?.[game.game_id]} stars={featured?.stars} />
        {games.length ? <Slate games={games} scores={scores} /> : <Link className="panel" to="/predict">{t("比赛预测")} →</Link>}
      </div> : schedule.isLoading || feature.isLoading ? <Loading what="比赛预测" /> :
        <section className="panel halftone offday">
          <div>
            <h2>KNOW THE GAME</h2>
            <p>{t("Hoopedia 用 2015-16 赛季以来的逐回合数据、追踪数据和战术类型，把每个人的打法拆成几种纯粹原型，再把最突出的那几项变成超能力。所有数字都能追到来源。")}</p>
            <Link to="/roles">{t("定位实验室")} →</Link>
          </div>
          {leaders.map(p => <Link key={p.player_id} to={"/players/" + p.player_id}>
            <Portrait id={p.player_id} name={p.name} size={145} />{p.name}</Link>)}
        </section>}
      {schedule.error && <Failed error={schedule.error} />}
      <AdSlot />
      <section>
        <div className="front-heading">
          <h2>{zh ? "探索球员" : "Explore players"}</h2>
          <Link to="/rankings">{t("排名")} →</Link>
        </div>
        <div className="front-links">
          {offDay ? <>
            <Link to="/#hall">{t("名人堂")} →</Link>
            <Link to="/teams">{t("球队体系")} →</Link>
          </> : spotlights.map(p => <Link key={p.player_id} to={"/players/" + p.player_id}>
            <div className="front-thumb"><Portrait id={p.player_id} name={p.name} size={56} /></div>
            <span>{p.name}<small>{p.ovr != null && "OVR " + p.ovr}</small></span>
          </Link>)}
          <Link className="halftone" to="/roles">{t("定位实验室")} →</Link>
        </div>
      </section>
      <PredictionSummary />

      {players.isLoading && <Loading what="球员" />}
      {players.error && <Failed error={players.error} />}
      {sections.map((sec) => (
        <section key={sec.title} id={sec.title === "名人堂" ? "hall" : undefined}>
          <h2 style={{ fontSize: "var(--size-h2)", marginBottom: 14 }}>
            {t(sec.title)} <span className="note">{t(sec.note, { season: season ?? "" })}</span>
          </h2>
          <OneRow>
            {sec.list.map((p) => <PlayerCard key={p.player_id} id={p.player_id} name={p.name} team={p.team} style={p.off_style} archetype={p.off_top} season={"career" in sec ? undefined : season} ovr={p.ovr}
              off={"titles" in p ? undefined : p.off} def={"titles" in p ? undefined : p.def}
              extra={"titles" in p ? <Honors p={p as HallRow} /> : undefined} />)}
          </OneRow>
        </section>
      ))}
    </>
  );
}
