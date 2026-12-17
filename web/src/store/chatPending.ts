import { create } from "zustand";
import { api } from "../lib/api";
import { queryClient } from "../lib/queryClient";
import type { AgentReply } from "../types";

export type ChatPendingStatus = "pending" | "error";

export type ChatDraftSnapshot = {
  title: string | null;
  items: Array<{ title: string; selected: boolean; meta?: Record<string, unknown> }>;
};

export type ChatPendingEntry = {
  userText: string;
  startedAt: number;
  status: ChatPendingStatus;
  errorText?: string;
  requestId: string;
  draft: ChatDraftSnapshot;
  conversationId?: string | null;
  userId: number;
  reviewSessionId?: number;
};

type SendArgs = {
  scopeKey: string;
  userId: number;
  userText: string;
  draft: ChatDraftSnapshot;
  conversationId?: string | null;
  reviewSessionId?: number;
  /** 重发时复用原 requestId / startedAt 之外的上下文；默认新发 */
  requestId?: string;
};

type ChatPendingState = {
  byScope: Record<string, ChatPendingEntry>;
  send: (args: SendArgs) => Promise<void>;
  retry: (scopeKey: string) => Promise<void>;
  clearScope: (scopeKey: string) => void;
  clearError: (scopeKey: string) => void;
  resetAll: () => void;
};

export function coachScopeKey(userId: number) {
  return `coach:${userId}`;
}

export function reviewScopeKey(userId: number, sessionId: number) {
  return `review:${userId}:${sessionId}`;
}

function convQueryKey(entry: Pick<ChatPendingEntry, "userId" | "reviewSessionId">) {
  return entry.reviewSessionId
    ? (["chat-review", entry.userId, entry.reviewSessionId] as const)
    : (["chat-conversation", entry.userId] as const);
}

function newRequestId() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

async function runChatRequest(entry: ChatPendingEntry, scopeKey: string) {
  try {
    const reply = await api<AgentReply>("/api/chat", {
      method: "POST",
      timeoutMs: 60_000,
      timeoutMessage: "教练响应超时，请检查网络后重试",
      body: JSON.stringify({
        text: entry.userText,
        draft_title: entry.draft.title,
        draft_items: entry.draft.items,
        conversation_id: entry.conversationId ?? undefined,
      }),
    });

    const current = useChatPendingStore.getState().byScope[scopeKey];
    // 已被新请求或 clear/reset 顶替则不再改状态
    if (!current || current.requestId !== entry.requestId) return;

    if ((reply.confirmed_pending_ids ?? []).length > 0) {
      void queryClient.invalidateQueries({ queryKey: ["profile"] });
    }
    try {
      // 先等活跃查询把最新落库消息拉回缓存，再清 pending，避免过渡闪烁或丢新消息
      await queryClient.invalidateQueries({ queryKey: [...convQueryKey(entry)] });
    } catch {
      /* ignore */
    }

    const afterRefetch = useChatPendingStore.getState().byScope[scopeKey];
    if (!afterRefetch || afterRefetch.requestId !== entry.requestId) return;

    useChatPendingStore.setState((s) => {
      const next = { ...s.byScope };
      delete next[scopeKey];
      return { byScope: next };
    });
  } catch (e) {
    const current = useChatPendingStore.getState().byScope[scopeKey];
    if (!current || current.requestId !== entry.requestId) return;
    const raw = e instanceof Error ? e.message : String(e);
    const errorText =
      raw.includes("超时") || raw.includes("timeout") || raw.includes("Timeout") || raw.includes("aborted")
        ? "教练响应超时，请检查网络后重试"
        : raw.replace(/^Error:\s*/i, "") || "发送失败，请稍后重试";
    useChatPendingStore.setState((s) => ({
      byScope: {
        ...s.byScope,
        [scopeKey]: {
          ...current,
          status: "error",
          errorText,
        },
      },
    }));
  }
}

export const useChatPendingStore = create<ChatPendingState>((set, get) => ({
  byScope: {},

  send: async (args) => {
    const text = args.userText.trim();
    if (!text) return;
    const existing = get().byScope[args.scopeKey];
    if (existing?.status === "pending") return;

    const entry: ChatPendingEntry = {
      userText: text,
      startedAt: Date.now(),
      status: "pending",
      requestId: args.requestId || newRequestId(),
      draft: args.draft,
      conversationId: args.conversationId ?? null,
      userId: args.userId,
      reviewSessionId: args.reviewSessionId,
    };
    set((s) => ({
      byScope: { ...s.byScope, [args.scopeKey]: entry },
    }));
    await runChatRequest(entry, args.scopeKey);
  },

  retry: async (scopeKey) => {
    const prev = get().byScope[scopeKey];
    if (!prev || prev.status === "pending") return;
    const entry: ChatPendingEntry = {
      ...prev,
      status: "pending",
      errorText: undefined,
      startedAt: Date.now(),
      requestId: newRequestId(),
    };
    set((s) => ({
      byScope: { ...s.byScope, [scopeKey]: entry },
    }));
    await runChatRequest(entry, scopeKey);
  },

  clearScope: (scopeKey) => {
    set((s) => {
      if (!(scopeKey in s.byScope)) return s;
      const next = { ...s.byScope };
      delete next[scopeKey];
      return { byScope: next };
    });
  },

  clearError: (scopeKey) => {
    const prev = get().byScope[scopeKey];
    if (!prev || prev.status !== "error") return;
    get().clearScope(scopeKey);
  },

  resetAll: () => set({ byScope: {} }),
}));
