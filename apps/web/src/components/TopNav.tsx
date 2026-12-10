import { Link } from "react-router-dom";

type Props = {
  mode?: string;
  onMode?: unknown;
  onHistory: () => void;
  onSchedule?: () => void;
  onTrace?: () => void;
  onAbout?: () => void;
  /** Opens the guide for testers, which is also where feedback is sent from. */
  onGuide?: () => void;
  onStopAgent?: () => void;
  agentBusy?: boolean;
  onNewChat: () => void;
  user?: { displayName: string; email: string; creditsRemaining: number; isDemo?: boolean; isAdmin?: boolean };
  onLogout?: () => void;
};

export function TopNav({
  onHistory,
  onSchedule,
  onTrace,
  onAbout,
  onGuide,
  onStopAgent,
  agentBusy,
  onNewChat,
  user,
  onLogout,
}: Props) {
  return (
    <header className={`topnav${agentBusy ? " topnav-busy" : ""}`}>
      {/* Kairo logo */}
      <div className="topnav-logo">
        <div className="topnav-logo-mark">
          <img className="topnav-logo-img" src="/kairo-logo.svg" alt="" aria-hidden="true" />
        </div>
        <div className="topnav-logo-wordmark">
          <span className="topnav-logo-name">Kairo</span>
          <span className="topnav-logo-sub">Planning assistant</span>
        </div>
      </div>

      {/* Whether Kairo is working */}
      <div className="topnav-pm-pill">
        <div className="topnav-pm-badge">
          <div className="topnav-pm-badge-icon">
            <svg width="10" height="10" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <rect x="4" y="6" width="16" height="12" rx="3" stroke="white" strokeWidth="2" />
              <circle cx="9" cy="12" r="1.5" fill="white" />
              <circle cx="15" cy="12" r="1.5" fill="white" />
            </svg>
          </div>
          <div className="topnav-pm-status">
            <span className={`topnav-pm-status-dot ${agentBusy ? "working" : "ready"}`} aria-hidden="true" />
            <span className="topnav-pm-status-label">{agentBusy ? "working" : "ready"}</span>
          </div>
        </div>
      </div>

      {/* Controls */}
      <div className="topnav-actions">
        {agentBusy && onStopAgent && (
          <button
            type="button"
            className="topnav-action-btn topnav-stop-btn"
            onClick={onStopAgent}
            aria-label="Stop agent"
            title="Stop agent"
          >
            <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
              <rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" />
            </svg>
          </button>
        )}
        {onSchedule && (
          <button type="button" className="topnav-action-btn" onClick={onSchedule} aria-label="Toggle calendar" title="Toggle calendar">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <rect x="3" y="4" width="18" height="18" rx="3" stroke="currentColor" strokeWidth="1.5" />
              <path d="M16 2v4M8 2v4M3 10h18" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        )}
        {onTrace && (
          <button type="button" className="topnav-action-btn" onClick={onTrace} aria-label="Decision trace" title="Decision trace">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M18 20V10M12 20V4M6 20v-6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        )}
        {onAbout && (
          <button type="button" className="topnav-action-btn" onClick={onAbout} aria-label="About me" title="About me: what Kairo remembers">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="12" cy="8" r="4" stroke="currentColor" strokeWidth="1.5" />
              <path d="M4 21a8 8 0 0 1 16 0" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        )}
        {onGuide && (
          <button type="button" className="topnav-action-btn topnav-guide-btn" onClick={onGuide}
            aria-label="Guide and feedback" title="Guide and feedback: what to try, and how to tell us what went wrong">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="1.5" />
              <path d="M9.5 9.5a2.5 2.5 0 1 1 3.6 2.2c-.7.4-1.1.9-1.1 1.8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              <circle cx="12" cy="16.6" r="0.9" fill="currentColor" />
            </svg>
            <span className="topnav-guide-label">Guide</span>
          </button>
        )}
        <button type="button" className="topnav-action-btn" onClick={onHistory} aria-label="Chat history" title="Chat history">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" stroke="currentColor" strokeWidth="1.5" />
          </svg>
        </button>
        <button type="button" className="topnav-action-btn" onClick={onNewChat} aria-label="New chat" title="New chat">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M12 20h9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        {user && (
          <div className="topnav-user">
            <span
              className={`topnav-credits${user.creditsRemaining <= 0 ? " exhausted" : ""}`}
              title={`Each message to Kairo uses one. Approving or rejecting a card does not. ${user.creditsRemaining} left ${user.isDemo ? "in this demo" : "today"}.`}
            >
              <span className="topnav-credits-count">{user.creditsRemaining}</span>
              <span className="topnav-credits-label">{user.creditsRemaining === 1 ? "message" : "messages"} left</span>
              <span className="sr-only"> {user.isDemo ? "in this demo" : "today"}</span>
            </span>
            <span className="topnav-user-name" title={user.email}>{user.displayName}</span>
            {user.isAdmin && (
              <Link to="/admin" className="topnav-action-btn" title="Operations" aria-label="Operations">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </Link>
            )}
            <Link to="/account/security" className="topnav-action-btn" title="Account security" aria-label="Account security">
              <span aria-hidden="true">⚙</span>
            </Link>
            {onLogout && (
              <button type="button" className="topnav-action-btn topnav-logout-btn" onClick={onLogout} aria-label="Sign out" title="Sign out">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  <polyline points="16 17 21 12 16 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                  <line x1="21" y1="12" x2="9" y2="12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            )}
          </div>
        )}
      </div>
    </header>
  );
}
