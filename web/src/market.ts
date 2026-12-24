import { useQuery } from "@tanstack/react-query";

/* Polymarket's prices, for people to read on the game page. The browser asks its public API directly: nothing of it
   reaches our server, so neither Hoopedia's prediction nor the AI models can see it. Keep it that way. */

/** Polymarket's home win probability for one game; history points are [unix seconds, probability]. */
export interface GameMarket {
  url: string; start: number; closed: boolean; volume: number | null;
  pregame: number | null; current: number | null; history: [number, number][];
}
async function polymarket<T>(url: string): Promise<T> {
  const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
  if (!res.ok) throw new Error(`Polymarket ${res.status}`);
  return res.json() as Promise<T>;
}
/** The moneyline market of `nba-<away>-<home>-<ET game day>` (away team first); null when the game has none. */
export async function fetchMarket(away: string, home: string, date: string): Promise<GameMarket | null> {
  const slug = `nba-${away.toLowerCase()}-${home.toLowerCase()}-${date}`;
  const events = await polymarket<any[]>(`https://gamma-api.polymarket.com/events?slug=${slug}`);
  const ev = events[0];
  const mk = ev?.markets.find((m: any) => m.sportsMarketType === "moneyline");
  if (!mk) return null;
  // Moneyline outcomes and tokens are in away/home order.
  const quote = Number(JSON.parse(mk.outcomePrices || "[]")[1] ?? NaN);
  const iso: string = (mk.gameStartTime ?? ev.startTime).replace(" ", "T");
  const start = Math.floor(new Date(/[Zz]|[+-]\d\d(:\d\d)?$/.test(iso) ? iso.replace(/([+-]\d\d)$/, "$1:00") : `${iso}Z`).getTime() / 1000);
  let history: GameMarket["history"] = [];
  try {
    const token = JSON.parse(mk.clobTokenIds)[1];
    const { data } = await polymarket<{ data: { timestamp: number; price: number }[] }>(
      `https://data-api.polymarket.com/v2/prices-history?tokenId=${token}&interval=max&bucketSeconds=600`
    );
    // Open orders are cancelled at tipoff, so the price recorded in that minute is halfway to 0 or 1: leave it out.
    history = data.filter(h => Math.abs(h.timestamp - start) > 60 && Number.isFinite(h.timestamp) && Number.isFinite(h.price) && h.price >= 0 && h.price <= 1)
      .map((h): [number, number] => [h.timestamp, Math.round(h.price * 10000) / 10000])
      .sort(([a], [b]) => a - b);
  } catch {
    // Gamma still provides a live quote when the history service is unavailable.
  }
  const current = quote >= 0 && quote <= 1 ? quote : history.at(-1)?.[1] ?? null;
  const before = history.filter(([t]) => t <= start);
  return {
    url: `https://polymarket.com/event/${slug}`, start, closed: !!(ev.closed || mk.closed || ev.ended), volume: ev.volume ?? null,
    pregame: before.length ? before[before.length - 1][1] : null, current, history,
  };
}
export const useMarket = (away: string, home: string, date: string | undefined) =>
  useQuery({ queryKey: ["market", away, home, date], enabled: !!date, staleTime: 60_000, retry: false, queryFn: () => fetchMarket(away, home, date!) });
