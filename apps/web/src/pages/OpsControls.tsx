import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  createInvite, deleteAccountAsAdmin, fetchAdminLog, fetchInvites, fetchReports, fetchSwitches, findAccount,
  resolveReport, revokeInvite, setAccountBeta, setAccountDisabled, setSwitch,
} from "../api";
import {
  logLine, switchTitle, when, type OpsAccount, type OpsInvite, type OpsLogEntry, type OpsReport, type OpsSwitch,
} from "../lib/ops";

function message(err: unknown): string {
  return err instanceof Error ? err.message : "Please try again.";
}

/** Turn new accounts, the demo or chat off without a deploy, and back on. */
export function Switches({ onChanged }: { onChanged: () => void }) {
  const [switches, setSwitches] = useState<OpsSwitch[] | null>(null);
  const [busy, setBusy] = useState("");
  const [asking, setAsking] = useState("");     // the switch being asked about before it is turned off
  const [error, setError] = useState("");

  useEffect(() => {
    fetchSwitches().then(setSwitches).catch((err) => setError(message(err)));
  }, []);

  async function flip(target: OpsSwitch) {
    if (busy) return;
    setBusy(target.name); setError(""); setAsking("");
    try {
      const changed = await setSwitch(target.name, !target.off);
      setSwitches((all) => (all ?? []).map((one) => (one.name === changed.name ? changed : one)));
      onChanged();
    } catch (err) { setError(message(err)); }
    finally { setBusy(""); }
  }

  return <section className="ops-section" aria-labelledby="ops-switches">
    <h2 className="ops-heading" id="ops-switches">Emergency switches</h2>
    <p className="ops-note">A switch takes effect on the next request. Nothing anyone has stored is touched.</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <ul className="ops-list">{(switches ?? []).map((one) => (
      <li key={one.name} className="ops-row">
        <div>
          <strong>{switchTitle(one.name)}</strong>{" "}
          <span className={one.off ? "ops-state ops-state-off" : "ops-state"}>{one.off ? "Off" : "On"}</span>
          <p className="ops-note">{one.off
            ? `People are told: “${one.message}” Turned off ${when(one.changed_at)} by ${one.changed_by}.`
            : `While off, people are told: “${one.message}”`}</p>
        </div>
        {asking === one.name
          ? <div className="ops-actions">
              <button type="button" className="ops-btn ops-btn-danger" disabled={busy !== ""}
                onClick={() => void flip(one)}>Turn off for everyone</button>
              <button type="button" className="ops-btn" onClick={() => setAsking("")}>Cancel</button>
            </div>
          : <button type="button" className={one.off ? "ops-btn" : "ops-btn ops-btn-danger"} disabled={busy !== ""}
              onClick={() => (one.off ? void flip(one) : setAsking(one.name))}>
              {busy === one.name ? "Saving…" : one.off ? "Turn back on" : "Turn off…"}</button>}
      </li>
    ))}</ul>
  </section>;
}

/** Invite someone to be a beta tester: a link that makes their account, already verified. */
export function Invites({ onChanged }: { onChanged: () => void }) {
  const [email, setEmail] = useState("");
  const [invites, setInvites] = useState<OpsInvite[] | null>(null);
  const [terms, setTerms] = useState({ days: 0, beta: 0, standard: 0 });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [link, setLink] = useState("");

  const load = useCallback(() => {
    fetchInvites()
      .then((body) => {
        setInvites(body.invites);
        setTerms({ days: body.days, beta: body.beta_daily, standard: body.standard_daily });
      })
      .catch((err) => setError(message(err)));
  }, []);
  useEffect(load, [load]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNote(""); setLink("");
    try { await action(); load(); onChanged(); }
    catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  function send(event: FormEvent) {
    event.preventDefault();
    const asked = email.trim();
    void run(async () => {
      const result = await createInvite(asked);
      if (result.status === "made_beta") {
        setNote(`${result.account.email} already had an account. It is now a beta tester.`);
      } else {
        setLink(result.link);
        setNote(result.emailed
          ? `Invitation emailed to ${result.invite.email}. You can also send them this link yourself:`
          : `The invitation could not be emailed. Send ${result.invite.email} this link yourself:`);
      }
      setEmail("");
    });
  }

  return <section className="ops-section" aria-labelledby="ops-invites">
    <h2 className="ops-heading" id="ops-invites">Invite a beta tester</h2>
    <p className="ops-note">The link makes an account with the address you type and no other, already verified, so
      they choose a name and a password and are in.{terms.beta > 0 && ` A beta tester gets ${terms.beta} messages
      a day; an ordinary account gets ${terms.standard}.`}{terms.days > 0 && ` A link works once and expires
      after ${terms.days} days.`}</p>
    <form className="ops-find" onSubmit={send}>
      <label className="sr-only" htmlFor="ops-invite-email">Email to invite</label>
      <input id="ops-invite-email" type="email" required maxLength={254} placeholder="tester@example.com"
        autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} disabled={busy} />
      <button className="ops-btn" disabled={busy || !email.trim()}>{busy ? "Working…" : "Invite"}</button>
    </form>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {note && <p className="auth-confirm" role="status">{note}</p>}
    {link && <input className="ops-link" readOnly value={link} aria-label="Invitation link"
      onFocus={(e) => e.target.select()} />}
    {invites && invites.length > 0 && <ul className="ops-list">{invites.map((one) => (
      <li key={one.id} className="ops-row">
        <div><strong>{one.email}</strong>
          <p className="ops-note">Invited {when(one.created_at)} by {one.created_by}. Expires {when(one.expires_at)}.</p>
        </div>
        <button type="button" className="ops-btn" disabled={busy}
          onClick={() => void run(async () => { await revokeInvite(one.id); setNote(`The invitation to ${one.email} was withdrawn.`); })}>
          Withdraw</button>
      </li>
    ))}</ul>}
  </section>;
}

/** Find one account by its exact email, then disable it, enable it or delete it. */
export function Accounts({ onChanged }: { onChanged: () => void }) {
  const [email, setEmail] = useState("");
  const [account, setAccount] = useState<OpsAccount | null>(null);
  const [searched, setSearched] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [disabling, setDisabling] = useState(false);     // asked about before an account is disabled
  const [typedEmail, setTypedEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(""); setNote("");
    try { await action(); onChanged(); }
    catch (err) { setError(message(err)); }
    finally { setBusy(false); }
  }

  function closeDelete() {
    setDeleting(false); setDisabling(false); setTypedEmail(""); setPassword(""); setCode("");
  }

  function find(event: FormEvent) {
    event.preventDefault();
    closeDelete();
    void run(async () => {
      const asked = email.trim();
      setAccount(await findAccount(asked));
      setSearched(asked);
    });
  }

  function toggle(target: OpsAccount) {
    const disable = !target.disabled_at;
    setDisabling(false);
    void run(async () => {
      setAccount(await setAccountDisabled(target.id, disable));
      setNote(disable ? "Disabled, and signed out everywhere. They will get an email about it." : "Enabled again. They will get an email about it.");
    });
  }

  function remove(target: OpsAccount) {
    void run(async () => {
      await deleteAccountAsAdmin(target.id, typedEmail.trim(), password, code.trim());
      closeDelete(); setAccount(null); setSearched("");
      setNote(`${target.email} and everything stored for it were deleted. They will get an email about it.`);
    });
  }

  const matches = account !== null && typedEmail.trim().toLowerCase() === account.email;

  return <section className="ops-section" aria-labelledby="ops-accounts">
    <h2 className="ops-heading" id="ops-accounts">Accounts</h2>
    <p className="ops-note">Find an account by its exact email. You see how it stands, never what it stored.
      Each look-up is written to the record below.</p>
    <form className="ops-find" onSubmit={find}>
      <label className="sr-only" htmlFor="ops-find-email">Account email</label>
      <input id="ops-find-email" type="email" required maxLength={254} placeholder="person@example.com"
        autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} disabled={busy} />
      <button className="ops-btn" disabled={busy || !email.trim()}>{busy ? "Working…" : "Find"}</button>
    </form>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {note && <p className="auth-confirm" role="status">{note}</p>}
    {searched && !account && !error && <p role="status" className="ops-note">No account has the email {searched}.</p>}
    {account && <div className="ops-account">
      <dl className="ops-facts">
        <div><dt>Email</dt><dd>{account.email}</dd></div>
        <div><dt>Name</dt><dd>{account.display_name}</dd></div>
        <div><dt>Status</dt><dd className={account.disabled_at ? "ops-bad" : undefined}>
          {account.disabled_at ? `Disabled ${when(account.disabled_at)}` : account.is_demo ? "Demo account" : "Active"}</dd></div>
        <div><dt>Created</dt><dd>{when(account.created_at)}</dd></div>
        <div><dt>Last seen</dt><dd>{account.last_seen_at ? when(account.last_seen_at) : "Signed out everywhere"}</dd></div>
        <div><dt>Email verified</dt><dd>{account.email_verified ? "Yes" : "No"}</dd></div>
        <div><dt>Two-step sign-in</dt><dd>{account.mfa_enabled ? "On" : "Off"}</dd></div>
        <div><dt>Messages left today</dt><dd>{account.credits_remaining}</dd></div>
        <div><dt>Beta tester</dt><dd>{account.is_beta ? "Yes" : "No"}</dd></div>
        <div><dt>Chat threads</dt><dd>{account.threads}</dd></div>
        <div><dt>Account id</dt><dd><code>{account.id}</code></dd></div>
      </dl>
      {account.is_admin
        ? <p className="ops-note">This is an admin account. Take it out of ADMIN_EMAILS before disabling or deleting it.</p>
        : deleting
          ? <div className="auth-form ops-delete">
              <p><strong>This cannot be undone.</strong> The account, its schedule, tasks, habits, journal, notes, chat
                history, what Kairo remembers and what it reported are deleted, and its access to a connected calendar
                is ended. Do this only when the account's owner asked for it.</p>
              <label>Type {account.email} to confirm<input autoComplete="off" value={typedEmail}
                onChange={(e) => setTypedEmail(e.target.value)} disabled={busy} /></label>
              <label>Your own password<input type="password" autoComplete="current-password" maxLength={1024}
                value={password} onChange={(e) => setPassword(e.target.value)} disabled={busy} /></label>
              <label>Your authenticator or recovery code<input autoComplete="one-time-code" maxLength={64}
                value={code} onChange={(e) => setCode(e.target.value)} disabled={busy} /></label>
              <button type="button" className="auth-danger" disabled={busy || !matches || !password || !code.trim()}
                onClick={() => remove(account)}>{busy ? "Deleting…" : "Delete this account permanently"}</button>
              <button type="button" className="auth-quiet" disabled={busy} onClick={closeDelete}>Cancel</button>
            </div>
          : disabling
            ? <div className="ops-actions">
                <p className="ops-note">They are signed out everywhere and cannot sign in until you enable the
                  account again. Nothing they stored is changed.</p>
                <button type="button" className="ops-btn ops-btn-danger" disabled={busy}
                  onClick={() => toggle(account)}>Disable {account.email}</button>
                <button type="button" className="ops-btn" disabled={busy} onClick={() => setDisabling(false)}>Cancel</button>
              </div>
            : <div className="ops-actions">
                <button type="button" className="ops-btn" disabled={busy}
                  onClick={() => (account.disabled_at ? toggle(account) : setDisabling(true))}>
                  {account.disabled_at ? "Enable account" : "Disable account…"}</button>
                {!account.is_demo && <button type="button" className="ops-btn" disabled={busy}
                  onClick={() => void run(async () => {
                    const changed = await setAccountBeta(account.id, !account.is_beta);
                    setAccount(changed);
                    setNote(changed.is_beta ? "Now a beta tester, with the larger daily allowance."
                      : "An ordinary account again.");
                  })}>{account.is_beta ? "Make an ordinary account" : "Make a beta tester"}</button>}
                <button type="button" className="ops-btn ops-btn-danger" disabled={busy}
                  onClick={() => { setDeleting(true); setNote(""); setError(""); }}>Delete account…</button>
              </div>}
    </div>}
  </section>;
}

/** Replies users reported as wrong: what they said, what Kairo answered, and where its trace is. */
export function Reports({ onChanged }: { onChanged: () => void }) {
  const [resolved, setResolved] = useState(false);
  const [reports, setReports] = useState<OpsReport[] | null>(null);
  const [days, setDays] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback((showResolved: boolean) => {
    setError("");
    fetchReports(showResolved)
      .then((body) => { setReports(body.feedback); setDays(body.retention_days); })
      .catch((err) => setError(message(err)));
  }, []);
  useEffect(() => load(resolved), [load, resolved]);

  async function resolve(id: string) {
    if (busy) return;
    setBusy(id); setError("");
    try {
      await resolveReport(id);
      setReports((all) => (all ?? []).filter((one) => one.id !== id));
      onChanged();
    } catch (err) { setError(message(err)); }
    finally { setBusy(""); }
  }

  return <section className="ops-section" aria-labelledby="ops-reports">
    <h2 className="ops-heading" id="ops-reports">Reported replies</h2>
    <p className="ops-note">Sent by a user who pressed “Report this reply” and was told what it sends. To see the
      whole turn, search LangSmith for traces whose <code>session</code> metadata is the value shown, around the
      time shown.{days > 0 && ` A report is deleted after ${days} days.`}</p>
    <div className="ops-range" role="group" aria-label="Reports shown">
      <button type="button" className="ops-range-btn" aria-pressed={!resolved} onClick={() => setResolved(false)}>Open</button>
      <button type="button" className="ops-range-btn" aria-pressed={resolved} onClick={() => setResolved(true)}>Resolved</button>
    </div>
    {error && <p className="auth-error" role="alert">{error}</p>}
    {reports && reports.length === 0 && <p role="status" className="ops-note">
      {resolved ? "Nothing has been resolved yet." : "No open reports."}</p>}
    <ul className="ops-list">{(reports ?? []).map((one) => (
      <li key={one.id} className="ops-report">
        <p className="ops-note">{when(one.at)} · account <code>{one.user_id}</code> · trace session <code>{one.trace_session}</code></p>
        {one.reply
          ? <dl className="ops-turn">
              <dt>They said</dt><dd>{one.message || "(not sent)"}</dd>
              <dt>Kairo replied</dt><dd>{one.reply}</dd>
              <dt>Their note</dt><dd>{one.note || "(none)"}</dd>
            </dl>
          : <dl className="ops-turn"><dt>Feedback, about no one reply</dt><dd>{one.note}</dd></dl>}
        {one.resolved_at
          ? <p className="ops-note">Resolved {when(one.resolved_at)} by {one.resolved_by}.</p>
          : <button type="button" className="ops-btn" disabled={busy !== ""} onClick={() => void resolve(one.id)}>
              {busy === one.id ? "Saving…" : "Mark as resolved"}</button>}
      </li>
    ))}</ul>
  </section>;
}

/** Who did what from these pages. `refresh` changes whenever something on the page was done. */
export function AdminLog({ refresh }: { refresh: number }) {
  const [entries, setEntries] = useState<OpsLogEntry[] | null>(null);
  const [days, setDays] = useState(0);
  const [error, setError] = useState("");

  useEffect(() => {
    fetchAdminLog()
      .then((body) => { setEntries(body.log); setDays(body.retention_days); })
      .catch((err) => setError(message(err)));
  }, [refresh]);

  return <section className="ops-section" aria-labelledby="ops-log">
    <h2 className="ops-heading" id="ops-log">Record of admin actions</h2>
    <p className="ops-note">Everything done from this page, a look included, newest first. An account is recorded
      by its id, never its email.{days > 0 && ` Kept for ${days} days.`}</p>
    {error && <p className="auth-error" role="alert">{error}</p>}
    <div className="ops-table-wrap">
      <table className="ops-table ops-log">
        <thead><tr><th scope="col">When</th><th scope="col">Admin</th><th scope="col">What</th></tr></thead>
        <tbody>{(entries ?? []).map((entry, index) => (
          <tr key={`${entry.at}-${index}`}>
            <th scope="row">{when(entry.at)}</th><td>{entry.admin_email}</td><td>{logLine(entry)}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  </section>;
}
