"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  Bot,
  Check,
  Copy,
  History,
  Maximize2,
  MessageSquarePlus,
  Minimize2,
  RotateCcw,
  Send,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  X,
} from "lucide-react";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { useToast } from "@/components/providers";
import { SafeMarkdown } from "@/components/safe-markdown";
import { dtmApi } from "@/lib/api-client";
import type {
  ChatConversationSummary,
  ChatMessageDTO,
  ChatProposedAction,
  RepositorySummary,
} from "@/lib/types";

const QUICK_PROMPTS = [
  { label: "Explain My Risk", text: "Explain the risk score and highest-risk dependencies in my repository." },
  { label: "Smart Upgrade Advisor", text: "Which dependencies should I upgrade first and why?" },
  { label: "Risk Trends", text: "Compare historical snapshots and explain whether risk improved or deteriorated." },
  { label: "One-Click Risk Report", text: "Generate a formal risk report for my current repository scope." },
];

export function ChatbotWidget() {
  const { showToast } = useToast();
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [showHistory, setShowHistory] = useState(false);

  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>("");
  const [conversations, setConversations] = useState<ChatConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessageDTO[]>([]);
  const [beginnerMode, setBeginnerMode] = useState(false);
  const [suggestions, setSuggestions] = useState<string[]>([]);

  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [lastFailedText, setLastFailedText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<{
    messageId: string;
    actionIndex: number;
    action: ChatProposedAction;
  } | null>(null);
  const [executingAction, setExecutingAction] = useState(false);
  const [executedResultUrl, setExecutedResultUrl] = useState<Record<string, string>>({});

  const endRef = useRef<HTMLDivElement | null>(null);
  const activeConvIdRef = useRef<string | null>(null);
  const initialBootstrapDoneRef = useRef(false);

  useEffect(() => {
    activeConvIdRef.current = activeConvId;
  }, [activeConvId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending, open]);

  const loadBootstrap = useCallback(async () => {
    try {
      const [repoRes, convList] = await Promise.all([
        dtmApi.listRepositories(),
        dtmApi.listChatConversations(),
      ]);
      setRepos(repoRes.items);
      setConversations(convList);
      if (!initialBootstrapDoneRef.current) {
        initialBootstrapDoneRef.current = true;
        if (convList[0] && !activeConvIdRef.current) {
          const detail = await dtmApi.getChatConversation(convList[0].id);
          setActiveConvId(detail.id);
          setMessages(detail.messages);
          setBeginnerMode(detail.beginner_mode);
          setSelectedRepoId(detail.repository_id || "");
        }
      }
    } catch {
      // Quietly handle initial bootstrap when session changes
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadBootstrap();
    }
  }, [open, loadBootstrap]);

  useEffect(() => {
    if (!open) return;
    dtmApi
      .getChatSuggestions(selectedRepoId || undefined)
      .then((res) => setSuggestions(res.suggestions))
      .catch(() => setSuggestions([]));
  }, [open, selectedRepoId]);

  const ensureConversation = async (): Promise<string> => {
    if (activeConvId) return activeConvId;
    const created = await dtmApi.createChatConversation({
      repository_id: selectedRepoId || null,
      beginner_mode: beginnerMode,
    });
    setActiveConvId(created.id);
    setConversations((prev) => [created, ...prev]);
    return created.id;
  };

  const handleNewConversation = async () => {
    setError(null);
    setLastFailedText(null);
    try {
      const created = await dtmApi.createChatConversation({
        repository_id: selectedRepoId || null,
        beginner_mode: beginnerMode,
      });
      setActiveConvId(created.id);
      setMessages([]);
      setConversations((prev) => [created, ...prev]);
      setShowHistory(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start new conversation.");
    }
  };

  const handleSelectConversation = async (id: string) => {
    setError(null);
    try {
      const detail = await dtmApi.getChatConversation(id);
      setActiveConvId(detail.id);
      setMessages(detail.messages);
      setBeginnerMode(detail.beginner_mode);
      setSelectedRepoId(detail.repository_id || "");
      setShowHistory(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversation.");
    }
  };

  const handleDeleteConversation = async () => {
    if (!activeConvId) {
      setMessages([]);
      setConfirmClearOpen(false);
      return;
    }
    try {
      await dtmApi.deleteChatConversation(activeConvId);
      const remaining = conversations.filter((c) => c.id !== activeConvId);
      setConversations(remaining);
      setActiveConvId(null);
      setMessages([]);
      setConfirmClearOpen(false);
      showToast("Conversation cleared", "info");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete conversation.");
    }
  };

  const handleToggleBeginnerMode = async () => {
    const next = !beginnerMode;
    setBeginnerMode(next);
    if (activeConvId) {
      await dtmApi
        .updateChatConversation(activeConvId, { beginner_mode: next })
        .catch(() => {});
    }
  };

  const handleChangeRepoContext = async (nextRepoId: string) => {
    setSelectedRepoId(nextRepoId);
    if (activeConvId) {
      await dtmApi
        .updateChatConversation(
          activeConvId,
          nextRepoId ? { repository_id: nextRepoId } : { clear_repository: true }
        )
        .catch(() => {});
    }
  };

  const sendMessageText = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || sending) return;
    setError(null);
    setLastFailedText(null);
    setSending(true);
    setDraft("");

    const optimisticUser: ChatMessageDTO = {
      id: `temp-${Date.now()}`,
      conversation_id: activeConvId || "pending",
      repository_id: selectedRepoId || null,
      role: "user",
      content: text,
      tool_calls_used: [],
      suggested_actions: [],
      feedback: null,
      provider_metadata: {},
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);

    try {
      const convId = await ensureConversation();
      const assistantMsg = await dtmApi.sendChatMessage(convId, {
        content: text,
        repository_id: selectedRepoId || null,
        beginner_mode: beginnerMode,
      });
      const detail = await dtmApi.getChatConversation(convId);
      setMessages(detail.messages);
      const updatedList = await dtmApi.listChatConversations();
      setConversations(updatedList);
      if (assistantMsg.provider_metadata?.fallback) {
        showToast("Deterministic assistant mode", "info", "Using live workspace records.");
      }
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== optimisticUser.id));
      setLastFailedText(text);
      setError(err instanceof Error ? err.message : "Failed to get assistant response.");
    } finally {
      setSending(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessageText(draft);
    }
  };

  const handleFeedback = async (messageId: string, feedback: "helpful" | "not_helpful") => {
    try {
      const updated = await dtmApi.submitChatFeedback(messageId, feedback);
      setMessages((prev) => prev.map((m) => (m.id === messageId ? updated : m)));
    } catch {
      // ignore transient feedback errors
    }
  };

  const handleExecuteConfirmedAction = async () => {
    if (!confirmAction || !activeConvId) return;
    setExecutingAction(true);
    const resultKey = `${confirmAction.messageId}:${confirmAction.actionIndex}`;
    try {
      const res = await dtmApi.confirmChatAction({
        conversation_id: activeConvId,
        message_id: confirmAction.messageId,
        action_type: confirmAction.action.action_type,
        params: confirmAction.action.params,
      });
      setExecutedResultUrl((prev) => ({
        ...prev,
        [resultKey]: res.download_pdf_url || res.url,
      }));
      const detail = await dtmApi.getChatConversation(activeConvId);
      setMessages(detail.messages);
      showToast("Action executed", "success", res.title || "Completed safely.");
      setConfirmAction(null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Action execution failed.";
      setError(msg);
      showToast("Action failed", "error", msg);
      const detail = await dtmApi.getChatConversation(activeConvId).catch(() => null);
      if (detail) setMessages(detail.messages);
    } finally {
      setExecutingAction(false);
    }
  };

  return (
    <>
      {/* Floating Launcher Button */}
      {!open && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Open Dependency Intelligence Assistant"
          className="fixed bottom-5 right-5 z-40 flex items-center gap-2.5 rounded-full bg-gradient-to-r from-sky-500 to-indigo-600 px-4 py-3 text-sm font-semibold text-white shadow-2xl transition hover:scale-105 hover:from-sky-400 hover:to-indigo-500"
        >
          <Bot className="h-5 w-5" />
          <span className="hidden sm:inline">Dependency Assistant</span>
        </button>
      )}

      {/* Expandable Chat Drawer */}
      {open && (
        <section
          aria-label="Dependency Intelligence Assistant"
          className={`fixed bottom-4 right-4 z-50 flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900 ${
            expanded
              ? "inset-4 sm:inset-auto sm:bottom-5 sm:right-5 sm:h-[82vh] sm:w-[680px]"
              : "inset-x-3 bottom-3 h-[78vh] sm:inset-auto sm:bottom-5 sm:right-5 sm:h-[600px] sm:w-[430px]"
          }`}
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-3 dark:border-slate-800 dark:bg-slate-950">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 text-white">
                <Bot className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <div className="truncate text-sm font-bold text-slate-900 dark:text-white">
                  Dependency Intelligence Assistant
                </div>
                <div className="text-[11px] text-slate-500 dark:text-slate-400">
                  Repository-grounded AI reliability advisor
                </div>
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => setShowHistory((v) => !v)}
                title="Conversation history"
                aria-label="Conversation history"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 dark:text-slate-400 dark:hover:bg-slate-800"
              >
                <History className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => void handleNewConversation()}
                title="New conversation"
                aria-label="New conversation"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 dark:text-slate-400 dark:hover:bg-slate-800"
              >
                <MessageSquarePlus className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setConfirmClearOpen(true)}
                title="Clear or delete conversation"
                aria-label="Clear conversation"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-500/15 hover:text-rose-500 dark:text-slate-400"
              >
                <Trash2 className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                title={expanded ? "Restore size" : "Expand chat"}
                aria-label="Toggle chat size"
                className="hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 dark:text-slate-400 dark:hover:bg-slate-800 sm:inline-flex"
              >
                {expanded ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close assistant"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 dark:text-slate-400 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {/* Context & Mode Bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2 text-xs dark:border-slate-800 dark:bg-slate-900">
            <select
              aria-label="Select repository context for chatbot"
              value={selectedRepoId}
              onChange={(e) => void handleChangeRepoContext(e.target.value)}
              className="max-w-[200px] truncate rounded-lg border border-slate-300 bg-slate-50 px-2 py-1 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              <option value="">All repositories (Portfolio)</option>
              {repos.map((r) => (
                <option key={r.id} value={r.id}>
                  Repo: {r.name}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => void handleToggleBeginnerMode()}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
                beginnerMode
                  ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-500"
                  : "border-slate-300 text-slate-500 dark:border-slate-700 dark:text-slate-400"
              }`}
            >
              <Sparkles className="h-3 w-3" />
              Beginner Mode: {beginnerMode ? "ON" : "OFF"}
            </button>
          </div>

          {/* History Drawer Overlay */}
          {showHistory ? (
            <div className="flex-1 overflow-y-auto p-4 space-y-2">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Saved Conversations ({conversations.length})
                </h3>
                <button
                  type="button"
                  onClick={() => setShowHistory(false)}
                  className="text-xs text-sky-500 hover:underline"
                >
                  Back to chat
                </button>
              </div>
              {conversations.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  No past conversations yet. Start asking questions below!
                </p>
              ) : (
                conversations.map((conv) => (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => void handleSelectConversation(conv.id)}
                    className={`flex w-full items-center justify-between rounded-xl border p-3 text-left text-xs transition ${
                      conv.id === activeConvId
                        ? "border-sky-500 bg-sky-500/10"
                        : "border-slate-200 hover:border-sky-500/40 dark:border-slate-800"
                    }`}
                  >
                    <div className="min-w-0 pr-2">
                      <div className="truncate font-semibold text-slate-900 dark:text-white">
                        {conv.title}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {conv.message_count} messages • {new Date(conv.updated_at).toLocaleString()}
                      </div>
                    </div>
                  </button>
                ))
              )}
            </div>
          ) : (
            /* Messages Area */
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              {messages.length === 0 && (
                <div className="space-y-4">
                  <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950/70 dark:text-slate-300">
                    <div className="font-semibold text-slate-900 dark:text-white">
                      Welcome to Dependency Intelligence Assistant
                    </div>
                    <p className="mt-1">
                      Ask me about your repositories, OSV CVEs, outdated packages, upgrade impact,
                      risk trends, or ask me to prepare a scenario or Risk Report.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-1.5">
                      {QUICK_PROMPTS.map((qp) => (
                        <button
                          key={qp.label}
                          type="button"
                          onClick={() => void sendMessageText(qp.text)}
                          className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-600 hover:bg-sky-500/20 dark:text-sky-300"
                        >
                          {qp.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {suggestions.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        Suggested Questions
                      </div>
                      {suggestions.map((s) => (
                        <button
                          key={s}
                          type="button"
                          onClick={() => void sendMessageText(s)}
                          className="block w-full rounded-xl border border-slate-200 px-3 py-2 text-left text-xs text-slate-700 transition hover:border-sky-500/50 hover:bg-slate-50 dark:border-slate-800 dark:text-slate-300 dark:hover:bg-slate-800/60"
                        >
                          {s}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {messages.map((msg) => {
                const isUser = msg.role === "user";
                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
                  >
                    <div
                      className={`max-w-[90%] rounded-2xl px-3.5 py-2.5 ${
                        isUser
                          ? "bg-sky-600 text-xs text-white"
                          : "border border-slate-200 bg-slate-50 text-slate-800 dark:border-slate-800 dark:bg-slate-950/90 dark:text-slate-200"
                      }`}
                    >
                      {isUser ? (
                        <div className="whitespace-pre-wrap">{msg.content}</div>
                      ) : (
                        <SafeMarkdown content={msg.content} />
                      )}

                      {/* Confirmation Action Cards */}
                      {!isUser && msg.suggested_actions?.length > 0 && (
                        <div className="mt-3 space-y-2 border-t border-slate-200 pt-2.5 dark:border-slate-800">
                          {msg.suggested_actions.map((act, idx) => {
                            const actionKey = `${msg.id}:${idx}`;
                            const resultUrl = executedResultUrl[actionKey];
                            return (
                              <div
                                key={`${msg.id}-${act.action_type}-${idx}`}
                                className="rounded-xl border border-indigo-500/40 bg-indigo-500/10 p-2.5 text-xs"
                              >
                                <div className="font-semibold text-indigo-700 dark:text-indigo-300">
                                  {act.title}
                                </div>
                                <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-300">
                                  {act.description}
                                </p>
                                {resultUrl ? (
                                  <Link
                                    href={resultUrl.startsWith("/api/") ? "/reports" : resultUrl}
                                    className="mt-2 inline-block font-semibold text-emerald-500 hover:underline"
                                  >
                                    Executed — Open Result →
                                  </Link>
                                ) : act._consumed ? (
                                  <span className="mt-2 inline-block rounded bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
                                    Executed (Confirmed)
                                  </span>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setConfirmAction({
                                        messageId: msg.id,
                                        actionIndex: idx,
                                        action: act,
                                      })
                                    }
                                    className="mt-2 rounded-lg bg-indigo-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-indigo-500"
                                  >
                                    Review &amp; Confirm Action
                                  </button>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>

                    {/* Assistant Controls: Provider badge, Tools badge, Copy, Feedback */}
                    {!isUser && (
                      <div className="mt-1 flex flex-wrap items-center gap-2 px-1 text-[11px] text-slate-500">
                        {msg.provider_metadata?.provider && (
                          <span className="rounded bg-slate-200/70 px-1.5 py-0.5 font-mono text-[10px] text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            {msg.provider_metadata.fallback
                              ? "deterministic-fallback"
                              : `${msg.provider_metadata.provider}${
                                  msg.provider_metadata.model && msg.provider_metadata.model !== "none"
                                    ? ` · ${msg.provider_metadata.model}`
                                    : ""
                                }`}
                          </span>
                        )}
                        {msg.tool_calls_used?.length > 0 && (
                          <span className="font-mono text-[10px] text-sky-500">
                            Tools: {msg.tool_calls_used.join(", ")}
                          </span>
                        )}
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(msg.content);
                              setCopiedId(msg.id);
                              setTimeout(() => setCopiedId(null), 1500);
                            } catch {
                              showToast("Clipboard unavailable", "error", "Copy text manually from the response.");
                            }
                          }}
                          aria-label="Copy response"
                          className="inline-flex items-center gap-1 hover:text-slate-900 dark:hover:text-white"
                        >
                          {copiedId === msg.id ? (
                            <Check className="h-3 w-3 text-emerald-500" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleFeedback(msg.id, "helpful")}
                          aria-label="Helpful"
                          className={`hover:text-emerald-500 ${
                            msg.feedback === "helpful" ? "text-emerald-500" : ""
                          }`}
                        >
                          <ThumbsUp className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleFeedback(msg.id, "not_helpful")}
                          aria-label="Not helpful"
                          className={`hover:text-rose-500 ${
                            msg.feedback === "not_helpful" ? "text-rose-500" : ""
                          }`}
                        >
                          <ThumbsDown className="h-3 w-3" />
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}

              {sending && (
                <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                  <span className="h-2 w-2 animate-bounce rounded-full bg-sky-500" />
                  <span className="h-2 w-2 animate-bounce rounded-full bg-sky-500 [animation-delay:0.15s]" />
                  <span className="h-2 w-2 animate-bounce rounded-full bg-sky-500 [animation-delay:0.3s]" />
                  <span>Querying workspace tools &amp; analyzing...</span>
                </div>
              )}

              {error && (
                <div
                  role="alert"
                  className="flex items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-500"
                >
                  <span>{error}</span>
                  {lastFailedText && (
                    <button
                      type="button"
                      onClick={() => void sendMessageText(lastFailedText)}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-rose-500/40 px-2 py-1 font-semibold hover:bg-rose-500/20"
                    >
                      <RotateCcw className="h-3 w-3" /> Retry
                    </button>
                  )}
                </div>
              )}

              <div ref={endRef} />
            </div>
          )}

          {/* Input Composer */}
          {!showHistory && (
            <div className="border-t border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950">
              <div className="flex items-end gap-2">
                <textarea
                  rows={2}
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="Ask about CVEs, dependencies, upgrade impacts, or reports... (Enter to send)"
                  className="max-h-28 min-h-[42px] flex-1 resize-none rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 placeholder-slate-400 focus:border-sky-500 focus:outline-none dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                />
                <button
                  type="button"
                  disabled={sending || !draft.trim()}
                  onClick={() => void sendMessageText(draft)}
                  aria-label="Send message"
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-sky-500 text-slate-950 transition hover:bg-sky-400 disabled:opacity-50"
                >
                  <Send className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}
        </section>
      )}

      <ConfirmDialog
        open={confirmClearOpen}
        title="Clear conversation history?"
        description="This permanently deletes the current conversation and all stored assistant messages."
        confirmLabel="Delete conversation"
        danger
        onConfirm={() => void handleDeleteConversation()}
        onCancel={() => setConfirmClearOpen(false)}
      />

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={confirmAction?.action.title || "Confirm Assistant Action"}
        description={
          confirmAction?.action.description ||
          "Confirm executing this validated action against your repository."
        }
        confirmLabel="Confirm & Execute"
        busy={executingAction}
        onConfirm={() => void handleExecuteConfirmedAction()}
        onCancel={() => setConfirmAction(null)}
      />
    </>
  );
}
