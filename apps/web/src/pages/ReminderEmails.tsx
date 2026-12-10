import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { fetchReminders, setReminders, turnOffRemindersFromEmail, type ReminderStatus, whatToSay } from "../api";
import { EntryBrand } from "./EntryBrand";

/** The switch for reminder emails on the Account security page. They are off until it is turned on. */
export function ReminderEmails() {
  const [status, setStatus] = useState<ReminderStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    fetchReminders().then(s => { if (active) setStatus(s); }).catch(e => { if (active) setError(whatToSay(e, "Could not load your reminder settings. Try again.")); });
    return () => { active = false; };
  }, []);

  async function flip(on: boolean) {
    if (busy) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const changed = await setReminders(on);
      setStatus(changed);
      setMessage(changed.on
        ? `Reminder emails are on. An email saying so was sent to ${changed.email}; if it does not arrive, check your spam folder.`
        : "Reminder emails are off.");
    } catch (err) { setError(whatToSay(err, "Please try again.")); }
    finally { setBusy(false); }
  }

  return <section className="auth-form security-section" aria-labelledby="reminder-emails">
    <h2 id="reminder-emails">Reminder emails</h2>
    <p>When a task with a due time comes due, Kairo can email you its title at that time. A task due
      on a day with no time is not emailed, and neither is a calendar event. The email is delivered
      by Brevo; the <Link to="/privacy">privacy policy</Link> says what is sent.</p>
    {message && <p role="status" className="auth-confirm">{message}</p>}
    {error && <p role="alert" className="auth-error">{error}</p>}
    {status && <>
      <label className="security-switch">
        <input type="checkbox" role="switch" checked={status.on} disabled={busy || (!status.on && !status.available)}
          onChange={e => void flip(e.target.checked)} />
        <span>{busy ? "Saving…" : status.on ? `On: sent to ${status.email}` : "Off: no reminder is emailed"}</span>
      </label>
      {!status.available && !status.on && <p>Reminder emails are not available on this server.</p>}
      {status.paused && <p role="status">Reminder emails are paused for everyone right now. Your tasks keep
        their due times.</p>}
      <small>Due times are read in the time zone this browser last reported, {status.timezone}. At most{" "}
        {status.daily_limit} reminders are sent to you in 24 hours. A reminder that cannot be sent within an
        hour of its time is not sent. Every email has a link that turns them off.</small>
    </>}
  </section>;
}

/** Where the link in a reminder email leads: turn reminder emails off without signing in. */
export function RemindersOffPage() {
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    // Keep the email's token in memory only, and out of history and address-bar copies.
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname);
  }, []);

  async function turnOff() {
    if (busy) return;
    setBusy(true); setError("");
    try { setMessage((await turnOffRemindersFromEmail(token)).detail); }
    catch (err) { setError(whatToSay(err, "Please try again.")); }
    finally { setBusy(false); }
  }

  return <main className="auth-page entry-auth"><section className="auth-card">
    <EntryBrand />
    <h1 className="auth-title">Turn off reminder emails</h1>
    {message ? <p role="status" className="auth-confirm">{message}</p> : !token ?
      <p role="alert">This page needs the link from a reminder email. Reopen that link, or sign in and turn
        reminder emails off under Account security.</p> :
      <div className="auth-form">
        <p>Kairo will stop emailing you when a task comes due. Your tasks and their due times stay as they are.</p>
        {error && <p role="alert" className="auth-error">{error}</p>}
        <button className="auth-submit" disabled={busy} onClick={() => void turnOff()}>
          {busy ? "Please wait…" : "Turn off reminder emails"}</button>
      </div>}
    <div className="auth-links"><Link to="/login">Sign in</Link><Link to="/privacy">Privacy policy</Link></div>
  </section></main>;
}
