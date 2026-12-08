/** What /ops/stats returns, and how the operations page words it. */

export type OpsDay = {
  day: string;
  turns: number;
  p50_seconds: number | null;
  p90_seconds: number | null;
  server_errors: number;
  failed_turns: number;
  no_credit: number;
  rate_limited: number;
  model_calls: number;
  model_failures: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
};

export type OpsStats = { generated_at: string; days: OpsDay[]; alerts: string[]; prices_set: boolean };

const NONE = "–";

export function seconds(value: number | null): string {
  return value === null ? NONE : `${value.toFixed(1)} s`;
}

/** A day's model cost. Under a cent still shows as a fraction, so a small bill does not read as free. */
export function cost(value: number | null): string {
  if (value === null) return NONE;
  return value > 0 && value < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

export function count(value: number): string {
  return value.toLocaleString("en-US");
}

/** Requests that failed outright plus chat turns that broke after their reply had started. */
export function errors(day: OpsDay): number {
  return day.server_errors + day.failed_turns;
}

/** "Thu 10 Dec" for a YYYY-MM-DD day, which is a UTC day. */
export function dayLabel(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", {
    weekday: "short", day: "numeric", month: "short", timeZone: "UTC",
  });
}

/** The last full day: yesterday when there are two days or more, else the only day there is. */
export function lastFullDay(days: OpsDay[]): OpsDay | null {
  return days.length >= 2 ? days[days.length - 2] : days[days.length - 1] ?? null;
}
