export type GameTab = "review" | "analysis" | "form" | "teams" | "ai";

/** The tabs a game page has: the review once there is one, and nothing that needs a prediction without one. */
export function gameTabs(hasPrediction: boolean, hasReview: boolean): GameTab[] {
  return [...(hasReview ? ["review" as const] : []), ...(hasPrediction ? ["analysis" as const] : []), "form", "teams",
    ...(hasPrediction ? ["ai" as const] : [])];
}

/** The tab to show for ?tab=: the first one when it is missing, unknown or not there for this game. */
export function openTab(asked: string | null, tabs: GameTab[]): GameTab {
  return tabs.find((t) => t === asked) ?? tabs[0];
}
