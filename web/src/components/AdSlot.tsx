import { useEffect } from "react";
import { useLang } from "../i18n";

// A Google AdSense display ad (unit "hoopedia-inline") in a frame of the site's own. The AdSense script itself is in
// index.html. Nothing shows in development, and the frame hides itself while Google has no ad for the slot
// (theme.css: data-ad-status="unfilled"), which is always the case before the site is approved.
const CLIENT = "ca-pub-3146668424927503";
const INLINE_SLOT = "7388945829";

export function AdSlot({ slot = INLINE_SLOT }: { slot?: string }) {
  const { t } = useLang();
  useEffect(() => {
    if (!import.meta.env.PROD) return;
    try {
      const w = window as unknown as { adsbygoogle?: unknown[] };
      (w.adsbygoogle = w.adsbygoogle || []).push({});
    } catch { /* blocked by an ad blocker, or the script failed to load */ }
  }, []);
  if (!import.meta.env.PROD) return null;
  return (
    <aside className="ad-slot" aria-label={t("广告")}>
      <span className="ad-label">{t("广告")}</span>
      <ins className="adsbygoogle" style={{ display: "block" }} data-ad-client={CLIENT} data-ad-slot={slot}
        data-ad-format="auto" data-full-width-responsive="true" />
    </aside>
  );
}
