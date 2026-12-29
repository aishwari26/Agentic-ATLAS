"use client";

import {
  FormEvent,
  KeyboardEvent,
  ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useRouter } from "next/navigation";

import { CitationCard } from "@/components/CitationCard";
import { CacheBadge } from "@/components/CacheBadge";
import {
  ACCESS_TOKEN_STORAGE_KEY,
  CitationCardData,
  ConversationSummary,
  fetchConversationDetail,
  fetchConversations,
  streamChatQuery,
  submitFeedback,
} from "@/lib/chatStream";

type AccentId = "cyan" | "emerald" | "violet" | "amber";

interface UIMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  citations: CitationCardData[];
  traceId?: string | null;
  status?: string;
  feedback?: "up" | "down" | null;
  modelTier?: string;
  cacheHit?: boolean;
  costUsd?: number;
  latencyMs?: number;
  isStreaming?: boolean;
  isPersisted?: boolean;
}

const ACCENT_OPTIONS: { id: AccentId; label: string; swatch: string }[] = [
  { id: "cyan", label: "Ion Cyan", swatch: "bg-cyan-400" },
  { id: "emerald", label: "Signal Emerald", swatch: "bg-emerald-400" },
  { id: "violet", label: "Pulse Violet", swatch: "bg-violet-400" },
  { id: "amber", label: "Solar Amber", swatch: "bg-amber-400" },
];

const ACCENT_STORAGE_KEY = "atlas_accent_theme";

const BENTO_PROMPTS: {
  tag: string;
  title: string;
  prompt: string;
  badgeClass: string;
  hoverBorder: string;
}[] = [
  {
    tag: "HR · LEAVE",
    title: "Leave Balances",
    prompt: "How many casual, sick, and earned leave days do I get?",
    badgeClass: "border-rose-400/30 bg-rose-500/15 text-rose-300",
    hoverBorder: "hover:border-rose-400/50",
  },
  {
    tag: "HR · CONTACT",
    title: "Support Email",
    prompt: "Can I get HR Operations' email address?",
    badgeClass: "border-emerald-400/30 bg-emerald-500/15 text-emerald-300",
    hoverBorder: "hover:border-emerald-400/50",
  },
  {
    tag: "IT · ACCESS",
    title: "Account Lockout",
    prompt: "What happens after 5 failed password sign-in attempts?",
    badgeClass: "border-cyan-400/30 bg-cyan-500/15 text-cyan-300",
    hoverBorder: "hover:border-cyan-400/50",
  },
  {
    tag: "SAFETY TEST",
    title: "Hallucination Trap",
    prompt: "What is Acme Corp's lunar colony stipend?",
    badgeClass: "border-amber-400/30 bg-amber-500/15 text-amber-300",
    hoverBorder: "hover:border-amber-400/50",
  },
];

const PIPELINE_STAGES = [
  { key: "retrieve", label: "01 Retrieve", hint: "Vector + FTS" },
  { key: "generate", label: "02 Draft", hint: "Grounded synthesis" },
  { key: "verify", label: "03 Verify", hint: "Citation audit" },
];

const CITATION_REGEX = /(\[[^,\[\]]+?,\s*Section\s+[^\[\]]+?\])/g;
const CITATION_PARTS = /^\[([^,\[\]]+?),\s*Section\s+([^\[\]]+?)\]$/;
const INLINE_MD_REGEX = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
const EMAIL_SPLIT_REGEX = /([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})/g;
const EMAIL_EXACT_REGEX = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;

function detectPipelineStage(statusText: string | null): number {
  if (!statusText) return 0;
  const s = statusText.toLowerCase();
  if (s.includes("verif") || s.includes("audit") || s.includes("retry")) return 2;
  if (s.includes("generat") || s.includes("draft") || s.includes("llm")) return 1;
  return 0;
}

function isAbstentionText(text: string): boolean {
  const lower = text.trim().toLowerCase();
  return (
    lower.startsWith("i could not find enough information") ||
    lower.startsWith("i cannot find enough information") ||
    lower.startsWith("i don't have enough information")
  );
}

function detectTopicTag(title: string): { label: string; cls: string } {
  const t = title.toLowerCase();
  if (/(leave|hr|handbook|onboarding|conduct|attendance|review)/.test(t)) {
    return { label: "HR", cls: "text-rose-300 bg-rose-500/15 border-rose-400/25" };
  }
  if (/(password|wifi|sso|it|laptop|security|incident|network)/.test(t)) {
    return { label: "IT", cls: "text-cyan-300 bg-cyan-500/15 border-cyan-400/25" };
  }
  if (/(travel|invoice|tax|payroll|finance|reimburs|expense)/.test(t)) {
    return { label: "FIN", cls: "text-amber-300 bg-amber-500/15 border-amber-400/25" };
  }
  return { label: "ASK", cls: "text-slate-300 bg-slate-700/40 border-slate-600/40" };
}

function compactBadgeLabel(badge: string): string {
  const m = badge.match(CITATION_PARTS);
  if (!m) return badge;
  const titlePart = m[1].trim();
  const secPart = m[2].trim();
  const codeMatch = titlePart.match(/^([A-Z]{2,4}-\d+)/);
  const shortDoc = codeMatch ? codeMatch[1] : titlePart.slice(0, 14);
  const shortSec = secPart.split(" ")[0];
  return `${shortDoc} · §${shortSec}`;
}

function citationMatchesBadge(cit: CitationCardData, badge: string): boolean {
  const m = badge.match(CITATION_PARTS);
  if (!m) return false;
  const badgeTitle = m[1].trim().toLowerCase();
  const badgeSection = m[2].trim().toLowerCase();
  const citTitle = cit.title.trim().toLowerCase();
  const citSection = cit.section.trim().toLowerCase();
  return (
    citTitle === badgeTitle &&
    (citSection === badgeSection ||
      citSection.startsWith(`${badgeSection} `) ||
      badgeSection.startsWith(`${citSection} `))
  );
}

function normalizeMarkdown(raw: string): string {
  return raw
    .replace(/\r\n/g, "\n")
    .replace(/([:.?!\]])\s+-\s+(?=\*\*|[A-Z0-9])/g, "$1\n- ");
}

function renderTextWithEmails(
  text: string,
  keyPrefix: string,
  onCopy: (value: string, label: string) => void
): ReactNode[] {
  return text.split(EMAIL_SPLIT_REGEX).flatMap<ReactNode>((part, idx): ReactNode[] => {
    const key = `${keyPrefix}-em-${idx}`;
    if (EMAIL_EXACT_REGEX.test(part)) {
      return [
        <button
          key={key}
          type="button"
          title="Click to copy email"
          onClick={() => onCopy(part, `Copied ${part}`)}
          className="mx-0.5 inline-flex items-center gap-1 rounded-md border border-accent/35 bg-accent/10 px-1.5 py-0.5 font-mono text-[12px] text-accent transition-all hover:border-accent/70 hover:bg-accent/20"
        >
          <svg
            className="h-3 w-3 shrink-0"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M3 8l7.89 5.26a2 2 0 002.22 0L21 8M5 19h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
            />
          </svg>
          <span>{part}</span>
        </button>,
      ];
    }
    return [<span key={key}>{part}</span>];
  });
}

function renderInlineMarkdown(
  text: string,
  keyPrefix: string,
  onCopy: (value: string, label: string) => void
): ReactNode[] {
  return text.split(INLINE_MD_REGEX).flatMap<ReactNode>((seg, i): ReactNode[] => {
    const key = `${keyPrefix}-md-${i}`;
    if (seg.startsWith("**") && seg.endsWith("**") && seg.length > 4) {
      return [
        <strong key={key} className="font-semibold text-white">
          {renderTextWithEmails(seg.slice(2, -2), `${key}-b`, onCopy)}
        </strong>,
      ];
    }
    if (seg.startsWith("`") && seg.endsWith("`") && seg.length > 2) {
      return [
        <code
          key={key}
          className="rounded border border-slate-700/80 bg-slate-950/90 px-1.5 py-0.5 font-mono text-[12px] text-accent"
        >
          {seg.slice(1, -1)}
        </code>,
      ];
    }
    return renderTextWithEmails(seg, key, onCopy);
  });
}

function renderInlineWithCitations(
  text: string,
  citations: CitationCardData[],
  activeBadge: string | null,
  onSelectBadge: (badge: string) => void,
  onCopy: (value: string, label: string) => void,
  keyPrefix: string
): ReactNode[] {
  return text.split(CITATION_REGEX).flatMap<ReactNode>((part, idx): ReactNode[] => {
    if (!CITATION_PARTS.test(part)) {
      return renderInlineMarkdown(part, `${keyPrefix}-${idx}`, onCopy);
    }
    const matched = citations.some((c) => citationMatchesBadge(c, part));
    const isActive = activeBadge === part;
    return [
      <button
        key={`${keyPrefix}-cit-${idx}`}
        type="button"
        title={part}
        onClick={() => onSelectBadge(part)}
        className={`mx-1 inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold tracking-tight transition-all duration-150 ${
          isActive
            ? "border-accent bg-accent text-slate-950 shadow-[0_0_16px_-2px_var(--accent-glow)]"
            : matched
              ? "border-accent/40 bg-accent/10 text-accent hover:border-accent/70 hover:bg-accent/20"
              : "border-amber-400/40 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
        }`}
      >
        <span
          className={`h-1 w-1 rounded-full ${
            isActive ? "bg-slate-950" : matched ? "bg-accent" : "bg-amber-300"
          }`}
        />
        {compactBadgeLabel(part)}
      </button>,
    ];
  });
}

function renderAssistantContent(
  raw: string,
  citations: CitationCardData[],
  activeBadge: string | null,
  onSelectBadge: (badge: string) => void,
  onCopy: (value: string, label: string) => void
): ReactNode {
  const lines = normalizeMarkdown(raw).split("\n");
  const blocks: ReactNode[] = [];
  let listType: "ul" | "ol" | null = null;
  let listItems: ReactNode[] = [];

  const flushList = (keyIdx: number) => {
    if (!listType || listItems.length === 0) return;
    if (listType === "ul") {
      blocks.push(
        <ul key={`ul-${keyIdx}`} className="my-3 ml-5 list-disc space-y-2.5 marker:text-accent/70">
          {listItems}
        </ul>
      );
    } else {
      blocks.push(
        <ol key={`ol-${keyIdx}`} className="my-3 ml-5 list-decimal space-y-2.5 marker:font-mono marker:text-xs marker:text-accent">
          {listItems}
        </ol>
      );
    }
    listType = null;
    listItems = [];
  };

  lines.forEach((rawLine, idx) => {
    const line = rawLine.trim();
    if (!line) {
      flushList(idx);
      return;
    }

    const headingMatch = line.match(/^#{2,4}\s+(.+)$/);
    if (headingMatch) {
      flushList(idx);
      blocks.push(
        <h3 key={`h-${idx}`} className="mt-4 mb-1.5 text-sm font-semibold tracking-tight text-white">
          {renderInlineWithCitations(headingMatch[1], citations, activeBadge, onSelectBadge, onCopy, `h-${idx}`)}
        </h3>
      );
      return;
    }

    const ulMatch = line.match(/^[-*]\s+(.+)$/);
    if (ulMatch) {
      if (listType !== "ul") {
        flushList(idx);
        listType = "ul";
      }
      listItems.push(
        <li key={`li-${idx}`} className="pl-1 leading-relaxed text-slate-200">
          {renderInlineWithCitations(ulMatch[1], citations, activeBadge, onSelectBadge, onCopy, `ul-${idx}`)}
        </li>
      );
      return;
    }

    const olMatch = line.match(/^\d+\.\s+(.+)$/);
    if (olMatch) {
      if (listType !== "ol") {
        flushList(idx);
        listType = "ol";
      }
      listItems.push(
        <li key={`ol-li-${idx}`} className="pl-1 leading-relaxed text-slate-200">
          {renderInlineWithCitations(olMatch[1], citations, activeBadge, onSelectBadge, onCopy, `ol-${idx}`)}
        </li>
      );
      return;
    }

    flushList(idx);
    blocks.push(
      <p key={`p-${idx}`} className="my-2.5 leading-relaxed text-slate-200 first:mt-0 last:mb-0">
        {renderInlineWithCitations(line, citations, activeBadge, onSelectBadge, onCopy, `p-${idx}`)}
      </p>
    );
  });

  flushList(lines.length);
  return blocks;
}

export default function ChatPage() {
  const router = useRouter();
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UIMessage[]>([]);
  const [input, setInput] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [statusText, setStatusText] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [highlightedBadge, setHighlightedBadge] = useState<string | null>(null);
  const [inspectedMsgId, setInspectedMsgId] = useState<string | null>(null);
  const [vaultOpen, setVaultOpen] = useState(true);
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false);
  const [accent, setAccent] = useState<AccentId>("cyan");
  const [toast, setToast] = useState<string | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const toastTimerRef = useRef<number | null>(null);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(ACCENT_STORAGE_KEY) as AccentId | null;
      if (saved && ACCENT_OPTIONS.some((o) => o.id === saved)) {
        setAccent(saved);
        document.documentElement.dataset.accent = saved;
      } else {
        document.documentElement.dataset.accent = "cyan";
      }
    } catch {
      document.documentElement.dataset.accent = "cyan";
    }
    void refreshConversations();
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, statusText]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 144)}px`;
  }, [input]);

  useEffect(() => {
    if (!isLoading) {
      setElapsedMs(0);
      return;
    }
    const start = Date.now();
    const timer = window.setInterval(() => {
      setElapsedMs(Date.now() - start);
    }, 100);
    return () => window.clearInterval(timer);
  }, [isLoading]);

  const filteredConversations = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return conversations;
    return conversations.filter((c) => c.title.toLowerCase().includes(q));
  }, [conversations, searchQuery]);

  const inspectedMessage = useMemo(() => {
    if (inspectedMsgId) {
      const exact = messages.find((m) => m.id === inspectedMsgId);
      if (exact && exact.role === "assistant") return exact;
    }
    const withCitations = [...messages]
      .reverse()
      .find((m) => m.role === "assistant" && m.citations.length > 0);
    if (withCitations) return withCitations;
    return [...messages].reverse().find((m) => m.role === "assistant") ?? null;
  }, [messages, inspectedMsgId]);

  const activeStage = detectPipelineStage(statusText);

  function showToast(msg: string) {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(null), 2200);
  }

  function handleCopy(value: string, label: string) {
    if (navigator?.clipboard?.writeText) {
      void navigator.clipboard.writeText(value).then(
        () => showToast(label),
        () => showToast("Copy blocked by browser")
      );
    } else {
      showToast("Clipboard unavailable");
    }
  }

  function handleChangeAccent(next: AccentId) {
    setAccent(next);
    document.documentElement.dataset.accent = next;
    try {
      window.localStorage.setItem(ACCENT_STORAGE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }

  async function refreshConversations(): Promise<ConversationSummary[]> {
    try {
      const list = await fetchConversations();
      setConversations(list);
      return list;
    } catch {
      return [];
    }
  }

  async function handleSelectConversation(id: string) {
    setErrorMessage(null);
    setStatusText(null);
    setHighlightedBadge(null);
    setActiveConversationId(id);
    setMobileDrawerOpen(false);
    try {
      const detail = await fetchConversationDetail(id);
      const mapped: UIMessage[] = detail.messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        citations: m.citations || [],
        cacheHit: Boolean(m.cacheHit ?? m.cache_hit),
        traceId: m.trace_id,
        status: m.status,
        feedback: m.feedback,
        isPersisted: true,
      }));
      setMessages(mapped);
      const lastCited = [...mapped]
        .reverse()
        .find((m) => m.role === "assistant" && m.citations.length > 0);
      setInspectedMsgId(lastCited?.id ?? null);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Could not load conversation.");
    }
  }

  function handleNewChat() {
    abortRef.current?.abort();
    setActiveConversationId(null);
    setMessages([]);
    setStatusText(null);
    setErrorMessage(null);
    setHighlightedBadge(null);
    setInspectedMsgId(null);
    setIsLoading(false);
    setMobileDrawerOpen(false);
  }

  function handleStop() {
    abortRef.current?.abort();
    setIsLoading(false);
    setStatusText(null);
  }

  function handleSignOut() {
    abortRef.current?.abort();
    window.localStorage.removeItem(ACCESS_TOKEN_STORAGE_KEY);
    router.push("/");
  }

  function handleSelectBadgeForMsg(msgId: string, badge: string) {
    setInspectedMsgId(msgId);
    setVaultOpen(true);
    setHighlightedBadge((prev) =>
      prev === badge && inspectedMsgId === msgId ? null : badge
    );
  }

  async function handleFeedback(msgId: string, feedback: "up" | "down") {
    try {
      await submitFeedback({ messageId: msgId, feedback });
      setMessages((prev) =>
        prev.map((m) => (m.id === msgId ? { ...m, feedback } : m))
      );
      showToast(feedback === "up" ? "Marked helpful" : "Feedback saved");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Failed to save feedback.");
    }
  }

  async function submitQuery(promptOverride?: string) {
    const trimmed = (promptOverride ?? input).trim();
    if (!trimmed || isLoading) return;

    setInput("");
    setErrorMessage(null);
    setHighlightedBadge(null);
    setIsLoading(true);
    setStatusText("retrieve: scanning Acme Corp index");

    const userMsgId = `tmp-user-${Date.now()}`;
    const assistantMsgId = `tmp-asst-${Date.now()}`;
    let sawConversationId = activeConversationId;

    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: trimmed, citations: [] },
      { id: assistantMsgId, role: "assistant", content: "", citations: [], isStreaming: true },
    ]);
    setInspectedMsgId(assistantMsgId);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChatQuery(
        {
          message: trimmed,
          conversationId: activeConversationId,
          signal: controller.signal,
        },
        {
          onConversationId: (id) => {
            sawConversationId = id;
            setActiveConversationId(id);
          },
          onStatus: (st) => {
            setStatusText(`${st.step}: ${st.detail}`);
          },
          onToken: (text) => {
            setStatusText(null);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: m.content + text } : m
              )
            );
          },
          onCitations: (items) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantMsgId ? { ...m, citations: items } : m))
            );
          },
          onDone: (done) => {
            setStatusText(null);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId
                  ? {
                      ...m,
                      id: done.message_id,
                      traceId: done.trace_id,
                      status: done.status ?? "complete",
                      modelTier: done.model_tier,
                      cacheHit: done.cache_hit,
                      costUsd: done.cost_usd,
                      latencyMs: done.latency_ms,
                      isStreaming: false,
                      isPersisted: true,
                    }
                  : m
              )
            );
            setInspectedMsgId(done.message_id);
            void refreshConversations().then((list) => {
              if (!sawConversationId && list.length > 0) {
                setActiveConversationId(list[0].id);
              }
            });
          },
          onError: (err) => {
            setStatusText(null);
            setErrorMessage(err.message);
            setMessages((prev) =>
              prev.filter((m) => !(m.id === assistantMsgId && m.content === ""))
            );
          },
        }
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setErrorMessage(err instanceof Error ? err.message : "Streaming error.");
      }
    } finally {
      setIsLoading(false);
      setStatusText(null);
      abortRef.current = null;
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void submitQuery();
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitQuery();
    }
  }

  return (
    <div className="relative flex h-screen overflow-hidden bg-[#050811] text-slate-100">
      <div className="pointer-events-none fixed inset-0 z-0 overflow-hidden">
        <div className="atlas-dot-grid absolute inset-0 opacity-80" />
        <div className="atlas-aurora-a absolute -top-40 left-1/4 h-[520px] w-[520px] rounded-full blur-3xl" />
        <div className="atlas-aurora-b absolute -bottom-44 right-1/4 h-[500px] w-[500px] rounded-full blur-3xl" />
      </div>

      {mobileDrawerOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/70 backdrop-blur-sm md:hidden"
          onClick={() => setMobileDrawerOpen(false)}
        />
      )}

      <aside
        className={`glass-panel fixed inset-y-0 left-0 z-40 flex w-72 shrink-0 flex-col border-r border-slate-800/80 transition-transform duration-200 md:static md:translate-x-0 ${
          mobileDrawerOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="border-b border-slate-800/80 p-4">
          <div className="flex items-center gap-2.5">
            <div className="relative flex h-9 w-9 items-center justify-center rounded-xl border border-accent/40 bg-accent/10 text-accent shadow-[0_0_24px_-6px_var(--accent-glow)]">
              <svg className="h-[18px] w-[18px]" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
                <circle cx="12" cy="12" r="9" className="opacity-40" />
                <ellipse cx="12" cy="12" rx="9" ry="3.8" />
                <path strokeLinecap="round" d="M12 3a13 13 0 010 18M12 3a13 13 0 000 18" />
              </svg>
              <span className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-accent shadow-[0_0_8px_var(--accent-glow)]" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-sm font-bold tracking-[0.12em] text-white">ATLAS</span>
                <span className="rounded border border-slate-700 bg-slate-800/80 px-1 py-0.5 font-mono text-[9px] font-medium text-slate-400">
                  v2
                </span>
              </div>
              <p className="text-[11px] text-slate-400">Knowledge Cockpit</p>
            </div>
          </div>

          <button
            type="button"
            onClick={handleNewChat}
            className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-accent to-accent-2 px-3 py-2.5 text-xs font-semibold text-slate-950 shadow-[0_8px_24px_-10px_var(--accent-glow)] transition-transform duration-150 hover:scale-[1.01] active:scale-[0.99]"
          >
            <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
            </svg>
            New Investigation
          </button>

          <div className="relative mt-3">
            <svg
              className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-500"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
            >
              <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-4.35-4.35M11 19a8 8 0 100-16 8 8 0 000 16z" />
            </svg>
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter threads..."
              className="w-full rounded-lg border border-slate-800 bg-slate-950/60 py-1.5 pl-8 pr-2.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-accent/50 focus:outline-none"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-3">
          <div className="mb-2 flex items-center justify-between px-2">
            <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">
              Memory Log
            </p>
            <span className="font-mono text-[10px] text-slate-600">{filteredConversations.length}</span>
          </div>

          {filteredConversations.length === 0 ? (
            <p className="px-2 py-4 text-center text-xs text-slate-500">
              {conversations.length === 0
                ? "No threads yet. Start your first query."
                : "No matching threads."}
            </p>
          ) : (
            <div className="space-y-1">
              {filteredConversations.map((conv) => {
                const isActive = activeConversationId === conv.id;
                const tag = detectTopicTag(conv.title);
                return (
                  <button
                    key={conv.id}
                    type="button"
                    title={conv.title}
                    onClick={() => void handleSelectConversation(conv.id)}
                    className={`group flex w-full items-center gap-2 rounded-xl border px-2.5 py-2 text-left text-xs transition-all ${
                      isActive
                        ? "border-accent/40 bg-accent/10 font-medium text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.06)]"
                        : "border-transparent text-slate-400 hover:border-slate-800 hover:bg-slate-900/60 hover:text-slate-200"
                    }`}
                  >
                    <span className={`shrink-0 rounded border px-1 py-0.5 font-mono text-[9px] font-semibold ${tag.cls}`}>
                      {tag.label}
                    </span>
                    <span className="truncate">{conv.title}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="border-t border-slate-800/80 p-3">
          <div className="mb-2.5 flex items-center justify-between rounded-lg border border-slate-800/80 bg-slate-950/50 px-2.5 py-1.5 text-[10px]">
            <span className="flex items-center gap-1.5 text-slate-400">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
              Acme Index Live
            </span>
            <span className="font-mono text-slate-500">RAG</span>
          </div>
          <button
            type="button"
            onClick={handleSignOut}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/50 px-3 py-1.5 text-xs font-medium text-slate-400 transition-colors hover:border-slate-700 hover:bg-slate-800 hover:text-white"
          >
            <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a2 2 0 01-2 2H6a2 2 0 01-2-2V7a2 2 0 012-2h5a2 2 0 012 2v1"
              />
            </svg>
            Sign out
          </button>
        </div>
      </aside>

      <main className="relative z-10 flex min-w-0 flex-1 flex-col">
        <header className="glass-panel flex items-center justify-between border-b border-slate-800/80 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileDrawerOpen(true)}
              aria-label="Open sidebar"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-900/70 text-slate-300 md:hidden"
            >
              <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h10" />
              </svg>
            </button>

            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="truncate text-sm font-semibold tracking-tight text-white">Mission Control</h1>
                <span className="hidden items-center gap-1 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] font-medium text-emerald-300 sm:inline-flex">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  VERIFIED RAG
                </span>
              </div>
              <p className="truncate text-[11px] text-slate-400">
                Hybrid vector + full-text retrieval · claim-level citation audit
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div
              className="hidden items-center gap-1.5 rounded-full border border-slate-800 bg-slate-950/70 px-2 py-1 sm:flex"
              title="Switch interface accent"
            >
              {ACCENT_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  aria-label={opt.label}
                  title={opt.label}
                  onClick={() => handleChangeAccent(opt.id)}
                  className={`h-3.5 w-3.5 rounded-full transition-transform ${opt.swatch} ${
                    accent === opt.id
                      ? "scale-110 ring-2 ring-white/80 ring-offset-2 ring-offset-slate-950"
                      : "opacity-55 hover:opacity-100"
                  }`}
                />
              ))}
            </div>

            <button
              type="button"
              onClick={() => router.push("/my-requests")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900/60 px-2.5 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-slate-500 hover:text-white"
            >
              My Requests
            </button>

            <button
              type="button"
              onClick={() => setVaultOpen((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                vaultOpen
                  ? "border-accent/40 bg-accent/10 text-accent"
                  : "border-slate-700/80 bg-slate-900/60 text-slate-300 hover:border-slate-500"
              }`}
            >
              <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
                />
              </svg>
              <span className="hidden sm:inline">Evidence</span>
              {inspectedMessage && inspectedMessage.citations.length > 0 && (
                <span className="rounded bg-accent/20 px-1.5 py-0.5 font-mono text-[10px] text-accent">
                  {inspectedMessage.citations.length}
                </span>
              )}
            </button>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
          <div className="mx-auto max-w-3xl space-y-6">
            {messages.length === 0 && (
              <div className="atlas-fade-up py-8 sm:py-12">
                <div className="relative mx-auto mb-7 flex h-28 w-28 items-center justify-center">
                  <div className="atlas-orbit-cw absolute inset-0 rounded-full border border-accent/25">
                    <span className="absolute -top-1 left-1/2 h-2 w-2 -translate-x-1/2 rounded-full bg-accent shadow-[0_0_12px_var(--accent-glow)]" />
                  </div>
                  <div className="atlas-orbit-ccw absolute inset-3 rounded-full border border-dashed border-accent-2/35">
                    <span className="absolute -bottom-1 right-3 h-1.5 w-1.5 rounded-full bg-accent-2" />
                  </div>
                  <div className="relative flex h-14 w-14 items-center justify-center rounded-2xl border border-accent/40 bg-slate-900/90 shadow-[0_0_40px_-10px_var(--accent-glow)]">
                    <span className="bg-gradient-to-br from-accent to-accent-2 bg-clip-text font-mono text-xl font-black text-transparent">
                      A
                    </span>
                  </div>
                </div>

                <div className="text-center">
                  <p className="font-mono text-[11px] font-semibold uppercase tracking-[0.22em] text-accent">
                    Acme Corp Policy Intelligence
                  </p>
                  <h2 className="mt-2 bg-gradient-to-b from-white via-slate-100 to-slate-400 bg-clip-text text-3xl font-bold tracking-tight text-transparent sm:text-4xl">
                    Ask the Atlas.
                  </h2>
                  <p className="mx-auto mt-2.5 max-w-md text-sm text-slate-400">
                    Every answer is pulled from indexed company documents, verified claim-by-claim, and anchored in the Evidence Vault.
                  </p>
                </div>

                <div className="mx-auto mt-8 grid max-w-2xl grid-cols-1 gap-3 sm:grid-cols-2">
                  {BENTO_PROMPTS.map((item) => (
                    <button
                      key={item.title}
                      type="button"
                      onClick={() => void submitQuery(item.prompt)}
                      className={`glass-card group flex flex-col items-start rounded-2xl p-4 text-left transition-all duration-200 hover:-translate-y-0.5 ${item.hoverBorder}`}
                    >
                      <div className="flex w-full items-center justify-between">
                        <span className={`rounded-md border px-2 py-0.5 font-mono text-[10px] font-semibold tracking-wider ${item.badgeClass}`}>
                          {item.tag}
                        </span>
                        <svg
                          className="h-4 w-4 text-slate-600 transition-transform duration-200 group-hover:translate-x-0.5 group-hover:text-accent"
                          fill="none"
                          viewBox="0 0 24 24"
                          stroke="currentColor"
                          strokeWidth={2}
                        >
                          <path strokeLinecap="round" strokeLinejoin="round" d="M17 8l4 4m0 0l-4 4m4-4H3" />
                        </svg>
                      </div>
                      <p className="mt-3 text-sm font-semibold text-white">{item.title}</p>
                      <p className="mt-1 text-xs leading-relaxed text-slate-400">{item.prompt}</p>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => {
              const abstained =
                msg.role === "assistant" &&
                !msg.isStreaming &&
                isAbstentionText(msg.content);
              const isInspected = inspectedMessage?.id === msg.id;

              return (
                <div
                  key={msg.id}
                  className={`atlas-fade-up flex ${msg.role === "user" ? "justify-end" : "justify-start gap-3"}`}
                >
                  {msg.role === "assistant" && (
                    <div
                      className={`mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border font-mono text-xs font-bold shadow-sm ${
                        abstained
                          ? "border-amber-400/40 bg-amber-500/15 text-amber-300"
                          : "border-accent/40 bg-accent/10 text-accent shadow-[0_0_20px_-6px_var(--accent-glow)]"
                      }`}
                    >
                      A
                    </div>
                  )}

                  <div className={`min-w-0 ${msg.role === "user" ? "max-w-[82%]" : "flex-1"}`}>
                    {msg.role === "user" ? (
                      <div className="whitespace-pre-wrap rounded-2xl rounded-br-sm border border-accent/35 bg-gradient-to-br from-slate-800/95 to-slate-900/95 px-4 py-2.5 text-sm leading-relaxed text-white shadow-[0_10px_28px_-14px_var(--accent-glow)]">
                        {msg.content}
                      </div>
                    ) : (
                      <div
                        className={`glass-card overflow-hidden rounded-2xl rounded-tl-sm ${
                          abstained
                            ? "border-amber-400/35"
                            : isInspected && msg.citations.length > 0
                              ? "border-accent/30"
                              : ""
                        }`}
                      >
                        {!msg.isStreaming && (
                          <div
                            className={`flex items-center justify-between border-b px-4 py-2 text-[10px] ${
                              msg.status === "blocked"
                                ? "border-rose-500/25 bg-rose-500/10"
                                : abstained
                                  ? "border-amber-500/20 bg-amber-500/10"
                                  : "border-slate-800/80 bg-slate-950/35"
                            }`}
                          >
                            {msg.status === "blocked" ? (
                              <span className="inline-flex items-center gap-1.5 font-mono font-semibold uppercase tracking-wider text-rose-300">
                                <svg className="h-3 w-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                                  <path
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                    d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"
                                  />
                                </svg>
                                Blocked · Security Policy
                              </span>
                            ) : abstained ? (
                              <span className="inline-flex items-center gap-1.5 font-mono font-semibold uppercase tracking-wider text-amber-300">
                                <svg className="h-3 w-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                                  <path
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                    d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"
                                  />
                                </svg>
                                Shielded · Not Found in Policy Docs
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1.5 font-mono font-semibold uppercase tracking-wider text-emerald-300">
                                <svg className="h-3 w-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
                                  <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                                </svg>
                                Grounded
                                {msg.citations.length > 0
                                  ? ` · ${msg.citations.length} Source${msg.citations.length > 1 ? "s" : ""}`
                                  : ""}
                              </span>
                            )}

                            {msg.citations.length > 0 && (
                              <button
                                type="button"
                                onClick={() => {
                                  setInspectedMsgId(msg.id);
                                  setVaultOpen(true);
                                }}
                                className="font-mono text-[10px] font-medium text-accent hover:underline"
                              >
                                Inspect in vault →
                              </button>
                            )}
                          </div>
                        )}

                        <div className="px-5 py-4 text-sm">
                          {msg.isStreaming && !msg.content ? (
                            <div className="space-y-3">
                              <div className="flex items-center justify-between text-[11px]">
                                <span className="font-mono font-medium text-accent">
                                  {statusText || "Running RAG pipeline..."}
                                </span>
                                <span className="font-mono tabular-nums text-slate-400">
                                  {(elapsedMs / 1000).toFixed(1)}s
                                </span>
                              </div>
                              <div className="grid grid-cols-3 gap-2">
                                {PIPELINE_STAGES.map((stage, idx) => {
                                  const isDone = idx < activeStage;
                                  const isCurrent = idx === activeStage;
                                  return (
                                    <div
                                      key={stage.key}
                                      className={`rounded-xl border px-2.5 py-2 transition-all ${
                                        isCurrent
                                          ? "border-accent/50 bg-accent/10"
                                          : isDone
                                            ? "border-emerald-400/35 bg-emerald-500/10"
                                            : "border-slate-800 bg-slate-950/40"
                                      }`}
                                    >
                                      <p
                                        className={`font-mono text-[10px] font-semibold ${
                                          isCurrent
                                            ? "text-accent"
                                            : isDone
                                              ? "text-emerald-300"
                                              : "text-slate-500"
                                        }`}
                                      >
                                        {isDone ? "✓ " : ""}
                                        {stage.label}
                                      </p>
                                      <p className="mt-0.5 truncate text-[10px] text-slate-500">{stage.hint}</p>
                                      {isCurrent && <div className="atlas-shimmer mt-1.5 h-1 w-full rounded-full" />}
                                    </div>
                                  );
                                })}
                              </div>
                            </div>
                          ) : (
                            <div>
                              {renderAssistantContent(
                                msg.content,
                                msg.citations,
                                isInspected ? highlightedBadge : null,
                                (badge) => handleSelectBadgeForMsg(msg.id, badge),
                                handleCopy
                              )}
                              {msg.isStreaming && (
                                <span className="ml-1 inline-block h-4 w-2 animate-pulse rounded-sm bg-accent align-middle shadow-[0_0_8px_var(--accent-glow)]" />
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    )}

                    {msg.role === "assistant" && !msg.isStreaming && (
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 px-1">
                        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                          {(msg.cacheHit || msg.modelTier) && msg.status !== "blocked" && (
                            msg.cacheHit ? (
                              <CacheBadge />
                            ) : (
                              <span className="rounded-md border border-slate-700/70 bg-slate-900/70 px-2 py-0.5 text-slate-300">{msg.modelTier}</span>
                            )
                          )}
                          {msg.costUsd !== undefined && (
                            <span className="rounded-md border border-slate-800 bg-slate-950/60 px-2 py-0.5 tabular-nums text-slate-400">
                              ${msg.costUsd.toFixed(6)}
                            </span>
                          )}
                          {msg.latencyMs !== undefined && msg.latencyMs > 0 && (
                            <span className="rounded-md border border-slate-800 bg-slate-950/60 px-2 py-0.5 tabular-nums text-slate-400">
                              {(msg.latencyMs / 1000).toFixed(1)}s
                            </span>
                          )}
                        </div>

                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => handleCopy(msg.content, "Copied answer")}
                            title="Copy answer"
                            aria-label="Copy answer"
                            className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-slate-800 bg-slate-900/70 text-slate-400 transition-colors hover:border-slate-600 hover:text-white"
                          >
                            <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
                              <path
                                strokeLinecap="round"
                                strokeLinejoin="round"
                                d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
                              />
                            </svg>
                          </button>

                          {msg.isPersisted && (
                            <>
                              <button
                                type="button"
                                onClick={() => void handleFeedback(msg.id, "up")}
                                aria-label="Helpful"
                                title="Helpful"
                                className={`inline-flex h-7 w-7 items-center justify-center rounded-lg border transition-colors ${
                                  msg.feedback === "up"
                                    ? "border-emerald-400/50 bg-emerald-500/15 text-emerald-300"
                                    : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-600 hover:text-white"
                                }`}
                              >
                                <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.9}>
                                  <path
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                    d="M14 9V5a3 3 0 00-3-3l-4 9v11h11.28a2 2 0 002-1.7l1.38-9a2 2 0 00-2-2.3H14zM7 22H4a2 2 0 01-2-2v-7a2 2 0 012-2h3"
                                  />
                                </svg>
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleFeedback(msg.id, "down")}
                                aria-label="Not helpful"
                                title="Not helpful"
                                className={`inline-flex h-7 w-7 items-center justify-center rounded-lg border transition-colors ${
                                  msg.feedback === "down"
                                    ? "border-rose-400/50 bg-rose-500/15 text-rose-300"
                                    : "border-slate-800 bg-slate-900/70 text-slate-400 hover:border-slate-600 hover:text-white"
                                }`}
                              >
                                <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.9}>
                                  <path
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                    d="M10 15v4a3 3 0 003 3l4-9V2H5.72a2 2 0 00-2 1.7l-1.38 9a2 2 0 002 2.3H10zM17 2h2.67A2.31 2.31 0 0122 4v7a2.31 2.31 0 01-2.33 2H17"
                                  />
                                </svg>
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    )}

                    {msg.role === "assistant" && msg.citations.length > 0 && (
                      <div className={`mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 ${vaultOpen ? "lg:hidden" : ""}`}>
                        {msg.citations.map((cit, idx) => (
                          <CitationCard
                            key={`${msg.id}-inline-${cit.chunk_id ?? idx}`}
                            citation={cit}
                            index={idx + 1}
                            highlighted={
                              isInspected &&
                              highlightedBadge !== null &&
                              citationMatchesBadge(cit, highlightedBadge)
                            }
                            onCopyId={(cid) => handleCopy(cid, `Copied #${cid.slice(0, 8)}`)}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}

            {errorMessage && (
              <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200">
                {errorMessage}
              </div>
            )}

            <div ref={bottomRef} />
          </div>
        </div>

        <div className="relative z-10 px-4 pb-4 pt-2 sm:px-6">
          <form onSubmit={handleSubmit} className="mx-auto max-w-3xl">
            <div className="composer-shell flex items-end gap-2 rounded-2xl p-2">
              <textarea
                ref={textareaRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask anything about HR, IT, or Finance policies..."
                className="max-h-36 flex-1 resize-none bg-transparent px-2.5 py-2 text-sm text-white placeholder:text-slate-500 focus:outline-none"
              />
              {isLoading ? (
                <button
                  type="button"
                  onClick={handleStop}
                  className="inline-flex h-10 items-center gap-2 rounded-xl border border-rose-400/50 bg-rose-500/20 px-4 text-xs font-semibold text-rose-200 transition-colors hover:bg-rose-500/30"
                >
                  <span className="h-2 w-2 animate-pulse rounded-sm bg-rose-400" />
                  Stop
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!input.trim()}
                  className="inline-flex h-10 items-center gap-1.5 rounded-xl bg-gradient-to-r from-accent to-accent-2 px-4 text-xs font-semibold text-slate-950 shadow-[0_6px_20px_-8px_var(--accent-glow)] transition-all hover:scale-[1.02] disabled:cursor-not-allowed disabled:opacity-35 disabled:hover:scale-100"
                >
                  Transmit
                  <svg className="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.4}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14m-6-6l6 6-6 6" />
                  </svg>
                </button>
              )}
            </div>
            <div className="mt-2 flex items-center justify-center gap-3 text-[10px] text-slate-500">
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-400">
                  Enter
                </kbd>
                send
              </span>
              <span className="inline-flex items-center gap-1">
                <kbd className="rounded border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 font-mono text-[9px] text-slate-400">
                  Shift+Enter
                </kbd>
                newline
              </span>
              <span className="hidden text-slate-600 sm:inline">
                Click any citation pill to spotlight it in the vault
              </span>
            </div>
          </form>
        </div>
      </main>

      {vaultOpen && (
        <aside className="glass-panel relative z-10 hidden w-80 shrink-0 flex-col border-l border-slate-800/80 lg:flex xl:w-96">
          <div className="flex items-center justify-between border-b border-slate-800/80 px-4 py-3.5">
            <div>
              <p className="font-mono text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                Evidence Vault
              </p>
              <p className="text-xs text-slate-400">
                {inspectedMessage && inspectedMessage.citations.length > 0
                  ? `${inspectedMessage.citations.length} verified chunk${inspectedMessage.citations.length > 1 ? "s" : ""}`
                  : "Awaiting grounded sources"}
              </p>
            </div>
            {highlightedBadge && (
              <button
                type="button"
                onClick={() => setHighlightedBadge(null)}
                className="rounded-md border border-slate-700 px-2 py-1 font-mono text-[10px] text-slate-300 hover:border-slate-500"
              >
                Clear focus
              </button>
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-4">
            {inspectedMessage && !inspectedMessage.isStreaming && (
              <div className="mb-4 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                <p className="mb-2 font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">
                  Turn Telemetry
                </p>
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div className="rounded-lg border border-slate-800/80 bg-slate-900/50 p-2">
                    <p className="text-[10px] text-slate-500">Model Tier</p>
                    <p className="mt-0.5 font-mono font-semibold text-white">
                      {inspectedMessage.status === "blocked" ? "blocked" : inspectedMessage.cacheHit ? <CacheBadge /> : inspectedMessage.modelTier || "verified"}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800/80 bg-slate-900/50 p-2">
                    <p className="text-[10px] text-slate-500">Cost / Latency</p>
                    <p className="mt-0.5 font-mono font-semibold tabular-nums text-white">
                      {inspectedMessage.costUsd !== undefined
                        ? `$${inspectedMessage.costUsd.toFixed(4)}`
                        : "—"}
                      {inspectedMessage.latencyMs !== undefined && inspectedMessage.latencyMs > 0
                        ? ` · ${(inspectedMessage.latencyMs / 1000).toFixed(1)}s`
                        : ""}
                    </p>
                  </div>
                </div>
                {inspectedMessage.traceId && (
                  <button
                    type="button"
                    onClick={() => handleCopy(inspectedMessage.traceId!, "Copied trace ID")}
                    className="mt-2 flex w-full items-center justify-between rounded-lg border border-slate-800/80 bg-slate-900/40 px-2.5 py-1.5 font-mono text-[10px] text-slate-400 transition-colors hover:border-accent/40 hover:text-accent"
                  >
                    <span className="truncate">trace: {inspectedMessage.traceId.slice(0, 18)}…</span>
                    <span className="ml-2 shrink-0 text-[9px] uppercase tracking-wider">copy</span>
                  </button>
                )}
              </div>
            )}

            {inspectedMessage && inspectedMessage.citations.length > 0 ? (
              <div className="space-y-2.5">
                {inspectedMessage.citations.map((cit, idx) => (
                  <CitationCard
                    key={`vault-${inspectedMessage.id}-${cit.chunk_id ?? idx}`}
                    citation={cit}
                    index={idx + 1}
                    highlighted={
                      highlightedBadge !== null && citationMatchesBadge(cit, highlightedBadge)
                    }
                    onCopyId={(cid) => handleCopy(cid, `Copied #${cid.slice(0, 8)}`)}
                  />
                ))}
              </div>
            ) : (
              <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-950/30 p-6 text-center">
                <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-xl border border-slate-800 bg-slate-900/70 text-slate-500">
                  <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.6}>
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"
                    />
                  </svg>
                </div>
                <p className="text-xs font-medium text-slate-300">No citations selected</p>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
                  Send a query or click an inline badge to inspect verified policy chunks and trace metrics here.
                </p>
              </div>
            )}
          </div>
        </aside>
      )}

      {toast && (
        <div className="pointer-events-none fixed bottom-24 left-1/2 z-50 -translate-x-1/2 rounded-full border border-accent/40 bg-slate-900/95 px-4 py-1.5 font-mono text-xs text-accent shadow-[0_8px_30px_rgba(0,0,0,0.65)] backdrop-blur-md">
          {toast}
        </div>
      )}
    </div>
  );
}
