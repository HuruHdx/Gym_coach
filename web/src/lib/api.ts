import type {
  CustomPlanUpsertInput,
  FollowingProgress,
  PlanDetail,
  PlanExpandResponse,
  PlanListResponse,
} from "../types";

const TOKEN_KEY = "gym-app-token";
const AUTH_FLAG = "gym-authed";

/** App/独立部署时由 Vite 注入；H5 同源代理时为空字符串 */
const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

/** 把相对 API 路径拼成可请求的绝对地址；已是绝对/内联协议则原样返回 */
export function apiUrl(path: string): string {
  if (
    path.startsWith("http://") ||
    path.startsWith("https://") ||
    path.startsWith("data:") ||
    path.startsWith("blob:")
  ) {
    return path;
  }
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

/** 媒体地址绝对化：空 → ""；已绝对/协议相对/内联 → 原样；否则走 apiUrl */
export function resolveMediaUrl(url: string | null | undefined): string {
  if (!url) return "";
  if (
    url.startsWith("http://") ||
    url.startsWith("https://") ||
    url.startsWith("data:") ||
    url.startsWith("blob:") ||
    url.startsWith("//")
  ) {
    return url;
  }
  return apiUrl(url);
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearAuth() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(AUTH_FLAG);
  try {
    sessionStorage.removeItem("last_reply");
    sessionStorage.removeItem("coach_prefill");
  } catch {
    /* ignore */
  }
}

export function markAuthed() {
  localStorage.setItem(AUTH_FLAG, "1");
}

export function isAuthed(): boolean {
  return localStorage.getItem(AUTH_FLAG) === "1" && Boolean(getToken());
}

type AuthListener = () => void;
const authInvalidatedListeners = new Set<AuthListener>();

/** App 订阅：401 清本地态后强制回登录页 */
export function subscribeAuthInvalidated(listener: AuthListener) {
  authInvalidatedListeners.add(listener);
  return () => {
    authInvalidatedListeners.delete(listener);
  };
}

function notifyAuthInvalidated() {
  authInvalidatedListeners.forEach((fn) => fn());
}

export type ApiInit = RequestInit & {
  /** 可选超时（毫秒）；超时后 abort，并抛出 timeoutMessage 或默认中文提示 */
  timeoutMs?: number;
  timeoutMessage?: string;
};

/**
 * 业务请求：自动带 Authorization: Bearer <jwt>。
 * 401 清本地登录态，交给上层回登录页。
 * 支持 timeoutMs（AbortController；与调用方传入的 init.signal 兼容）。
 */
export async function api<T>(path: string, init: ApiInit = {}): Promise<T> {
  const { timeoutMs, timeoutMessage, signal: userSignal, ...rest } = init;
  const headers = new Headers(rest.headers);
  const token = getToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  // FormData 必须由浏览器自带 multipart boundary，禁止手写 Content-Type
  if (rest.body && !(rest.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let controller: AbortController | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let onUserAbort: (() => void) | undefined;
  let timedOut = false;
  let signal = userSignal;

  if (timeoutMs != null && timeoutMs > 0) {
    controller = new AbortController();
    if (userSignal) {
      if (userSignal.aborted) {
        controller.abort(userSignal.reason);
      } else {
        onUserAbort = () => controller?.abort(userSignal.reason);
        userSignal.addEventListener("abort", onUserAbort, { once: true });
      }
    }
    timer = setTimeout(() => {
      timedOut = true;
      controller?.abort("timeout");
    }, timeoutMs);
    signal = controller.signal;
  }

  try {
    const res = await fetch(apiUrl(path), { ...rest, headers, signal });
    if (res.status === 401) {
      // 仅当本地凭证仍与本次请求一致时才清态，避免并发 401 重复广播或旧请求误清刚登录的新 Token
      if (token ? getToken() === token : isAuthed()) {
        clearAuth();
        notifyAuthInvalidated();
      }
      const text = await res.text();
      throw new Error(`401: ${text || "unauthorized"}`);
    }
    if (!res.ok) {
      const text = await res.text();
      throw new Error(`${res.status}: ${text}`);
    }
    if (res.status === 204) return undefined as T;
    return res.json() as Promise<T>;
  } catch (e) {
    if (timedOut || (controller?.signal.aborted && timedOut)) {
      throw new Error(timeoutMessage || "请求超时，请检查网络后重试");
    }
    if (e instanceof DOMException && e.name === "AbortError" && timedOut) {
      throw new Error(timeoutMessage || "请求超时，请检查网络后重试");
    }
    throw e;
  } finally {
    if (timer != null) clearTimeout(timer);
    if (userSignal && onUserAbort) {
      userSignal.removeEventListener("abort", onUserAbort);
    }
  }
}

export type PlanListQuery = {
  scope?: "official" | "mine";
  type?: "framework" | "fixed" | "";
  scene?: string;
  muscle?: string;
  level?: string;
};

export function fetchPlans(query: PlanListQuery = {}) {
  const params = new URLSearchParams();
  if (query.scope) params.set("scope", query.scope);
  if (query.type) params.set("type", query.type);
  if (query.scene && query.scene !== "全部") params.set("scene", query.scene);
  if (query.muscle && query.muscle !== "全部") params.set("muscle", query.muscle);
  if (query.level && query.level !== "全部") params.set("level", query.level);
  const qs = params.toString();
  return api<PlanListResponse>(`/api/plans${qs ? `?${qs}` : ""}`);
}

export function createCustomPlan(payload: CustomPlanUpsertInput) {
  return api<PlanDetail>("/api/plans/custom", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateCustomPlan(id: string, payload: CustomPlanUpsertInput) {
  return api<PlanDetail>(`/api/plans/custom/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteCustomPlan(id: string) {
  return api<void>(`/api/plans/custom/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function fetchPlanDetail(id: string) {
  return api<PlanDetail>(`/api/plans/${encodeURIComponent(id)}`);
}

export function expandPlan(id: string, blockId: number) {
  return api<PlanExpandResponse>(`/api/plans/${encodeURIComponent(id)}/expand`, {
    method: "POST",
    body: JSON.stringify({ block_id: blockId }),
  });
}

export function fetchFollowing() {
  return api<FollowingProgress>("/api/plans/following");
}

export function followPlan(id: string) {
  return api<FollowingProgress>(`/api/plans/${encodeURIComponent(id)}/follow`, {
    method: "POST",
  });
}

export function unfollowPlan() {
  return api<FollowingProgress>("/api/plans/follow", { method: "DELETE" });
}

export function startReviewSessionChat(sessionId: number) {
  return api<import("../types").ConversationState>("/api/chat/conversation", {
    method: "POST",
    body: JSON.stringify({ mode: "review_session", session_id: sessionId }),
  });
}

export function resetCoachChat() {
  return api<import("../types").ConversationState>("/api/chat/conversation", {
    method: "POST",
    body: JSON.stringify({ mode: "coach" }),
  });
}

export function fetchPeriodReport(period: "week" | "month", offset = 0, retry = false) {
  const retryQ = retry ? "&retry=1" : "";
  return api<import("../types").TrainingPeriodReport>(
    `/api/training/report?period=${period}&offset=${offset}${retryQ}`,
  );
}
