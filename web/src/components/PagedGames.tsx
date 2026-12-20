import { ReactNode, useState } from "react";
import { useLang } from "../i18n";

export function PagedGames<T extends { game_date: string }>({ games, children }: {
  games: T[];
  children: (visible: T[]) => ReactNode;
}) {
  const zh = useLang().lang === "zh";
  const [requested, setDate] = useState("");
  // The API uses Eastern calendar dates. Keep them independent of the browser's time zone.
  const dates = [...new Set(games.map(g => g.game_date))].sort().reverse();
  if (!dates.length) return null;
  const index = Math.max(0, dates.indexOf(requested));
  const date = dates[index];
  const format = new Intl.DateTimeFormat(zh ? "zh-CN" : "en-US", {
    year: "numeric", month: "short", day: "numeric", weekday: "short", timeZone: "UTC",
  });
  return (
    <div className="hp-paged">
      <nav className="hp-pages" aria-label={zh ? "按比赛日翻页" : "Browse game days"}>
        <button disabled={index === dates.length - 1} onClick={() => setDate(dates[index + 1])}>
          {zh ? "前一天" : "Prev"}
        </button>
        <select aria-label={zh ? "选择比赛日" : "Game date"} value={date} onChange={e => setDate(e.target.value)}>
          {dates.map(d => <option key={d} value={d}>{format.format(new Date(d))}</option>)}
        </select>
        <button disabled={index === 0} onClick={() => setDate(dates[index - 1])}>
          {zh ? "后一天" : "Next"}
        </button>
      </nav>
      {children(games.filter(g => g.game_date === date))}
    </div>
  );
}
