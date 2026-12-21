import { useEffect, useState } from "react";
import type { TrainingSession } from "../types";

export function elapsedSeconds(session: TrainingSession, now: number): number {
  let total = session.duration_seconds ?? 0;
  if (session.timer_started_at && session.status === "active") {
    const start = Date.parse(session.timer_started_at);
    if (!Number.isNaN(start)) total += Math.max(0, Math.floor((now - start) / 1000));
  }
  return total;
}

export function formatClock(seconds: number): string {
  const safe = Math.max(0, seconds);
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

/** 仅在需要跳动的小组件内使用，避免 TodayPage 每秒整页重渲染 */
export function useSessionNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [running]);
  return now;
}
