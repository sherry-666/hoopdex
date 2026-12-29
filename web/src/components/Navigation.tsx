import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useLang } from "../i18n";

const paths = {
  home: "M3 10 12 3l9 7v11h-6v-8H9v8H3Z",
  games: "M12 2a10 10 0 1 0 .01 0M2 12h20M12 2v20M5 5q9 7 0 14M19 5q-9 7 0 14",
  record: "M5 3h14v6a7 7 0 0 1-14 0ZM12 16v5M7 21h10M5 5H2v5l4 2M19 5h3v5l-4 2",
  players: "M12 3a4 4 0 1 0 .01 0M4 21a8 7 0 0 1 16 0Z",
  more: "M3 12h2M11 12h2M19 12h2",
  search: "M10 3a7 7 0 1 0 .01 0M15 15l6 6",
  close: "M5 5l14 14M19 5 5 19",
  dark: "M20 15A9 9 0 0 1 9 3a9.5 9.5 0 1 0 11 12Z",
  light: "M12 7a5 5 0 1 0 .01 0M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1 1M18 18l1 1M5 19l1-1M18 6l1-1",
};
function Icon({ kind }: { kind: keyof typeof paths }) {
  return <svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d={paths[kind]} /></svg>;
}

export default function Navigation({ dark, toggle }: { dark: boolean; toggle: () => void }) {
  const { lang, setLang, t } = useLang();
  const zh = lang === "zh";
  const navigate = useNavigate();
  const { pathname, hash, search, key } = useLocation();
  const section = pathname.split("/")[1];
  const record = pathname.startsWith("/predict/record");
  const board = section === "ai-ranking" || section === "ai";
  const games = section === "predict" || board;
  const data = ["players","teams","rankings"].includes(section);
  const lab = section === "roles" || section === "tactics";
  const map = "/roles" + (section === "roles" ? search : "");     // keeps the season picked there
  const [searching, setSearching] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  const more = useRef<HTMLDialogElement>(null);
  const searchToggle = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    more.current?.close();
    setSearching(false);
    if (box.current) box.current.value = "";
  }, [key]);
  useEffect(() => {
    if (searching) box.current?.focus();
  }, [searching]);
  useEffect(() => {
    const wide = matchMedia("(min-width: 961px)");
    const reset = () => { more.current?.close(); setSearching(false); };
    wide.addEventListener("change", reset);
    return () => wide.removeEventListener("change", reset);
  }, []);

  const link = (to: string, text: string, active: boolean, icon?: keyof typeof paths) =>
    <Link to={to} aria-current={active ? "page" : undefined}>{icon && <Icon kind={icon} />}{text}</Link>;
  const teams = link("/teams", t("球队体系"), section === "teams");
  const ranks = link("/rankings", t("排名"), section === "rankings");
  const hall = link("/#hall", t("名人堂"), !section && hash === "#hall");
  const results = link("/predict/record", t("预测战绩"), record);
  const leaderboard = link("/ai-ranking", zh ? "AI 排行榜" : "AI leaderboard", board);
  const roles = link("/roles", t("定位实验室"), section === "roles" && !hash);
  const tactics = link("/tactics", t("战术实验室"), section === "tactics");
  return <>
    <header className="masthead">
      <div className="brand-row">
        <Link to="/" className="logo"><img alt="" src="/logo.svg" width="46" height="46" />HOOPEDIA</Link>
        <nav className="primary-nav" aria-label={t("主导航")}>
          {link("/", t("首页"), !section)}
          {link("/predict", zh ? "比赛中心" : "Games", games)}
          {link("/players", zh ? "数据库" : "Database", data)}
          {link("/roles", zh ? "实验室" : "Lab", lab)}
        </nav>
        <form className={"global-search" + (searching ? " expanded" : "")} role="search" id="global-search"
          onKeyDown={e => { if (e.key === "Escape" && searching) { setSearching(false); searchToggle.current?.focus(); } }}
          onSubmit={e => {
            e.preventDefault();
            const q = box.current?.value.trim();
            navigate(q ? "/players?q=" + encodeURIComponent(q) : "/players");
            box.current?.blur();
            window.scrollTo(0, 0);
          }}>
          <input ref={box} type="search" aria-label={t("搜索球员")} placeholder={t("搜索球员")} />
          <button aria-label={t("搜索")}><Icon kind="search" /></button>
        </form>
        <div className="masthead-tools">
          <button ref={searchToggle} className="search-toggle" aria-label={t("搜索球员")} aria-controls="global-search"
            aria-expanded={searching} onClick={() => setSearching(!searching)}><Icon kind={searching ? "close" : "search"} /></button>
          <button aria-label={zh ? "English" : "中文"} onClick={() => setLang(zh ? "en" : "zh")}>{zh ? "EN" : "中文"}</button>
          <button aria-label={dark ? t("日间版") : t("夜间版")} onClick={toggle}><Icon kind={dark ? "light" : "dark"} /></button>
        </div>
      </div>
      <nav className="secondary-nav" aria-label={zh ? "栏目导航" : "Section navigation"}>
        {games ? <>{link("/predict", zh ? "赛程与预测" : "Schedule & picks", !record && !board)}{leaderboard}{results}</>
          : data ? <>{link("/players", t("球员名册"), section === "players")}{teams}{ranks}{hall}</>
          : lab ? <>{roles}{link(map + "#map", t("风格地图"), hash === "#map")}
            {link(map + "#profile", t("原型画像"), hash === "#profile")}{tactics}</>
          : <>{link("/predict", t("比赛预测"), false)}{leaderboard}{results}{ranks}{hall}</>}
      </nav>
    </header>
    <nav className="bottom-nav" aria-label={t("主导航")}>
      {link("/", t("首页"), !section, "home")}
      {link("/predict", zh ? "比赛" : "Games", games && !record && !board, "games")}
      {link("/ai-ranking", zh ? "排行" : "Ranking", record || board, "record")}
      {link("/players", zh ? "球员" : "Players", section === "players", "players")}
      <button aria-haspopup="dialog" className={lab || (data && section !== "players") ? "selected" : ""}
        onClick={() => more.current?.showModal()}><Icon kind="more" />{zh ? "更多" : "More"}</button>
    </nav>
    <dialog className="more-links" ref={more} aria-label={zh ? "更多" : "More"}
      onClick={e => { if (e.target === e.currentTarget) more.current?.close(); }}>
      <div><button aria-label={zh ? "关闭" : "Close"} onClick={() => more.current?.close()}><Icon kind="close" /></button>
        {teams}{ranks}{roles}{tactics}{hall}</div>
    </dialog>
  </>;
}
