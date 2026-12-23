// When to invite a visitor to turn on notifications (components/PushPrompt.tsx).

export const ASK_AFTER_S = 30;          // seconds with the site on screen, added up over visits
export const SNOOZE_DAYS = 30;          // after "Not now", a refusal, or turning notifications off
export const MAX_ASKS = 3;              // then never again

export interface PromptMemory { seconds: number; asks: number; until: number }

export const due = (m: PromptMemory, now: number) => m.seconds >= ASK_AFTER_S && m.asks < MAX_ASKS && now >= m.until;
export const snoozed = (m: PromptMemory, now: number): PromptMemory =>
  ({ ...m, asks: m.asks + 1, until: now + SNOOZE_DAYS * 86_400_000 });

const KEY = "push-prompt";
let memory: PromptMemory | null = null;   // still counts within the visit when storage is blocked

export function recall(): PromptMemory {
  if (memory) return memory;
  let saved: Partial<PromptMemory> = {};
  try { saved = JSON.parse(localStorage.getItem(KEY) ?? "{}") ?? {}; } catch { /* storage blocked or unreadable */ }
  return memory = { seconds: Number(saved.seconds) || 0, asks: Number(saved.asks) || 0, until: Number(saved.until) || 0 };
}

export function remember(m: PromptMemory): void {
  memory = m;
  try { localStorage.setItem(KEY, JSON.stringify(m)); } catch { /* storage blocked */ }
}

export const snooze = () => remember(snoozed(recall(), Date.now()));
