import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate } from "react-router-dom";
import { lookAtInvite } from "../api";
import { useAuth } from "../contexts/AuthContext";
import { BETA_NOTICE } from "../lib/site";
import { EntryBrand } from "./EntryBrand";

/** Where an invitation link lands: choose a name and a password, and you are in. The address is the
 *  one that was invited, so there is no email to verify. */
export function InvitePage() {
  const { user, acceptInvite } = useAuth();
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [gone, setGone] = useState("");

  useEffect(() => {
    // Keep the token in memory only, and out of history and copies of the address bar.
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname);
    if (!token) { setGone("This page needs the link from your invitation. Open that link again."); return; }
    let active = true;
    lookAtInvite(token)
      .then((invited) => { if (active) setEmail(invited); })
      .catch((err) => { if (active) setGone(err instanceof Error ? err.message : "This invitation could not be opened."); });
    return () => { active = false; };
  }, [token]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true); setError("");
    try { await acceptInvite(token, name.trim(), password); }
    catch (err) { setError(err instanceof Error ? err.message : "Please try again."); setBusy(false); }
  }

  // Signed in, by this invitation or already: the app is the place to be.
  if (user && !user.isDemo) return <Navigate to="/app" replace />;

  return <main className="auth-page entry-auth"><section className="auth-card">
    <EntryBrand />
    <h1 className="auth-title">You're invited to try Kairo</h1>
    {gone ? <>
      <p role="alert">{gone}</p>
      <div className="auth-links"><Link to="/signup">Create an account</Link><Link to="/login">Sign in</Link></div>
    </> : !email ? <p role="status">Opening your invitation…</p> :
      <form className="auth-form" onSubmit={submit}>
        <p>This invitation is for <strong>{email}</strong>. Choose a name and a password and you're in: there is
          no email to confirm.</p>
        <label>Your name<input autoComplete="name" required maxLength={100} value={name}
          onChange={(e) => setName(e.target.value)} disabled={busy} /></label>
        <label>Password<input type="password" autoComplete="new-password" required minLength={8} maxLength={1024}
          value={password} onChange={(e) => setPassword(e.target.value)} disabled={busy} />
          <small>At least 8 characters.</small></label>
        {error && <p role="alert" className="auth-error">{error}</p>}
        <small>{BETA_NOTICE} By joining you agree to this, to the <Link to="/terms">terms of use</Link> and to
          the <Link to="/privacy">privacy policy</Link>.</small>
        <button className="auth-submit" disabled={busy || !name.trim() || password.length < 8}>
          {busy ? "Please wait…" : "Join Kairo"}</button>
      </form>}
  </section></main>;
}
