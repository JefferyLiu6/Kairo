import type { OpsAccount, OpsInvite, OpsLogEntry, OpsReport, OpsStats, OpsSwitch } from "./lib/ops";
import type { ScheduleData } from "./types";

// Production support: set VITE_API_BASE=/api and proxy through Vercel rewrites.
const _API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

// CSRF token — fetched from /auth/csrf on mount, injected on state-changing requests.
let _csrfToken = "";
export const AUTH_REQUIRED_EVENT = "kairo:auth-required";


const _CSRF_METHODS = ["POST", "PUT", "PATCH", "DELETE"];

/** The address of an API path, for links the browser opens itself instead of fetching. */
export function apiUrl(path: string): string {
  return _API_BASE ? `${_API_BASE}${path}` : path;
}

// ── Failures ──────────────────────────────────────────────────────────────────
// A person is never shown a status number or the server's raw text. Every failed request becomes a
// RequestFailed whose message is a sentence: the one the server wrote for them (a JSON `detail`
// string), or one chosen here. The number is kept on the error for code that has to branch on it,
// and written to the console for whoever is debugging.

/** Said when the server cannot be reached at all, or is restarting behind its proxy. */
export const UNREACHABLE = "Kairo can't be reached right now. Check your connection, or try again in a moment.";
/** Said when a reply stops arriving part way. Some of the message may already have been carried out. */
export const REPLY_CUT_OFF = "The connection dropped before Kairo finished replying. Check what was saved before you send that again.";

/** A request that failed. `message` is fit to show; `status` is 0 when no response came back.
 *  `fromServer` says the sentence is Kairo's own answer, not one chosen here for a bare status. */
export class RequestFailed extends Error {
  readonly status: number;
  readonly fromServer: boolean;
  constructor(message: string, status: number, fromServer = false) {
    super(message);
    this.name = "RequestFailed";
    this.status = status;
    this.fromServer = fromServer;
  }
}

function _sentenceFor(status: number, otherwise: string): string {
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status === 429) return "You're sending requests too quickly. Wait a moment and try again.";
  if (status === 502 || status === 503 || status === 504) return UNREACHABLE;
  if (status >= 500) return "Something went wrong on Kairo's side. Try again.";
  return otherwise;
}

/** The error for a response that was not OK. `otherwise` is what to say when the server gave no
 *  sentence of its own and the status says nothing more useful. */
async function failure(res: Response, otherwise: string): Promise<RequestFailed> {
  const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  const said = typeof body?.detail === "string" ? body.detail.trim() : "";
  console.warn(`Kairo request failed: ${res.status} ${res.url.split("?")[0]}`);
  return new RequestFailed(said || _sentenceFor(res.status, otherwise), res.status, said !== "");
}

/** The words to show for something caught. Only a RequestFailed has words written for a person;
 *  anything else is a fault in this page: it goes to the console and `otherwise` is shown. */
export function whatToSay(err: unknown, otherwise: string): string {
  if (err instanceof RequestFailed) return err.message;
  console.error(err);
  return otherwise;
}

/** fetch, with "no response at all" turned into the same kind of error as a failed response. */
async function _fetch(url: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    console.warn(`Kairo request got no response: ${url.split("?")[0]}`, err);
    throw new RequestFailed(UNREACHABLE, 0);
  }
}

function _send(path: string, init?: RequestInit): Promise<Response> {
  const url = apiUrl(path);
  const merged = new Headers(init?.headers);
  merged.set("X-Timezone", Intl.DateTimeFormat().resolvedOptions().timeZone);
  merged.set("Content-Type", merged.get("Content-Type") ?? "application/json");
  const method = (init?.method ?? "GET").toUpperCase();
  if (_csrfToken && _CSRF_METHODS.includes(method)) {
    merged.set("X-CSRF-Token", _csrfToken);
  }
  return _fetch(url, { ...init, headers: merged, credentials: "include" });
}

async function _isCsrfRejection(res: Response): Promise<boolean> {
  if (res.status !== 403) return false;
  const body = (await res.clone().json().catch(() => null)) as { detail?: string } | null;
  return body?.detail === "Invalid or missing CSRF token";
}

// Never replay a write after a session change: another tab may have signed in
// as a different person. Return to sign-in instead of writing to that account.
async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const method = (init?.method ?? "GET").toUpperCase();
  const preauth = ["/auth/login", "/auth/signup", "/auth/demo", "/auth/invite/look", "/auth/invite/accept", "/auth/verification/request",
    "/auth/verification/confirm", "/auth/password/forgot", "/auth/password/reset", "/auth/reminders/off"].includes(path);
  if (!preauth && _CSRF_METHODS.includes(method) && !_csrfToken) await authCsrf();
  const res = await _send(path, init);
  if (!preauth && (res.status === 401 || await _isCsrfRejection(res))) {
    _csrfToken = "";
    window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
  }
  return res;
}

/** Fire-and-forget ping so a spun-down backend starts waking the moment the page loads. */
export function warmBackend(): void {
  apiFetch("/health").catch(() => {});
}

// ── Auth API ──────────────────────────────────────────────────────────────────

export type AuthUser = {
  id: string;
  email: string;
  displayName: string;
  isDemo: boolean;
  creditsRemaining: number;
  /** Whether the server lists this account as an admin. It decides what is shown; the server decides what is served. */
  isAdmin: boolean;
  isBeta: boolean;
};

function _parseUser(data: {
  id: string;
  email: string;
  display_name: string;
  is_demo?: boolean;
  credits_remaining?: number;
  is_admin?: boolean;
  is_beta?: boolean;
}): AuthUser {
  return {
    id: data.id,
    email: data.email,
    displayName: data.display_name,
    isDemo: data.is_demo ?? false,
    creditsRemaining: data.credits_remaining ?? 0,
    isAdmin: data.is_admin ?? false,
    isBeta: data.is_beta ?? false,
  };
}

export async function authCsrf(): Promise<void> {
  const res = await _fetch(apiUrl("/auth/csrf"), { credentials: "include" });
  if (!res.ok) {
    _csrfToken = "";
    if (res.status === 401) window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
    throw await failure(res, "Could not start a secure session. Reload the page and try again.");
  }
  const data = (await res.json()) as { csrf_token: string };
  _csrfToken = data.csrf_token;
}

export async function authMe(): Promise<AuthUser> {
  const res = await apiFetch("/auth/me");
  if (!res.ok) throw await failure(res, "Could not load your account. Try again.");
  return _parseUser(await res.json());
}

export async function authDemo(): Promise<AuthUser> {
  const res = await apiFetch("/auth/demo", { method: "POST" });
  if (!res.ok) throw await failure(res, "Could not start the demo. Try again.");
  return _parseUser(await res.json());
}

export async function authLogin(email: string, password: string, code = ""): Promise<AuthUser> {
  const res = await apiFetch("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password, code }),
  });
  if (!res.ok) throw await failure(res, "Could not sign you in. Try again.");
  return _parseUser(await res.json());
}

export async function authSignup(
  email: string,
  password: string,
  displayName: string,
): Promise<void> {
  const res = await apiFetch("/auth/signup", {
    method: "POST",
    body: JSON.stringify({ email, password, display_name: displayName }),
  });
  if (!res.ok) throw await failure(res, "Could not create the account. Check your entries and try again.");
}

/** Who an invitation link is for. Fails if the link is used, withdrawn or expired. */
export async function lookAtInvite(token: string): Promise<string> {
  const res = await apiFetch("/auth/invite/look", { method: "POST", body: JSON.stringify({ token }) });
  if (!res.ok) throw await failure(res, "This invitation could not be opened.");
  const body = await res.json().catch(() => ({})) as { email?: string };
  if (!body.email) throw new RequestFailed("This invitation could not be opened.", res.status);
  return body.email;
}

/** Make the invited account and sign it in. */
export async function acceptInvite(token: string, displayName: string, password: string): Promise<AuthUser> {
  const res = await apiFetch("/auth/invite/accept", {
    method: "POST", body: JSON.stringify({ token, display_name: displayName, password }),
  });
  if (!res.ok) throw await failure(res, "Check your entries and try again.");
  return _parseUser(await res.json());
}

export async function authLogout(): Promise<void> {
  const res = await apiFetch("/auth/logout", { method: "POST" });
  if (!res.ok) throw new RequestFailed("Sign out failed. Please try again.", res.status);
  _csrfToken = "";
}

async function accountRequest<T>(path: string, payload?: object): Promise<T> {
  const res = await apiFetch(path, payload === undefined ? undefined : {
    method: "POST", body: JSON.stringify(payload),
  });
  if (!res.ok) throw await failure(res, "Check your entries and try again.");
  return (await res.json().catch(() => ({}))) as T;
}

export function requestAccountEmail(email: string, verification = false) {
  return accountRequest<{ detail: string }>(verification ? "/auth/verification/request" : "/auth/password/forgot", { email });
}

export async function confirmAccountEmail(token: string, password: string, verification = false) {
  const result = await accountRequest<{ detail: string }>(verification ? "/auth/verification/confirm" : "/auth/password/reset", { token, password });
  _csrfToken = "";
  window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
  return result;
}

/** The service's last `days` days and what has gone wrong in the last hour. Admins only. */
export async function fetchOpsStats(days: number): Promise<OpsStats> {
  const res = await apiFetch(`/ops/stats?days=${days}`);
  // On a 403 the server says which it is: not an admin, or an admin without two-step sign-in.
  if (!res.ok) throw await failure(res, res.status === 403 ? "This page is for admins." : "Could not load the figures. Try again.");
  return (await res.json()) as OpsStats;
}

/** What the server tells an admin whose account has no two-step sign-in yet. */
export const ADMIN_NEEDS_MFA = "Turn on two-step sign-in for this account to use the operations pages.";

export const fetchSwitches = () =>
  accountRequest<{ switches: OpsSwitch[] }>("/ops/switches").then((body) => body.switches);
export const setSwitch = (name: string, off: boolean) =>
  accountRequest<OpsSwitch>(`/ops/switches/${encodeURIComponent(name)}`, { off });

/** The account with exactly this email, or null. Sent in the body, so the email is in no address. */
export const findAccount = (email: string) =>
  accountRequest<{ account: OpsAccount | null }>("/ops/accounts/find", { email }).then((body) => body.account);
export const setAccountDisabled = (id: string, disabled: boolean) =>
  accountRequest<{ account: OpsAccount }>(`/ops/accounts/${encodeURIComponent(id)}/${disabled ? "disable" : "enable"}`, {})
    .then((body) => body.account);
/** Delete someone's account for them. Takes its email typed again and the admin's own password and code. */
export const deleteAccountAsAdmin = (id: string, email: string, password: string, code: string) =>
  accountRequest<{ detail: string }>(`/ops/accounts/${encodeURIComponent(id)}/delete`, { email, password, code });

export type InviteResult =
  | { status: "invited"; invite: OpsInvite; link: string; emailed: boolean }
  | { status: "made_beta"; account: OpsAccount };
export const fetchInvites = () =>
  accountRequest<{ invites: OpsInvite[]; days: number; beta_daily: number; standard_daily: number }>("/ops/invites");
/** Invite one address to be a beta tester. An address that has an account is made one on the spot. */
export const createInvite = (email: string) => accountRequest<InviteResult>("/ops/invites", { email });
export const revokeInvite = (id: string) =>
  accountRequest<{ detail: string }>(`/ops/invites/${encodeURIComponent(id)}/revoke`, {});
export const setAccountBeta = (id: string, beta: boolean) =>
  accountRequest<{ account: OpsAccount }>(`/ops/accounts/${encodeURIComponent(id)}/${beta ? "beta" : "standard"}`, {})
    .then((body) => body.account);

export const fetchReports = (resolved: boolean) =>
  accountRequest<{ feedback: OpsReport[]; retention_days: number }>(`/ops/feedback?resolved=${resolved}`);
export const resolveReport = (id: string) =>
  accountRequest<{ detail: string }>(`/ops/feedback/${encodeURIComponent(id)}/resolve`, {});
export const fetchAdminLog = () =>
  accountRequest<{ log: OpsLogEntry[]; retention_days: number }>("/ops/log");

/** Send one reply to the Kairo team as wrong, with the message it answered and an optional note. */
export const reportTurn = (sessionId: string, message: string, reply: string, note: string) =>
  accountRequest<{ id: string }>("/personal-manager/feedback", { session_id: sessionId, message, reply, note });

export type SecurityStatus = { email_verified: boolean; mfa_enabled: boolean; recovery_codes_remaining: number };
export const fetchSecurity = () => accountRequest<SecurityStatus>("/auth/security");
export const setupMfa = (password: string) => accountRequest<{ secret: string; otpauth_uri: string }>("/auth/mfa/setup", { password });
export const updateMfa = (action: "enable" | "disable" | "recovery", password: string, code: string) =>
  accountRequest<{ mfa_enabled: boolean; recovery_codes: string[] }>(`/auth/mfa/${action}`, { password, code });

/** Whether reminder emails are on for the account, and what they would be sent by. */
export type ReminderStatus = {
  on: boolean;
  email: string;          // where they are sent
  timezone: string;       // the zone due times are read in: the one this browser last reported
  daily_limit: number;    // the most reminders one account is sent in 24 hours
  available: boolean;     // false when the server has no way to send mail
  paused: boolean;        // true while the Kairo team has reminder emails stopped for everyone
};
export const fetchReminders = () => accountRequest<ReminderStatus>("/auth/reminders");
/** Turn reminder emails on or off. Turning them on sends one email that says so. */
export const setReminders = (on: boolean) => accountRequest<ReminderStatus>("/auth/reminders", { on });
/** Turn reminder emails off with the token from the link in one of them. Needs no sign-in. */
export const turnOffRemindersFromEmail = (token: string) =>
  accountRequest<{ detail: string }>("/auth/reminders/off", { token });

/** Everything the account holds, as a zip. Asks for the password again, and a code when MFA is on. */
export async function exportAccount(password: string, code: string): Promise<{ blob: Blob; filename: string }> {
  const res = await apiFetch("/auth/account/export", { method: "POST", body: JSON.stringify({ password, code }) });
  if (!res.ok) throw await failure(res, "Check your entries and try again.");
  const named = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  return { blob: await res.blob(), filename: named?.[1] ?? "kairo-export.zip" };
}

/** Delete the account and everything stored for it. The session ends with it. */
export async function deleteAccount(password: string, code: string): Promise<void> {
  await accountRequest<{ detail: string }>("/auth/account/delete", { password, code });
  _csrfToken = "";
}

export type SessionEntry = {
  sessionId: string;
  messageCount: number;
  createdAt?: string;
  title?: string;
};

export type ServerMessage = {
  role: "user" | "assistant";
  content: string;
};

/**
 * Stream a chat message via SSE.
 *
 * Calls onToken for each token chunk (accumulate to build the full reply).
 * Retries once on a failure, sending Last-Event-ID so the backend can
 * replay a completed-but-not-delivered reply without re-running the agent.
 * When the proxy answers for a backend that is restarting it keeps trying for
 * longer (restartRetry). onRetry is called before each retry so the UI can
 * reset the partial message.
 */
/** A random key that names one message, however many times it is sent. */
export function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Sending a chat message again when the proxy answered for a backend that is not up (a deploy or
 *  a changed setting restarts it, which takes about five seconds). The proxy does not resend a
 *  request that has a body, so this is where a message sent during a restart is saved.
 *  `delaysMs` are the waits before each further try. No further try starts once `giveUpAfterMs`
 *  has passed since the message was first sent: the proxy holds each try for up to 30 seconds, so
 *  without that limit a backend that is down for good would keep the person waiting for minutes.
 *  A test shortens both. */
export const restartRetry = { delaysMs: [1000, 2000, 3000, 4000, 5000, 5000, 5000], giveUpAfterMs: 25_000 };

/** A 502, 503 or 504 that Kairo itself did not write: the message never reached it. A 503 with
 *  Kairo's own sentence (chat is paused) is an answer: it gets the one ordinary retry and no more. */
function _backendIsAway(err: unknown): boolean {
  return err instanceof RequestFailed && !err.fromServer && [502, 503, 504].includes(err.status);
}

/** Wait, unless the person presses Stop first. */
function _pause(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const stopped = () => { clearTimeout(timer); reject(new DOMException("Aborted", "AbortError")); };
    const timer = setTimeout(() => { signal?.removeEventListener("abort", stopped); resolve(); }, ms);
    signal?.addEventListener("abort", stopped, { once: true });
  });
}

/** A finished chat turn: the reply, and whether the server said it carried anything out. */
export type ChatTurn = { reply: string; acted: boolean };

export async function streamChat(
  message: string,
  sessionId: string,
  onToken: (token: string) => void,
  signal?: AbortSignal,
  onProgress?: (status: string) => void,
  /** Called before a retry attempt so the UI can clear any partial content. */
  onRetry?: () => void,
): Promise<ChatTurn> {
  const MAX_RETRIES = 1;
  let lastEventId = "";
  // One key per message, sent again on the retry: the server then carries the message out once,
  // and a retry after a dropped connection follows or replays it instead of running it again.
  const idempotencyKey = newIdempotencyKey();

  let retries = 0;          // after a failure of any other kind
  let waits = 0;            // for a backend that is restarting
  const firstSent = Date.now();
  for (let attempt = 0; ; attempt++) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");

    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    };
    if (attempt > 0 && lastEventId) {
      headers["Last-Event-ID"] = lastEventId;
    }

    let caughtError: unknown;
    try {
      const res = await apiFetch("/orchestrator/stream", {
        method: "POST",
        headers,
        body: JSON.stringify({ message, session_id: sessionId }),
        signal,
      });

      if (!res.ok) throw await failure(res, "Kairo could not take that message. Try again.");

      const reader = res.body!.getReader();
      const decoder = new TextDecoder();
      let full = "";
      let acted = false;
      let buf = "";

      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });

          const lines = buf.split("\n");
          buf = lines.pop() ?? "";

          for (const line of lines) {
            if (line.startsWith("id: ")) {
              lastEventId = line.slice(4).trim();
              continue;
            }
            if (!line.startsWith("data: ")) continue;
            const data = line.slice(6);
            if (data === "[DONE]") return { reply: full, acted };
            try {
              const parsed = JSON.parse(data) as { token?: string; progress?: string; outcome?: string };
              if (parsed.outcome === "acted") acted = true;
              if (typeof parsed.progress === "string" && onProgress) {
                onProgress(parsed.progress);
              }
              if (typeof parsed.token === "string") {
                onToken(parsed.token);
                full += parsed.token;
              }
            } catch {
              // skip malformed chunks
            }
          }
        }
        // Stream closed without [DONE] — eligible for retry
        caughtError = new RequestFailed(REPLY_CUT_OFF, 0);
      } finally {
        try { reader.releaseLock(); } catch { /* already released */ }
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") throw err;
      caughtError = err;
    }

    let wait: number;
    const inTime = Date.now() - firstSent < restartRetry.giveUpAfterMs;
    if (_backendIsAway(caughtError) && inTime && waits < restartRetry.delaysMs.length) {
      wait = restartRetry.delaysMs[waits++];
      onProgress?.("reconnecting…");
    } else if (!_backendIsAway(caughtError) && retries < MAX_RETRIES) {
      retries += 1;
      wait = 800;
    } else {
      throw caughtError;
    }
    onRetry?.();
    await _pause(wait, signal);
  }
}

export type PetState = { xp: number; energy: number; bond: number; focusStreak: number };

/** Fetch the persisted Kairo pet state for the current user. */
export async function fetchPmPet(): Promise<PetState | null> {
  try {
    const res = await apiFetch("/personal-manager/pet");
    if (!res.ok) return null;
    return res.json() as Promise<PetState>;
  } catch {
    return null;
  }
}

export type ApprovalStatus = {
  status: "pending" | "executing" | "approved" | "executed" | "rejected" | "failed" | "expired";
  expiresAt: string | null;
};

/** Where an approval stands now (it may have been decided, or expired, since its card was shown). */
export async function fetchApprovalStatus(approvalId: string): Promise<ApprovalStatus | null> {
  try {
    const res = await apiFetch(`/personal-manager/approvals/${encodeURIComponent(approvalId)}`);
    if (!res.ok) return null;
    const body = (await res.json()) as { status?: string; expiresAt?: string | null };
    if (!body.status) return null;
    return { status: body.status as ApprovalStatus["status"], expiresAt: body.expiresAt ?? null };
  } catch {
    return null;
  }
}

/** Persist the Kairo pet state for the current user. */
export async function savePmPet(state: PetState): Promise<void> {
  await apiFetch("/personal-manager/pet", {
    method: "PUT",
    body: JSON.stringify(state),
  });
}

export type PmTask = {
  id: string;
  title: string;
  /** YYYY-MM-DD, when the task has a deadline. */
  due: string | null;
};

/** The user's open tasks. Throws on failure so callers can tell "none" from "couldn't load". */
export async function fetchPmTasks(): Promise<PmTask[]> {
  const res = await apiFetch("/personal-manager/tasks");
  if (!res.ok) throw await failure(res, "Could not load your tasks. Try again.");
  const data = (await res.json()) as { tasks: PmTask[] };
  return data.tasks ?? [];
}

export type PmMemory = {
  /** Every fact in the user's profile, in stored order. */
  facts: string[];
  /** How many sensitive facts are kept as private notes. Their text is never sent. */
  privateNotes: number;
  /** What the user asked Kairo to remember, newest first, and whether it is still stored word for word. */
  asked: Array<{ text: string; at: string; kept: boolean }>;
};

/** What Kairo remembers about the user. Throws on failure so callers can tell "nothing" from "couldn't load". */
export async function fetchPmMemory(): Promise<PmMemory> {
  const res = await apiFetch("/personal-manager/memory");
  if (!res.ok) throw await failure(res, "Could not load what Kairo remembers. Try again.");
  return (await res.json()) as PmMemory;
}

/** Delete a PM session (thread) by ID. */
export async function deleteSession(sessionId: string): Promise<boolean> {
  const res = await apiFetch(`/personal-manager/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
  return res.ok;
}

/** Fetch list of all PM sessions (threads). */
export async function fetchSessions(): Promise<SessionEntry[]> {
  const res = await apiFetch("/personal-manager/sessions");
  if (!res.ok) return [];
  const data = (await res.json()) as { sessions: Array<{ sessionId: string; title: string | null; lastActiveAt: string }> };
  return (data.sessions ?? []).map((s) => ({
    sessionId: s.sessionId,
    // PM threads don't count messages; use 1 so HistoryPanel's messageCount>0 filter passes.
    messageCount: 1,
    createdAt: s.lastActiveAt,
    title: s.title ?? undefined,
  }));
}

/** Fetch the human/assistant message transcript for a PM thread from its LangGraph checkpoint. */
export async function fetchSession(sessionId: string): Promise<ServerMessage[]> {
  try {
    const res = await apiFetch(`/personal-manager/sessions/${sessionId}/messages`);
    if (!res.ok) return [];
    const data = (await res.json()) as { messages: ServerMessage[] };
    return data.messages ?? [];
  } catch {
    return [];
  }
}

/** Load the Kairo schedule for the chat session (server applies `pm-` prefix). */
export async function fetchPmSchedule(sessionId: string): Promise<ScheduleData> {
  const res = await apiFetch(
    `/personal-manager/schedule/${encodeURIComponent(sessionId)}`,
  );
  if (!res.ok) throw await failure(res, "Could not load your schedule. Try again.");
  const data = (await res.json()) as ScheduleData;
  if (data && Array.isArray(data.entries) && typeof data.version === "number") {
    return data;
  }
  return { version: 1, entries: [] };
}

/** Persist schedule for this Kairo session. */
export async function savePmSchedule(sessionId: string, schedule: ScheduleData): Promise<void> {
  const res = await apiFetch(`/personal-manager/schedule/${encodeURIComponent(sessionId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(schedule),
  });
  if (!res.ok) throw await failure(res, "Could not save your schedule. Try again.");
}

export type UpcomingEvent = {
  id: string;
  title: string;
  date: string;
  start: string;
  end: string;
  notes: string;
};

/** Fetch events in the next `days` days for this session. */
export async function fetchUpcomingEvents(
  sessionId: string,
  days = 1,
): Promise<UpcomingEvent[]> {
  const res = await apiFetch(
    `/personal-manager/upcoming?sessionId=${encodeURIComponent(sessionId)}&days=${days}`,
  );
  if (!res.ok) return [];
  const data = (await res.json()) as { events: UpcomingEvent[] };
  return data.events ?? [];
}

export type GoogleCalendarAccount = {
  id: string;
  sessionId: string;
  provider: "google";
  accountEmail: string;
  calendarId: string;
  scopes: string[];
  syncTokenPresent: boolean;
  status: string;
  lastSyncAt?: string | null;
  nextSyncAfter?: string | null;
  syncStatus?: string;
  lastSyncError?: string;
  lastSyncErrorAt?: string | null;
  createdAt: string;
  updatedAt: string;
};

export type GoogleCalendarEvent = {
  id: string;
  accountId: string;
  provider: "google";
  providerEventId: string;
  title: string;
  startAt: string;
  endAt: string;
  timezone: string;
  status: string;
  notes: string;
  location: string;
  updatedAt: string;
};

export type GoogleCalendarSyncResult = {
  accountId: string;
  provider: "google";
  synced: number;
  fullSync: boolean;
};

export async function fetchGoogleCalendarAccounts(
  sessionId: string,
): Promise<GoogleCalendarAccount[]> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/accounts?sessionId=${encodeURIComponent(sessionId)}`,
  );
  if (!res.ok) return [];
  const data = (await res.json()) as { accounts: GoogleCalendarAccount[] };
  return data.accounts ?? [];
}

export async function fetchGoogleCalendarEvents(
  sessionId: string,
  start?: string,
  end?: string,
): Promise<GoogleCalendarEvent[]> {
  const params = new URLSearchParams({ sessionId, limit: "500" });
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  const res = await apiFetch(`/personal-manager/google-calendar/events?${params.toString()}`);
  if (!res.ok) return [];
  const data = (await res.json()) as { events: GoogleCalendarEvent[] };
  return data.events ?? [];
}

export async function syncGoogleCalendar(
  sessionId: string,
): Promise<GoogleCalendarSyncResult[]> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/sync?sessionId=${encodeURIComponent(sessionId)}`,
    { method: "POST" },
  );
  if (!res.ok) throw await failure(res, "Could not sync Google Calendar. Try again.");
  const data = (await res.json()) as { sync: GoogleCalendarSyncResult[] };
  return data.sync ?? [];
}

export async function autoSyncGoogleCalendar(
  sessionId: string,
  staleSeconds = 60,
): Promise<GoogleCalendarSyncResult[]> {
  const params = new URLSearchParams({
    sessionId,
    staleSeconds: String(staleSeconds),
  });
  const res = await apiFetch(`/personal-manager/google-calendar/auto-sync?${params.toString()}`, {
    method: "POST",
  });
  if (!res.ok) throw await failure(res, "Could not sync Google Calendar. Try again.");
  const data = (await res.json()) as { sync: GoogleCalendarSyncResult[] };
  return data.sync ?? [];
}

export type GoogleCalendarEventWrite = {
  title: string;
  date: string;
  start: string;
  end: string;
  notes?: string;
  location?: string;
};

export async function createGoogleCalendarEvent(
  sessionId: string,
  event: GoogleCalendarEventWrite,
): Promise<GoogleCalendarEvent> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/events?sessionId=${encodeURIComponent(sessionId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
    },
  );
  if (!res.ok) throw await failure(res, "Could not add the event to Google Calendar. Try again.");
  const data = (await res.json()) as { event: GoogleCalendarEvent };
  return data.event;
}

export async function updateGoogleCalendarEvent(
  sessionId: string,
  providerEventId: string,
  event: Partial<GoogleCalendarEventWrite>,
): Promise<GoogleCalendarEvent> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/events/${encodeURIComponent(providerEventId)}?sessionId=${encodeURIComponent(sessionId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(event),
    },
  );
  if (!res.ok) throw await failure(res, "Could not change the event in Google Calendar. Try again.");
  const data = (await res.json()) as { event: GoogleCalendarEvent };
  return data.event;
}

export async function deleteGoogleCalendarEvent(
  sessionId: string,
  providerEventId: string,
): Promise<void> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/events/${encodeURIComponent(providerEventId)}?sessionId=${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
  if (!res.ok) throw await failure(res, "Could not delete the event from Google Calendar. Try again.");
}

export async function disconnectGoogleCalendarAccount(
  sessionId: string,
  accountId: string,
): Promise<void> {
  const res = await apiFetch(
    `/personal-manager/google-calendar/accounts/${encodeURIComponent(accountId)}?sessionId=${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
  if (!res.ok) throw await failure(res, "Could not disconnect Google Calendar. Try again.");
}

export type TurnIntent = {
  intent: string;
  confidence: number;
  source: string;
  missing: string[];
};

export type FieldCompletionCandidate = {
  id?: string;
  label?: string;
  score?: number;
  candidate_confidence?: number;
  source?: string;
  reason?: string;
  signals?: Record<string, unknown>;
  scope?: Record<string, unknown>;
};

export type TurnDecision = {
  id: string;
  sessionId: string;
  createdAt: string;
  durationMs: number;
  messagePreview: string;
  workingMemory: {
    mode: string | null;
    source: string | null;
    stale: boolean;
    outcome: string;
  };
  intentTrace: {
    tasks: TurnIntent[];
    planConfidence: number;
    extractionSource: string;
  };
  routing: {
    mode: string;
    reason: string;
  };
  blocker: {
    type: string | null;
    missing: string[];
    fcCandidates: FieldCompletionCandidate[];
  };
  memoryIO: {
    read: string[];
    written: string[];
  };
  replyPreview: string;
  wmAfter: string;
};

export type AuditEvent = {
  id: string;
  sessionId: string;
  eventType: string;
  intent: string | null;
  actionType: string | null;
  payloadSummary: string | null;
  resultSummary: string | null;
  approvalId: string | null;
  createdAt: string;
};

/** Fetch per-turn decision trace (intent, working memory, routing, reply) for a PM session. */
export async function fetchPmDecisions(
  sessionId: string,
  limit = 20,
): Promise<TurnDecision[]> {
  const params = new URLSearchParams({ sessionId, limit: String(limit) });
  const res = await apiFetch(`/personal-manager/decisions?${params.toString()}`);
  if (!res.ok) return [];
  const data = (await res.json()) as { decisions: TurnDecision[] };
  return data.decisions ?? [];
}

/** Seed a fresh demo session with default calendar/todos/habits data. */
export async function seedDemoSession(sessionId: string): Promise<void> {
  try {
    await apiFetch("/demo/seed", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sessionId }),
    });
  } catch {}
}

/** Fetch PM mutation/audit events for a session. */
export async function fetchPmAuditEvents(
  sessionId: string,
  limit = 50,
): Promise<AuditEvent[]> {
  const params = new URLSearchParams({ sessionId, limit: String(limit) });
  const res = await apiFetch(`/personal-manager/audit?${params.toString()}`);
  if (!res.ok) return [];
  const data = (await res.json()) as { events: AuditEvent[] };
  return data.events ?? [];
}
