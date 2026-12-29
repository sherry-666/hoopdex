import { useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useLang } from "./i18n";
import Navigation from "./components/Navigation";
import { PushPrompt } from "./components/PushPrompt";
import Home from "./pages/Home";
import RolesLab from "./pages/RolesLab";
import Roster from "./pages/Roster";
import Matchup from "./pages/Matchup";
import Predict from "./pages/Predict";
import ModelPage from "./pages/ModelPage";
import PredictRecord from "./pages/PredictRecord";
import AiRanking from "./pages/AiRanking";
import Rankings from "./pages/Rankings";
import Teams from "./pages/Teams";
import TeamPage from "./pages/TeamPage";
import PlayerPage from "./pages/PlayerPage";
import ComingSoon from "./pages/ComingSoon";
import Privacy from "./pages/Privacy";
import TacticsLab from "./pages/TacticsLab";

type Theme = "light" | "dark" | null;

function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("theme") as Theme) ?? null; } catch { return null; }
  });
  useEffect(() => {
    if (theme) document.documentElement.dataset.theme = theme;
    else delete document.documentElement.dataset.theme;
    try { theme ? localStorage.setItem("theme", theme) : localStorage.removeItem("theme"); } catch { /* storage blocked */ }
  }, [theme]);
  const [systemDark, setSystemDark] = useState(() => window.matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setSystemDark(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  const dark = theme ? theme === "dark" : systemDark;
  return [dark ? "dark" : "light", () => setTheme(dark ? "light" : "dark")];
}

export default function App() {
  const location = useLocation();
  const [theme, toggle] = useTheme();
  const { t } = useLang();
  useEffect(() => {
    // A link with this state swaps part of a page (a tactic in the Tactics Lab): the reader stays where they are.
    const stay = (location.state as { stay?: boolean } | null)?.stay;
    if (!location.hash && !stay) window.scrollTo(0, 0);
  }, [location.pathname, location.hash]);
  return (
    <>
      <Navigation dark={theme === "dark"} toggle={toggle} />
      <main className="page">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/roles" element={<RolesLab />} />
          <Route path="/tactics/:slug?" element={<TacticsLab />} />
          <Route path="/players" element={<Roster />} />
          <Route path="/players/:id" element={<PlayerPage />} />
          <Route path="/teams" element={<Teams />} />
          <Route path="/teams/:team" element={<TeamPage />} />
          <Route path="/rankings" element={<Rankings />} />
          <Route path="/predict" element={<Predict />} />
          <Route path="/predict/record" element={<PredictRecord />} />
          <Route path="/ai-ranking" element={<AiRanking />} />
          <Route path="/predict/ai" element={<Navigate replace to={{ pathname: "/ai-ranking", search: location.search, hash: location.hash }} />} />
          <Route path="/ai/:slug" element={<ModelPage />} />
          <Route path="/privacy" element={<Privacy />} />
          <Route path="/predict/:gameId" element={<Matchup />} />
          <Route path="/predict/:away/:home" element={<Matchup />} />
          <Route path="*" element={<ComingSoon title={t("走错片场了")} line={t("这一页不存在。回首页看看其他球员吧。")} />} />
        </Routes>
      </main>
      <footer className="site-footer">
        {t("Hoopedia 是独立的球迷数据项目，与 NBA 及各球队没有关联。数据来自 stats.nba.com。")}
        {" · "}<Link to="/privacy">{t("隐私政策")}</Link>
      </footer>
      <PushPrompt />
    </>
  );
}
