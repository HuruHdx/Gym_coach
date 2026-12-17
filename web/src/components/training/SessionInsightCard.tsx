import { useEffect, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { MessageSquare, RefreshCw } from "lucide-react";
import { api } from "../../lib/api";
import { feedbackError, toast } from "../../feedback";
import type { InsightPoint, TrainingSession } from "../../types";

type Props = {
  session: TrainingSession;
  onSessionUpdated?: (next: TrainingSession) => void;
  onRegenerate?: () => Promise<void> | void;
  busy?: boolean;
};

const POINT_BADGE: Record<InsightPoint["kind"], { cls: string; fallback: string }> = {
  highlight: { cls: "bg-done-bg text-ok", fallback: "亮点" },
  caution: { cls: "bg-tint text-[color:var(--warn)]", fallback: "留意" },
  next: { cls: "bg-tint text-accent-text", fallback: "下次" },
};

/** 渲染私教短评里的 **重点** 加粗（不做完整 markdown）。 */
function renderCoachComment(text: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*)/g).filter(Boolean);
  return parts.map((part, idx) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-extrabold text-ink">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

export function SessionInsightCard({
  session,
  onSessionUpdated,
  busy = false,
}: Props) {
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const insight = session.insight;
  const isPending = insight?.status === "pending";
  const [polling, setPolling] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const showSkeleton = busy || regenerating || isPending || polling;

  function publish(next: TrainingSession) {
    onSessionUpdated?.(next);
    qc.setQueryData<TrainingSession | null>(["training-today"], (old) =>
      old && old.id === next.id ? next : old,
    );
    qc.setQueryData<TrainingSession[]>(["training-sessions"], (old) =>
      old?.map((row) => (row.id === next.id ? next : row)),
    );
  }

  async function regenerate() {
    if (!session.id || regenerating || polling) return;
    setRegenerating(true);
    try {
      const next = await api<TrainingSession>(`/api/training/sessions/${session.id}/resummarize`, {
        method: "POST",
      });
      publish(next);
      if (next.insight?.status === "failed") {
        toast.err("这次没写成新的复盘，请再试一次");
        setRegenerating(false);
      } else if (next.insight?.status !== "pending") {
        setRegenerating(false);
      }
    } catch (e) {
      toast.err(feedbackError(e));
      setRegenerating(false);
    }
  }

  function openDeepReview() {
    if (!session.id) return;
    navigate(`/coach/review/${session.id}`, { state: { from: location.pathname } });
  }

  useEffect(() => {
    if (!isPending || !session.id) {
      setPolling(false);
      return;
    }
    let stopped = false;
    let attempts = 0;
    setPolling(true);
    const id = window.setInterval(async () => {
      if (stopped) return;
      attempts += 1;
      try {
        const latest = await api<TrainingSession>(`/api/training/sessions/${session.id}`);
        if (stopped) return;
        if (latest.insight && latest.insight.status !== "pending") {
          setPolling(false);
          setRegenerating(false);
          publish(latest);
          window.clearInterval(id);
          return;
        }
      } catch {
        /* 轮询失败忽略，等下次或停止 */
      }
      if (attempts >= 8) {
        setPolling(false);
        setRegenerating(false);
        window.clearInterval(id);
      }
    }, 1500);

    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [isPending, session.id, onSessionUpdated]);

  const metrics = insight?.metrics;
  const volDelta = metrics?.volume_delta_pct;
  const prCount = metrics?.pr_count ?? 0;
  const hasKcal =
    session.estimated_kcal_min != null &&
    session.estimated_kcal_max != null &&
    session.estimated_kcal_min > 0;
  const headline = insight?.headline || session.summary || "";
  const comment = (insight?.comment || "").trim();
  const points = insight?.points || [];

  if (!headline && !comment && points.length === 0 && !isPending && !hasKcal) {
    return null;
  }

  return (
    <section
      aria-label="教练复盘"
      className="rounded-[20px] border border-line bg-elevated p-4 rise-in"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-full bg-tint px-2.5 py-0.5 text-[10.5px] font-extrabold text-accent-text">
            教练复盘
          </span>
          {volDelta != null && volDelta !== 0 && (
            <span
              className={`num rounded-full px-2 py-0.5 text-[10.5px] font-bold ${
                volDelta > 0 ? "bg-done-bg text-ok" : "bg-bg text-muted"
              }`}
            >
              容量 {volDelta > 0 ? `+${volDelta}%` : `${volDelta}%`}
            </span>
          )}
          {prCount > 0 && (
            <span className="num rounded-full bg-done-bg px-2 py-0.5 text-[10.5px] font-extrabold text-ok">
              PR ×{prCount}
            </span>
          )}
        </div>

        <button
          type="button"
          disabled={showSkeleton}
          onClick={() => void regenerate()}
          className="pressable inline-flex items-center gap-1 rounded-full border border-line bg-bg px-2.5 py-1 text-[10.5px] font-semibold text-muted disabled:opacity-50"
          aria-label="重新生成复盘"
        >
          <RefreshCw size={11} className={showSkeleton ? "animate-spin" : ""} />
          {showSkeleton ? "生成中" : "重写"}
        </button>
      </div>

      {headline && (
        <h3 className="mt-2.5 font-display text-[16px] font-bold leading-snug text-ink">
          {headline}
        </h3>
      )}

      {showSkeleton ? (
        <div className="mt-3 space-y-2" aria-busy="true">
          <div className="h-3.5 w-11/12 animate-pulse rounded bg-line" />
          <div className="h-3.5 w-4/5 animate-pulse rounded bg-line" />
          <p className="text-[11px] text-soft">教练正在结合你的历史数据整理复盘…</p>
        </div>
      ) : comment ? (
        <p className="mt-2.5 text-[13px] leading-relaxed text-muted">
          {renderCoachComment(comment)}
        </p>
      ) : points.length > 0 ? (
        <ul className="mt-3 space-y-2">
          {points.map((pt, idx) => {
            const style = POINT_BADGE[pt.kind] ?? POINT_BADGE.highlight;
            return (
              <li key={idx} className="flex items-start gap-2 text-[12.5px] leading-snug">
                <span
                  className={`mt-0.5 shrink-0 rounded-md px-1.5 py-0.5 text-[10px] font-extrabold ${style.cls}`}
                >
                  {pt.label || style.fallback}
                </span>
                <span className="text-ink">{pt.text}</span>
              </li>
            );
          })}
        </ul>
      ) : null}

      {hasKcal && (
        <div className="mt-3 flex items-center justify-between border-t border-line pt-2.5 text-[11px] text-muted">
          <span>本场训练消耗（按动作类型估算）</span>
          <span className="num font-bold text-ink">
            约 {session.estimated_kcal_min}–{session.estimated_kcal_max} kcal
          </span>
        </div>
      )}

      {session.status === "done" && session.id > 0 && (
        <div className="mt-3 border-t border-line pt-2.5">
          <button
            type="button"
            onClick={openDeepReview}
            className="pressable inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-line bg-bg py-2 text-[12px] font-bold text-accent-text"
          >
            <MessageSquare size={13} />
            找教练深聊这场 ›
          </button>
        </div>
      )}
    </section>
  );
}
