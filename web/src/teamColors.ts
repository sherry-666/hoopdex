// Each team's color for a banner and a second one for when the opponent's is too close. White text reads on all of them.
const COLORS: Record<string, [string, string]> = {
  ATL: ["#c8232c", "#5a6b12"], BOS: ["#00793a", "#8a6a2f"], BKN: ["#33363b", "#4a6296"], CHA: ["#00788c", "#4a2a8a"],
  CHI: ["#b8102f", "#33363b"], CLE: ["#7a1138", "#8f6a1c"], DAL: ["#0a56b8", "#5b6b7a"], DEN: ["#17406e", "#a06500"],
  DET: ["#1d4fc4", "#b8102f"], GSW: ["#1d4b9c", "#946a00"], HOU: ["#c4122f", "#4a4f57"], IND: ["#0c2f66", "#946a00"],
  LAC: ["#1c4390", "#b8203a"], LAL: ["#6a2fa5", "#946a00"], MEM: ["#4a6296", "#1c2b45"], MIA: ["#98002e", "#b84d00"],
  MIL: ["#0f5227", "#7d6a45"], MIN: ["#1b3a63", "#3d7a1e"], NOP: ["#1a3258", "#8a6a2f"], NYK: ["#0f5fae", "#bb4a00"],
  OKC: ["#0072b0", "#bb4a00"], ORL: ["#0068b0", "#33363b"], PHI: ["#0f5cb5", "#c4122f"], PHX: ["#b84a00", "#4a2a7a"],
  POR: ["#b52b2b", "#33363b"], SAC: ["#5a2d81", "#8a6a2f"], SAS: ["#3a3f45", "#8a5a6a"], TOR: ["#b8102f", "#4a2a7a"],
  UTA: ["#0f2f5e", "#946a00"], WAS: ["#14305c", "#c4122f"],
};
const OTHER: [string, string] = ["#1d4fc4", "#b8102f"];
const TOO_CLOSE = 90;

const rgb = (c: string) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
export const colorGap = (a: string, b: string) => Math.hypot(...rgb(a).map((v, i) => v - rgb(b)[i]));

/** The two teams' colors for one game: their own, unless those look alike; then the home team wears its second one. */
export function gameColors(away: string, home: string): [string, string] {
  const [a, a2] = COLORS[away] ?? OTHER, [h, h2] = COLORS[home] ?? [OTHER[1], OTHER[0]];
  const options: [string, string][] = [[a, h], [a, h2], [a2, h], [a2, h2]];
  return options.find(([x, y]) => colorGap(x, y) >= TOO_CLOSE) ?? options[1];
}
