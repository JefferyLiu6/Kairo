import { useState } from "react";
import { Link } from "react-router-dom";
import { useModalDialog } from "../hooks/useModalDialog";
import { whatToSay } from "../api";

/** Messages worth trying first: each is something Kairo is meant to get right in one go. */
export const GUIDE_MESSAGES = [
  "dentist tue 3pm, lunch with Sam wed noon",
  "add tasks: renew passport by friday, book flights, call mum",
  "remind me at 4pm to call the bank",
  "what do I have this week?",
];

const SEEN = "kairo.guide.seen.";

/** Whether this account has had the guide put in front of it on this device. */
export function guideSeen(userId: string): boolean {
  try { return localStorage.getItem(SEEN + userId) !== null; } catch { return true; }   // no storage: do not nag
}

export function markGuideSeen(userId: string): void {
  try { localStorage.setItem(SEEN + userId, new Date().toISOString()); } catch { /* private mode */ }
}

type Props = {
  onClose: () => void;
  /** Sends one of the suggested messages. Left out while Kairo is replying. */
  onTry?: (text: string) => void;
  /** Sends feedback that is not about one reply. */
  onFeedback: (note: string) => Promise<void>;
  messagesLeft: number;
  isDemo: boolean;
};

/** What a tester should know before the first message: what to try, what Kairo cannot do yet, and
 *  how to tell the people who run it that something went wrong. */
export function TesterGuide({ onClose, onTry, onFeedback, messagesLeft, isDemo }: Props) {
  const panelRef = useModalDialog<HTMLDivElement>(onClose);
  const [note, setNote] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState("");

  async function send() {
    if (!note.trim() || state === "sending") return;
    setState("sending"); setError("");
    try {
      await onFeedback(note.trim());
      setNote(""); setState("sent");
    } catch (err) {
      setError(whatToSay(err, "Could not send it. Try again."));
      setState("idle");
    }
  }

  return (
    <div className="history-overlay" onClick={onClose}>
      <div ref={panelRef} className="history-panel about-panel guide-panel" role="dialog" aria-modal="true"
        aria-labelledby="guide-title" tabIndex={-1} onClick={(e) => e.stopPropagation()}>
        <div className="history-header">
          <div>
            <h2 className="history-title" id="guide-title">Testing Kairo</h2>
            <p className="about-subtitle">What to try, what it can't do yet, and how to tell us</p>
          </div>
          <button type="button" className="history-close" onClick={onClose} aria-label="Close the guide">
            <span aria-hidden="true">✕</span>
          </button>
        </div>

        <div className="about-body guide-body">
          <section aria-labelledby="guide-try">
            <h3 className="about-section-title" id="guide-try">Try these</h3>
            <div className="guide-chips">
              {GUIDE_MESSAGES.map((text) => (
                <button key={text} type="button" className="suggestion-chip" disabled={!onTry}
                  onClick={() => { onTry?.(text); onClose(); }}>{text}</button>
              ))}
            </div>
            <p className="guide-note">Say several things in one message if that is how you would type it. Then
              try changing something you added: move it, rename it, cancel it.</p>
          </section>

          <section aria-labelledby="guide-know">
            <h3 className="about-section-title" id="guide-know">Good to know</h3>
            <ul className="guide-list">
              <li>Moving, cancelling or deleting something waits for you to approve it. Approving or rejecting
                does not use a message.</li>
              <li>You have <strong>{messagesLeft}</strong> {messagesLeft === 1 ? "message" : "messages"} left{" "}
                {isDemo ? "in this demo." : "today. They refill at midnight UTC."}</li>
              <li>Kairo can look something up on the web a few times a day. When today’s searches are
                used up it says so, and when they come back.</li>
              <li>“Remind me at 4pm to…” becomes a task due at 4 PM. {isDemo
                ? "The demo sends no reminder emails."
                : <>To get an email when it is due, turn on Reminder emails
                  in <Link to="/account/security">Account security</Link>.</>}</li>
            </ul>
          </section>

          <section aria-labelledby="guide-not-yet">
            <h3 className="about-section-title" id="guide-not-yet">Not yet</h3>
            <ul className="guide-list">
              <li>Kairo cannot send an email or a message for you.</li>
              <li>An event cannot carry a note, and cannot be all day.</li>
              <li>The only reminder is that email, and only for a task with a time.</li>
              <li>It can lose part of a long request. Check that the reply covers everything you asked for.</li>
            </ul>
          </section>

          <section aria-labelledby="guide-tell">
            <h3 className="about-section-title" id="guide-tell">When something is wrong</h3>
            <ul className="guide-list">
              <li>Under any reply, <strong>Report this reply</strong> sends that message, the reply and your note
                to the Kairo team.</li>
              <li>For anything else, write it here.</li>
            </ul>
            <label className="guide-feedback">
              <span className="sr-only">Your feedback</span>
              <textarea rows={3} maxLength={1000} placeholder="What went wrong, what was confusing, what you wanted to do…"
                value={note} onChange={(e) => { setNote(e.target.value); if (state === "sent") setState("idle"); }}
                disabled={state === "sending"} />
            </label>
            {error && <p className="auth-error" role="alert">{error}</p>}
            <div className="msg-report-actions">
              <button type="button" className="msg-report-send" disabled={!note.trim() || state === "sending"}
                onClick={() => void send()}>{state === "sending" ? "Sending…" : "Send feedback"}</button>
              {state === "sent" && <span className="msg-report-done" role="status">Sent to the Kairo team. Thank you.</span>}
            </div>
            <p className="guide-note">What you write here is sent to the Kairo team with your account's identifier.
              Nothing else from your account goes with it.</p>
          </section>
        </div>
      </div>
    </div>
  );
}
