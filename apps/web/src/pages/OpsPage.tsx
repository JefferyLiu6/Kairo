import { useEffect, useState } from "react";
import { Link, Navigate } from "react-router-dom";
import { ADMIN_NEEDS_MFA, fetchOpsStats } from "../api";
import { useAuth } from "../contexts/AuthContext";
import { cost, count, dayLabel, errors, lastFullDay, seconds, switchTitle, type OpsStats } from "../lib/ops";
import { Accounts, AdminLog, Invites, Reports, Switches } from "./OpsControls";

const RANGES = [7, 14, 30];

export function OpsPage() {
  const { user } = useAuth();
  const [days, setDays] = useState(7);
  const [stats, setStats] = useState<OpsStats | null>(null);
  const [error, setError] = useState("");
  // Counts what was done on this page, so the figures and the record of admin actions are read again.
  const [changes, setChanges] = useState(0);
  const changed = () => setChanges((n) => n + 1);

  useEffect(() => {
    if (!user?.isAdmin) return;
    let active = true;
    setError("");
    fetchOpsStats(days)
      .then((loaded) => { if (active) setStats(loaded); })
      .catch((err) => { if (active) setError(err instanceof Error ? err.message : "Could not load the figures."); });
    return () => { active = false; };
  }, [days, changes, user?.id, user?.isAdmin]);

  if (!user?.isAdmin) return <Navigate to="/app" replace />;
  const yesterday = stats ? lastFullDay(stats.days) : null;

  return <main className="auth-page"><section className="auth-card ops-card">
    <Link to="/app" className="auth-logo-name">Kairo</Link>
    <h1 className="auth-title">Operations</h1>
    <p className="ops-note">What the service did, by UTC day, and what an admin can do about it. The figures say
      nothing about who a user is or what they wrote.</p>
    {error && <p className="auth-error" role="alert">{error}{" "}
      {error === ADMIN_NEEDS_MFA && <Link to="/account/security">Set it up in Account security.</Link>}</p>}
    {stats && <>
      {stats.off.length > 0 && <div className="ops-alerts" role="alert"><strong>Turned off right now</strong>
        <ul>{stats.off.map((name) => <li key={name}>{switchTitle(name)}</li>)}</ul></div>}
      {stats.alerts.length > 0
        ? <div className="ops-alerts" role="alert"><strong>In the last hour</strong>
            <ul>{stats.alerts.map((alert) => <li key={alert}>{alert}</li>)}</ul></div>
        : <p className="ops-quiet" role="status">Nothing has gone wrong in the last hour.</p>}

      {yesterday && <>
        <h2 className="ops-heading">{dayLabel(yesterday.day)}, the last full day</h2>
        <dl className="ops-tiles">
          <div><dt>Chat turns</dt><dd>{count(yesterday.turns)}</dd></div>
          <div><dt>p90 latency</dt><dd>{seconds(yesterday.p90_seconds)}</dd></div>
          <div><dt>Errors</dt><dd>{count(errors(yesterday))}</dd></div>
          <div><dt>Out of credits (402)</dt><dd>{count(yesterday.no_credit)}</dd></div>
          <div><dt>Model cost</dt><dd>{cost(yesterday.cost_usd)}</dd></div>
        </dl>
      </>}

      <div className="ops-range" role="group" aria-label="Days shown">
        {RANGES.map((range) => (
          <button key={range} type="button" className="ops-range-btn" aria-pressed={range === days}
            onClick={() => setDays(range)}>{range} days</button>
        ))}
      </div>
      <div className="ops-table-wrap">
        <table className="ops-table">
          <thead><tr>
            <th scope="col">Day</th><th scope="col">Turns</th><th scope="col">p50</th><th scope="col">p90</th>
            <th scope="col">Errors</th><th scope="col">402</th><th scope="col">429</th>
            <th scope="col">Model calls</th><th scope="col">Failed</th><th scope="col">Tokens in</th>
            <th scope="col">Tokens out</th><th scope="col">Cost</th>
          </tr></thead>
          <tbody>{[...stats.days].reverse().map((day) => (
            <tr key={day.day}>
              <th scope="row">{dayLabel(day.day)}</th>
              <td>{count(day.turns)}</td><td>{seconds(day.p50_seconds)}</td><td>{seconds(day.p90_seconds)}</td>
              <td className={errors(day) ? "ops-bad" : undefined}>{count(errors(day))}</td>
              <td>{count(day.no_credit)}</td><td>{count(day.rate_limited)}</td>
              <td>{count(day.model_calls)}</td>
              <td className={day.model_failures ? "ops-bad" : undefined}>{count(day.model_failures)}</td>
              <td>{count(day.input_tokens)}</td><td>{count(day.output_tokens)}</td><td>{cost(day.cost_usd)}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <p className="ops-note">
        Errors are requests that answered 5xx plus chat turns that broke after the reply began. Latency is to
        the end of the reply. {stats.prices_set
          ? "A day shows no cost when one of its models has no price in MODEL_PRICES."
          : "Set MODEL_PRICES on the server to see cost."}
      </p>

      <Switches onChanged={changed} />
      <Invites onChanged={changed} />
      <Accounts onChanged={changed} />
      <Reports onChanged={changed} />
      <AdminLog refresh={changes} />
    </>}
    {!stats && !error && <p role="status">Loading…</p>}
  </section></main>;
}
