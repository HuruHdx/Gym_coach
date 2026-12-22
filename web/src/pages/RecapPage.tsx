import { useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { toPng } from "html-to-image";
import { TrainingPoster, buildPosterModel } from "../components/TrainingPoster";
import { SessionInsightCard } from "../components/training/SessionInsightCard";
import { api } from "../lib/api";
import { saveOrShareDataUrl } from "../lib/native";
import { estimateSessionKcal } from "../lib/todayHints";
import { feedbackError, toast } from "../feedback";
import type { Profile, TrainingSession } from "../types";

function coachText(summary?: string | null): string {
  if (!summary) return "";
  const marker = "教练补充：";
  const at = summary.indexOf(marker);
  if (at >= 0) return summary.slice(at + marker.length).trim();
  if (summary.startsWith("今天主要是") || summary.startsWith("这次没有勾选")) return "";
  return summary.trim();
}

function streakDays(sessions: TrainingSession[] | undefined): number {
  if (!sessions?.length) return 0;
  const doneDays = [
    ...new Set(
      sessions
        .filter((s) => s.status === "done" && s.source !== "rest")
        .map((s) => s.session_date)
        .filter(Boolean),
    ),
  ].sort((a, b) => (a < b ? 1 : -1));
  if (!doneDays.length) return 0;
  let streak = 1;
  for (let i = 1; i < doneDays.length; i += 1) {
    const newer = new Date(`${doneDays[i - 1]}T00:00:00`);
    const older = new Date(`${doneDays[i]}T00:00:00`);
    const gap = Math.round((newer.getTime() - older.getTime()) / 86400000);
    if (gap === 1) streak += 1;
    else break;
  }
  return streak;
}

export function RecapPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { data: session, isLoading } = useQuery({
    queryKey: ["training-today"],
    queryFn: () => api<TrainingSession | null>("/api/training/today"),
  });
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: () => api<Profile>("/api/profile"),
  });

  function goBack() {
    if (typeof window !== "undefined" && window.history.length > 1) {
      navigate(-1);
      return;
    }
    navigate("/");
  }
  const { data: history } = useQuery({
    queryKey: ["training-sessions", "recap-30"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=30&exclude_rest=true"),
  });
  const [busy, setBusy] = useState(false);
  const [local, setLocal] = useState<TrainingSession | null>(null);
  const [saving, setSaving] = useState(false);
  const posterRef = useRef<HTMLDivElement>(null);
  const [editingTime, setEditingTime] = useState(false);
  const [minuteDraft, setMinuteDraft] = useState("");
  const current = local ?? session ?? null;
  const line = coachText(current?.summary);
  const streak = streakDays(history);
  const streakShown = Math.max(streak, current?.status === "done" ? 1 : 0);
  const fallbackKcal = estimateSessionKcal(profile?.weight_kg, current?.duration_minutes);
  const poster = useMemo(
    () => (current ? buildPosterModel(current, history, streakShown, line, fallbackKcal) : null),
    [current, history, streakShown, line, fallbackKcal],
  );
  const minutes = current?.duration_minutes;

  async function savePoster() {
    const node = posterRef.current;
    if (!node || !current || saving) return;
    setSaving(true);
    try {
      const dataUrl = await toPng(node, { pixelRatio: 2, cacheBust: true });
      await saveOrShareDataUrl(dataUrl, `打卡海报-${current.session_date}.png`);
    } catch (error) {
      toast.err(feedbackError(error));
    } finally {
      setSaving(false);
    }
  }

  async function saveDuration() {
    if (!current || busy) return;
    const minutes = Number(minuteDraft);
    if (!Number.isFinite(minutes) || minutes < 1 || minutes > 300) {
      toast.info("填 1 到 300 分钟");
      return;
    }
    setBusy(true);
    try {
      const next = await api<TrainingSession>(`/api/training/sessions/${current.id}/duration`, {
        method: "POST",
        body: JSON.stringify({ duration_minutes: Math.round(minutes) }),
      });
      setLocal(next);
      qc.setQueryData(["training-today"], next);
      setEditingTime(false);
    } catch (error) {
      toast.err(feedbackError(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="recap-poster relative flex min-h-full flex-col px-5 pb-[max(32px,env(safe-area-inset-bottom))] pt-4 text-ink">
      <button
        type="button"
        onClick={goBack}
        className="pressable -ml-1 mb-1 inline-flex h-9 w-fit items-center gap-1 rounded-lg px-1 text-[13px] font-bold text-ink"
        aria-label="返回"
      >
        <ArrowLeft size={18} strokeWidth={2.25} />
        返回今日
      </button>

      {isLoading && <p className="mt-8 text-sm text-muted">正在打开结算…</p>}

      {!isLoading && !current && (
        <p className="mt-16 font-display text-display font-semibold">今天还没有完成的训练。</p>
      )}

      {current && poster && (
        <div className="mt-3 flex flex-1 flex-col">
          <TrainingPoster ref={posterRef} model={poster} />

          {!editingTime ? (
            <button
              type="button"
              onClick={() => {
                setMinuteDraft(minutes != null ? String(minutes) : "");
                setEditingTime(true);
              }}
              className="mt-3.5 w-full text-center text-xs font-semibold text-accent-text"
            >
              {minutes != null && minutes >= 1 ? "改训练时长" : "记下训练时长"}
            </button>
          ) : (
            <div className="mt-3.5 flex items-center justify-center gap-2">
              <input
                type="number"
                min={1}
                max={300}
                inputMode="numeric"
                value={minuteDraft}
                onChange={(e) => setMinuteDraft(e.target.value)}
                className="w-20 rounded-md border border-line bg-elevated px-2 py-2 text-center font-display text-[16px] font-semibold text-ink"
              />
              <span className="text-xs text-muted">分钟</span>
              <button
                type="button"
                disabled={busy}
                onClick={() => void saveDuration()}
                className="rounded-full bg-accent px-3 py-2 text-xs font-semibold text-accent-ink disabled:opacity-50"
              >
                保存
              </button>
            </div>
          )}

          <div className="mt-4">
            <SessionInsightCard
              session={current}
              onSessionUpdated={(next) => {
                setLocal(next);
                qc.setQueryData(["training-today"], next);
              }}
            />
          </div>

          <div className="mt-5 flex items-center gap-2.5">
            <button
              type="button"
              disabled={saving}
              onClick={() => void savePoster()}
              className="cta-primary pressable flex-1 rounded-full py-3.5 font-display text-sm font-semibold disabled:opacity-50"
            >
              {saving ? "生成中…" : "保存打卡海报"}
            </button>
            <button
              type="button"
              onClick={goBack}
              className="smoked-glass pressable shrink-0 rounded-full px-5 py-3.5 text-xs font-semibold text-ink"
            >
              回到今日
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
