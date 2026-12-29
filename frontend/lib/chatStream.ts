export interface CitationCardData {
  title: string;
  section: string;
  page: number | null;
  chunk_id: string | null;
}

export interface StatusEvent {
  type: "status";
  step: string;
  detail: string;
}

export interface TokenEvent {
  type: "token";
  text: string;
}

export interface CitationsEvent {
  type: "citations";
  items: CitationCardData[];
}

export interface ApprovalEvent {
  type: "approval";
  approval_id: string;
  action_type: string;
  summary: string;
}

export interface DoneEvent {
  type: "done";
  trace_id: string;
  message_id: string;
  model_tier: "small" | "large" | "cache";
  cache_hit: boolean;
  cost_usd: number;
  latency_ms: number;
  status?: "complete" | "awaiting_approval" | "blocked" | "failed";
}

export interface StreamErrorEvent {
  type: "error";
  message: string;
}

export type SSEEvent =
  | StatusEvent
  | TokenEvent
  | CitationsEvent
  | ApprovalEvent
  | DoneEvent
  | StreamErrorEvent;

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface PersistedMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  citations: CitationCardData[];
  trace_id: string | null;
  status: "complete" | "awaiting_approval" | "blocked" | "failed";
  feedback: "up" | "down" | null;
  feedback_comment: string | null;
  approval: Record<string, unknown> | null;
  ticket_number: string | null;
  created_at: string;
  cache_hit?: boolean;
  cacheHit?: boolean;
}

export interface ConversationDetail extends ConversationSummary {
  messages: PersistedMessage[];
}

export interface StreamCallbacks {
  onConversationId?: (conversationId: string) => void;
  onStatus?: (data: StatusEvent) => void;
  onToken?: (text: string) => void;
  onCitations?: (items: CitationCardData[]) => void;
  onApproval?: (data: ApprovalEvent) => void;
  onDone?: (data: DoneEvent) => void;
  onError?: (data: StreamErrorEvent) => void;
}

const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001/api"
).replace(/\/$/, "");

// Align with your Phase 1 login page's localStorage key if different.
export const ACCESS_TOKEN_STORAGE_KEY = "access_token";

export function getAccessToken(): string {
  if (typeof window === "undefined") return "";
  return window.localStorage.getItem(ACCESS_TOKEN_STORAGE_KEY) || "";
}

function authHeaders(): HeadersInit {
  const token = getAccessToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function fetchConversations(): Promise<ConversationSummary[]> {
  const res = await fetch(`${API_BASE_URL}/chat/conversations`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    throw new Error(`Failed to load conversations (HTTP ${res.status})`);
  }
  return res.json();
}

export async function fetchConversationDetail(
  conversationId: string
): Promise<ConversationDetail> {
  const res = await fetch(
    `${API_BASE_URL}/chat/conversations/${conversationId}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    throw new Error(`Failed to load conversation (HTTP ${res.status})`);
  }
  return res.json();
}

export async function submitFeedback(params: {
  messageId: string;
  feedback: "up" | "down";
  comment?: string;
}): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/chat/feedback`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(),
    },
    body: JSON.stringify({
      message_id: params.messageId,
      feedback: params.feedback,
      comment: params.comment,
    }),
  });
  if (!res.ok) {
    throw new Error(`Failed to save feedback (HTTP ${res.status})`);
  }
}

export async function streamChatQuery(
  params: {
    message: string;
    conversationId?: string | null;
    signal?: AbortSignal;
  },
  callbacks: StreamCallbacks
): Promise<void> {
  const body: { message: string; conversation_id?: string } = {
    message: params.message,
  };
  if (params.conversationId) {
    body.conversation_id = params.conversationId;
  }

  const res = await fetch(`${API_BASE_URL}/chat/query`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...authHeaders(),
    },
    body: JSON.stringify(body),
    signal: params.signal,
  });

  if (!res.ok || !res.body) {
    let message = `Request failed (HTTP ${res.status})`;
    try {
      const errJson = await res.json();
      message = errJson?.error?.message || errJson?.detail || message;
    } catch {
      // Keep default error message.
    }
    callbacks.onError?.({ type: "error", message });
    return;
  }

  const headerConvId = res.headers.get("X-Conversation-Id");
  if (headerConvId) {
    callbacks.onConversationId?.(headerConvId);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchBlock = (rawBlock: string) => {
    const dataLines = rawBlock
      .split("\n")
      .map((l) => l.trimEnd())
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).trimStart());

    if (dataLines.length === 0) return;

    const payload = JSON.parse(dataLines.join("\n")) as SSEEvent;
    switch (payload.type) {
      case "status":
        callbacks.onStatus?.(payload);
        break;
      case "token":
        callbacks.onToken?.(payload.text ?? "");
        break;
      case "citations":
        callbacks.onCitations?.(payload.items || []);
        break;
      case "approval":
        callbacks.onApproval?.(payload);
        break;
      case "done":
        callbacks.onDone?.(payload);
        break;
      case "error":
        callbacks.onError?.(payload);
        break;
      default:
        break;
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      if (block.trim()) {
        dispatchBlock(block);
      }
      boundary = buffer.indexOf("\n\n");
    }
  }
}
