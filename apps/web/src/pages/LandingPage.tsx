import { Link, Navigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import { EntryBrand } from "./EntryBrand";
import { WalkthroughLink } from "../components/WalkthroughLink";
import { LegalFooter } from "./LegalPage";
import { BETA_NOTICE, REPO_URL } from "../lib/site";

export function LandingPage() {
  const { user, loading } = useAuth();
  if (!loading && user && !user.isDemo) return <Navigate to="/app" replace />;
  return <div className="entry-home">
    <header className="entry-nav"><EntryBrand /><nav aria-label="Account">
      <Link to="/login">Sign in</Link><Link to="/signup">Create account</Link>
    </nav></header>
    <main className="entry-content">
      <section className="entry-hero">
        <div className="entry-intro">
          <h1>Make room for<br /><em>what matters.</em></h1>
          <p>Plan your day with Kairo. Bring your calendar, tasks, and habits into one conversation.</p>
          <div className="entry-choices">
            <div className="entry-live-demo">
              <Link to="/demo" className="entry-action" aria-describedby="demo-signup-note">Try the demo</Link>
              <span id="demo-signup-note">No signup required</span>
            </div>
            <WalkthroughLink />
          </div>
          <small>The demo opens a temporary workspace with sample data. {BETA_NOTICE} See
            the <Link to="/privacy">privacy policy</Link>.</small>
          <p className="entry-built"><strong>How it’s built</strong>
            LangGraph agent · approval-gated actions · 1,500+ tests
            ·&nbsp;<a href={REPO_URL} target="_blank" rel="noopener">GitHub <span className="sr-only">(opens in a new tab)</span></a>
          </p>
        </div>
        <figure className="entry-agenda">
          <figcaption>Example day plan</figcaption>
          <h2>Monday morning</h2>
          <dl>{[["09:00", "Team standup"], ["09:30", "Prepare the project brief"], ["11:00", "Design review"]].map(([time, task]) =>
            <div key={time}><dt>{time}</dt><dd>{task}</dd></div>)}</dl>
          <blockquote>“Find time to prepare my brief before the design review.”</blockquote>
        </figure>
      </section>
      <section className="entry-features" aria-label="What you can do with Kairo">
        <article><h2>Plan around your calendar</h2><p>Find a free window between meetings and review the time Kairo suggests.</p></article>
        <article><h2>Keep tasks in reach</h2><p>Add a task as it comes to mind. Ask what’s still open when you’re ready to start.</p></article>
        <article><h2>Look back on your week</h2><p>Log a habit or write a journal entry, then return to it when you plan your next day.</p></article>
      </section>
    </main>
    <LegalFooter><Link to="/login">Sign in to your workspace</Link></LegalFooter>
  </div>;
}
