import { ReactNode, useRef, useState } from "react";
import { useLang } from "../i18n";

export function PagedGames<T>({ games, size, children }: {
  games: T[];
  size: number;
  children: (visible: T[]) => ReactNode;
}) {
  const { lang } = useLang();
  const zh = lang === "zh";
  const top = useRef<HTMLDivElement>(null);
  const [requested, setPage] = useState(1);
  const pages = Math.ceil(games.length / size);
  const page = Math.min(requested, pages);
  if (!games.length) return null;
  function go(next: number) {
    setPage(next);
    requestAnimationFrame(() => top.current?.scrollIntoView({ block: "start" }));
  }
  const start = (page - 1) * size;
  return (
    <div ref={top} className="hp-paged">
      {children(games.slice(start, start + size))}
      {pages > 1 && (
        <nav className="hp-pages" aria-label={zh ? "比赛分页" : "Game pages"}>
          <button disabled={page === 1} onClick={() => go(page - 1)}>{zh ? "上一页" : "Prev"}</button>
          <select aria-label={zh ? "跳转到页" : "Go to page"} value={page} onChange={e => go(Number(e.target.value))}>
            {Array.from({ length: pages }, (_, i) => (
              <option key={i} value={i + 1}>{i + 1} / {pages}</option>
            ))}
          </select>
          <button disabled={page === pages} onClick={() => go(page + 1)}>{zh ? "下一页" : "Next"}</button>
        </nav>
      )}
    </div>
  );
}
