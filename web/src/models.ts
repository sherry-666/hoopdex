/** The address of an AI model's page. ballstats/ai_models.py makes the same one. */
export const modelPath = (name: string) => `/ai/${name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")}`;

/** Dollars. Under ten cents, two significant digits: a prediction can cost a twentieth of a cent. */
export function money(x: number): string {
  if (x >= 0.1) return "$" + x.toFixed(2);
  return x > 0 ? "$" + Number(x.toPrecision(2)).toFixed(6).replace(/0+$/, "") : "$0";
}

/** Where a value sits between lo and hi on a log scale, 0 to 1. */
export const logPosition = (x: number, lo: number, hi: number) => Math.log(x / lo) / Math.log(hi / lo);
