import { create } from "zustand";
import { api, apiUrl, clearAuth, getToken } from "../lib/api";
import { queryClient } from "../lib/queryClient";
import type { AgentReply, CardBlock, ConversationState } from "../types";

export type ChatPendingStatus = "pending" | "error";

export type ChatDraftSnapshot = {
  title: string | null;
  items: Array<{ title: string; selected: boolean; meta?: Record<string, unknown> }>;
};

export type ChatPendingEntry = {
  userText: string;
  imageKeys?: string[];
  imageUrls?: string[];
  /** 本地 blob 预览地址，避免发出瞬间二次拉图空白闪烁 */
  localPreviewUrls?: string[];
  startedAt: number;
  status: ChatPendingStatus;
  errorText?: string;
  errorCode?: string;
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
  imageKeys?: string[];
  imageUrls?: string[];
  localPreviewUrls?: string[];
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

function revokeBlobUrls(urls: string[] | undefined, delayMs = 0) {
  if (!urls?.length) return;
  const run = () => {
    for (const u of urls) {
      if (u.startsWith("blob:")) {
        try {
          URL.revokeObjectURL(u);
        } catch {
          /* ignore */
        }
      }
    }
  };
  if (delayMs > 0) {
    window.setTimeout(run, delayMs);
  } else {
    run();
  }
}

const activeControllers = new Map<string, AbortController>();

function abortRequest(requestId: string | undefined) {
  if (!requestId) return;
  const ctrl = activeControllers.get(requestId);
  if (ctrl) {
    activeControllers.delete(requestId);
    try {
      ctrl.abort("cancelled");
    } catch {
      /* ignore */
    }
  }
}

function abortAllRequests() {
  for (const [id, ctrl] of activeControllers.entries()) {
    activeControllers.delete(id);
    try {
      ctrl.abort("cancelled");
    } catch {
      /* ignore */
    }
  }
}

async function postChatStream(
  entry: ChatPendingEntry,
  scopeKey: string,
): Promise<AgentReply> {
  const controller = new AbortController();
  activeControllers.set(entry.requestId, controller);
  const timeoutMs = 60_000;
  const deadline = Date.now() + timeoutMs;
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
    const reqBody = JSON.stringify({
      text: entry.userText,
      draft_title: entry.draft.title,
      draft_items: entry.draft.items,
      conversation_id: entry.conversationId ?? undefined,
      image_keys: entry.imageKeys?.length ? entry.imageKeys : undefined,
    });
    const res = await fetch(apiUrl("/api/chat/stream"), {
      method: "POST",
      headers,
      signal: controller.signal,
      body: reqBody,
    });

    if (res.status === 401) {
      if (token ? getToken() === token : true) {
        clearAuth();
      }
      throw new Error("401: 登录已过期，请重新登录");
    }

    // 仅 404/405 视为老后端未部署流式接口才回退 /api/chat；5xx/429/422 严禁自动重发双烧 Token
    if (res.status === 404 || res.status === 405) {
      const remainingMs = Math.max(5_000, deadline - Date.now());
      return await api<AgentReply>("/api/chat", {
        method: "POST",
        signal: controller.signal,
        timeoutMs: remainingMs,
        timeoutMessage: "教练响应超时，请检查网络后重试",
        body: reqBody,
      });
    }

    if (!res.ok) {
      const errText = await res.text();
      throw new Error(`${res.status}: ${errText}`);
    }

    const contentType = res.headers.get("content-type") || "";
    if (!contentType.includes("text/event-stream") || !res.body) {
      // 某些代理若把 200 响应直接以 JSON 返回，直接解析，避免再发第二遍请求
      if (contentType.includes("application/json")) {
        return (await res.json()) as AgentReply;
      }
      throw new Error("服务端未返回有效流式响应，请稍后重试");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let accText = "";
    let doneReply: AgentReply | null = null;
    let streamError: string | null = null;
    let streamErrorCode: string | undefined;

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
        streamErrorCode = typeof data.code === "string" ? data.code : undefined;
        streamError =
          typeof data.message === "string" && data.message.trim()
            ? data.message.trim()
            : "教练暂时开小差了，请稍后重试";
      }
    };

    const frameSepRe = /\r?\n\r?\n/;
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      let match = frameSepRe.exec(buffer);
      while (match) {
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        handleBlock(block);
        if (doneReply || streamError) break;
        match = frameSepRe.exec(buffer);
      }
      if (doneReply || streamError) {
        // 收到终态事件后立刻退出并取消底层读流，避免尾包/EOF 抖动把已成功回复覆盖成 error
        void reader.cancel().catch(() => undefined);
        break;
      }
    }
    if (!doneReply && !streamError && buffer.trim()) {
      handleBlock(buffer);
    }
    if (streamError) {
      const err = new Error(streamError) as Error & { code?: string };
      if (streamErrorCode) err.code = streamErrorCode;
      throw err;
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
    activeControllers.delete(entry.requestId);
  }
}

function extractReplyParts(reply: AgentReply): { text: string; card: CardBlock | null } {
  const texts: string[] = [];
  let card: CardBlock | null = null;
  for (const b of reply.blocks ?? []) {
    if (b.kind === "text") {
      if (b.text) texts.push(b.text);
    } else if (!card) {
      card = b;
    }
  }
  return { text: texts.join("\n\n"), card };
}

async function runChatRequest(entry: ChatPendingEntry, scopeKey: string) {
  try {
    const reply = await postChatStream(entry, scopeKey);

    const current = useChatPendingStore.getState().byScope[scopeKey];
    // 已被新请求或 clear/reset 顶替则不再改状态
    if (!current || current.requestId !== entry.requestId) return;

    const { text: finalText, card: finalCard } = extractReplyParts(reply);

    // 收到终态 reply 后立刻把最终文本同步进 pending 气泡（修补 reset_text 或后处理改写导致的过渡空白）
    useChatPendingStore.setState((s) => {
      const latest = s.byScope[scopeKey];
      if (!latest || latest.requestId !== entry.requestId) return s;
      return {
        byScope: {
          ...s.byScope,
          [scopeKey]: {
            ...latest,
            streamStage: undefined,
            streamText: finalText || latest.streamText,
          },
        },
      };
    });

    if ((reply.confirmed_pending_ids ?? []).length > 0) {
      void queryClient.invalidateQueries({ queryKey: ["profile"] });
    }

    const qk = [...convQueryKey(entry)];
    let refetched = false;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        await queryClient.invalidateQueries({ queryKey: qk }, { throwOnError: true });
        refetched = true;
        break;
      } catch {
        if (attempt === 0) {
          await new Promise((r) => setTimeout(r, 600));
        }
      }
    }

    if (!refetched) {
      // 列表重拉连续失败时把已收到的回复乐观写入缓存，防止清掉 pending 后新消息在界面凭空消失
      queryClient.setQueryData<ConversationState>(qk, (prev) => {
        if (!prev) return prev;
        const nowIso = new Date().toISOString();
        const prevMsgs = prev.messages || [];
        return {
          ...prev,
          messages: [
            ...prevMsgs,
            {
              id: `opt-u-${entry.requestId}`,
              role: "user",
              text: entry.userText,
              attachments: entry.imageUrls?.length
                ? entry.imageUrls.map((url) => ({ url }))
                : undefined,
              created_at: nowIso,
            },
            {
              id: `opt-a-${entry.requestId}`,
              role: "assistant",
              text: finalText,
              card: finalCard,
              suggestions: reply.suggestions ?? [],
              trace_id: reply.trace_id ?? null,
              turn_id: reply.turn_id ?? null,
              created_at: nowIso,
            },
          ],
        };
      });
    }

    const afterRefetch = useChatPendingStore.getState().byScope[scopeKey];
    if (!afterRefetch || afterRefetch.requestId !== entry.requestId) return;

    useChatPendingStore.setState((s) => {
      const next = { ...s.byScope };
      delete next[scopeKey];
      return { byScope: next };
    });
    revokeBlobUrls(afterRefetch.localPreviewUrls, 1_500);
  } catch (e) {
    const current = useChatPendingStore.getState().byScope[scopeKey];
    if (!current || current.requestId !== entry.requestId) return;
    const errObj = e as Error & { code?: string };
    const raw = e instanceof Error ? e.message : String(e);
    const errorCode =
      errObj?.code || (raw.includes("content_blocked") ? "content_blocked" : undefined);
    const errorText =
      errorCode === "content_blocked"
        ? "图片内容未通过安全审核，请更换合规照片重试"
        : raw.includes("超时") || raw.includes("timeout") || raw.includes("Timeout") || raw.includes("aborted")
          ? "教练响应超时，请检查网络后重试"
          : raw.replace(/^Error:\s*/i, "") || "发送失败，请稍后重试";
    useChatPendingStore.setState((s) => ({
      byScope: {
        ...s.byScope,
        [scopeKey]: {
          ...current,
          status: "error",
          errorText,
          errorCode,
        },
      },
    }));
  }
}

export const useChatPendingStore = create<ChatPendingState>((set, get) => ({
  byScope: {},

  send: async (args) => {
    const text = args.userText.trim();
    const imageKeys = args.imageKeys?.filter(Boolean) ?? [];
    const imageUrls = args.imageUrls?.filter(Boolean) ?? [];
    const localPreviewUrls = args.localPreviewUrls?.filter(Boolean) ?? [];
    if (!text && !imageKeys.length) return;
    const existing = get().byScope[args.scopeKey];
    if (existing?.status === "pending") return;
    if (existing?.localPreviewUrls?.length) {
      revokeBlobUrls(existing.localPreviewUrls, 500);
    }

    const entry: ChatPendingEntry = {
      userText: text,
      imageKeys: imageKeys.length ? imageKeys : undefined,
      imageUrls: imageUrls.length ? imageUrls : undefined,
      localPreviewUrls: localPreviewUrls.length ? localPreviewUrls : undefined,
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
    // 内容安全拦截已物理删片，禁止用原 imageKeys 重发防 404 死循环
    if (prev.errorCode === "content_blocked") {
      get().clearScope(scopeKey);
      return;
    }
    const entry: ChatPendingEntry = {
      ...prev,
      status: "pending",
      errorText: undefined,
      errorCode: undefined,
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
    const prev = get().byScope[scopeKey];
    abortRequest(prev?.requestId);
    revokeBlobUrls(prev?.localPreviewUrls, 500);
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

  resetAll: () => {
    const all = Object.values(get().byScope);
    abortAllRequests();
    for (const entry of all) {
      revokeBlobUrls(entry.localPreviewUrls, 500);
    }
    set({ byScope: {} });
  },
}));
