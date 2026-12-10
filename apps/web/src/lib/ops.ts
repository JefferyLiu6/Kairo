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

export type OpsStats = {
  generated_at: string; days: OpsDay[]; alerts: string[]; prices_set: boolean;
  off: string[];            // the switches an admin has turned off
  open_reports: number;     // turns users reported that nobody has resolved
};

/** A part of the service an admin can turn off, and what a user is told while it is off. */
export type OpsSwitch = {
  name: string; off: boolean; changed_at: string | null; changed_by: string | null; message: string;
};

/** An account as the operator sees it: how it stands, and nothing it stored. */
export type OpsAccount = {
  id: string; email: string; display_name: string; created_at: string; is_demo: boolean;
  disabled_at: string | null; credits_remaining: number; last_seen_at: string | null; threads: number;
  email_verified: boolean; mfa_enabled: boolean; is_admin: boolean;
  is_beta: boolean;         // a beta tester, with the larger daily allowance
};

/** An invitation an admin sent that has not been accepted, withdrawn or expired. */
export type OpsInvite = { id: string; email: string; created_at: string; expires_at: string; created_by: string };

/** A reply a user reported as wrong, with the `session` value its thread's traces carry. */
export type OpsReport = {
  id: string; at: string; user_id: string; session_id: string; message: string; reply: string; note: string;
  trace_session: string; resolved_at: string | null; resolved_by: string | null;
};

export type OpsLogEntry = { at: string; admin_email: string; action: string; target: string; detail: string };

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

const SWITCH_TITLES: Record<string, string> = {
  signups: "New accounts", demo: "Demo", chat: "Chat", reminders: "Reminder emails",
};

export function switchTitle(name: string): string {
  return SWITCH_TITLES[name] ?? name;
}

/** "10 Dec 2026, 04:07 UTC" for a stored time, which is UTC. */
export function when(iso: string | null): string {
  if (!iso) return NONE;
  const at = new Date(iso);
  const day = at.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
  return `${day}, ${time} UTC`;
}

const ACTIONS: Record<string, string> = {
  "stats.view": "Read the figures",
  "account.lookup": "Looked up an account",
  "account.disable": "Disabled an account",
  "account.enable": "Enabled an account",
  "account.delete": "Deleted an account",
  "account.beta": "Made an account a beta tester",
  "account.standard": "Made an account an ordinary one",
  "invite.create": "Sent an invitation",
  "invite.revoke": "Withdrew an invitation",
  "switch.off": "Turned off",
  "switch.on": "Turned back on",
  "feedback.view": "Read the reported replies",
  "feedback.resolve": "Resolved a report",
};

/** What an admin did, in words. An account is named by its id: the log never holds its email. */
export function logLine(entry: OpsLogEntry): string {
  const action = ACTIONS[entry.action] ?? entry.action;
  const target = entry.action.startsWith("switch.") ? switchTitle(entry.target).toLowerCase() : entry.target;
  return [action, target, entry.detail && `(${entry.detail})`].filter(Boolean).join(" ");
}
