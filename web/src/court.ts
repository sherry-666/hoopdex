/** Half a court in feet, the hoop at (0, 0) and the baseline at the top, so that a shooter's left is on the left. */
type Point = [number, number];
export const BASELINE = -5.25, SIDELINE = 25, DEPTH = 30;   // drawn 35 of the 47 feet to the halfway line
const LANE = 8, FREE_THROW = 13.75, ARC = 23.75, CORNER = 22;
const BREAK = Math.sqrt(ARC ** 2 - CORNER ** 2);            // where the straight line of the corner three meets the arc
const BREAK_DEG = (Math.atan2(BREAK, CORNER) * 180) / Math.PI;
const WING_DEG = 60;                                        // wing and center part on the line from the hoop through the elbow

/** Points of a circle around the hoop, by degrees from the right sideline towards the halfway line. */
const round = (r: number, from: number, to: number): Point[] => {
  const steps = Math.max(1, Math.ceil(Math.abs(to - from) / 3));
  return Array.from({ length: steps + 1 }, (_, i) => {
    const a = ((from + ((to - from) * i) / steps) * Math.PI) / 180;
    return [r * Math.cos(a), r * Math.sin(a)];
  });
};
const outline = (points: Point[]) => "M" + points.map((p) => p.map((v) => +v.toFixed(2)).join(" ")).join("L") + "Z";
const mirror = (points: Point[]): Point[] => points.map(([x, y]) => [-x, y]);
const box = (x0: number, y0: number, x1: number, y1: number): Point[] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
const OUT = SIDELINE + 1, FAR = DEPTH + 1, BACK = BASELINE - 1;     // areas run past the edge of the picture
const spoke = FAR / Math.tan((WING_DEG * Math.PI) / 180);

const mid_r: Point[] = [[0, BACK], [CORNER, BACK], [CORNER, BREAK], [0, 0]];
const mid_rc: Point[] = [[0, 0], ...round(ARC, BREAK_DEG, WING_DEG)];
const arc_rc: Point[] = [[0, 0], [CORNER, BREAK], [OUT, BREAK], [OUT, FAR], [spoke, FAR]];
const corner_r = box(CORNER, BACK, OUT, BREAK);
/** The outlines overlap on purpose: each one covers what is under it, so draw them in this order. */
export const ZONES: { id: string; path: string; at: Point }[] = [
  { id: "arc_lc", path: outline(mirror(arc_rc)), at: [-19.8, 21.6] },
  { id: "arc_c", path: outline([[0, 0], [spoke, FAR], [-spoke, FAR]]), at: [0, 26.9] },
  { id: "arc_rc", path: outline(arc_rc), at: [19.8, 21.6] },
  { id: "corner_l", path: outline(mirror(corner_r)), at: [-23.5, 1.9] },
  { id: "corner_r", path: outline(corner_r), at: [23.5, 1.9] },
  { id: "mid_l", path: outline(mirror(mid_r)), at: [-15, 0.4] },
  { id: "mid_lc", path: outline(mirror(mid_rc)), at: [-13.9, 11.6] },
  { id: "mid_c", path: outline([[0, 0], ...round(ARC, WING_DEG, 180 - WING_DEG)]), at: [0, 18.7] },
  { id: "mid_rc", path: outline(mid_rc), at: [13.9, 11.6] },
  { id: "mid_r", path: outline(mid_r), at: [15, 0.4] },
  { id: "paint", path: outline(box(-LANE, BACK, LANE, FREE_THROW)), at: [0, 8.9] },
  { id: "rim", path: outline([[4, BACK], ...round(4, 0, 180), [-4, BACK]]), at: [0, 2.6] },
];
export const BANDS: { id: string; path: string; at: Point }[] = [
  { id: "three", path: outline(box(-OUT, BACK, OUT, FAR)), at: [0, 26.9] },
  { id: "two", path: outline([[CORNER, BACK], ...round(ARC, BREAK_DEG, 180 - BREAK_DEG), [-CORNER, BACK]]), at: [0, 17] },
  { id: "ft10", path: outline(round(10, 0, 360)), at: [0, 8.1] },
  { id: "ft6", path: outline(round(6, 0, 360)), at: [0, 3] },
];
/** The painted lines, on top of the areas. */
export const LINES = [
  `M${-CORNER} ${BASELINE}V${BREAK.toFixed(2)}A${ARC} ${ARC} 0 0 0 ${CORNER} ${BREAK.toFixed(2)}V${BASELINE}`,
  `M${-LANE} ${BASELINE}V${FREE_THROW}H${LANE}V${BASELINE}`,
  "M-3 -1.25H3", "M-0.75 0a.75 .75 0 1 0 1.5 0a.75 .75 0 1 0 -1.5 0",
];

type Area = { zone: string; made: number; att: number; league: number };
const SHRINK = 25;                    // attempts at the league's percentage added to his, so that a few lucky shots do not paint an area
const STEPS = [0.02, 0.05, 0.09];
const over = (a: Area) => (a.made - a.att * a.league) / (a.att + SHRINK);
/** How hot an area is, from -3 (cold) to 3 (hot): his percentage against the league's there, muted when there are few attempts. */
export const heat = (a: Area) => Math.sign(over(a)) * STEPS.filter((s) => Math.abs(over(a)) >= s).length;
/** The hottest and the coldest area, if any stands out from the league's average. */
export function extremes<T extends Area>(areas: T[]): { hot?: T; cold?: T } {
  const sorted = [...areas].sort((x, y) => over(y) - over(x)), hot = sorted[0], cold = sorted[sorted.length - 1];
  return { hot: hot && heat(hot) > 0 ? hot : undefined, cold: cold && heat(cold) < 0 ? cold : undefined };
}
