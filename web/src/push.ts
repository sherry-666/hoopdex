// Browser side of web push (the server side is ballstats/push.py).
import type { Lang } from "./i18n";

/** "ios-install": iPhone and iPad only offer push to a site opened from the Home Screen. */
export type PushSupport = "yes" | "no" | "ios-install";
export interface PushState { followed_teams: string[] }

interface Env { userAgent: string; platform: string; touchPoints: number; standalone: boolean; hasPush: boolean }

export function pushSupport(env: Env): PushSupport {
  const ios = /iPhone|iPad|iPod/.test(env.userAgent) || (env.platform === "MacIntel" && env.touchPoints > 1);
  if (ios && !env.standalone) return "ios-install";
  return env.hasPush ? "yes" : "no";
}

export const browserSupport = (): PushSupport => pushSupport({
  userAgent: navigator.userAgent,
  platform: navigator.platform,
  touchPoints: navigator.maxTouchPoints,
  standalone: matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true,
  hasPush: window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window,
});

/** A base64url VAPID key as the bytes pushManager.subscribe takes. */
export function keyBytes(key: string): Uint8Array {
  const raw = atob(key.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(key.length / 4) * 4, "="));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export function sameKey(a: ArrayBuffer | null | undefined, b: Uint8Array): boolean {
  const x = a ? new Uint8Array(a) : null;
  return !!x && x.length === b.length && x.every((v, i) => v === b[i]);
}

async function send<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`/api/push/${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

/** Store the subscription; without teams the server keeps the ones it has. */
const store = (sub: PushSubscription, language: Lang, teams?: string[]) =>
  send<PushState>("subscribe", { ...sub.toJSON(), language, followed_teams: teams ?? null });

export async function currentSubscription(): Promise<PushSubscription | null> {
  const reg = await navigator.serviceWorker.getRegistration("/");
  return (await reg?.pushManager.getSubscription()) ?? null;
}

/** This device's state, null when it is not subscribed. Stores the subscription again on the way, so the language is
    the one in use and a device the server had dropped counts again. */
export async function restore(publicKey: string, language: Lang): Promise<PushState | null> {
  const sub = await currentSubscription();
  if (!sub || Notification.permission !== "granted") return null;
  if (!sameKey(sub.options.applicationServerKey, keyBytes(publicKey))) return null;   // the site's key was replaced
  return store(sub, language);
}

/** Subscribe this device, or change its teams. Call it from a click, with the permission already granted. */
export async function subscribe(publicKey: string, language: Lang, teams: string[]): Promise<PushState> {
  await navigator.serviceWorker.register("/sw.js");
  const reg = await navigator.serviceWorker.ready;
  const key = keyBytes(publicKey);
  let sub = await reg.pushManager.getSubscription();
  if (sub && !sameKey(sub.options.applicationServerKey, key)) {
    await sub.unsubscribe();
    sub = null;
  }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  return store(sub, language, teams);
}

export async function unsubscribe(): Promise<void> {
  const sub = await currentSubscription();
  if (!sub) return;
  await sub.unsubscribe();   // first: from here on nothing can arrive, even if the server is not reached
  await send("unsubscribe", { endpoint: sub.endpoint }).catch(() => undefined);
}
