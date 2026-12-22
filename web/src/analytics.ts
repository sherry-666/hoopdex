/// <reference types="vite/client" />
// Google Analytics 4. The measurement ID comes from VITE_GA_MEASUREMENT_ID at build time:
// it is set on the Railway web service, and the Dockerfile passes it into the frontend build.
// Without it (local dev, other builds) nothing loads. GA4's enhanced measurement counts
// client-side route changes (history pushState) as page views on its own, so there are no
// manual page_view calls here; adding them would count every page twice.

type Gtag = (...args: unknown[]) => void;

const GA_ID = (import.meta.env.VITE_GA_MEASUREMENT_ID ?? "").trim();

export function initAnalytics(): void {
  if (!import.meta.env.PROD || !/^G-[A-Z0-9]+$/.test(GA_ID)) return;
  const w = window as unknown as { dataLayer: unknown[]; gtag: Gtag };
  w.dataLayer = w.dataLayer || [];
  // gtag.js reads the `arguments` object itself, so this must stay a plain function.
  w.gtag = function gtag() {
    // eslint-disable-next-line prefer-rest-params
    w.dataLayer.push(arguments);
  };
  w.gtag("js", new Date());
  w.gtag("config", GA_ID);
  const script = document.createElement("script");
  script.async = true;
  script.src = `https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(GA_ID)}`;
  document.head.appendChild(script);
}
