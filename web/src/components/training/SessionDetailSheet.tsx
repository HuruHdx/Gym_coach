import { useMemo } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Drawer } from "vaul";
import { MessageSquare, X } from "lucide-react";
import {
  SessionExerciseList,
  groupSessionSets,
} from "./SessionExerciseList";
import type { TrainingSession } from "../../types";

const STATUS_LABEL: Record<string, string> = {
  active: "进行中",
  done: "已完成",
  abandoned: "已作废",
  draft: "草稿",
};

export function SessionDetailSheet({
  session,
  sessions,
  onClose,
  onOpenExercise,
}: {
  session: TrainingSession;
  sessions: TrainingSession[];
  onClose: () => void;
  onOpenExercise: (name: string) => void;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const groups = useMemo(() => groupSessionSets(session.sets), [session.sets]);

  function openDeepReview() {
    if (!session.id) return;
    onClose();
    navigate(`/coach/review/${session.id}`, { state: { from: location.pathname } });
  }

  return (
    <Drawer.Root
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[88dvh] w-full max-w-md flex-col overflow-hidden rounded-t-[28px] outline-none">
          <Drawer.Handle className="mx-auto mb-2 mt-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
          <div className="shrink-0 border-b border-[var(--border-subtle)] px-5 pb-3 pt-1">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-widest text-muted">
                  {session.session_date}
                </p>
                <Drawer.Title className="font-display mt-1 text-xl font-extrabold">
                  {session.split_label || "训练"}
                </Drawer.Title>
                <Drawer.Description className="sr-only">本场训练动作组次明细</Drawer.Description>
              </div>
              <button
                type="button"
                className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[var(--text-secondary)]"
                aria-label="关闭"
                onClick={onClose}
              >
                <X size={16} strokeWidth={1.75} />
              </button>
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5 text-[11px]">
              <Chip
                label={STATUS_LABEL[session.status] || session.status}
                tone={session.status === "done" ? "ok" : "muted"}
              />
              <Chip label={`${session.progress.done}/${session.progress.total} 组`} />
              {session.duration_minutes != null && session.duration_minutes >= 1 && (
                <Chip label={`${session.duration_minutes} 分钟`} />
              )}
              {session.session_outcome && <Chip label={session.session_outcome} />}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4" data-vaul-no-drag>
            <p className="mb-2 text-[11px] font-bold uppercase tracking-widest text-muted">
              动作组次 ({groups.length})
            </p>
            <SessionExerciseList
              session={session}
              sessions={sessions}
              onOpenExercise={onOpenExercise}
            />
            {session.summary && (
              <div className="mt-5">
                <p className="text-[11px] font-bold uppercase tracking-widest text-muted">教练总结</p>
                <div className="mt-2 whitespace-pre-wrap rounded-xl border border-line bg-elevated px-3.5 py-3 text-sm leading-relaxed text-ink">
                  {session.summary}
                </div>
              </div>
            )}
          </div>

          <div className="shrink-0 space-y-2 border-t border-[var(--border-subtle)] px-5 py-3 pb-[max(12px,env(safe-area-inset-bottom))]">
            {session.status === "done" && session.id > 0 && (
              <button
                type="button"
                onClick={openDeepReview}
                className="pressable inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-accent py-2.5 font-display text-sm font-extrabold text-accent-ink"
              >
                <MessageSquare size={14} />
                找教练深聊这场
              </button>
            )}
            {session.status === "active" ? (
              <Link
                to="/"
                onClick={onClose}
                className="pressable block w-full rounded-md bg-accent py-3 text-center font-display text-sm font-extrabold text-accent-ink"
              >
                回到今日继续打卡
              </Link>
            ) : session.status === "done" && isToday(session.session_date) ? (
              <Link
                to="/recap"
                onClick={onClose}
                className="pressable block w-full rounded-md border border-line py-2.5 text-center text-sm font-bold"
              >
                打开今日结算海报
              </Link>
            ) : (
              <button
                type="button"
                onClick={onClose}
                className="pressable w-full rounded-md border border-line py-2.5 text-sm font-bold"
              >
                关闭
              </button>
            )}
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}

function Chip({ label, tone = "muted" }: { label: string; tone?: "muted" | "ok" }) {
  return (
    <span
      className={`rounded-md px-2 py-1 font-bold ${
        tone === "ok" ? "bg-ok/15 text-ok" : "border border-line bg-elevated text-muted"
      }`}
    >
      {label}
    </span>
  );
}

function isToday(sessionDate: string) {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return sessionDate === `${now.getFullYear()}-${month}-${day}`;
}
