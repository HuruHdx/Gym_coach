import type { TrainingSession } from "../../types";
import { elapsedSeconds, formatClock, useSessionNow } from "../../lib/todayClock";

/** 训练中右上角正计时胶囊：独立跳动，避免整页每秒重渲染 */
export function HeaderTimerPill({
  session,
  onClick,
}: {
  session: TrainingSession;
  onClick: () => void;
}) {
  const now = useSessionNow(true);
  const seconds = elapsedSeconds(session, now);
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`本场用时 ${formatClock(seconds)}，打开结束选项`}
      className="smoked-glass pressable flex items-center gap-2 rounded-full px-3 py-1.5"
    >
      <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--accent-primary)]" aria-hidden />
      <span className="num text-[14px] font-bold text-[var(--text-primary)]">{formatClock(seconds)}</span>
    </button>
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
