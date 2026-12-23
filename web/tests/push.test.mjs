import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { keyBytes, pushSupport, sameKey } from "../src/push.ts";

const root = new URL("../", import.meta.url);
const env = { userAgent: "Chrome", platform: "Linux", touchPoints: 0, standalone: false, hasPush: true };

test("the button shows where push works, the hint on iPhone and iPad outside the Home Screen", () => {
  const iphone = { ...env, userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)", hasPush: false };
  assert.equal(pushSupport(env), "yes");
  assert.equal(pushSupport({ ...env, hasPush: false }), "no");
  assert.equal(pushSupport(iphone), "ios-install");
  assert.equal(pushSupport({ ...iphone, standalone: true, hasPush: true }), "yes");
  assert.equal(pushSupport({ ...iphone, standalone: true }), "no");                         // before iOS 16.4
  assert.equal(pushSupport({ ...env, platform: "MacIntel", touchPoints: 5 }), "ios-install");   // iPad as a Mac
  assert.equal(pushSupport({ ...env, platform: "MacIntel" }), "yes");
});

test("VAPID keys are decoded from base64url", () => {
  assert.deepEqual([...keyBytes("-_8B")], [251, 255, 1]);
  assert.deepEqual([...keyBytes("AQ")], [1]);
  assert.equal(sameKey(new Uint8Array([1]).buffer, keyBytes("AQ")), true);
  assert.equal(sameKey(new Uint8Array([2]).buffer, keyBytes("AQ")), false);
  assert.equal(sameKey(null, keyBytes("AQ")), false);
});

test("the manifest makes the site installable and its icons exist", () => {
  const m = JSON.parse(readFileSync(new URL("public/manifest.webmanifest", root), "utf8"));
  assert.equal(m.display, "standalone");
  assert.ok(m.name && m.start_url);
  for (const i of m.icons) assert.ok(existsSync(new URL(`public${i.src}`, root)), i.src);
  assert.match(readFileSync(new URL("index.html", root), "utf8"), /rel="manifest" href="\/manifest\.webmanifest"/);
});

/** Run sw.js with a fake worker scope; `tabs` are the site's open pages. */
function worker(tabs = []) {
  const on = {}, shown = [], opened = [];
  const self = {
    addEventListener: (n, f) => { on[n] = f; }, location: { origin: "https://hoopedia.xyz" },
    registration: { showNotification: async (title, o) => { shown.push({ title, ...o }); } },
    clients: { matchAll: async () => tabs, openWindow: async (u) => { opened.push(u); } },
  };
  vm.runInNewContext(readFileSync(new URL("public/sw.js", root), "utf8"), { self, URL });
  const fire = async (name, e) => { let p; on[name]({ ...e, waitUntil: (x) => { p = x; } }); await p; };
  const click = (url) => fire("notificationclick", { notification: { close() {}, data: { url } } });
  return { fire, click, shown, opened };
}

test("a push becomes a notification, even one without readable data", async () => {
  const w = worker();
  await w.fire("push", { data: { json: () => ({ title: "5 games tonight", body: "In", url: "/predict/1", tag: "d" }) } });
  await w.fire("push", { data: { json: () => { throw new Error("bad"); } } });
  assert.equal(w.shown[0].title, "5 games tonight");
  assert.equal(w.shown[0].data.url, "/predict/1");
  assert.equal(w.shown[1].title, "Hoopedia");
});

test("a click focuses the page, reuses a tab or opens one, and never leaves the site", async () => {
  const log = [];
  const tab = (url, moves = true) => ({
    url, focus: async () => { log.push(`focus ${url}`); },
    navigate: async (to) => { if (!moves) throw new Error("no"); return tab(to); },
  });
  await worker([tab("https://hoopedia.xyz/"), tab("https://hoopedia.xyz/predict")]).click("/predict");
  await worker([tab("https://hoopedia.xyz/")]).click("/predict/7");
  assert.deepEqual(log, ["focus https://hoopedia.xyz/predict", "focus https://hoopedia.xyz/predict/7"]);
  const refused = worker([tab("https://hoopedia.xyz/", false)]);
  await refused.click("/predict/7");
  assert.deepEqual(refused.opened, ["https://hoopedia.xyz/predict/7"]);
  const away = worker();
  await away.click("https://example.com/");
  assert.deepEqual(away.opened, []);
});
