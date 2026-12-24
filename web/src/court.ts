/** Half a court in feet, the hoop at (0, 0) and the baseline at the top, so that a shooter's left is on the left. */
type Point = [number, number];
type Shape = { id: string; path: string; at: Point };        // `at` is where its number stands
export const BASELINE = -5.25, SIDELINE = 25, DEPTH = 30;    // drawn 35 of the 47 feet to the halfway line
const RIM = 4, LANE = 8, FREE_THROW = 13.75, CORNER = 22, ARC = 23.75;
const BREAK = Math.sqrt(ARC ** 2 - CORNER ** 2);             // where the straight line of the corner three meets the arc
// Two lines from the hoop part baseline, wing and center: through that break and through the elbow (as in shot_zones.py).
const LOW = Math.atan2(BREAK, CORNER), HIGH = Math.atan2(FREE_THROW, LANE);
const OUT = SIDELINE + 1, FAR = DEPTH + 1, BACK = BASELINE - 1;   // areas run past the edge of the picture

/** Points of a circle around the hoop, from one angle to another: 0 is the right sideline, a quarter turn the halfway line. */
const round = (r: number, from: number, to: number): Point[] => {
  const steps = Math.ceil(Math.abs(to - from) / 0.05);
  return Array.from({ length: steps + 1 }, (_, i) => {
    const a = from + ((to - from) * i) / steps;
    return [r * Math.cos(a), r * Math.sin(a)];
  });
};
const outline = (points: Point[]) => "M" + points.map((p) => p.map((v) => +v.toFixed(2)).join(" ")).join("L") + "Z";
const mirror = (points: Point[]): Point[] => points.map(([x, y]) => [-x, y]);
const low: Point = [LANE, LANE * Math.tan(LOW)], elbow: Point = [LANE, FREE_THROW], spoke = FAR / Math.tan(HIGH);
const top = round(ARC, HIGH, Math.PI - HIGH), wing = round(ARC, LOW, HIGH);
/** An area on his right and its mirror image on his left. */
const pair = (left: string, right: string, points: Point[], [x, y]: Point): Shape[] =>
  [{ id: left, path: outline(mirror(points)), at: [-x, y] }, { id: right, path: outline(points), at: [x, y] }];

/** The areas his shots are counted in (ballstats/shot_zones.py). */
export const ZONES: Shape[] = [
  { id: "rim", path: outline([[RIM, BACK], ...round(RIM, 0, Math.PI), [-RIM, BACK]]), at: [0, 2.6] },
  { id: "paint", path: outline([[LANE, BACK], elbow, ...mirror([elbow, [LANE, BACK], [RIM, BACK]]), ...round(RIM, Math.PI, 0), [RIM, BACK]]), at: [0, 8.9] },
  ...pair("mid_l", "mid_r", [[LANE, BACK], [CORNER, BACK], [CORNER, BREAK], low], [15, 0.4]),
  ...pair("mid_lc", "mid_rc", [low, ...wing, elbow], [13.9, 11.6]),
  { id: "mid_c", path: outline([elbow, ...top, ...mirror([elbow])]), at: [0, 18.7] },
  ...pair("corner_l", "corner_r", [[CORNER, BACK], [OUT, BACK], [OUT, BREAK], [CORNER, BREAK]], [23.5, 1.9]),
  ...pair("arc_lc", "arc_rc", [...wing, [spoke, FAR], [OUT, FAR], [OUT, BREAK]], [19.8, 21.6]),
  { id: "arc_c", path: outline([...top, [-spoke, FAR], [spoke, FAR]]), at: [0, 26.9] },
];
const inside = outline([[CORNER, BACK], ...round(ARC, LOW, Math.PI - LOW), [-CORNER, BACK]]);
const circle = (r: number) => outline(round(r, 0, 2 * Math.PI));
/** Defended shots by distance. A path with two outlines is the ring between them (fill-rule evenodd). */
export const BANDS: Shape[] = [
  { id: "ft6", path: circle(6), at: [0, 3] },
  { id: "ft10", path: circle(10) + circle(6), at: [0, 8.1] },
  { id: "two", path: inside + circle(10), at: [0, 17] },
  { id: "three", path: outline([[OUT, BACK], [OUT, FAR], [-OUT, FAR], [-OUT, BACK]]) + inside, at: [0, 26.9] },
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
/** The hottest and the coldest area with ten attempts or more, if any stands out from the league's average. */
export function extremes<T extends Area>(areas: T[]): { hot?: T; cold?: T } {
  const sorted = areas.filter((a) => a.att >= 10).sort((x, y) => over(y) - over(x)), hot = sorted[0], cold = sorted[sorted.length - 1];
  return { hot: hot && heat(hot) > 0 ? hot : undefined, cold: cold && heat(cold) < 0 ? cold : undefined };
}
