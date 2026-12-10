import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Message } from "./Message";
import { useAuth } from "../contexts/AuthContext";
import type { Message as MessageType, Mode } from "../types";

const SHARED_SUGGESTIONS = [
  "What's on my schedule today?",
  "Add event: team standup tomorrow at 9am",
  "Add a task: follow up with Alex tomorrow",
];
/** Moves an event in the demo's sample day, which Kairo may not do without asking. */
const DEMO_APPROVAL_SUGGESTION = "Move my lunch with Maya to 1 PM.";
const ACCOUNT_SUGGESTIONS = [...SHARED_SUGGESTIONS, "What do I have tomorrow?"];

/** How close to the bottom (px) still counts as "following" the conversation. */
const STICK_TO_BOTTOM_PX = 80;

function KairoEmptyState({ onAction, onGuide }: { onAction?: (t: string) => void; onGuide?: () => void }) {
  const { user } = useAuth();
  const suggestions = user?.isDemo ? SHARED_SUGGESTIONS : ACCOUNT_SUGGESTIONS;
  return (
    <div className="empty-state">
      <div className="empty-logo-mark">
        <img className="empty-logo-img" src="/kairo-logo.svg" alt="" aria-hidden="true" />
      </div>
      <h1 className="empty-title">Ask Kairo to plan, update, or review</h1>
      {onAction && user?.isDemo && (
        <div className="empty-featured">
          <span className="empty-featured-label" id="empty-featured-label">Try a change that needs your approval</span>
          <button
            type="button"
            className="suggestion-chip suggestion-chip-featured"
            aria-describedby="empty-featured-label"
            onClick={() => onAction(DEMO_APPROVAL_SUGGESTION)}
          >
            {DEMO_APPROVAL_SUGGESTION}
          </button>
        </div>
      )}
      {onAction && (
        <div className="empty-suggestions" role="group" aria-label="Suggested messages">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              className="suggestion-chip"
              onClick={() => onAction(s)}
            >
              {s}
            </button>
          ))}
        </div>
      )}
      {onGuide && (
        <button type="button" className="empty-guide-link" onClick={onGuide}>
          New here? What to try, what Kairo can't do yet, and how to send feedback
        </button>
      )}
    </div>
  );
}

type Props = {
  messages: MessageType[];
  mode: Mode;
  agentActivity?: string | null;
  progressSteps?: string[];
  onStopAgent?: () => void;
  onAction?: (text: string) => void;
  onSpeak?: (text: string) => void;
  /** Opens the decision trace. A demo visitor is pointed to it after Kairo's first reply. */
  onShowTrace?: () => void;
  /** Reports a reply as wrong: the message it answered, the reply, and the user's note. */
  onReport?: (message: string, reply: string, note: string) => Promise<void>;
  /** Opens the guide for testers. */
  onGuide?: () => void;
};

/** What the user said that the reply at `index` answered: the nearest message of theirs before it. */
function askedBefore(messages: MessageType[], index: number): string {
  for (let i = index - 1; i >= 0; i -= 1) {
    if (messages[i].role === "user") return messages[i].content;
  }
  return "";
}

export function ChatWindow({ messages, agentActivity, progressSteps, onStopAgent, onAction, onSpeak, onShowTrace, onReport, onGuide }: Props) {
  const { user } = useAuth();
  const scrollRef = useRef<HTMLDivElement>(null);
  const followRef = useRef(true);
  const lastCountRef = useRef(0);
  const streamingIdRef = useRef<string | null>(null);
  const [announcement, setAnnouncement] = useState("");

  // Follow new content only while the reader is at the bottom, so scrolling
  // up to re-read isn't yanked back down by each streamed token.
  function handleScroll() {
    const el = scrollRef.current;
    if (!el) return;
    followRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_TO_BOTTOM_PX;
  }

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const grew = messages.length > lastCountRef.current;
    lastCountRef.current = messages.length;
    // A newly sent message always brings the view back to the bottom.
    if (grew) followRef.current = true;
    if (followRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, agentActivity, progressSteps]);

  // Announce a reply to screen readers once, when it finishes streaming,
  // instead of making the whole transcript a noisy live region.
  useEffect(() => {
    const streaming = messages.find((m) => m.role === "assistant" && m.streaming);
    if (streaming) {
      streamingIdRef.current = streaming.id;
      return;
    }
    const finishedId = streamingIdRef.current;
    if (!finishedId) return;
    streamingIdRef.current = null;
    const finished = messages.find((m) => m.id === finishedId);
    if (finished?.content) setAnnouncement(`Kairo replied: ${finished.content}`);
  }, [messages]);

  const steps = progressSteps ?? [];
  const firstReply = messages.find((m) => m.role === "assistant");
  const traceHintId = user?.isDemo && onShowTrace && firstReply && !firstReply.streaming ? firstReply.id : null;

  return (
    <div className="chat-window" ref={scrollRef} onScroll={handleScroll}>
      <div className="sr-only" aria-live="polite">{announcement}</div>
      {messages.length === 0 ? (
        <KairoEmptyState onAction={onAction} onGuide={onGuide} />
      ) : (
        <div className="messages-list">
          {messages.map((msg, index) => (
            <Fragment key={msg.id}>
              <Message message={msg} onAction={onAction} onSpeak={onSpeak}
                onReport={onReport && ((note) => onReport(askedBefore(messages, index), msg.content, note))} />
              {msg.id === traceHintId && (
                <button type="button" className="trace-hint" onClick={onShowTrace}>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                    <path d="M18 20V10M12 20V4M6 20v-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                  </svg>
                  See why Kairo did that
                </button>
              )}
            </Fragment>
          ))}
          {agentActivity && (
            <div className="agent-activity" role="status" aria-live="polite">
              <div className="agent-activity-steps">
                {steps.map((step, i) => (
                  <div
                    key={i}
                    className={`agent-activity-step${i === steps.length - 1 ? " active" : " done"}`}
                  >
                    <span className={`agent-activity-pulse${i === steps.length - 1 ? "" : " done"}`} aria-hidden="true" />
                    <span className="agent-activity-text">{step}</span>
                  </div>
                ))}
              </div>
              {onStopAgent && (
                <button
                  type="button"
                  className="agent-activity-stop"
                  onClick={onStopAgent}
                >
                  Stop
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
