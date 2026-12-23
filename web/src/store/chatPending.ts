import { create } from "zustand";
import { api, apiUrl, clearAuth, getToken } from "../lib/api";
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
  /** 后端 SSE 推送的实时阶段文案（如「正在检索动作库…」） */
  streamStage?: string;
  /** 后端 SSE 流式吐出的正文增量 */
  streamText?: string;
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

async function postChatStream(
  entry: ChatPendingEntry,
  scopeKey: string,
): Promise<AgentReply> {
  const controller = new AbortController();
  const timeoutMs = 60_000;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort("timeout");
  }, timeoutMs);

  const patchPending = (patch: Partial<Pick<ChatPendingEntry, "streamStage" | "streamText">>) => {
    const cur = useChatPendingStore.getState().byScope[scopeKey];
    if (!cur || cur.requestId !== entry.requestId || cur.status !== "pending") return;
    useChatPendingStore.setState((s) => ({
      byScope: {
        ...s.byScope,
        [scopeKey]: { ...cur, ...patch },
      },
    }));
  };

  try {
    const headers = new Headers({
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    });
    const token = getToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    const res = await fetch(apiUrl("/api/chat/stream"), {
      method: "POST",
      headers,
      signal: controller.signal,
      body: JSON.stringify({
        text: entry.userText,
        draft_title: entry.draft.title,
        draft_items: entry.draft.items,
        conversation_id: entry.conversationId ?? undefined,
      }),
    });

    if (res.status === 401) {
      clearAuth();
      throw new Error("401: 登录已过期，请重新登录");
    }

    const contentType = res.headers.get("content-type") || "";
    if (res.status === 404 || res.status === 405 || !contentType.includes("text/event-stream") || !res.body) {
      // 兼容未部署流式接口的旧后端：自动回退普通 POST /api/chat
      return await api<AgentReply>("/api/chat", {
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
    }

    if (!res.ok) {
      const errText = await res.text();
      throw new Error(`${res.status}: ${errText}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let accText = "";
    let doneReply: AgentReply | null = null;
    let streamError: string | null = null;

    const handleBlock = (rawBlock: string) => {
      const block = rawBlock.replace(/\r/g, "").trim();
      if (!block) return;
      let evName = "message";
      const dataLines: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) {
          evName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) return;
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      } catch {
        return;
      }
      if (evName === "stage") {
        const label = typeof data.label === "string" ? data.label.trim() : "";
        if (label) patchPending({ streamStage: label });
      } else if (evName === "delta") {
        const piece = typeof data.text === "string" ? data.text : "";
        if (piece) {
          accText += piece;
          patchPending({ streamText: accText });
        }
      } else if (evName === "reset_text") {
        accText = "";
        patchPending({ streamText: "" });
      } else if (evName === "done") {
        doneReply = data as unknown as AgentReply;
      } else if (evName === "error") {
        streamError =
          typeof data.message === "string" && data.message.trim()
            ? data.message.trim()
            : "教练暂时开小差了，请稍后重试";
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sepIdx = buffer.indexOf("\n\n");
      while (sepIdx >= 0) {
        const block = buffer.slice(0, sepIdx);
        buffer = buffer.slice(sepIdx + 2);
        handleBlock(block);
        sepIdx = buffer.indexOf("\n\n");
      }
    }
    if (buffer.trim()) {
      handleBlock(buffer);
    }
    if (streamError) {
      throw new Error(streamError);
    }
    if (!doneReply) {
      throw new Error("连接中断，未收到完整回复");
    }
    return doneReply;
  } catch (e) {
    if (timedOut) {
      throw new Error("教练响应超时，请检查网络后重试");
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

async function runChatRequest(entry: ChatPendingEntry, scopeKey: string) {
  try {
    const reply = await postChatStream(entry, scopeKey);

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
      streamStage: undefined,
      streamText: undefined,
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
