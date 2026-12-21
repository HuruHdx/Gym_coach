import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { createPortal } from "react-dom";
import { api, expandPlan, fetchFollowing, fetchPlanDetail, resolveMediaUrl, unfollowPlan } from "../lib/api";
import { toast } from "../feedback";
import { getExerciseWeightMode } from "../lib/exerciseWeightRule";
import { toDateKey } from "../lib/trainingAnalytics";
import type {
  CardBlock,
  PlanBlockDetail,
  Profile,
  SetLog,
  TrainingDashboard,
  TrainingSession,
} from "../types";
import { ReorderItem, ReorderList } from "../components/ReorderList";
import { DraftCard } from "../components/DraftCard";
import { TodayBentoGrid } from "../components/today/TodayBentoGrid";
import { ExerciseCheckCard, parseDefaultReps } from "../components/today/ExerciseCheckCard";
import { SessionInsightCard } from "../components/training/SessionInsightCard";
import {
  buildBlockRecoveryHint,
  buildMuscleGap,
  buildRestHints,
  estimateSessionKcal,
  lastCompletedReps,
} from "../lib/todayHints";

const THUMB_TONES = [
  "from-[#cdbcf7] to-[#a98fe9]",
  "from-[#c9dcf8] to-[#96bdf1]",
  "from-[#c3ecd7] to-[#8fd6b4]",
  "from-[#f9d9c9] to-[#f0ad8d]",
  "from-[#f6c9e0] to-[#e793bd]",
];

export function TodayPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { data: session, isLoading, refetch } = useQuery({
    queryKey: ["training-today"],
    queryFn: () => api<TrainingSession | null>("/api/training/today"),
  });

  const [local, setLocal] = useState<TrainingSession | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [timerBusy, setTimerBusy] = useState(false);
  const [completing, setCompleting] = useState(false);
  const [needMinutes, setNeedMinutes] = useState(false);
  const [minuteDraft, setMinuteDraft] = useState("45");
  const [openName, setOpenName] = useState<string | null>(null);
  const [doneExercisesOpen, setDoneExercisesOpen] = useState(false);
  const [order, setOrder] = useState<string[]>([]);
  const orderRef = useRef<string[]>([]);
  orderRef.current = order;
  const timerAnchorRef = useRef<HTMLDivElement>(null);
  const [timerPinned, setTimerPinned] = useState(false);
  const [blockPickerOpen, setBlockPickerOpen] = useState(false);
  useEffect(() => {
    setLocal(session ?? null);
  }, [session]);
  useEffect(() => {
    setOrder([]);
  }, [session?.id]);
  const running = Boolean(local?.timer_started_at) && local?.status === "active";
  const sessionAllSetsDone =
    (local?.progress.total ?? 0) > 0 &&
    (local?.progress.done ?? 0) >= (local?.progress.total ?? 0);
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [running]);
  // 进行中且未全打完：顶部「本场用时」滚出视野后显示左下角圆形小表盘
  useEffect(() => {
    const track = running && local?.status === "active" && !sessionAllSetsDone;
    if (!track) {
      setTimerPinned(false);
      return;
    }
    const el = timerAnchorRef.current;
    if (!el) return;
    const root = el.closest("main");
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) setTimerPinned(!entry.isIntersecting);
      },
      { root: root instanceof Element ? root : null, threshold: 0 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [running, local?.status, local?.id, sessionAllSetsDone]);

  const baseGroups = useMemo(() => groupByExercise(local?.sets || []), [local]);
  const groups = useMemo(() => sortGroups(baseGroups, order), [baseGroups, order]);
  useEffect(() => {
    // 完成后收起组明细，需要时再点开回顾
    if (local?.status === "done") {
      setOpenName(null);
    }
  }, [local?.id, local?.status]);


  const { data: historySessions = [] } = useQuery({
    queryKey: ["training-sessions", "today-40"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=40&exclude_rest=true"),
  });
  const todayDoneCount = useMemo(() => {
    const today = toDateKey(new Date());
    return historySessions.filter(
      (s) =>
        s.status === "done" &&
        s.source !== "rest" &&
        String(s.session_date || "").slice(0, 10) === today,
    ).length;
  }, [historySessions]);
  const { data: following } = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: () => api<Profile>("/api/profile"),
  });
  const { data: weightHistory = [] } = useQuery({
    queryKey: ["weight-history"],
    queryFn: () => api<{ weight_kg: number; recorded_at: string }[]>("/api/profile/weight-history?limit=8"),
  });
  const { data: dashboard } = useQuery({
    queryKey: ["training-dashboard", "week"],
    queryFn: () => api<TrainingDashboard>("/api/training/dashboard?period=week"),
  });

  const weightPoints = useMemo(
    () => weightHistory.map((p) => p.weight_kg).filter((n) => Number.isFinite(n)),
    [weightHistory],
  );
  const latestWeight =
    weightPoints.length > 0 ? weightPoints[weightPoints.length - 1] : (profile?.weight_kg ?? null);
  const weightDelta = useMemo(() => {
    if (weightPoints.length < 2) return null;
    return Math.round((weightPoints[weightPoints.length - 1] - weightPoints[0]) * 10) / 10;
  }, [weightPoints]);
  const trainedDays = dashboard?.week.trained_days ?? 0;
  const targetDays = dashboard?.week.target_days || profile?.days_per_week || 4;
  const prLift =
    (dashboard?.key_lifts || []).find((l) => l.is_pr) ?? dashboard?.key_lifts?.[0] ?? null;

  const exerciseNames = useMemo(() => groups.map((g) => g.name), [groups]);
  const { data: resolvedThumbs } = useQuery({
    queryKey: ["exercise-resolve", exerciseNames.join("|")],
    queryFn: () =>
      api<{
        items: Record<
          string,
          {
            id?: string;
            name_zh?: string;
            thumb_url?: string | null;
            gear?: string | null;
            modality?: string | null;
          }
        >;
      }>(`/api/exercises/resolve?names=${encodeURIComponent(exerciseNames.join(","))}`),
    enabled: exerciseNames.length > 0,
  });
  const resolvedIds = useMemo(() => {
    const ids = new Set<string>();
    for (const item of Object.values(resolvedThumbs?.items || {})) {
      if (item.id && (!item.gear || !item.modality)) ids.add(item.id);
    }
    return [...ids];
  }, [resolvedThumbs]);
  const detailQueries = useQueries({
    queries: resolvedIds.map((id) => ({
      queryKey: ["catalog-exercise", id],
      queryFn: () =>
        api<{ id: string; gear?: string | null; modality?: string | null; cues_zh?: string[] }>(
          `/api/exercises/${encodeURIComponent(id)}`,
        ),
      staleTime: 10 * 60 * 1000,
    })),
  });
  const detailById = useMemo(() => {
    const map = new Map<string, { gear?: string | null; modality?: string | null; cues_zh?: string[] }>();
    resolvedIds.forEach((id, idx) => {
      const data = detailQueries[idx]?.data;
      if (data) map.set(id, data);
    });
    return map;
  }, [resolvedIds, detailQueries]);
  const thumbByName = useMemo(() => {
    const map = new Map<
      string,
      { thumb?: string | null; id?: string | null; gear?: string | null; modality?: string | null }
    >();
    for (const [name, item] of Object.entries(resolvedThumbs?.items || {})) {
      const detail = item.id ? detailById.get(item.id) : undefined;
      map.set(name, {
        thumb: item.thumb_url,
        id: item.id,
        gear: item.gear ?? detail?.gear ?? null,
        modality: item.modality ?? detail?.modality ?? null,
      });
    }
    return map;
  }, [resolvedThumbs, detailById]);

  const currentGroup =
    groups.find((g) => g.sets.some((s) => !s.completed)) ?? groups[groups.length - 1] ?? null;
  const currentSet = currentGroup?.sets.find((s) => !s.completed) ?? null;
  const currentMeta = currentGroup ? thumbByName.get(currentGroup.name) : undefined;
  const currentWeightMode = useMemo(
    () =>
      getExerciseWeightMode({
        gear: currentMeta?.gear,
        modality: currentMeta?.modality,
        targetReps: currentSet?.target_reps,
        isWarmup: currentSet?.is_warmup,
      }),
    [currentMeta?.gear, currentMeta?.modality, currentSet?.target_reps, currentSet?.is_warmup],
  );

  const { data: planForCues } = useQuery({
    queryKey: ["plan-detail-cues", local?.plan_template_id],
    queryFn: () => fetchPlanDetail(local!.plan_template_id!),
    enabled: Boolean(local?.plan_template_id) && local?.status === "active",
  });
  const planCue = useMemo(() => {
    if (!currentGroup || !planForCues) return null;
    const blocks = planForCues.blocks || [];
    const block =
      (local?.plan_block_id != null
        ? blocks.find((b) => b.id === local.plan_block_id)
        : null) ?? blocks[0];
    const row = block?.exercises?.find(
      (e) => (e.exercise_name || "").trim() === currentGroup.name.trim(),
    );
    const text = row?.cues_zh?.[0];
    return typeof text === "string" && text.trim() ? text.trim() : null;
  }, [currentGroup, planForCues, local?.plan_block_id]);

  const { data: currentDetail } = useQuery({
    queryKey: ["catalog-exercise-cue", currentMeta?.id],
    queryFn: () =>
      api<{ cues_zh?: string[]; id: string }>(
        `/api/exercises/${encodeURIComponent(currentMeta!.id!)}`,
      ),
    enabled: Boolean(currentMeta?.id) && local?.status === "active" && !planCue,
  });
  const currentCue = planCue || currentDetail?.cues_zh?.[0] || null;

  const prevReps = useMemo(() => {
    if (!currentGroup) return null;
    return lastCompletedReps(historySessions, currentGroup.name, local?.id);
  }, [historySessions, currentGroup, local?.id]);

  const patchSet = useCallback(
    async (
      setId: number,
      body: Record<string, unknown>,
      options?: { propagateWeight?: boolean },
    ) => {
      const hasWeight = Object.prototype.hasOwnProperty.call(body, "actual_weight");
      let extraSetIds: number[] = [];
      if (options?.propagateWeight && hasWeight && local) {
        const target = local.sets.find((s) => s.id === setId);
        if (target && !target.is_warmup) {
          extraSetIds = local.sets
            .filter(
              (s) =>
                s.exercise_name === target.exercise_name &&
                !s.is_warmup &&
                !s.completed &&
                s.id !== setId &&
                s.set_index > target.set_index,
            )
            .map((s) => s.id);
        }
      }
      const affectedIds = new Set([setId, ...extraSetIds]);

      // 乐观更新：立刻反映在 UI，改重量顺延后续未完成正式组
      setLocal((prev) => {
        if (!prev) return prev;
        const sets = prev.sets.map((s) => {
          if (!affectedIds.has(s.id)) return s;
          if (s.id !== setId) {
            return {
              ...s,
              actual_weight: (body.actual_weight as number | null) ?? null,
            };
          }
          return {
            ...s,
            ...(Object.prototype.hasOwnProperty.call(body, "completed")
              ? { completed: Boolean(body.completed) }
              : {}),
            ...(hasWeight ? { actual_weight: (body.actual_weight as number | null) ?? null } : {}),
            ...(Object.prototype.hasOwnProperty.call(body, "actual_reps")
              ? { actual_reps: (body.actual_reps as number | null) ?? null }
              : {}),
            ...(Object.prototype.hasOwnProperty.call(body, "feeling")
              ? { feeling: (body.feeling as string | null) ?? null }
              : {}),
            ...(Object.prototype.hasOwnProperty.call(body, "note")
              ? { note: (body.note as string | null) ?? null }
              : {}),
          };
        });
        const done = sets.filter((s) => s.completed).length;
        if (body.completed === true) {
          const name = prev.sets.find((s) => s.id === setId)?.exercise_name;
          const groupDone =
            Boolean(name) && sets.filter((s) => s.exercise_name === name).every((s) => s.completed);
          if (groupDone && name) {
            setOpenName(null);
          }
        }
        const nextLocal = { ...prev, sets, progress: { done, total: sets.length } };
        qc.setQueryData(["training-today"], nextLocal);
        return nextLocal;
      });
      try {
        const updated = await api<SetLog>(`/api/training/sets/${setId}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        });
        const propagated = extraSetIds.length
          ? await Promise.all(
              extraSetIds.map((id) =>
                api<SetLog>(`/api/training/sets/${id}`, {
                  method: "PATCH",
                  body: JSON.stringify({ actual_weight: body.actual_weight ?? null }),
                }),
              ),
            )
          : [];
        const updatedMap = new Map<number, SetLog>([
          [updated.id, updated],
          ...propagated.map((r) => [r.id, r] as const),
        ]);
        setLocal((prev) => {
          if (!prev) return prev;
          const sets = prev.sets.map((s) => updatedMap.get(s.id) ?? s);
          const done = sets.filter((s) => s.completed).length;
          const nextLocal = { ...prev, sets, progress: { done, total: sets.length } };
          qc.setQueryData(["training-today"], nextLocal);
          return nextLocal;
        });
        void qc.invalidateQueries({ queryKey: ["training-sessions"] });
      } catch (e) {
        void refetch();
        throw e;
      }
    },
    [local, qc, refetch],
  );

  const patchExerciseFeedback = useCallback(
    async (exerciseName: string, payload: { feeling?: string | null; note?: string | null }) => {
      if (!local) return;
      const next = await api<TrainingSession>(
        `/api/training/sessions/${local.id}/exercise-feedback`,
        {
          method: "PATCH",
          body: JSON.stringify({ exercise_name: exerciseName, ...payload }),
        },
      );
      setLocal(next);
      qc.setQueryData(["training-today"], next);
      void qc.invalidateQueries({ queryKey: ["training-sessions"] });
    },
    [local, qc],
  );

  async function startTimer() {
    if (!local || timerBusy || local.status === "done" || local.timer_started_at) return;
    setTimerBusy(true);
    try {
      const next = await api<TrainingSession>(`/api/training/sessions/${local.id}/timer`, {
        method: "POST",
        body: JSON.stringify({ action: "start" }),
      });
      setLocal(next);
      qc.setQueryData(["training-today"], next);
      setNow(Date.now());
    } catch (e) {
      alert(String(e));
    } finally {
      setTimerBusy(false);
    }
  }

  async function completeSession(manualMinutes?: number, forceAsIs?: boolean) {
    if (!local || completing) return;
    const elapsed = elapsedSeconds(local, Date.now());
    const clockMinutes = Math.floor(elapsed / 60);

    // 没开计时（0分）或计时过短（<3分钟），且用户未显式确认补充或强制直接完成
    if (manualMinutes == null && !forceAsIs && clockMinutes < 3) {
      setNeedMinutes(true);
      return;
    }
    if (manualMinutes != null && (manualMinutes < 1 || manualMinutes > 300)) {
      alert("时长填 1 到 300 分钟");
      return;
    }
    const unfinished = local.progress.total > 0 && local.progress.done < local.progress.total;
    // 全部打完直接提交；仅提前结束（仍有未完成组）才二次确认
    if (
      unfinished &&
      !confirm(`还有 ${local.progress.total - local.progress.done} 组没打完，确定提前结束本场训练吗？`)
    ) {
      return;
    }
    setCompleting(true);
    try {
      const done = await api<TrainingSession>(`/api/training/sessions/${local.id}/complete`, {
        method: "POST",
        body: JSON.stringify(
          manualMinutes != null ? { duration_minutes: manualMinutes } : {},
        ),
      });
      setLocal(done);
      qc.setQueryData(["training-today"], done);
      void qc.invalidateQueries({ queryKey: ["training-today"] });
      void qc.invalidateQueries({ queryKey: ["training-sessions"] });
      void qc.invalidateQueries({ queryKey: ["training-dashboard"] });
      void qc.invalidateQueries({ queryKey: ["exercises"] });
      void qc.invalidateQueries({ queryKey: ["plans-following"] });
      void qc.invalidateQueries({ queryKey: ["training-report"] });
      void qc.invalidateQueries({ queryKey: ["exercise-history"] });
      navigate("/recap");
    } catch (e) {
      alert(String(e));
    } finally {
      setCompleting(false);
    }
  }

  const handleReorder = useCallback(
    (nextOrder: string[]) => {
      setOrder(nextOrder);
      if (!local) return;
      void api<TrainingSession>(`/api/training/sessions/${local.id}/reorder`, {
        method: "POST",
        body: JSON.stringify({ names: nextOrder }),
      })
        .then((updated) => {
          setLocal(updated);
          qc.setQueryData(["training-today"], updated);
          void qc.invalidateQueries({ queryKey: ["training-sessions"] });
        })
        .catch(() => {
          toast.err("保存动作顺序失败");
          void refetch();
        });
    },
    [local, qc, refetch],
  );

  if (isLoading) {
    return <div className="px-4 pt-8 text-sm text-muted">加载今日…</div>;
  }

  if (!local || local.status === "abandoned") {
    return <TodayIdleWorkbench />;
  }

  if (local.source === "rest" && local.status === "done") {
    return <TodayRestDone split={local.split_label} summary={local.summary} />;
  }

  const pct =
    local.progress.total > 0
      ? Math.round((local.progress.done / local.progress.total) * 100)
      : 0;
  const isDone = local.status === "done";
  const started = running || local.progress.done > 0 || (local.duration_seconds ?? 0) > 0;
  const locked = isDone || !started;
  const seconds = elapsedSeconds(local, now);
  const exerciseCount = groups.length;
  const isCoachPlan = local.plan_type === "custom" || (!local.plan_template_id && local.plan_type !== "framework" && local.plan_type !== "fixed");
  const sourceLine = buildSourceLine(local, following ?? null);
  const muscleSummary = [
    ...new Set(groups.map((g) => g.sets[0]?.muscle).filter(Boolean) as string[]),
  ]
    .slice(0, 4)
    .join(" · ");

  async function completeCurrentSet() {
    if (!currentSet || locked) return;
    if (
      currentWeightMode.weightRequired &&
      (currentSet.actual_weight == null || currentSet.actual_weight <= 0) &&
      (currentSet.target_weight == null || currentSet.target_weight <= 0)
    ) {
      if (currentGroup?.name) {
        setOpenName(currentGroup.name);
      }
      toast.info(`请先在下方填写「${currentGroup?.name || "当前动作"}」重量再打卡`);
      return;
    }
    const defaultReps = parseDefaultReps(currentSet.target_reps);
    const patch: Record<string, unknown> = { completed: true };
    if (currentSet.actual_reps == null) patch.actual_reps = defaultReps;
    if (currentSet.actual_weight == null && currentSet.target_weight != null) {
      patch.actual_weight = currentSet.target_weight;
    }
    try {
      await patchSet(currentSet.id, patch);
    } catch (e) {
      alert(String(e));
    }
  }

  const remainMoves = groups.filter((g) => g.sets.some((s) => !s.completed)).length;
  const allSetsDone = sessionAllSetsDone;
  const estimatedKcal = estimateSessionKcal(
    profile?.weight_kg,
    local.duration_minutes,
  );
  const dateLabel = formatTodayLabel();
  const showFinishBar = !isDone && allSetsDone;
  const showFloatTimer = running && !isDone && !allSetsDone && timerPinned;

  return (
    <div
      className={[
        "flex min-h-full flex-col px-5 pt-4 rise-in",
        showFinishBar
          ? "pb-[calc(108px+env(safe-area-inset-bottom))]"
          : showFloatTimer
            ? "pb-[calc(88px+env(safe-area-inset-bottom))]"
            : "pb-6",
      ].join(" ")}
    >
      <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-muted">Gym Coach</p>
      <div className="mt-1.5 flex items-start justify-between gap-3">
        <h1 className="font-display text-[28px] font-extrabold tracking-tight">今日</h1>
        {running && !isDone ? (
          <div ref={timerAnchorRef} className="text-right">
            <p className="text-[10px] font-bold tracking-wide text-muted">本场用时</p>
            <p className="font-num mt-0.5 text-[26px] font-extrabold leading-none tracking-tight">
              {formatClock(seconds)}
            </p>
            {/* 组次未打完时结束放次级；打完后主 CTA 在底部收尾条 */}
            {!allSetsDone ? (
              <button
                type="button"
                onClick={() => void completeSession()}
                className="pressable mt-1.5 rounded-lg border border-line bg-elevated/80 px-2.5 py-1 text-[11px] font-bold text-accent-text"
              >
                结束这场
              </button>
            ) : null}
          </div>
        ) : (
          <p className="pt-2 text-[12px] font-semibold text-muted">{dateLabel}</p>
        )}
      </div>

      {/* Hero：D 已完成 / C 训练中 / C′ 组次打完待收尾 / B 有计划未开练 */}
      <div className="mt-3 overflow-hidden rounded-[24px] border border-line bg-gradient-to-br from-[var(--tint)] via-elevated to-elevated p-4">
        <TodaySeg />

        {isDone ? (
          <>
            <p className="mt-3 text-[12px] font-semibold text-muted">
              {sourceLine}
              {todayDoneCount > 1
                ? ` · 今日已完成 ${todayDoneCount} 场 · 本场已结束`
                : " · 本场已结束"}
            </p>
            <div className="mt-1.5 flex items-start justify-between gap-2">
              <h2 className="font-display text-[26px] font-extrabold tracking-tight">
                {local.split_label || "训练"}
              </h2>
              <span className="mt-2 shrink-0 rounded-md bg-done-bg px-2 py-1 text-[10px] font-bold text-ok">
                已完成
              </span>
            </div>
            <p className="mt-1.5 text-[12px] text-muted">
              <span className="num">
                {exerciseCount} 动作 · {local.progress.done} 组
                {local.duration_minutes != null && local.duration_minutes >= 1
                  ? ` · ${local.duration_minutes} 分钟`
                  : ""}
              </span>
            </p>
            <div className="mt-3 flex border-t border-line pt-3">
              <MiniStat label="完成组数" value={`${local.progress.done}`} unit="组" />
              <MiniStat
                label="训练时长"
                value={
                  local.duration_minutes != null && local.duration_minutes >= 1
                    ? String(local.duration_minutes)
                    : "—"
                }
                unit="分钟"
              />
              <MiniStat
                label="估算消耗"
                value={
                  local.estimated_kcal_min != null && local.estimated_kcal_max != null
                    ? `${local.estimated_kcal_min}–${local.estimated_kcal_max}`
                    : estimatedKcal != null
                      ? `~${estimatedKcal}`
                      : "—"
                }
                unit={
                  local.estimated_kcal_min != null || estimatedKcal != null ? "kcal" : ""
                }
              />
            </div>
            <div className="mt-3.5 flex flex-wrap items-center gap-x-3 gap-y-2">
              <Link to="/recap" className="text-[12px] font-bold text-accent-text">
                查看战绩海报 ›
              </Link>
              {todayDoneCount >= 2 ? (
                <Link
                  to="/coach"
                  onClick={() => {
                    try {
                      sessionStorage.setItem("coach_prefill", "__INPUT__:帮我把下一练排到明天");
                    } catch {
                      /* ignore */
                    }
                  }}
                  className="text-[12px] font-bold text-accent-text"
                >
                  排明日计划 ›
                </Link>
              ) : null}
              {following?.active_plan_id ? (
                <button
                  type="button"
                  onClick={() => setBlockPickerOpen(true)}
                  className="text-[12px] font-bold text-ink underline-offset-2 hover:underline"
                >
                  {todayDoneCount >= 2 ? "仍要再练一场 ›" : "再练一场 ›"}
                </button>
              ) : (
                <Link
                  to="/coach"
                  className="text-[12px] font-bold text-ink underline-offset-2 hover:underline"
                >
                  {todayDoneCount >= 2 ? "仍要再练一场 · 去教练 ›" : "再练一场 · 去教练 ›"}
                </Link>
              )}
            </div>
          </>
        ) : running && currentGroup && currentSet ? (
          <>
            <div className="mt-3.5 flex gap-3.5">
              <ThumbTile
                src={currentMeta?.thumb}
                tone={0}
                size="lg"
                onClick={() =>
                  currentMeta?.id &&
                  navigate(`/exercises/${encodeURIComponent(currentMeta.id)}`)
                }
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[21px] font-extrabold tracking-tight">
                  {currentGroup.name}
                </p>
                <p className="mt-1.5 text-[11.5px] leading-relaxed text-muted">
                  第{" "}
                  <b className="text-ink">
                    {currentSet.set_index} / {currentGroup.sets.length}
                  </b>{" "}
                  组 · 计划{" "}
                  <b className="text-ink">
                    {currentSet.target_weight != null
                      ? `${currentSet.target_weight} kg`
                      : currentWeightMode.isBodyweight
                        ? "自重"
                        : "待填重量"}{" "}
                    × {currentSet.target_reps || "—"}
                  </b>
                  {prevReps != null ? (
                    <>
                      <br />
                      上次 {prevReps} 次
                    </>
                  ) : null}
                </p>
              </div>
            </div>
            {currentCue && (
              <div className="mt-3 flex gap-2">
                <span className="shrink-0 pt-0.5 text-[10px] font-extrabold tracking-wide text-accent-text">
                  提示
                </span>
                <p className="text-[12px] leading-relaxed text-ink/90">{currentCue}</p>
              </div>
            )}
            {currentMeta?.id && (
              <button
                type="button"
                onClick={() => navigate(`/exercises/${encodeURIComponent(currentMeta.id!)}`)}
                className="mt-1.5 text-[11px] font-bold text-accent-text"
              >
                完整要领 · 常见错误 ›
              </button>
            )}
            <div className="mt-3.5 h-1 overflow-hidden rounded-full bg-line">
              <div
                className="h-full rounded-full bg-accent transition-all"
                style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
              />
            </div>
            <div className="mt-2 flex justify-between text-[11px] text-muted">
              <span className="num">
                {local.progress.done} / {local.progress.total} 组 · {pct}%
              </span>
              <span>还剩 {remainMoves} 个动作</span>
            </div>
            <button
              type="button"
              onClick={() => void completeCurrentSet()}
              className="pressable mt-3.5 flex w-full items-center justify-center rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink"
            >
              完成这组
            </button>
          </>
        ) : allSetsDone || running ? (
          <>
            <p className="mt-3 text-[12px] font-semibold text-muted">
              {sourceLine} · {allSetsDone ? "组次已打完" : "今日进行中"}
            </p>
            <div className="mt-1.5 flex items-start justify-between gap-2">
              <h2 className="font-display text-[26px] font-extrabold tracking-tight">
                {local.split_label || "训练"}
              </h2>
              <span className="mt-2 shrink-0 rounded-md bg-ok/15 px-2 py-1 text-[10px] font-bold text-ok">
                {allSetsDone ? "待收尾" : "进行中"}
              </span>
            </div>
            <p className="mt-1.5 text-[12px] text-muted">
              <span className="num">
                {exerciseCount} 动作 · {local.progress.done} / {local.progress.total} 组
              </span>
              {muscleSummary ? ` · ${muscleSummary}` : ""}
            </p>
            <div className="mt-3.5 h-1 overflow-hidden rounded-full bg-line">
              <div
                className="h-full rounded-full bg-accent transition-all"
                style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
              />
            </div>
            <div className="mt-2 text-[11px] text-muted">
              {allSetsDone
                ? "本场组次都勾完了，点结束生成总结"
                : `还剩 ${remainMoves} 个动作 · 可在下方清单继续勾组`}
            </div>
            <button
              type="button"
              onClick={() => void completeSession()}
              className="pressable mt-3.5 w-full rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink"
            >
              结束这场
            </button>
          </>
        ) : (
          <>
            <p className="mt-3 text-[12px] font-semibold text-muted">{sourceLine}</p>
            <div className="mt-1.5 flex items-start justify-between gap-2">
              <h2 className="font-display text-[26px] font-extrabold tracking-tight">
                {local.split_label || "训练"}
              </h2>
              <span className="mt-2 shrink-0 rounded-md bg-tint px-2 py-1 text-[10px] font-bold text-accent-text">
                今天
              </span>
            </div>
            <p className="mt-1.5 text-[12px] text-muted">
              {exerciseCount} 动作 · {local.progress.total} 组
              {muscleSummary ? ` · ${muscleSummary}` : ""}
            </p>
            {isCoachPlan && local.note ? (
              <p className="mt-2 text-[12px] leading-relaxed text-muted">
                「{local.note.length > 72 ? `${local.note.slice(0, 72)}…` : local.note}」
              </p>
            ) : null}
            <button
              type="button"
              disabled={timerBusy}
              onClick={() => void startTimer()}
              className="pressable mt-4 w-full rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink disabled:opacity-50"
            >
              开始这场
            </button>
            {following?.active_plan_id ? (
              <button
                type="button"
                onClick={() => setBlockPickerOpen(true)}
                className="pressable mt-2.5 w-full rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink"
              >
                今天想练别的？
              </button>
            ) : isCoachPlan ? (
              <Link
                to="/coach"
                className="pressable mt-2.5 block w-full rounded-[14px] border border-line bg-elevated/80 py-3 text-center text-[13px] font-bold text-ink"
              >
                重新排 ›
              </Link>
            ) : null}
          </>
        )}
      </div>

      {blockPickerOpen && following?.active_plan_id && (
        <BlockPickerSheet
          planId={following.active_plan_id}
          currentBlockId={local.plan_block_id}
          onClose={() => setBlockPickerOpen(false)}
          onPicked={async (card) => {
            if (!isDone && local.progress.done > 0) {
              const ok = confirm("当前还有未完成的训练。确定换成这个板块并重新开练吗？已勾进度会作废。");
              if (!ok) return;
            }
            const started = await adoptExpandedCardAndStart(card, {
              appendToday: isDone,
              replaceToday: !isDone,
            });
            setBlockPickerOpen(false);
            setLocal(started);
            qc.setQueryData(["training-today"], started);
            setNow(Date.now());
            void qc.invalidateQueries({ queryKey: ["plans-following"] });
            void refetch();
          }}
        />
      )}
      <TomorrowPreviewCard todayStatus={isDone ? "done" : "active"} />

      {isDone && (
        <div className="mt-4 space-y-4">
          <SessionInsightCard
            session={local}
            onSessionUpdated={(next) => {
              setLocal(next);
              qc.setQueryData(["training-today"], next);
            }}
          />
          <TodayBentoGrid
            profile={profile}
            weightPoints={weightPoints}
            latestWeight={latestWeight}
            weightDelta={weightDelta}
            trainedDays={trainedDays}
            targetDays={targetDays}
            weekDays={dashboard?.week.days}
            prLift={prLift}
            sessionKcalMin={local.estimated_kcal_min}
            sessionKcalMax={local.estimated_kcal_max}
          />
        </div>
      )}

      {!isDone ? (
        <div className="mt-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <p className="text-[12.5px] font-extrabold text-[color:var(--text-2,#54506b)]">本场动作</p>
            {!started && (
              <span className="text-[11px] font-semibold text-muted">点击上方「开始这场」后开始打卡</span>
            )}
          </div>
          {groups.length > 1 && !locked && (
            <span className="text-[11.5px] font-semibold text-muted">长按拖动调序</span>
          )}
        </div>
      ) : (
        <button
          type="button"
          onClick={() => setDoneExercisesOpen((v) => !v)}
          className="mt-4 flex w-full items-center justify-between rounded-xl border border-line bg-elevated px-3.5 py-2.5 text-left"
        >
          <span className="text-[12.5px] font-bold text-ink">
            本场动作明细（{exerciseCount} 动作 · {local.progress.total} 组）
          </span>
          <span className="text-[11.5px] font-bold text-muted">
            {doneExercisesOpen ? "收起 ▴" : "查看 ▾"}
          </span>
        </button>
      )}

      {(!isDone || doneExercisesOpen) &&
        (groups.length > 1 && !locked ? (
          <ReorderList
            ids={groups.map((g) => g.name)}
            labelOf={(id) => id}
            onReorder={handleReorder}
            className="divide-y divide-line border-t border-line"
          >
            {groups.map((g, idx) => (
              <ReorderItem key={g.name} id={g.name}>
                <ExerciseCheckCard
                  group={g}
                  active={!isDone && currentGroup?.name === g.name}
                  tone={idx % THUMB_TONES.length}
                  thumb={thumbByName.get(g.name)?.thumb}
                  exerciseId={thumbByName.get(g.name)?.id}
                  gear={thumbByName.get(g.name)?.gear}
                  modality={thumbByName.get(g.name)?.modality}
                  open={openName === g.name}
                  locked={locked}
                  historySessions={historySessions}
                  excludeSessionId={local.id}
                  onToggle={() => {
                    setOpenName(openName === g.name ? null : g.name);
                  }}
                  onPatch={patchSet}
                  onExerciseFeedback={patchExerciseFeedback}
                />
              </ReorderItem>
            ))}
          </ReorderList>
        ) : (
          <div className="divide-y divide-line border-t border-line">
            {groups.map((g, idx) => (
              <ExerciseCheckCard
                key={g.name}
                group={g}
                active={!isDone && currentGroup?.name === g.name}
                tone={idx % THUMB_TONES.length}
                thumb={thumbByName.get(g.name)?.thumb}
                exerciseId={thumbByName.get(g.name)?.id}
                gear={thumbByName.get(g.name)?.gear}
                modality={thumbByName.get(g.name)?.modality}
                open={openName === g.name}
                locked={locked}
                historySessions={historySessions}
                excludeSessionId={local.id}
                onToggle={() => {
                  setOpenName(openName === g.name ? null : g.name);
                }}
                onPatch={patchSet}
                onExerciseFeedback={patchExerciseFeedback}
              />
            ))}
          </div>
        ))}

      {!isDone &&
        needMinutes &&
        createPortal(
          <div
            className="fixed inset-0 z-[60] flex items-center justify-center bg-black/45 px-5"
            onClick={() => setNeedMinutes(false)}
          >
            <div
              className="w-full max-w-sm rounded-2xl border border-line bg-elevated p-5 shadow-xl"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-[15px] font-extrabold text-ink">
                  {Math.floor(elapsedSeconds(local, Date.now()) / 60) < 1
                    ? "补充本场实际训练时长"
                    : `本次计时仅 ${Math.floor(elapsedSeconds(local, Date.now()) / 60)} 分钟，要补充吗？`}
                </p>
                <button
                  type="button"
                  onClick={() => setNeedMinutes(false)}
                  className="rounded-md px-1.5 py-0.5 text-sm font-bold text-muted hover:text-ink"
                  aria-label="关闭"
                >
                  ✕
                </button>
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-muted">
                方便准确估算本场消耗热量与历史训练时长。
              </p>
              <div className="mt-3.5 flex items-center gap-2">
                <input
                  type="number"
                  min={1}
                  max={300}
                  inputMode="numeric"
                  value={minuteDraft}
                  onChange={(e) => setMinuteDraft(e.target.value)}
                  className="w-24 rounded-lg border border-line bg-bg px-3 py-2 font-display text-lg font-bold text-ink"
                />
                <span className="text-sm font-semibold text-muted">分钟</span>
              </div>
              <div className="mt-4 flex flex-col gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const n = Number(minuteDraft);
                    if (!Number.isFinite(n) || n < 1 || n > 300) {
                      alert("时长填 1 到 300 分钟");
                      return;
                    }
                    void completeSession(Math.round(n));
                  }}
                  className="pressable w-full rounded-xl bg-accent py-3 font-display text-sm font-extrabold text-accent-ink"
                >
                  补充时长并完成
                </button>
                <button
                  type="button"
                  onClick={() => void completeSession(undefined, true)}
                  className="pressable w-full rounded-xl border border-line bg-bg py-2.5 text-xs font-bold text-muted hover:text-ink"
                >
                  先不补，直接完成
                </button>
              </div>
            </div>
          </div>,
          document.body,
        )}

      {isDone ? (
        <div className="mt-5">
          <DoneNextHint />
        </div>
      ) : null}

      {/* 打卡中途：顶部计时滚出后显示左下角圆形小表盘（全打完时由收尾条接管） */}
      {showFloatTimer
        ? createPortal(
            <div className="pointer-events-none fixed inset-x-0 bottom-[calc(72px+env(safe-area-inset-bottom))] z-30 flex justify-center px-4">
              <div className="pointer-events-none relative w-full max-w-md">
                <SessionTimerDial seconds={seconds} progressPct={pct} />
              </div>
            </div>,
            document.body,
          )
        : null}

      {/* 全组打完：吸底收尾条，免滑回顶部点结束 */}
      {showFinishBar
        ? createPortal(
            <div className="pointer-events-none fixed inset-x-0 bottom-[calc(72px+env(safe-area-inset-bottom))] z-30 flex justify-center px-3">
              <div className="pointer-events-auto flex w-full max-w-md items-center gap-3 rounded-2xl border border-line bg-elevated/95 px-3 py-2.5 shadow-float backdrop-blur-sm">
                <p className="min-w-0 flex-1 text-[12px] font-semibold leading-snug text-ink">
                  全部组次已完成 · 本场用时{" "}
                  <span className="num font-extrabold">{formatClock(seconds)}</span>
                </p>
                <button
                  type="button"
                  onClick={() => void completeSession()}
                  className="pressable shrink-0 rounded-xl bg-accent px-3 py-2.5 text-[13px] font-extrabold text-accent-ink"
                >
                  结束并生成复盘
                </button>
              </div>
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}

function DoneNextHint() {
  const { data: following } = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });
  const next = following?.week?.next_block;
  const total = following?.week?.total_blocks ?? 0;
  // 单板块/当日练：下次还是同一场，没信息量（还会拼出「背 · 背」）
  if (!following?.active_plan_id || !next || total <= 1) return null;
  // 本轮已跟完也不催
  if (following.week?.week_cycle_done) return null;
  const muscles = (next.muscles || []).filter((m) => m && m !== next.title);
  return (
    <p className="mt-3 text-center text-[12px] text-muted">
      下次：<span className="font-bold text-ink">{next.title}</span>
      {muscles.length > 0 ? ` · ${muscles.join(" + ")}` : ""}
    </p>
  );
}

/** 状态 A / 跟练待开练：无今日 session */
function TodayIdleWorkbench() {
  const qc = useQueryClient();
  const [starting, setStarting] = useState(false);
  const [blockPickerOpen, setBlockPickerOpen] = useState(false);
  const [restBusy, setRestBusy] = useState(false);
  const [unfollowBusy, setUnfollowBusy] = useState(false);

  const followingQuery = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });
  const following = followingQuery.data;
  const nextBlock = following?.week?.next_block ?? null;
  const hasFollowReady = Boolean(following?.active_plan_id && nextBlock);
  const cycleDone = Boolean(following?.week?.week_cycle_done);

  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: () => api<Profile>("/api/profile"),
  });
  const { data: weightHistory = [] } = useQuery({
    queryKey: ["weight-history"],
    queryFn: () => api<{ weight_kg: number; recorded_at: string }[]>("/api/profile/weight-history?limit=8"),
  });
  const { data: dashboard } = useQuery({
    queryKey: ["training-dashboard", "week"],
    queryFn: () => api<TrainingDashboard>("/api/training/dashboard?period=week"),
  });
  const { data: sessions = [] } = useQuery({
    queryKey: ["training-sessions"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=40"),
  });

  const weightPoints = useMemo(
    () => weightHistory.map((p) => p.weight_kg).filter((n) => Number.isFinite(n)),
    [weightHistory],
  );
  const latestWeight =
    weightPoints.length > 0
      ? weightPoints[weightPoints.length - 1]
      : profile?.weight_kg ?? null;
  const weightDelta = useMemo(() => {
    if (weightPoints.length < 2) return null;
    return Math.round((weightPoints[weightPoints.length - 1] - weightPoints[0]) * 10) / 10;
  }, [weightPoints]);

  const trained = dashboard?.week.trained_days ?? 0;
  const target = dashboard?.week.target_days || profile?.days_per_week || 3;
  const prLift = (dashboard?.key_lifts || []).find((l) => l.is_pr) ?? dashboard?.key_lifts?.[0] ?? null;
  const muscleGap = useMemo(() => buildMuscleGap(dashboard?.muscle_pulse), [dashboard?.muscle_pulse]);
  const restHints = useMemo(
    () => buildRestHints(sessions, { targetDays: target, trainedDays: trained }),
    [sessions, target, trained],
  );
  const blockRecovery = useMemo(
    () =>
      hasFollowReady
        ? buildBlockRecoveryHint(nextBlock?.muscles, dashboard?.muscle_pulse)
        : null,
    [hasFollowReady, nextBlock?.muscles, dashboard?.muscle_pulse],
  );
  const musclesNeedRest = Boolean(blockRecovery && !blockRecovery.ready);
  const weekTargetMet = trained >= target && target > 0;
  /** 无跟练且达标 → 主推休息；跟练中肌群未恢复 / 本套已轮完也可记休息 */
  const suggestRestDay = weekTargetMet && !hasFollowReady;
  const showFollowRest =
    hasFollowReady && (musclesNeedRest || cycleDone || weekTargetMet);

  async function markRest() {
    if (restBusy) return;
    setRestBusy(true);
    try {
      await api<TrainingSession>("/api/training/rest-today", { method: "POST" });
      void qc.invalidateQueries({ queryKey: ["training-today"] });
      void qc.invalidateQueries({ queryKey: ["training-sessions"] });
      void qc.invalidateQueries({ queryKey: ["training-dashboard"] });
    } catch (e) {
      alert(String(e));
    } finally {
      setRestBusy(false);
    }
  }

  async function stopFollowing() {
    if (unfollowBusy) return;
    if (!confirm("先不跟这套了？只是不再推课，以前练过的记录都还在。")) return;
    setUnfollowBusy(true);
    try {
      await unfollowPlan();
      void qc.invalidateQueries({ queryKey: ["plans-following"] });
      void qc.invalidateQueries({ queryKey: ["profile"] });
    } catch (e) {
      alert(String(e));
    } finally {
      setUnfollowBusy(false);
    }
  }

  async function startNextBlock() {
    if (!following?.active_plan_id || !nextBlock || starting) return;
    setStarting(true);
    try {
      const res = await expandPlan(following.active_plan_id, nextBlock.id);
      const started = await adoptExpandedCardAndStart(res.card, { replaceToday: true });
      qc.setQueryData(["training-today"], started);
      void qc.invalidateQueries({ queryKey: ["training-today"] });
      void qc.invalidateQueries({ queryKey: ["plans-following"] });
    } catch (e) {
      alert(String(e));
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="flex min-h-full flex-col px-5 pb-6 pt-4 rise-in">
      <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-muted">Gym Coach</p>
      <div className="mt-1.5 flex items-start justify-between gap-3">
        <h1 className="font-display text-[28px] font-extrabold tracking-tight">今日</h1>
        <p className="pt-2 text-[12px] font-semibold text-muted">{formatTodayLabel()}</p>
      </div>

      <div className="mt-3 overflow-hidden rounded-[24px] border border-line bg-gradient-to-br from-[var(--tint)] via-elevated to-elevated p-4">
        <TodaySeg />

        {hasFollowReady && nextBlock ? (
          <>
            <p className="mt-3 text-[12px] font-semibold text-muted">
              {following?.plan?.title || "跟练计划"}
              {following?.week.progress_label ? ` · ${following.week.progress_label}` : ""}
              {cycleDone ? " · 可再开" : ""}
            </p>
            <div className="mt-1.5 flex items-start justify-between gap-2">
              <h2 className="font-display text-[26px] font-extrabold tracking-tight">
                {nextBlock.title}
              </h2>
              <span className="mt-2 shrink-0 rounded-md bg-tint px-2 py-1 text-[10px] font-bold text-accent-text">
                {cycleDone ? "已完成" : "今天"}
              </span>
            </div>
            <p className="mt-1.5 text-[12px] text-muted">
              {nextBlock.exercise_count ? (
                <>
                  <span className="num">{nextBlock.exercise_count}</span> 动作
                </>
              ) : (
                "—"
              )}
              {nextBlock.minutes_label ? (
                <>
                  {" · "}
                  <span className="num">{nextBlock.minutes_label}</span>
                </>
              ) : null}
              {(nextBlock.muscles || []).length > 0
                ? ` · ${(nextBlock.muscles || []).join(" · ")}`
                : ""}
            </p>
            {(nextBlock.preview_names || []).length > 0 && (
              <p className="mt-2 truncate text-[11.5px] text-muted">
                {(nextBlock.preview_names || []).slice(0, 4).join(" · ")}
              </p>
            )}
            {musclesNeedRest && blockRecovery?.text ? (
              <p className="mt-2 text-[12px] leading-relaxed text-muted">{blockRecovery.text}</p>
            ) : null}
            <div className="mt-4 flex flex-col gap-2.5">
              <button
                type="button"
                disabled={starting}
                onClick={() => void startNextBlock()}
                className="pressable flex w-full items-center justify-center gap-2 rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink disabled:opacity-50"
              >
                {starting ? "展开中…" : cycleDone ? "再练一场" : "开始这场"}
              </button>
              <button
                type="button"
                onClick={() => setBlockPickerOpen(true)}
                className="pressable flex w-full items-center justify-center rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink"
              >
                今天想练别的？
              </button>
              {showFollowRest ? (
                <button
                  type="button"
                  disabled={restBusy}
                  onClick={() => void markRest()}
                  className="pressable flex w-full items-center justify-center rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink disabled:opacity-50"
                >
                  {restBusy ? "记录中…" : "记今天休息"}
                </button>
              ) : null}
              <div className="flex items-center justify-center gap-3 pt-0.5 text-[12px] font-semibold text-muted">
                <Link to="/plans" className="underline-offset-2 hover:underline">
                  换计划
                </Link>
                <span aria-hidden>·</span>
                <button
                  type="button"
                  disabled={unfollowBusy}
                  onClick={() => void stopFollowing()}
                  className="underline-offset-2 hover:underline disabled:opacity-50"
                >
                  {unfollowBusy ? "处理中…" : "先不跟了"}
                </button>
              </div>
            </div>
          </>
        ) : suggestRestDay ? (
          <>
            <IdleArt />
            <h2 className="text-center font-display text-[23px] font-extrabold tracking-tight">
              休息 · 建议
            </h2>
            <p className="mt-2 px-2.5 text-center text-[12.5px] leading-relaxed text-muted">
              这周够了，歇一天也行
              <br />
              本周 {trained} / {target} 练已达标
            </p>
            <div className="mt-4 flex flex-col gap-2.5">
              <button
                type="button"
                disabled={restBusy}
                onClick={() => void markRest()}
                className="pressable flex w-full items-center justify-center rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink disabled:opacity-50"
              >
                {restBusy ? "记录中…" : "记今天休息"}
              </button>
              <Link
                to="/coach"
                className="pressable flex w-full items-center justify-center rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink"
              >
                还是想练 ›
              </Link>
            </div>
          </>
        ) : (
          <>
            <IdleArt />
            <h2 className="text-center font-display text-[23px] font-extrabold tracking-tight">
              今天还没有安排训练
            </h2>
            <p className="mt-2 px-2.5 text-center text-[12.5px] leading-relaxed text-muted">
              根据你的目标、伤痛和店里器械，
              <br />
              让 AI 排一场今天就能练的课
            </p>
            <div className="mt-4 flex flex-col gap-2.5">
              <Link
                to="/coach"
                className="pressable flex w-full items-center justify-center gap-2 rounded-[14px] bg-accent py-3.5 text-[15px] font-extrabold text-accent-ink"
              >
                AI 生成今日计划
                <span className="grid h-[22px] w-[22px] place-items-center rounded-full bg-white/20">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                    <path d="M13 2 4 14h6l-1 8 9-12h-6l1-8z" />
                  </svg>
                </span>
              </Link>
              <Link
                to="/plans"
                className="pressable flex w-full items-center justify-center rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink"
              >
                从热门计划挑选 ›
              </Link>
            </div>
          </>
        )}
      </div>

      {muscleGap && (
        <div className="mt-4 rounded-2xl border border-line bg-elevated px-3.5 py-3">
          <p className="text-[12.5px] font-extrabold text-ink">{muscleGap.headline}</p>
          <p className="mt-1 text-[11px] text-muted">{muscleGap.detail}</p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {muscleGap.rows.slice(0, 6).map((row) => (
              <span
                key={row.muscle}
                className="inline-flex items-center gap-1 rounded-full border border-line px-2 py-0.5 text-[10.5px] font-bold text-muted"
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${row.ready ? "bg-ok" : "bg-line"}`}
                  aria-hidden
                />
                {row.muscle} {row.days}d
              </span>
            ))}
          </div>
          {restHints.length > 0 && (
            <div className="mt-2 space-y-1">
              {restHints.map((h) => (
                <p key={h.text} className="text-[11.5px] font-semibold text-accent-text">
                  {h.text}
                </p>
              ))}
            </div>
          )}
        </div>
      )}
      {!muscleGap && restHints.length > 0 && (
        <div className="mt-4 rounded-2xl border border-line bg-elevated px-3.5 py-3">
          <p className="text-[11px] font-extrabold text-muted">恢复建议</p>
          <div className="mt-1 space-y-1">
            {restHints.map((h) => (
              <p key={h.text} className="text-[12px] font-semibold leading-relaxed text-accent-text">
                {h.text}
              </p>
            ))}
          </div>
        </div>
      )}

      <TomorrowPreviewCard todayStatus="none" />

      {/* 身体与数据 4 格 Bento */}
      <div className="mt-4">
        <TodayBentoGrid
          profile={profile}
          weightPoints={weightPoints}
          latestWeight={latestWeight}
          weightDelta={weightDelta}
          trainedDays={trained}
          targetDays={target}
          weekDays={dashboard?.week.days}
          prLift={prLift}
        />
      </div>

      {blockPickerOpen && following?.active_plan_id && (
        <BlockPickerSheet
          planId={following.active_plan_id}
          currentBlockId={nextBlock?.id}
          onClose={() => setBlockPickerOpen(false)}
          onPicked={async (card) => {
            const started = await adoptExpandedCardAndStart(card, { replaceToday: true });
            setBlockPickerOpen(false);
            qc.setQueryData(["training-today"], started);
            void qc.invalidateQueries({ queryKey: ["training-today"] });
            void qc.invalidateQueries({ queryKey: ["plans-following"] });
          }}
        />
      )}
    </div>
  );
}

function TodayRestDone({
  split,
  summary,
}: {
  split?: string | null;
  summary?: string | null;
}) {
  return (
    <div className="flex min-h-full flex-col px-5 pb-6 pt-4 rise-in">
      <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-muted">Gym Coach</p>
      <div className="mt-1.5 flex items-start justify-between gap-3">
        <h1 className="font-display text-[28px] font-extrabold tracking-tight">今日</h1>
        <p className="pt-2 text-[12px] font-semibold text-muted">{formatTodayLabel()}</p>
      </div>
      <div className="mt-3 overflow-hidden rounded-[24px] border border-line bg-gradient-to-br from-[var(--tint)] via-elevated to-elevated p-4">
        <TodaySeg />
        <p className="mt-3 text-[12px] font-semibold text-muted">休息日</p>
        <h2 className="mt-1.5 font-display text-[26px] font-extrabold tracking-tight">
          {split || "休息"}
        </h2>
        <p className="mt-2 text-[12.5px] leading-relaxed text-muted">
          {summary || "今天记为休息日，不算进本周训练次数。"}
        </p>
        <Link
          to="/coach"
          className="pressable mt-4 inline-flex w-full items-center justify-center rounded-[14px] border border-line bg-elevated/80 py-3 text-[13px] font-bold text-ink"
        >
          还是想练 ›
        </Link>
      </div>
      <TomorrowPreviewCard todayStatus="done" />
    </div>
  );
}

function buildTomorrowCard(sess: TrainingSession): CardBlock {
  const byName = new Map<
    string,
    {
      name: string;
      muscle: string;
      sets: number;
      warmupSets: number;
      reps: string;
      weight: number | null;
    }
  >();
  for (const row of sess.sets) {
    const cur = byName.get(row.exercise_name);
    if (cur) {
      if (row.is_warmup) cur.warmupSets += 1;
      else {
        cur.sets += 1;
        if (cur.weight == null && row.target_weight != null) cur.weight = row.target_weight;
        if (!cur.reps && row.target_reps) cur.reps = row.target_reps;
      }
    } else {
      byName.set(row.exercise_name, {
        name: row.exercise_name,
        muscle: row.muscle || "全身",
        sets: row.is_warmup ? 0 : 1,
        warmupSets: row.is_warmup ? 1 : 0,
        reps: row.target_reps || "8-12",
        weight: row.is_warmup ? null : (row.target_weight ?? null),
      });
    }
  }
  const items = [...byName.values()].map((ex, idx) => {
    const sets = Math.max(1, ex.sets || 3);
    const meta: Record<string, unknown> = {
      sets,
      reps: ex.reps,
      muscle: ex.muscle,
      ...(ex.weight != null ? { weight: ex.weight } : {}),
      ...(ex.warmupSets > 0 ? { warmup_sets: ex.warmupSets } : {}),
    };
    return {
      id: `tmr-${idx}-${ex.name}`,
      title: ex.name,
      subtitle: `${sets}×${ex.reps}${ex.weight != null ? ` · 建议 ${ex.weight}kg` : ""}`,
      meta,
      selected: true,
    };
  });
  return {
    kind: "card",
    card_type: "training_draft",
    title: sess.split_label ? `明日 · ${sess.split_label}` : "明日待练",
    status: "draft",
    items,
    actions: ["adopt"],
    meta: {
      target_date_offset: 1,
      editing_tomorrow: true,
      split_label: sess.split_label,
      plan_template_id: sess.plan_template_id,
      plan_block_id: sess.plan_block_id,
      plan_type: sess.plan_type,
    },
  };
}

function TomorrowPreviewCard({ todayStatus }: { todayStatus: "none" | "active" | "done" }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editingCard, setEditingCard] = useState<CardBlock | null>(null);

  const { data: tomorrow } = useQuery({
    queryKey: ["training-tomorrow"],
    queryFn: () => api<TrainingSession | null>("/api/training/tomorrow"),
  });
  const { data: todaySess } = useQuery({
    queryKey: ["training-today"],
    queryFn: () => api<TrainingSession | null>("/api/training/today"),
  });

  const overlapMuscles = useMemo(() => {
    if (!tomorrow || !todaySess || todaySess.source === "rest") return [];
    const primaryOf = (sess: TrainingSession): Set<string> => {
      const split = (sess.split_label || "").toUpperCase();
      if (/HIIT|有氧|全身|拉伸|恢复/.test(split)) return new Set();
      const counts = new Map<string, number>();
      let total = 0;
      for (const s of sess.sets) {
        if (s.is_warmup) continue;
        const m = (s.muscle || "").trim();
        total += 1;
        if (m && m !== "全身" && m !== "核心") {
          counts.set(m, (counts.get(m) || 0) + 1);
        }
      }
      if (!total) return new Set();
      const out = new Set<string>();
      for (const [m, cnt] of counts) {
        if (cnt / total >= 0.35) out.add(m);
      }
      return out;
    };
    const todaySet = primaryOf(todaySess);
    const tmrSet = primaryOf(tomorrow);
    return [...tmrSet].filter((m) => todaySet.has(m));
  }, [tomorrow, todaySess]);

  const exercises = useMemo(() => {
    if (!tomorrow) return [];
    const seen = new Map<string, { name: string; sets: number; reps: string }>();
    for (const s of tomorrow.sets) {
      if (s.is_warmup) continue;
      const cur = seen.get(s.exercise_name);
      if (cur) {
        cur.sets += 1;
      } else {
        seen.set(s.exercise_name, {
          name: s.exercise_name,
          sets: 1,
          reps: s.target_reps || "8-12",
        });
      }
    }
    return [...seen.values()];
  }, [tomorrow]);

  if (!tomorrow) return null;

  async function startToday() {
    if (!tomorrow || busy) return;
    let appendToday = false;
    if (todayStatus === "active") {
      if (!confirm("当前还有未完成的训练。确定取消这场，把明天待练提前到今天开练吗？")) return;
    } else if (todayStatus === "done") {
      if (!confirm("今天已完成过一场。要保留刚才的记录，把明天待练作为今日第 2 练开练吗？")) return;
      appendToday = true;
    }
    setBusy(true);
    try {
      await api<TrainingSession>(`/api/training/sessions/${tomorrow.id}/start-today`, {
        method: "POST",
        body: JSON.stringify({ append_today: appendToday, force_replace_done: false }),
      });
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["training-today"] }),
        qc.invalidateQueries({ queryKey: ["training-tomorrow"] }),
        qc.invalidateQueries({ queryKey: ["training-sessions"] }),
      ]);
    } catch (e) {
      alert(e instanceof Error ? e.message : "提前开练失败");
    } finally {
      setBusy(false);
    }
  }

  async function cancelTomorrow() {
    if (!tomorrow || busy) return;
    if (!confirm("确定取消明天的待练计划吗？")) return;
    setBusy(true);
    try {
      await api<{ ok: boolean }>(`/api/training/sessions/${tomorrow.id}`, {
        method: "DELETE",
      });
      await qc.invalidateQueries({ queryKey: ["training-tomorrow"] });
    } catch (e) {
      alert(e instanceof Error ? e.message : "取消失败");
    } finally {
      setBusy(false);
    }
  }

  function editInCoach() {
    const label = tomorrow?.split_label || "训练";
    const prompt = `我想把明天这套「${label}」重排一下：`;
    try {
      sessionStorage.setItem("coach_prefill", `__INPUT__:${prompt}`);
    } catch {
      /* ignore */
    }
    navigate("/coach");
  }

  return (
    <>
      <div className="mt-3.5 rounded-2xl border border-line bg-elevated px-3.5 py-3">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="flex w-full items-center justify-between gap-2 text-left"
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="shrink-0 rounded-md bg-tint px-1.5 py-0.5 text-[10px] font-extrabold text-accent-text">
                明日待练
              </span>
              <span className="truncate text-[13px] font-extrabold text-ink">
                {tomorrow.split_label || "专项训练"}
              </span>
              <span className="shrink-0 text-[11.5px] font-semibold text-muted">
                · {exercises.length} 动作
              </span>
            </div>
          </div>
          <span className="shrink-0 text-[11.5px] font-bold text-muted">
            {open ? "收起 ▴" : "查看 ▾"}
          </span>
        </button>

        {overlapMuscles.length > 0 ? (
          <p className="mt-2 rounded-lg bg-[var(--tint)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--warn)]">
            今天刚练过「{overlapMuscles.join("·")}」，连续两天练同一部位不利于恢复，建议取消或换个部位。
          </p>
        ) : null}

        {open ? (
          <div className="mt-2.5 border-t border-line pt-2.5">
            {exercises.length > 0 ? (
              <ul className="space-y-1 text-[12px] text-ink">
                {exercises.map((ex) => (
                  <li key={ex.name} className="flex items-center justify-between gap-2">
                    <span className="truncate">· {ex.name}</span>
                    <span className="shrink-0 text-[11px] font-semibold text-muted">
                      {ex.sets}×{ex.reps}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => void startToday()}
                className="pressable flex-1 rounded-xl bg-accent py-2 text-[12px] font-extrabold text-accent-ink disabled:opacity-50"
              >
                {busy ? "处理中…" : "提前今天练"}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setEditingCard(buildTomorrowCard(tomorrow))}
                className="pressable rounded-xl border border-line bg-bg px-3 py-2 text-[12px] font-bold text-ink disabled:opacity-50"
              >
                调整动作
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={editInCoach}
                className="pressable rounded-xl border border-line bg-bg px-3 py-2 text-[12px] font-bold text-muted disabled:opacity-50"
              >
                找教练重排
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void cancelTomorrow()}
                className="pressable rounded-xl border border-line bg-bg px-2.5 py-2 text-[12px] font-bold text-muted disabled:opacity-50"
              >
                取消
              </button>
            </div>
          </div>
        ) : null}
      </div>

      {editingCard && (
        <TodayDraftSheet onClose={() => setEditingCard(null)}>
          <DraftCard
            card={editingCard}
            onChange={setEditingCard}
            todayStatus={todayStatus}
            onAdopted={() => {
              void qc.invalidateQueries({ queryKey: ["training-tomorrow"] });
              setEditingCard(null);
            }}
          />
        </TodayDraftSheet>
      )}
    </>
  );
}

async function adoptExpandedCardAndStart(
  card: CardBlock,
  options: { appendToday?: boolean; replaceToday?: boolean } = {},
): Promise<TrainingSession> {
  const planTemplateId =
    typeof card.meta?.plan_template_id === "string" ? card.meta.plan_template_id : null;
  const planBlockId =
    typeof card.meta?.plan_block_id === "number" ? card.meta.plan_block_id : null;
  const planType = typeof card.meta?.plan_type === "string" ? card.meta.plan_type : null;
  const splitFromMeta =
    typeof card.meta?.split_label === "string" ? card.meta.split_label : null;
  const appendToday = Boolean(options.appendToday);
  const replaceToday = options.replaceToday ?? !appendToday;

  const adopted = await api<TrainingSession>("/api/training/adopt", {
    method: "POST",
    body: JSON.stringify({
      title: card.title,
      split_label:
        splitFromMeta ||
        (card.title.includes("·")
          ? card.title.split("·").pop()?.trim()
          : card.title.replace(/训$/, "") || null),
      items: card.items.filter((i) => i.selected),
      replace_today: replaceToday,
      append_today: appendToday,
      force_replace_done: false,
      target_date_offset: 0,
      plan_template_id: planTemplateId,
      plan_block_id: planBlockId,
      plan_type: planType,
      coach_quote: null,
    }),
  });
  return api<TrainingSession>(`/api/training/sessions/${adopted.id}/timer`, {
    method: "POST",
    body: JSON.stringify({ action: "start" }),
  });
}

function BlockPickerSheet({
  planId,
  currentBlockId,
  onClose,
  onPicked,
}: {
  planId: string;
  currentBlockId?: number | null;
  onClose: () => void;
  onPicked: (card: CardBlock) => Promise<void> | void;
}) {
  const [busyId, setBusyId] = useState<number | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["plan-detail", planId],
    queryFn: () => fetchPlanDetail(planId),
  });
  const blocks: PlanBlockDetail[] = data?.blocks || [];

  async function pick(blockId: number) {
    if (busyId != null) return;
    setBusyId(blockId);
    try {
      const res = await expandPlan(planId, blockId);
      await onPicked(res.card);
    } catch (e) {
      alert(String(e));
    } finally {
      setBusyId(null);
    }
  }

  return createPortal(
    <div className="fixed inset-0 z-[80] flex flex-col justify-end">
      <button
        type="button"
        aria-label="关闭"
        className="absolute inset-0 bg-scrim"
        onClick={onClose}
      />
      <div className="relative z-[1] max-h-[80dvh] overflow-y-auto rounded-t-2xl border border-line bg-bg px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-line" />
        <div className="mb-3 flex items-center justify-between gap-2">
          <p className="text-xs font-bold text-muted">今天想练别的？切本计划板块或另外安排</p>
          <button type="button" className="text-xs font-bold text-accent-text" onClick={onClose}>
            关闭
          </button>
        </div>
        {isLoading && <p className="py-6 text-center text-sm text-muted">加载板块…</p>}
        <ul className="divide-y divide-line border-t border-line">
          {blocks.map((block) => {
            const active = block.id === currentBlockId;
            return (
              <li key={block.id}>
                <button
                  type="button"
                  disabled={busyId != null}
                  onClick={() => void pick(block.id)}
                  className="pressable flex w-full items-start gap-3 py-3 text-left disabled:opacity-50"
                >
                  <div className="min-w-0 flex-1">
                    <p className={`text-[14px] font-bold ${active ? "text-accent-text" : "text-ink"}`}>
                      {block.title}
                      {active ? " · 当前" : ""}
                    </p>
                    <p className="mt-0.5 text-[11px] text-muted">
                      {(block.muscles || []).join(" · ") || "—"}
                      {block.minutes_label ? ` · ${block.minutes_label}` : ""}
                      {block.exercises?.length ? ` · ${block.exercises.length} 动作` : ""}
                    </p>
                  </div>
                  <span className="shrink-0 pt-0.5 text-[12px] font-bold text-accent-text">
                    {busyId === block.id ? "开启中…" : "练这个"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
        {!isLoading && blocks.length === 0 && (
          <p className="py-6 text-center text-sm text-muted">这个计划还没有板块</p>
        )}
        <div className="mt-3 space-y-2 border-t border-line pt-3">
          <Link
            to="/coach"
            onClick={onClose}
            className="pressable flex items-center justify-between rounded-xl border border-line bg-elevated px-3.5 py-2.5 text-[13px] font-bold text-ink"
          >
            <span>让 AI 教练单排一节今天的课</span>
            <span className="text-xs text-accent-text">去教练 ›</span>
          </Link>
          <Link
            to="/plans"
            onClick={onClose}
            className="pressable flex items-center justify-between rounded-xl border border-line bg-elevated px-3.5 py-2.5 text-[13px] font-bold text-ink"
          >
            <span>去计划库换套计划</span>
            <span className="text-xs text-muted">逛计划 ›</span>
          </Link>
        </div>
      </div>
    </div>,
    document.body,
  );
}

function buildSourceLine(
  session: TrainingSession,
  following: {
    plan?: { title?: string | null } | null;
    week?: {
      progress_label?: string | null;
      completed_count?: number;
      total_blocks?: number;
      today_block_id?: number | null;
      today_block_order?: number | null;
    };
  } | null,
): string {
  if (session.plan_type === "custom" || (!session.plan_template_id && session.plan_type !== "framework" && session.plan_type !== "fixed")) {
    return "教练排的 · 按你今天的状态";
  }
  const title = following?.plan?.title;
  const totalBlocks = following?.week?.total_blocks;
  const currentOrder =
    session.plan_block_id != null &&
    following?.week?.today_block_id === session.plan_block_id &&
    following.week.today_block_order
      ? following.week.today_block_order
      : null;
  const progress =
    currentOrder && totalBlocks
      ? `本套第 ${currentOrder}/${totalBlocks} 个板块`
      : following?.week?.progress_label ||
        (totalBlocks
          ? `第 ${Math.min((following?.week?.completed_count || 0) + 1, totalBlocks)} 个板块`
          : null);
  if (title && progress) return `${title} · ${progress}`;
  if (title) return title;
  if (session.plan_type === "framework" || session.plan_type === "fixed") return "计划场次";
  return "今日计划";
}

function TodayDraftSheet({
  children,
  onClose,
}: {
  children: ReactNode;
  onClose: () => void;
}) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const id = window.requestAnimationFrame(() => setShown(true));
    return () => {
      document.body.style.overflow = prev;
      window.cancelAnimationFrame(id);
    };
  }, []);

  return createPortal(
    <div className="fixed inset-0 z-[80] flex flex-col justify-end">
      <button
        type="button"
        aria-label="关闭草稿"
        className={`absolute inset-0 bg-scrim transition-opacity duration-200 ${
          shown ? "opacity-100" : "opacity-0"
        }`}
        onClick={onClose}
      />
      <div
        className={`relative z-[1] max-h-[88dvh] overflow-y-auto rounded-t-2xl border border-line bg-bg px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 transition-transform duration-200 ${
          shown ? "translate-y-0" : "translate-y-full"
        }`}
      >
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-line" />
        <div className="mb-3 flex items-center justify-between gap-2">
          <p className="text-xs font-bold text-muted">今日草稿 · 可微调后采纳</p>
          <button type="button" className="text-xs font-bold text-accent-text" onClick={onClose}>
            关闭
          </button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  );
}

function TodaySeg() {
  return (
    <div className="flex rounded-xl border border-line bg-bg/70 p-1">
      <span className="flex-1 rounded-[9px] bg-elevated py-2 text-center text-[13px] font-bold text-ink shadow-sm">
        训练
      </span>
      <span className="flex-1 rounded-[9px] py-2 text-center text-[13px] font-bold text-muted">
        饮食
      </span>
    </div>
  );
}

function ThumbTile({
  src,
  tone,
  size = "sm",
  onClick,
}: {
  src?: string | null;
  tone: number;
  size?: "sm" | "lg";
  onClick?: () => void;
}) {
  const dim = size === "lg" ? "h-14 w-14 rounded-2xl" : "h-9 w-9 rounded-[11px]";
  const grad = THUMB_TONES[tone % THUMB_TONES.length];
  const inner = src ? (
    <img src={resolveMediaUrl(src)} alt="" className={`object-cover ${dim}`} />
  ) : (
    <div className={`grid place-items-center bg-gradient-to-br ${grad} ${dim}`}>
      <DumbbellIcon size={size === "lg" ? 28 : 18} />
    </div>
  );
  if (onClick) {
    return (
      <button type="button" onClick={onClick} className="shrink-0 overflow-hidden">
        {inner}
      </button>
    );
  }
  return <div className="shrink-0 overflow-hidden">{inner}</div>;
}

function DumbbellIcon({ size }: { size: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="white"
      strokeWidth="2"
      strokeLinecap="round"
      aria-hidden
    >
      <path d="M6.5 6.5v11M17.5 6.5v11M4 9.5v5M20 9.5v5M6.5 12h11" />
    </svg>
  );
}

function MiniStat({ label, value, unit }: { label: string; value: string; unit?: string }) {
  return (
    <div className="flex-1 border-l border-line pl-3 first:border-l-0 first:pl-0">
      <p className="text-[10px] font-semibold text-muted">{label}</p>
      <p className="font-num mt-0.5 text-[15px] font-extrabold">
        {value}
        {unit ? <small className="ml-0.5 text-[10px] font-semibold text-muted">{unit}</small> : null}
      </p>
    </div>
  );
}

function IdleArt() {
  return (
    <svg className="mx-auto mb-3.5 mt-1.5 h-[108px] w-[132px]" viewBox="0 0 132 108" fill="none" aria-hidden>
      <ellipse cx="66" cy="90" rx="40" ry="8" fill="var(--accent)" opacity=".08" />
      <circle cx="66" cy="46" r="34" fill="var(--accent)" opacity=".10" />
      <circle cx="66" cy="46" r="22" fill="var(--accent)" opacity=".10" />
      <path
        d="M46 46h40M53 38v16M46 41v10M79 41v10"
        stroke="var(--accent)"
        strokeWidth="3.5"
        strokeLinecap="round"
        opacity=".4"
      />
      <path
        d="M92 20l4-4M36 20l-4-4"
        stroke="var(--accent)"
        strokeWidth="2"
        strokeLinecap="round"
        opacity=".25"
      />
    </svg>
  );
}

function formatTodayLabel(): string {
  const d = new Date();
  const week = ["日", "一", "二", "三", "四", "五", "六"][d.getDay()];
  return `${d.getMonth() + 1}月${d.getDate()}日 周${week}`;
}

function elapsedSeconds(session: TrainingSession, now: number): number {
  let total = session.duration_seconds ?? 0;
  if (session.timer_started_at && session.status === "active") {
    const start = Date.parse(session.timer_started_at);
    if (!Number.isNaN(start)) total += Math.max(0, Math.floor((now - start) / 1000));
  }
  return total;
}

function formatClock(seconds: number): string {
  const safe = Math.max(0, seconds);
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

/** 左下角圆形小表盘：组进度环 + 等宽用时（可复用于未来组间倒计时） */
function SessionTimerDial({
  seconds,
  progressPct,
}: {
  seconds: number;
  progressPct: number;
}) {
  const size = 54;
  const stroke = 2.5;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const ratio = Math.min(100, Math.max(0, progressPct)) / 100;
  const offset = c * (1 - ratio);
  const label = formatClock(seconds);
  const long = label.length >= 7; // 1:00:00+

  return (
    <div
      className="relative grid h-[54px] w-[54px] place-items-center rounded-full bg-ink text-bg shadow-float"
      aria-label={`本场用时 ${label}`}
    >
      <svg
        className="pointer-events-none absolute inset-0 -rotate-90"
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        aria-hidden
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="currentColor"
          strokeOpacity={0.22}
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="var(--accent)"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={offset}
          style={{ transition: "stroke-dashoffset 280ms ease-out" }}
        />
      </svg>
      <span
        className="absolute top-[9px] h-1.5 w-1.5 rounded-full bg-accent"
        style={{ animation: "session-timer-breathe 2.4s ease-in-out infinite" }}
        aria-hidden
      />
      <span
        className={[
          "num relative z-[1] font-extrabold leading-none tracking-tight text-bg",
          long ? "text-[9px]" : "text-[12px]",
        ].join(" ")}
      >
        {label}
      </span>
      <style>{`@keyframes session-timer-breathe{0%,100%{opacity:.35;transform:scale(.85)}50%{opacity:1;transform:scale(1)}}`}</style>
    </div>
  );
}

function sortGroups<T extends { name: string }>(groups: T[], order: string[]): T[] {
  if (order.length === 0) return groups;
  const map = new Map(groups.map((group) => [group.name, group]));
  const picked = order.flatMap((name) => {
    const group = map.get(name);
    return group ? [group] : [];
  });
  const rest = groups.filter((group) => !order.includes(group.name));
  return [...picked, ...rest];
}

function groupByExercise(sets: SetLog[]) {
  const map = new Map<string, { name: string; muscle?: string | null; sets: SetLog[] }>();
  for (const s of sets) {
    const g = map.get(s.exercise_name) || {
      name: s.exercise_name,
      muscle: s.muscle,
      sets: [],
    };
    g.sets.push(s);
    map.set(s.exercise_name, g);
  }
  return [...map.values()];
}
