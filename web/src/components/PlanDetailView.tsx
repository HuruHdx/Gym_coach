import { useEffect, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { ChevronDown, ChevronRight, Clock, Dumbbell, Layers, Pencil, Play, Sparkles } from "lucide-react";
import { BackButton, canGoBackInApp } from "./BackButton";
import { DraftCard } from "./DraftCard";
import { toast } from "../feedback";
import { LoopClip } from "./LoopClip";
import { hapticLight } from "../lib/native";
import { useCustomPlanDraftStore } from "../store/customPlanDraftStore";
import {
  api,
  expandPlan,
  fetchFollowing,
  fetchPlanDetail,
  followPlan,
  resolveMediaUrl,
  unfollowPlan,
} from "../lib/api";
import type {
  CardBlock,
  FollowingProgress,
  PlanBlockDetail,
  PlanDetail,
  PlanExerciseRow,
  PlanTemplateCard,
  TrainingSession,
} from "../types";

const BLOCK_SPRING = { type: "spring" as const, stiffness: 340, damping: 32 };
const RISE_EASE = [0.22, 1, 0.36, 1] as const;

function riseMotion(delay: number) {
  return {
    initial: { opacity: 0, y: 14 },
    animate: { opacity: 1, y: 0 },
    transition: { duration: 0.28, ease: RISE_EASE, delay },
  };
}

type PlanDetailViewProps = {
  planId: string;
  previewPlan?: PlanTemplateCard;
  onClose?: () => void;
  /** 从计划库 overlay 进入编辑时自定义跳转（用 replace 顶掉假 overlay 栈帧，防返回空点） */
  onEditNavigate?: () => void;
};

export function PlanDetailView({
  planId,
  previewPlan,
  onClose,
  onEditNavigate,
}: PlanDetailViewProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const startEditCustomPlan = useCustomPlanDraftStore((s) => s.startEdit);
  const [expandedBlockId, setExpandedBlockId] = useState<number | null>(null);
  const [draft, setDraft] = useState<CardBlock | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [expanding, setExpanding] = useState(false);
  const [followBusy, setFollowBusy] = useState(false);

  function goBack() {
    if (onClose) {
      onClose();
      return;
    }
    // 从教练荐卡 / 计划库 / 我的 进来都应回到上一页，不要写死计划库
    if (canGoBackInApp()) {
      navigate(-1);
      return;
    }
    const from = (location.state as { from?: string } | null)?.from;
    if (from === "coach") {
      navigate("/coach", { replace: true });
      return;
    }
    navigate("/plans", { replace: true });
  }

  const detailQuery = useQuery({
    queryKey: ["plan-detail", planId],
    queryFn: () => fetchPlanDetail(planId),
    enabled: Boolean(planId),
  });

  const followingQuery = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });

  const { data: todaySession } = useQuery({
    queryKey: ["training-today"],
    queryFn: () => api<TrainingSession | null>("/api/training/today"),
  });

  const todayStatus: "none" | "active" | "done" = !todaySession
    ? "none"
    : todaySession.status === "done"
      ? "done"
      : todaySession.status === "active"
        ? "active"
        : "none";

  const detail = detailQuery.data;
  const plan: PlanTemplateCard | undefined = detail ?? previewPlan;
  const blocks = useMemo(() => detail?.blocks ?? [], [detail]);
  const isFollowing = Boolean(planId) && followingQuery.data?.active_plan_id === planId;
  const blocksReady = Boolean(detail);
  const showBlockSkeleton = Boolean(previewPlan) && !detail && !detailQuery.isError;

  const totalExercises = useMemo(
    () => blocks.reduce((sum, block) => sum + block.exercises.length, 0),
    [blocks],
  );

  useEffect(() => {
    setExpandedBlockId(null);
  }, [planId]);

  useEffect(() => {
    if (!draft) setSheetOpen(false);
  }, [draft]);

  async function toggleFollow() {
    if (!planId || followBusy) return;
    if (isFollowing) {
      if (!confirm("退出跟练？只是不再推这套计划，以前练过的记录都还在。")) return;
    }
    setFollowBusy(true);
    try {
      const next = isFollowing ? await unfollowPlan() : await followPlan(planId);
      qc.setQueryData<FollowingProgress>(["plans-following"], next);
      qc.setQueryData<PlanDetail>(["plan-detail", planId], (old) =>
        old
          ? {
              ...old,
              is_following: next.active_plan_id === planId,
              week_progress: next.active_plan_id === planId ? next.week ?? null : null,
            }
          : old,
      );
      void qc.invalidateQueries({ queryKey: ["plans"] });
    } catch (e) {
      alert(String(e));
    } finally {
      setFollowBusy(false);
    }
  }

  async function adoptBlock(block: PlanBlockDetail) {
    if (!planId || expanding) return;
    setExpanding(true);
    try {
      const res = await expandPlan(planId, block.id);
      setDraft(res.card);
      setSheetOpen(true);
    } catch (e) {
      alert(String(e));
    } finally {
      setExpanding(false);
    }
  }

  if (!plan && detailQuery.isLoading) {
    return (
      <div className="px-4 pt-3">
        <BackButton variant="glass" onClick={goBack} />
        <p className="mt-6 text-sm text-[var(--text-secondary)]">加载计划…</p>
      </div>
    );
  }

  if (!plan || (detailQuery.isError && !previewPlan)) {
    return (
      <div className="flex min-h-full flex-col px-4 pb-6 pt-3">
        <BackButton variant="glass" onClick={goBack} />
        <p className="mt-6 text-sm text-danger">计划不存在或未发布。</p>
      </div>
    );
  }

  const hasCover = Boolean(plan.cover_url);
  const minutesText = plan.minutes_label ? plan.minutes_label.replace(/^约\s*/, "") : null;
  const heroLead = plan.subtitle?.trim() || plan.split_summary?.trim() || null;
  const blockCount = blocksReady ? blocks.length : plan.block_count ?? 0;

  return (
    <div className="relative flex min-h-full flex-col pb-[calc(32px+env(safe-area-inset-bottom))]">
      <section
        className={`relative overflow-hidden ${hasCover ? "min-h-[292px]" : "hero-glass mx-4 mt-3 min-h-[268px] rounded-[24px]"}`}
      >
        <div className={`absolute z-20 ${hasCover ? "left-4 top-3" : "left-3 top-3"}`}>
          <BackButton variant="glass" onClick={goBack} />
        </div>

        {detail?.is_custom ? (
          <div className={`absolute z-20 ${hasCover ? "right-4 top-3" : "right-3 top-3"}`}>
            <button
              type="button"
              aria-label="编辑计划"
              onClick={() => {
                void hapticLight();
                startEditCustomPlan(detail);
                if (onEditNavigate) {
                  onEditNavigate();
                } else {
                  navigate(`/plans/custom/edit?id=${encodeURIComponent(detail.id)}`, {
                    state: { fromPlanDetail: true },
                  });
                }
              }}
              className="smoked-glass-float pressable grid h-9 w-9 place-items-center rounded-full text-[var(--text-primary)]"
            >
              <Pencil size={16} strokeWidth={2.1} />
            </button>
          </div>
        ) : null}

        {hasCover ? (
          <>
            <div
              className="absolute inset-0 bg-cover bg-center"
              style={{ backgroundImage: `url("${resolveMediaUrl(plan.cover_url)}")` }}
            />
            <div
              className="absolute inset-0"
              style={{
                background:
                  "linear-gradient(180deg, rgba(0,0,0,0.28) 0%, rgba(0,0,0,0.18) 36%, rgba(0,0,0,0.72) 100%)",
              }}
            />
            <div
              className="absolute inset-x-0 bottom-0 h-16"
              style={{
                background: "linear-gradient(180deg, transparent 0%, var(--bg-canvas) 100%)",
              }}
            />
          </>
        ) : (
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background:
                "radial-gradient(120% 90% at 88% 16%, var(--accent-soft) 0%, transparent 58%)",
            }}
          />
        )}

        <div className="relative z-10 flex min-h-[inherit] flex-col justify-end px-4 pb-5 pt-16">
          <motion.div {...riseMotion(0.06)}>
            {(plan.level_label || plan.badge_label) && (
              <div className="mb-3 flex flex-wrap gap-1.5">
                {plan.level_label ? <CoverTag label={plan.level_label} onCover={hasCover} /> : null}
                {plan.badge_label ? <CoverTag label={plan.badge_label} onCover={hasCover} /> : null}
              </div>
            )}
            <h1
              className={`font-display text-[28px] font-extrabold tracking-tight ${
                hasCover ? "text-white" : "text-[var(--text-primary)]"
              }`}
            >
              {plan.title}
            </h1>
            {heroLead ? (
              <p
                className={`mt-2 text-[12px] font-semibold leading-relaxed ${
                  hasCover ? "text-white/78" : "text-[var(--text-secondary)]"
                }`}
              >
                {heroLead}
              </p>
            ) : null}

            <button
              type="button"
              disabled={followBusy}
              onClick={() => void toggleFollow()}
              className={`pressable mt-3 inline-flex w-fit items-center gap-1.5 rounded-full px-5 py-2.5 text-[13px] font-extrabold disabled:opacity-60 ${
                isFollowing ? "smoked-glass text-[var(--text-primary)]" : "cta-primary"
              }`}
            >
              {!isFollowing && !followBusy ? <Play size={14} fill="currentColor" /> : null}
              {followBusy ? "处理中…" : isFollowing ? "跟练中 · 点击退出" : "加入跟练"}
            </button>
          </motion.div>

          <motion.div
            className="smoked-glass mt-3 inline-flex max-w-full flex-wrap items-center gap-x-3 gap-y-1 rounded-full px-3 py-1.5 text-[12px] font-bold text-[var(--text-primary)]"
            {...riseMotion(0.12)}
          >
            <span className="inline-flex items-center gap-1">
              <Layers size={13} className="text-[var(--text-secondary)]" />
              <span className="font-num">{blockCount}</span>
              <span className="font-semibold text-[var(--text-secondary)]">板块</span>
            </span>
            {blocksReady ? (
              <span className="inline-flex items-center gap-1">
                <Dumbbell size={13} className="text-[var(--text-secondary)]" />
                <span className="font-num">{totalExercises}</span>
                <span className="font-semibold text-[var(--text-secondary)]">动作</span>
              </span>
            ) : null}
            {minutesText ? (
              <span className="inline-flex items-center gap-1">
                <Clock size={13} className="text-[var(--text-secondary)]" />
                <NumText text={minutesText} />
                <span className="font-semibold text-[var(--text-secondary)]">/场</span>
              </span>
            ) : null}
          </motion.div>
        </div>
      </section>

      <div className="px-4">
        <motion.div {...riseMotion(0.12)}>
          {plan.description ? (
            <p className="mt-3 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {plan.description}
            </p>
          ) : null}

          <div className="mt-3 flex flex-wrap gap-1.5">
            {(plan.muscle_tags || []).map((tag) => (
              <span
                key={tag}
                className="rounded-full bg-[var(--accent-soft)] px-2.5 py-1 text-[10.5px] font-bold text-[var(--accent-primary)]"
              >
                {tag}
              </span>
            ))}
            {(plan.gear_tags || []).map((tag) => (
              <span
                key={`g-${tag}`}
                className="smoked-glass rounded-full px-2.5 py-1 text-[10.5px] font-bold text-[var(--text-secondary)]"
              >
                {tag}
              </span>
            ))}
          </div>
        </motion.div>

        <motion.p
          className="mb-2 mt-5 text-[16px] font-bold text-[var(--text-primary)]"
          {...riseMotion(0.16)}
        >
          训练板块
        </motion.p>

        {showBlockSkeleton ? (
          <div className="space-y-2.5" aria-hidden>
            <div className="smoked-glass h-[68px] animate-pulse rounded-[20px]" />
            <div className="smoked-glass h-[68px] animate-pulse rounded-[20px] opacity-70" />
            <div className="smoked-glass h-[68px] animate-pulse rounded-[20px] opacity-45" />
          </div>
        ) : detailQuery.isError ? (
          <p className="text-sm text-danger">计划板块加载失败，请稍后重试。</p>
        ) : (
          <div className="space-y-2.5">
            {blocks.map((block, index) => {
              const sets = block.exercises.reduce((sum, ex) => sum + (ex.target_sets || 0), 0);
              const open = expandedBlockId === block.id;
              return (
                <motion.article
                  key={block.id}
                  className="smoked-glass overflow-hidden rounded-[20px]"
                  {...riseMotion(Math.min(0.2 + index * 0.05, 0.45))}
                >
                  <button
                    type="button"
                    onClick={() => setExpandedBlockId(open ? null : block.id)}
                    className="pressable flex w-full items-center gap-3 px-3 py-3 text-left"
                  >
                    <span className="font-num grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[var(--surface-control)] text-[18px] font-bold text-[var(--text-primary)]">
                      {index + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[14px] font-bold text-[var(--text-primary)]">
                        {block.title}
                      </p>
                      <p className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                        <span className="font-num">{block.exercises.length}</span> 个动作
                        {sets > 0 ? (
                          <>
                            {" · "}
                            <span className="font-num">{sets}</span> 组
                          </>
                        ) : null}
                        {block.minutes_label ? (
                          <>
                            {" · "}
                            <NumText text={block.minutes_label} />
                          </>
                        ) : null}
                      </p>
                    </div>
                    <motion.span
                      className="shrink-0 text-[var(--text-secondary)]"
                      animate={{ rotate: open ? 180 : 0 }}
                      transition={BLOCK_SPRING}
                    >
                      <ChevronDown size={18} />
                    </motion.span>
                  </button>

                  <AnimatePresence initial={false}>
                    {open ? (
                      <motion.div
                        key={`block-${block.id}`}
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: "auto", opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={BLOCK_SPRING}
                        className="overflow-hidden"
                      >
                        <div className="border-t border-[var(--border-subtle)] px-3 pb-3 pt-1">
                          <BlockExercises block={block} />
                          <button
                            type="button"
                            disabled={expanding}
                            onClick={() => void adoptBlock(block)}
                            className="smoked-glass pressable mx-auto mt-3 flex items-center justify-center gap-1.5 rounded-full px-4 py-2 text-[12.5px] font-bold text-[var(--text-primary)] disabled:opacity-60"
                          >
                            <Sparkles size={14} />
                            {expanding ? "展开中…" : "采纳本场为今日计划"}
                          </button>
                        </div>
                      </motion.div>
                    ) : null}
                  </AnimatePresence>
                </motion.article>
              );
            })}
          </div>
        )}
      </div>

      {draft && sheetOpen && (
        <DraftSheet
          onClose={() => {
            setSheetOpen(false);
            setDraft(null);
          }}
        >
          <DraftCard
            card={draft}
            onChange={setDraft}
            todayStatus={todayStatus}
            onAdopted={(_sess, confirmedCard) => {
              void qc.invalidateQueries({ queryKey: ["training-today"] });
              void qc.invalidateQueries({ queryKey: ["training-tomorrow"] });
              void qc.invalidateQueries({ queryKey: ["plans-following"] });
              void qc.invalidateQueries({ queryKey: ["training-sessions"] });
              void qc.invalidateQueries({ queryKey: ["training-dashboard"] });
              if (confirmedCard?.meta?.adopted_for_tomorrow) {
                toast.ok("已设为明日待练");
              }
              setSheetOpen(false);
              setDraft(null);
              navigate("/");
            }}
          />
        </DraftSheet>
      )}
    </div>
  );
}

function CoverTag({ label, onCover }: { label: string; onCover: boolean }) {
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
        onCover
          ? "bg-white/16 text-white"
          : "bg-[var(--surface-control)] text-[var(--text-secondary)]"
      }`}
    >
      {label}
    </span>
  );
}

function BlockExercises({ block }: { block: PlanBlockDetail }) {
  const warmupRows = block.exercises.filter((ex) => ex.role === "warmup");
  const formalRows = block.exercises.filter((ex) => ex.role !== "warmup");
  if (warmupRows.length > 0 && formalRows.length > 0) {
    return (
      <div className="space-y-3">
        <div>
          <p className="pb-1 text-[11px] font-extrabold tracking-wide text-[var(--text-secondary)]">
            热身激活 · <span className="font-num">{warmupRows.length}</span>
          </p>
          <ul className="divide-y divide-[var(--border-subtle)]">
            {warmupRows.map((ex, idx) => (
              <ExerciseRow key={ex.id} exercise={ex} index={idx} />
            ))}
          </ul>
        </div>
        <div>
          <p className="pb-1 text-[11px] font-extrabold tracking-wide text-[var(--text-secondary)]">
            正式训练 · <span className="font-num">{formalRows.length}</span>
          </p>
          <ul className="divide-y divide-[var(--border-subtle)]">
            {formalRows.map((ex, idx) => (
              <ExerciseRow key={ex.id} exercise={ex} index={warmupRows.length + idx} />
            ))}
          </ul>
        </div>
      </div>
    );
  }
  return (
    <ul className="divide-y divide-[var(--border-subtle)]">
      {block.exercises.map((ex, idx) => (
        <ExerciseRow key={ex.id} exercise={ex} index={idx} />
      ))}
    </ul>
  );
}

function formatTargetReps(reps: string) {
  const text = reps.trim();
  if (!text) return "";
  if (/[秒分次组sS]|min/i.test(text)) return text;
  return `${text} 次`;
}

function planRowHasViewerContent(exercise: PlanExerciseRow) {
  return Boolean(
    exercise.demo_url ||
      exercise.highlight_url ||
      exercise.thumb_url ||
      (exercise.cues_zh?.length ?? 0) > 0 ||
      (exercise.common_mistakes_zh?.length ?? 0) > 0,
  );
}

function ExerciseRow({ exercise, index }: { exercise: PlanExerciseRow; index: number }) {
  const name = exercise.exercise_name || "待补充";
  const canOpen = Boolean(exercise.exercise_id) || planRowHasViewerContent(exercise);
  const detailPath = !canOpen
    ? null
    : exercise.exercise_id
      ? `/exercises/${encodeURIComponent(exercise.exercise_id)}`
      : `/exercises/plan-row/${exercise.id}`;
  const inner = (
    <>
      <div className="grid h-11 w-11 shrink-0 place-items-center overflow-hidden rounded-xl border border-[var(--glass-border)] bg-[var(--surface-control)] text-[10px] font-bold text-[var(--text-secondary)]">
        {exercise.thumb_url ? (
          <LoopClip src={exercise.thumb_url} className="h-full w-full object-cover" lazy />
        ) : (
          name.slice(0, 2)
        )}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <p className="truncate text-[13.5px] font-bold text-[var(--text-primary)]">{name}</p>
          {!!exercise.warmup_sets && (
            <span className="rounded border border-dashed border-[var(--border-subtle)] px-1.5 py-0.5 text-[9px] font-bold text-[var(--text-secondary)]">
              热身 <span className="font-num">{exercise.warmup_sets}</span> 组
            </span>
          )}
        </div>
        <p className="mt-0.5 text-[10.5px] text-[var(--text-secondary)]">
          {[exercise.target_muscle, exercise.role_label || exercise.role].filter(Boolean).join(" · ") ||
            "—"}
        </p>
      </div>
      <div className="shrink-0 text-right">
        {exercise.target_sets != null && (
          <p className="font-num text-[12px] font-extrabold text-[var(--text-primary)]">
            {exercise.target_sets} 组
          </p>
        )}
        {exercise.target_reps && (
          <p className="mt-0.5 text-[10.5px] text-[var(--text-secondary)]">
            {formatTargetReps(exercise.target_reps)}
          </p>
        )}
      </div>
      {detailPath && (
        <ChevronRight size={16} className="shrink-0 text-[var(--text-secondary)] opacity-50" />
      )}
    </>
  );

  const motionProps = {
    initial: { opacity: 0, y: 8 },
    animate: { opacity: 1, y: 0 },
    transition: { duration: 0.2, delay: Math.min(index * 0.025, 0.18), ease: "easeOut" as const },
  };

  if (detailPath) {
    return (
      <motion.li {...motionProps}>
        <Link
          to={detailPath}
          state={{
            planExercise: {
              id: exercise.id,
              exercise_id: exercise.exercise_id,
              exercise_name: exercise.exercise_name,
              target_muscle: exercise.target_muscle,
              role: exercise.role,
              role_label: exercise.role_label,
              demo_url: exercise.demo_url,
              demo_cover_url: exercise.demo_cover_url,
              highlight_url: exercise.highlight_url,
              highlight_cover_url: exercise.highlight_cover_url,
              cues_zh: Array.isArray(exercise.cues_zh) ? exercise.cues_zh : [],
              common_mistakes_zh: Array.isArray(exercise.common_mistakes_zh)
                ? exercise.common_mistakes_zh
                : [],
              note: exercise.note,
            },
          }}
          className="pressable flex items-center gap-3 py-3"
        >
          {inner}
        </Link>
      </motion.li>
    );
  }
  return (
    <motion.li {...motionProps} className="flex items-center gap-3 py-3">
      {inner}
    </motion.li>
  );
}

function DraftSheet({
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
        className={`relative z-[1] max-h-[88dvh] overflow-y-auto rounded-t-2xl border border-line bg-bg px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 shadow-lg transition-transform duration-200 ${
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

function NumText({ text }: { text: string }) {
  const parts = text.split(/(\d+(?:[./-]\d+)?)/g);
  return (
    <>
      {parts.map((part, index) =>
        /^\d/.test(part) ? (
          <span key={`${part}-${index}`} className="font-num">
            {part}
          </span>
        ) : (
          <span key={`${part}-${index}`}>{part}</span>
        ),
      )}
    </>
  );
}
