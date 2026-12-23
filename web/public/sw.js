/* Service worker for web push only: it shows notifications and opens the page they are about.
   No fetch handler, so pages load exactly as without it. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch { /* shown with the defaults */ }
  // Always show something: browsers withdraw the permission of sites that receive a push silently.
  e.waitUntil(self.registration.showNotification(m.title || "Hoopedia", {
    body: m.body || "",
    icon: "/icons/icon-192.png",
    badge: "/icons/badge-96.png",
    tag: m.tag,
    data: { url: m.url || "/predict" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "/predict", self.location.origin);
  if (url.origin !== self.location.origin) return;
  e.waitUntil((async () => {
    const tabs = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const same = tabs.find((t) => t.url === url.href);
    if (same) return same.focus();
    // Another open page of the site goes there; when the browser refuses, a new window opens.
    for (const tab of tabs) {
      try {
        const moved = await tab.navigate(url.href);
        if (moved) return await moved.focus();
      } catch { /* try the next */ }
    }
    return self.clients.openWindow(url.href);
  })());
});
