import assert from "node:assert/strict";
import test from "node:test";
import { fetchMarket } from "../src/market.ts";

function market(t, history, closed = false) {
  const mk = { sportsMarketType: "moneyline", gameStartTime: "2026-12-20 20:00:00+00",
    clobTokenIds: '["away","home"]', outcomePrices: '["0.4","0.6"]', closed };
  t.mock.method(globalThis, "fetch", async url => {
    if (url.includes("gamma-api")) return Response.json([{markets: [mk]}]);
    if (history instanceof Error) throw history;
    return Response.json(history);
  });
  return fetchMarket("WAS", "BKN", "2026-12-20");
}

test("home token, sorted v2 points and a pregame price without the odd one at tipoff", async t => {
  const start = Date.parse("2026-12-20T20:00:00Z") / 1000;
  const m = await market(t, {data: [{timestamp: start+600, price: 1}, {timestamp: start, price: 0.255}, {timestamp: start-600, price: 0.51}]}, true);
  assert.equal(globalThis.fetch.mock.calls[1].arguments[0],
    "https://data-api.polymarket.com/v2/prices-history?tokenId=home&interval=max&bucketSeconds=600");
  assert.equal(m.closed, true);
  assert.equal(m.start, start);
  assert.equal(m.pregame, 0.51);
  assert.deepEqual(m.history, [[start-600,0.51],[start+600,1]]);
});
for (const [name, response] of [["timeout", new Error("timeout")], ["empty", {data: []}]]) {
  test(name + " keeps the live quote separate from the pregame price", async t => {
    const m = await market(t, response);
    assert.equal(m.current, 0.6);
    assert.equal(m.pregame, null);
    assert.deepEqual(m.history, []);
  });
}
test("a game without a market gives nothing", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json([]));
  assert.equal(await fetchMarket("WAS", "BKN", "2026-12-20"), null);
});
