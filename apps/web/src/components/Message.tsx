import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Message as MessageType } from "../types";
import { ApprovalCard } from "./ApprovalCard";
import { parseApproval } from "../approval";
import { whatToSay } from "../api";

type Props = {
  message: MessageType;
  onAction?: (text: string) => void;
  onSpeak?: (text: string) => void;
  /** Sends this reply to the Kairo team as wrong, with a note. Left out where a reply cannot be reported. */
  onReport?: (note: string) => Promise<void>;
};

/** "Report this reply": says what it sends before it sends anything, and takes an optional note. */
function ReportReply({ onReport }: { onReport: (note: string) => Promise<void> }) {
  const [state, setState] = useState<"closed" | "open" | "sending" | "sent">("closed");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  if (state === "sent") return <p className="msg-report-done" role="status">Sent to the Kairo team. Thank you.</p>;
  if (state === "closed") {
    return (
      <button type="button" className="msg-report-btn msg-report-open" onClick={() => setState("open")}>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="M5 21V4m0 0h11l-2 4 2 4H5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        Report this reply
      </button>
    );
  }

  async function send() {
    setState("sending"); setError("");
    try {
      await onReport(note.trim());
      setState("sent");
    } catch (err) {
      setError(whatToSay(err, "Could not send it. Try again."));
      setState("open");
    }
  }

  return (
    <div className="msg-report">
      <p>This sends your message, this reply and your note to the Kairo team, so they can see what went wrong.
        Nothing else from your account is sent.</p>
      <label>What was wrong? (optional)
        <textarea rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)}
          disabled={state === "sending"} /></label>
      {error && <p className="auth-error" role="alert">{error}</p>}
      <div className="msg-report-actions">
        <button type="button" className="msg-report-send" disabled={state === "sending"} onClick={() => void send()}>
          {state === "sending" ? "Sending…" : "Send report"}</button>
        <button type="button" className="msg-report-btn" disabled={state === "sending"}
          onClick={() => { setState("closed"); setError(""); }}>Cancel</button>
      </div>
    </div>
  );
}

function PmIcon() {
  return (
    <div className="message-label-icon">
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d="M12 2L13.5 8.5L20 10L13.5 11.5L12 18L10.5 11.5L4 10L10.5 8.5Z"
          stroke="var(--teal)"
          strokeWidth="1.5"
          fill="none"
        />
      </svg>
    </div>
  );
}

export function Message({ message, onAction, onSpeak, onReport }: Props) {
  const isUser = message.role === "user";

  const approval = !isUser && !message.streaming
    ? parseApproval(message.content)
    : null;

  return (
    <div className={`message ${message.role}`}>
      {!isUser && (
        <div className="message-label">
          <PmIcon />
          <span>Kairo</span>
          {message.streaming && !message.content && (
            <span className="message-mode-badge">thinking</span>
          )}
        </div>
      )}
      <div className={approval ? "message-bubble message-bubble-approval" : "message-bubble"}>
        {isUser ? (
          <span className="message-user-text">
            {message.content.replace(/^(approve|reject)\s+[a-f0-9]{6,12}$/i, (_match, action) =>
              action.charAt(0).toUpperCase() + action.slice(1)
            )}
          </span>
        ) : message.streaming && message.content === "" ? (
          <div className="thinking">
            <div className="thinking-dots" aria-hidden="true">
              <span /><span /><span />
            </div>
            <span className="sr-only">Kairo is thinking</span>
          </div>
        ) : approval ? (
          <>
            {/* Changes that needed no approval were already made; say so above the card. */}
            {approval.before && (
              <div className="approval-context">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{approval.before}</ReactMarkdown>
              </div>
            )}
            <ApprovalCard
              id={approval.id}
              summary={approval.summary}
              risk={approval.risk}
              onAction={onAction ?? (() => {})}
              disabled={!onAction}
            />
            {approval.after && (
              <div className="approval-context">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{approval.after}</ReactMarkdown>
              </div>
            )}
          </>
        ) : (
          <>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {message.content}
            </ReactMarkdown>
            {message.streaming && <span className="streaming-cursor" />}
            {!message.streaming && onSpeak && (
              <button
                type="button"
                className="msg-speak-btn"
                onClick={() => onSpeak(message.content)}
                aria-label="Read aloud"
                title="Read aloud"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M11 5L6 9H2v6h4l5 4V5z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round"/>
                  <path d="M15.54 8.46a5 5 0 0 1 0 7.07" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/>
                </svg>
              </button>
            )}
          </>
        )}
      </div>
      {!isUser && !message.streaming && message.content && onReport && <ReportReply onReport={onReport} />}
    </div>
  );
}
