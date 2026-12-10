import { useState, useCallback, useRef, useEffect } from "react";
import { Routes, Route, Navigate } from "react-router-dom";
import { TopNav } from "./components/TopNav";
import { ChatWindow } from "./components/ChatWindow";
import { InputBar } from "./components/InputBar";
import { HistoryPanel } from "./components/HistoryPanel";
import { SchedulePanel } from "./components/SchedulePanel";
import { DecisionTracePanel } from "./components/DecisionTracePanel";
import { AboutMePanel } from "./components/AboutMePanel";
import { TesterGuide, guideSeen, markGuideSeen } from "./components/TesterGuide";
import { KairoPanel } from "./components/KairoPanel";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { LandingPage } from "./pages/LandingPage";
import { AccountRecoveryPage } from "./pages/AccountRecoveryPage";
import { SecurityPage } from "./pages/SecurityPage";
import { RemindersOffPage } from "./pages/ReminderEmails";
import { InvitePage } from "./pages/InvitePage";
import { OpsPage } from "./pages/OpsPage";
import { AuthPage } from "./pages/AuthPage";
import { PrivacyPage, TermsPage } from "./pages/LegalPage";
import { BETA_NOTICE } from "./lib/site";
import { streamChat, fetchSession, reportTurn } from "./api";
import { useSpeech } from "./hooks/useSpeech";
import { isApprovalCommand, nextCreditRefill, outOfCreditsMessage } from "./lib/credits";
import type { Message, Mode } from "./types";

function makeId() {
  return crypto.randomUUID();
}

function getOrCreateSessionId(): string {
  return crypto.randomUUID();
}

function DemoBanner() {
  return (
    <div className="demo-banner">
      Demo account — data resets after 24 hours. Google Calendar and other integrations are disabled.
      {" "}{BETA_NOTICE}
    </div>
  );
}

function MainApp() {
  const { user, refreshUser, logout } = useAuth();
  const [logoutError, setLogoutError] = useState("");
  const [mode, setMode] = useState<Mode>("personal-manager");
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [calendarFull, setCalendarFull] = useState(false);
  const [traceOpen, setTraceOpen] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  // The guide is put in front of an account once on each device, and stays one press away after that.
  useEffect(() => {
    if (user && !user.isDemo && !guideSeen(user.id)) setGuideOpen(true);
  }, [user?.id, user?.isDemo]);
  const closeGuide = () => { if (user) markGuideSeen(user.id); setGuideOpen(false); };
  const [scheduleRefreshNonce, setScheduleRefreshNonce] = useState(0);
  const [pmPetRewardNonce, setPmPetRewardNonce] = useState(0);
  const [agentActivity, setAgentActivity] = useState<string | null>(null);
  const [progressSteps, setProgressSteps] = useState<string[]>([]);
  const sessionIdRef = useRef<string>(getOrCreateSessionId());
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);
  const speech = useSpeech();
  const speakRef = useRef(speech.speak);
  speakRef.current = speech.speak;
  const voiceEnabledRef = useRef(speech.voiceEnabled);
  voiceEnabledRef.current = speech.voiceEnabled;

  const prevMessagesRef = useRef<Message[]>([]);
  useEffect(() => {
    const prev = prevMessagesRef.current;
    prevMessagesRef.current = messages;
    if (!voiceEnabledRef.current) return;
    for (const msg of messages) {
      if (msg.role === "assistant" && !msg.streaming && msg.content) {
        const wasPending = prev.find((m) => m.id === msg.id);
        if (!wasPending || wasPending.streaming) {
          speakRef.current(msg.content);
          break;
        }
      }
    }
  }, [messages]);

  // Pick up the new day's credits without a reload: when the refill is due, and
  // when the tab is shown again, since a sleeping tab's timer can fire late.
  const waitingForRefill = Boolean(user && !user.isDemo && user.creditsRemaining <= 0);
  useEffect(() => {
    if (!waitingForRefill) return;
    const refresh = () => { void refreshUser(); };
    const onVisible = () => { if (document.visibilityState === "visible") refresh(); };
    const timer = window.setTimeout(refresh, nextCreditRefill().getTime() - Date.now() + 1000);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [waitingForRefill, refreshUser]);

  // Refresh schedule on mount
  useEffect(() => {
    setScheduleRefreshNonce((n) => n + 1);
  }, []);

  const handleMode = useCallback((m: Mode) => {
    setMode(m);
    if (m !== "personal-manager") { setScheduleOpen(false); setCalendarFull(false); }
  }, []);

  const handleClear = useCallback(() => {
    abortRef.current?.abort();
    setMessages([]);
    setInput("");
    setBusy(false);
    setAgentActivity(null);
    setCalendarFull(false);
  }, []);

  const handleNewPmSession = useCallback(() => {
    abortRef.current?.abort();
    sessionIdRef.current = crypto.randomUUID();
    setMessages([]);
    setInput("");
    setBusy(false);
    setAgentActivity(null);
    setProgressSteps([]);
    setScheduleRefreshNonce((n) => n + 1);
  }, []);

  const handleStop = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const handleLoadSession = useCallback(async (sessionId: string, sessionMode: Mode = "personal-manager") => {
    const serverMessages = await fetchSession(sessionId);
    sessionIdRef.current = sessionId;
    setMode(sessionMode);
    setMessages(
      serverMessages
        .filter((m) => m.role === "user" || m.role === "assistant")
        .map((m) => ({
          id: makeId(),
          role: m.role as "user" | "assistant",
          content: m.content,
          mode: sessionMode,
        })),
    );
  }, []);

  const handleSubmit = useCallback(async (overrideText?: string) => {
    const text = (overrideText ?? input).trim();
    if (!text || busy) return;
    if (user && user.creditsRemaining <= 0 && !isApprovalCommand(text)) return;

    const sessionId = sessionIdRef.current;

    const userMsg: Message = { id: makeId(), role: "user", content: text, mode };
    const assistantId = makeId();
    const assistantMsg: Message = { id: assistantId, role: "assistant", content: "", mode, streaming: true };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    if (!overrideText) setInput("");
    setBusy(true);
    setAgentActivity("starting…");
    setProgressSteps(["starting…"]);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      const resetAssistantMsg = () =>
        setMessages((prev) =>
          prev.map((m) => m.id === assistantId ? { ...m, content: "" } : m),
        );

      if (mode === "personal-manager") {
        const turn = await streamChat(
          text,
          sessionId,
          (token) => {
            setMessages((prev) =>
              prev.map((m) => m.id === assistantId ? { ...m, content: m.content + token } : m),
            );
          },
          ctrl.signal,
          (status) => {
            setAgentActivity(status);
            setProgressSteps((prev) => [...prev, status]);
          },
          resetAssistantMsg,
        );
        await refreshUser();
        setScheduleRefreshNonce((n) => n + 1);
        // XP is for something done, not for a question, a pending approval or a turn that got nowhere.
        if (turn.acted) setPmPetRewardNonce((n) => n + 1);
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantId
              ? {
                  ...m,
                  content: m.content.trim()
                    ? `${m.content.trim()}\n\n_Stopped._`
                    : "_Stopped._",
                  streaming: false,
                }
              : m,
          ),
        );
        return;
      }
      const errMsg = err instanceof Error ? err.message : "Something went wrong.";
      const displayMsg = errMsg.includes("429")
        ? "Rate limit reached — please wait a moment before sending another message."
        : errMsg.toLowerCase().includes("credit")
          ? outOfCreditsMessage(user?.isDemo ?? false)
        : `_${errMsg}_`;
      if (errMsg.toLowerCase().includes("credit")) {
        refreshUser().catch(() => {});
      }
      setMessages((prev) =>
        prev.map((m) => m.id === assistantId ? { ...m, content: displayMsg } : m),
      );
    } finally {
      setAgentActivity(null);
      setProgressSteps([]);
      setMessages((prev) =>
        prev.map((m) => m.id === assistantId ? { ...m, streaming: false } : m),
      );
      setBusy(false);
      abortRef.current = null;
    }
  }, [input, busy, mode, user, refreshUser]);

  const handleAction = useCallback((text: string) => {
    handleSubmit(text);
  }, [handleSubmit]);

  const isPmMode = mode === "personal-manager";

  return (
    <div className={`app${isPmMode ? " app-pm" : ""}`}>
      {/* Ambient gradient blobs */}
      <div className="blob blob-1" />
      <div className="blob blob-2" />
      <div className="blob blob-3" />

      <TopNav
        mode={mode}
        onMode={handleMode}
        onHistory={() => setHistoryOpen(true)}
        onSchedule={
          mode === "personal-manager"
            ? () => setScheduleOpen((v) => !v)
            : undefined
        }
        onTrace={
          mode === "personal-manager" ? () => setTraceOpen((v) => !v) : undefined
        }
        onAbout={mode === "personal-manager" ? () => setAboutOpen(true) : undefined}
        onGuide={() => setGuideOpen(true)}
        agentBusy={busy}
        onStopAgent={handleStop}
        onNewChat={mode === "personal-manager" ? handleNewPmSession : handleClear}
        user={user ?? undefined}
        onLogout={() => {
          setLogoutError("");
          logout().catch(() => setLogoutError("Sign out failed. Please try again."));
        }}
      />
      {logoutError && <p className="auth-error" role="alert">{logoutError}</p>}
      {user?.isDemo && <DemoBanner />}

      <div className="main">
        {/* Full-screen calendar mode */}
        {isPmMode && calendarFull ? (
          <div className="cal-full">
            {isPmMode && (
              <KairoPanel
                busy={busy}
                agentActivity={agentActivity}
                rewardNonce={pmPetRewardNonce}
                showProgress={!user?.isDemo}
                scheduleOpen={scheduleOpen}
                calendarFull={calendarFull}
                traceOpen={traceOpen}
                onToggleSchedule={() => setScheduleOpen((v) => !v)}
                onCalendarFull={(v) => { setCalendarFull(v); if (v) setScheduleOpen(false); }}
                onToggleTrace={() => setTraceOpen((v) => !v)}
              />
            )}
            <SchedulePanel
              sessionId={sessionIdRef.current}
              refreshNonce={scheduleRefreshNonce}
              onClose={() => setCalendarFull(false)}
              fullscreen
            />
          </div>
        ) : (
          <>
            {/* Chat column */}
            <div className="chat-col">
              {isPmMode && (
                <KairoPanel
                  busy={busy}
                  agentActivity={agentActivity}
                  rewardNonce={pmPetRewardNonce}
                showProgress={!user?.isDemo}
                  scheduleOpen={scheduleOpen}
                  calendarFull={calendarFull}
                  traceOpen={traceOpen}
                  onToggleSchedule={() => setScheduleOpen((v) => !v)}
                  onCalendarFull={(v) => { setCalendarFull(v); if (v) setScheduleOpen(false); }}
                  onToggleTrace={() => setTraceOpen((v) => !v)}
                />
              )}
              <ChatWindow
                messages={messages}
                mode={mode}
                agentActivity={agentActivity}
                progressSteps={progressSteps}
                onStopAgent={busy ? handleStop : undefined}
                onAction={busy ? undefined : handleAction}
                onSpeak={speech.speakDirect}
                onShowTrace={() => setTraceOpen(true)}
                onReport={async (asked, reply, note) => { await reportTurn(sessionIdRef.current, asked, reply, note); }}
                onGuide={() => setGuideOpen(true)}
              />
              <InputBar
                mode={mode}
                value={input}
                onChange={setInput}
                onSubmit={handleSubmit}
                disabled={busy || (user?.creditsRemaining ?? 1) <= 0}
                outOfCreditsNotice={outOfCreditsMessage(user?.isDemo ?? false)}
                onStop={busy ? handleStop : undefined}
                speechSupported={speech.supported}
                isListening={speech.isListening}
                isSpeaking={speech.isSpeaking}
                voiceEnabled={speech.voiceEnabled}
                onMicClick={() => {
                  if (speech.isListening) {
                    speech.stopListening();
                  } else {
                    speech.startListening((transcript) => {
                      setInput(transcript);
                    });
                  }
                }}
                onVoiceToggle={speech.toggleVoice}
              />
            </div>

            {/* Calendar sidebar */}
            {isPmMode && scheduleOpen && (
              <div className="cal-sidebar">
                <SchedulePanel
                  sessionId={sessionIdRef.current}
                  refreshNonce={scheduleRefreshNonce}
                  onClose={() => setScheduleOpen(false)}
                  sidebar
                />
              </div>
            )}
          </>
        )}
      </div>

      {/* Modal calendar for non-PM modes */}
      {!isPmMode && scheduleOpen && (
        <SchedulePanel
          sessionId={sessionIdRef.current}
          refreshNonce={scheduleRefreshNonce}
          onClose={() => setScheduleOpen(false)}
        />
      )}

      {historyOpen && (
        <HistoryPanel
          mode={mode}
          currentSessionId={sessionIdRef.current}
          onLoad={handleLoadSession}
          onNew={mode === "personal-manager" ? handleNewPmSession : handleClear}
          onClose={() => setHistoryOpen(false)}
          refreshNonce={scheduleRefreshNonce}
        />
      )}


      {aboutOpen && (
        <AboutMePanel refreshNonce={scheduleRefreshNonce} onClose={() => setAboutOpen(false)} />
      )}

      {guideOpen && user && (
        <TesterGuide onClose={closeGuide} onTry={busy ? undefined : handleAction}
          onFeedback={async (note) => { await reportTurn(sessionIdRef.current, "", "", note); }}
          messagesLeft={user.creditsRemaining} isDemo={user.isDemo} />
      )}

      {traceOpen && (
        <DecisionTracePanel
          sessionId={sessionIdRef.current}
          refreshNonce={scheduleRefreshNonce}
          onClose={() => setTraceOpen(false)}
        />
      )}

    </div>
  );
}

function AccountWorkspace() {
  const { user } = useAuth();
  return <MainApp key={user?.id} />;
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/login" element={<AuthPage key="login" />} />
        <Route path="/signup" element={<AuthPage key="signup" signup />} />
        <Route path="/forgot-password" element={<AccountRecoveryPage key="forgot" mode="forgot" />} />
        <Route path="/verify-email/request" element={<AccountRecoveryPage key="resend" mode="resend" />} />
        <Route path="/verify-email" element={<AccountRecoveryPage key="verify" mode="verify" />} />
        <Route path="/reset-password" element={<AccountRecoveryPage key="reset" mode="reset" />} />
        <Route path="/reminders/off" element={<RemindersOffPage />} />
        <Route path="/invite" element={<InvitePage />} />
        <Route path="/privacy" element={<PrivacyPage />} />
        <Route path="/terms" element={<TermsPage />} />
        <Route path="/account/security" element={<ProtectedRoute><SecurityPage /></ProtectedRoute>} />
        <Route path="/admin" element={<ProtectedRoute><OpsPage /></ProtectedRoute>} />
        <Route path="/demo" element={<ProtectedRoute demo>{null}</ProtectedRoute>} />
        <Route
          path="/app/*"
          element={
            <ProtectedRoute>
              <AccountWorkspace />
            </ProtectedRoute>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AuthProvider>
  );
}
