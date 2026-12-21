import type { RefObject } from "react";
import type { TrainingSession } from "../../types";
import { elapsedSeconds, formatClock, useSessionNow } from "../../lib/todayClock";

export function HeaderSessionTimer({
  session,
  timerAnchorRef,
  allSetsDone,
  onFinish,
}: {
  session: TrainingSession;
  timerAnchorRef: RefObject<HTMLDivElement>;
  allSetsDone: boolean;
  onFinish: () => void;
}) {
  const now = useSessionNow(true);
  const seconds = elapsedSeconds(session, now);
  return (
    <div ref={timerAnchorRef} className="text-right">
      <p className="text-[10px] font-bold tracking-wide text-muted">本场用时</p>
      <p className="font-num mt-0.5 text-[26px] font-extrabold leading-none tracking-tight">
        {formatClock(seconds)}
      </p>
      {!allSetsDone ? (
        <button
          type="button"
          onClick={onFinish}
          className="pressable mt-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2.5 py-1 text-[11px] font-bold text-[var(--accent-primary)]"
        >
          结束这场
        </button>
      ) : null}
    </div>
  );
}

export function LiveClockLabel({ session }: { session: TrainingSession }) {
  const now = useSessionNow(true);
  return <span className="num font-extrabold">{formatClock(elapsedSeconds(session, now))}</span>;
}

export function LiveElapsedMinutes({ session }: { session: TrainingSession }) {
  const now = useSessionNow(Boolean(session.timer_started_at));
  return <>{Math.floor(elapsedSeconds(session, now) / 60)}</>;
}
