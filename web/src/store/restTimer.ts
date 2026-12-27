import { create } from "zustand";
import {
  cancelRestNotification,
  flushRestNotification,
  hapticRestDone,
  scheduleRestNotification,
} from "../lib/native";

export type RestTimerPhase = "idle" | "running" | "done";

const DONE_FLASH_MS = 1800;
/** 切回前台时若刚过点 4 秒内仍触发轻震提示，超过则判定后台已过期直接静默关闭 */
const FOREGROUND_GRACE_MS = 4000;
/** 前台临近归零前主动取消原生通知，防止前台横幅 + 震动双重提醒 */
const PRE_CANCEL_LEAD_MS = 700;
const STORAGE_KEY = "gym_rest_timer_v1";
const SEEN_SETS_KEY = "gym_rest_timer_seen_v1";

type PersistedSeenSets = {
  sessionId: number;
  setIds: number[];
};

function loadSeenSets(): PersistedSeenSets | null {
  if (typeof sessionStorage === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(SEEN_SETS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedSeenSets>;
    if (typeof parsed.sessionId !== "number" || !Array.isArray(parsed.setIds)) {
      return null;
    }
    return {
      sessionId: parsed.sessionId,
      setIds: parsed.setIds.filter((x): x is number => typeof x === "number").slice(-200),
    };
  } catch {
    return null;
  }
}

function persistSeenSets(data: PersistedSeenSets | null): void {
  if (typeof sessionStorage === "undefined") return;
  try {
    if (!data) {
      sessionStorage.removeItem(SEEN_SETS_KEY);
    } else {
      sessionStorage.setItem(SEEN_SETS_KEY, JSON.stringify(data));
    }
  } catch {
    /* 静默忽略 */
  }
}

type PersistedRestTimer = {
  sessionId: number | null;
  triggerSetId: number | null;
  totalSec: number;
  targetEndMs: number;
};

function loadPersisted(): Partial<RestTimerState> {
  if (typeof sessionStorage === "undefined") return {};
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Partial<PersistedRestTimer>;
    const endMs = Number(parsed.targetEndMs);
    const totalSec = Number(parsed.totalSec);
    if (!Number.isFinite(endMs) || !Number.isFinite(totalSec) || endMs <= Date.now()) {
      sessionStorage.removeItem(STORAGE_KEY);
      return {};
    }
    return {
      phase: "running",
      sessionId: typeof parsed.sessionId === "number" ? parsed.sessionId : null,
      triggerSetId: typeof parsed.triggerSetId === "number" ? parsed.triggerSetId : null,
      totalSec: Math.max(5, Math.round(totalSec)),
      targetEndMs: endMs,
      doneUntilMs: null,
    };
  } catch {
    return {};
  }
}

function persistRunning(data: PersistedRestTimer | null): void {
  if (typeof sessionStorage === "undefined") return;
  try {
    if (!data) {
      sessionStorage.removeItem(STORAGE_KEY);
    } else {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(data));
    }
  } catch {
    /* 隐私模式或存储受限时静默忽略 */
  }
}

let preCancelledEndMs: number | null = null;

type RestTimerState = {
  phase: RestTimerPhase;
  sessionId: number | null;
  triggerSetId: number | null;
  totalSec: number;
  targetEndMs: number | null;
  doneUntilMs: number | null;
  seenSessionId: number | null;
  seenSetIds: number[];
  start: (sec: number, sessionId?: number | null, triggerSetId?: number | null) => void;
  adjust: (deltaSec: number) => void;
  dismiss: (opts?: { clearSeen?: boolean }) => void;
  hasTriggeredSet: (sessionId: number, setId: number) => boolean;
  seedTriggeredSets: (sessionId: number, setIds: number[]) => void;
  unmarkTriggeredSet: (sessionId: number, setId: number) => void;
  /** 校验当前时间：触发到点震动/绿闪或自动收起。返回 true 表示刚触发前台到点 */
  syncTick: (now?: number, isForeground?: boolean) => boolean;
};

const initial = loadPersisted();
const initialSeen = loadSeenSets();

export const useRestTimerStore = create<RestTimerState>((set, get) => ({
  phase: initial.phase ?? "idle",
  sessionId: initial.sessionId ?? null,
  triggerSetId: initial.triggerSetId ?? null,
  totalSec: initial.totalSec ?? 90,
  targetEndMs: initial.targetEndMs ?? null,
  doneUntilMs: null,
  seenSessionId: initialSeen?.sessionId ?? null,
  seenSetIds: initialSeen?.setIds ?? [],

  start: (sec, sessionId = null, triggerSetId = null) => {
    if (!Number.isFinite(sec)) return;
    const safeSec = Math.max(5, Math.round(sec));
    const endMs = Date.now() + safeSec * 1000;
    preCancelledEndMs = null;
    const cur = get();
    let nextSeenSessionId = cur.seenSessionId;
    let nextSeenSetIds = cur.seenSetIds;
    if (sessionId != null && triggerSetId != null) {
      const base = cur.seenSessionId === sessionId ? cur.seenSetIds : [];
      nextSeenSessionId = sessionId;
      nextSeenSetIds = base.includes(triggerSetId)
        ? base
        : [...base, triggerSetId].slice(-200);
      persistSeenSets({ sessionId, setIds: nextSeenSetIds });
    }
    set({
      phase: "running",
      sessionId,
      triggerSetId,
      totalSec: safeSec,
      targetEndMs: endMs,
      doneUntilMs: null,
      seenSessionId: nextSeenSessionId,
      seenSetIds: nextSeenSetIds,
    });
    persistRunning({ sessionId, triggerSetId, totalSec: safeSec, targetEndMs: endMs });
    // start 不防抖：用户勾完一组立刻锁屏也能稳稳挂上原生通知
    void scheduleRestNotification(endMs, { immediate: true });
  },

  adjust: (deltaSec) => {
    if (!Number.isFinite(deltaSec)) return;
    const cur = get();
    if (cur.phase !== "running" || cur.targetEndMs == null) return;
    const now = Date.now();
    const nextEndMs = cur.targetEndMs + deltaSec * 1000;
    const nextRemSec = Math.ceil((nextEndMs - now) / 1000);
    if (nextRemSec <= 0) {
      get().dismiss();
      return;
    }
    const nextTotal = Math.max(cur.totalSec, nextRemSec);
    preCancelledEndMs = null;
    set({
      totalSec: nextTotal,
      targetEndMs: nextEndMs,
    });
    persistRunning({
      sessionId: cur.sessionId,
      triggerSetId: cur.triggerSetId,
      totalSec: nextTotal,
      targetEndMs: nextEndMs,
    });
    void scheduleRestNotification(nextEndMs);
  },

  dismiss: (opts) => {
    const cur = get();
    preCancelledEndMs = null;
    persistRunning(null);
    if (opts?.clearSeen) {
      persistSeenSets(null);
    }
    if (
      cur.phase !== "idle" ||
      cur.targetEndMs != null ||
      cur.triggerSetId != null ||
      (opts?.clearSeen && (cur.seenSessionId != null || cur.seenSetIds.length > 0))
    ) {
      set({
        phase: "idle",
        sessionId: null,
        triggerSetId: null,
        targetEndMs: null,
        doneUntilMs: null,
        ...(opts?.clearSeen ? { seenSessionId: null, seenSetIds: [] } : {}),
      });
    }
    void cancelRestNotification();
  },

  hasTriggeredSet: (sessionId, setId) => {
    const cur = get();
    return cur.seenSessionId === sessionId && cur.seenSetIds.includes(setId);
  },

  seedTriggeredSets: (sessionId, setIds) => {
    const cur = get();
    const base = cur.seenSessionId === sessionId ? cur.seenSetIds : [];
    const merged = Array.from(new Set([...base, ...setIds])).slice(-200);
    if (cur.seenSessionId === sessionId && merged.length === cur.seenSetIds.length) return;
    persistSeenSets({ sessionId, setIds: merged });
    set({ seenSessionId: sessionId, seenSetIds: merged });
  },

  unmarkTriggeredSet: (sessionId, setId) => {
    const cur = get();
    if (cur.seenSessionId !== sessionId || !cur.seenSetIds.includes(setId)) return;
    const next = cur.seenSetIds.filter((id) => id !== setId);
    persistSeenSets({ sessionId, setIds: next });
    set({ seenSetIds: next });
  },

  syncTick: (now = Date.now(), isForeground = true) => {
    const cur = get();
    if (!isForeground) {
      // 后台绝不提前 cancel 原生通知（Android 14 精确闹钟受限时通知可能稍晚弹出）；只冲刷挂起的防抖注册
      flushRestNotification();
      return false;
    }

    if (cur.phase === "running" && cur.targetEndMs != null) {
      const remMs = cur.targetEndMs - now;
      if (remMs > 0 && remMs <= PRE_CANCEL_LEAD_MS && preCancelledEndMs !== cur.targetEndMs) {
        // 用户正在前台盯着倒计时：在到点前抢先撤掉原生通知，防前台横幅与震动重复提醒
        preCancelledEndMs = cur.targetEndMs;
        void cancelRestNotification();
        return false;
      }
      if (remMs <= 0) {
        const overdueMs = now - cur.targetEndMs;
        preCancelledEndMs = null;
        persistRunning(null);
        if (overdueMs <= FOREGROUND_GRACE_MS) {
          set({
            phase: "done",
            triggerSetId: null,
            targetEndMs: null,
            doneUntilMs: now + DONE_FLASH_MS,
          });
          void cancelRestNotification();
          void hapticRestDone();
          return true;
        }
        // 切回前台时已过期较久：静默收起，不留僵尸 00:00
        set({
          phase: "idle",
          sessionId: null,
          triggerSetId: null,
          targetEndMs: null,
          doneUntilMs: null,
        });
        void cancelRestNotification();
      }
      return false;
    }
    if (cur.phase === "done" && cur.doneUntilMs != null && now >= cur.doneUntilMs) {
      set({
        phase: "idle",
        sessionId: null,
        triggerSetId: null,
        targetEndMs: null,
        doneUntilMs: null,
      });
    }
    return false;
  },
}));

export function formatRestClock(totalSeconds: number): string {
  const safe = Number.isFinite(totalSeconds) ? Math.max(0, Math.ceil(totalSeconds)) : 0;
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
