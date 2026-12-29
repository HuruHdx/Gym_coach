import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Minus,
  PenLine,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { BackButton, goBackOr } from "../components/BackButton";
import { feedbackError, toast } from "../feedback";
import {
  createCustomPlan,
  deleteCustomPlan,
  fetchPlanDetail,
  resolveMediaUrl,
  updateCustomPlan,
} from "../lib/api";
import { hapticLight } from "../lib/native";
import { useVisualViewportBottom } from "../lib/useVisualViewportBottom";
import {
  MAX_BLOCK_EXERCISES,
  MAX_CUSTOM_BLOCKS,
  useCustomPlanDraftStore,
  type CustomPlanDraftExercise,
} from "../store/customPlanDraftStore";
import { clearPlanPickerSelection } from "../store/exercisesLibraryState";
import { MUSCLE_OPTIONS, type CustomPlanUpsertInput, type PlanDetail } from "../types";

const REP_PRESETS = ["6-8", "8-12", "12-15", "15-20", "30秒", "力竭"] as const;
const PICKABLE_MUSCLES = MUSCLE_OPTIONS.filter((m) => m !== "全身");

type EditingExTarget = {
  blockUid: string;
  exUid: string;
  index: number;
  total: number;
  exercise: CustomPlanDraftExercise;
};

/**
 * 极简自定义训练计划画布（新建/编辑共用）：
 * 计划名 + 1~7 个训练日 + 动作库多选 / 手写动作 + 点胶囊调组次与排序
 */
export function CustomPlanEditorPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const titleInputRef = useRef<HTMLInputElement>(null);
  const submittingRef = useRef(false);

  const urlEditId = (searchParams.get("id") || "").trim() || null;
  const fromPlanDetail = Boolean((location.state as { fromPlanDetail?: boolean } | null)?.fromPlanDetail);

  const mode = useCustomPlanDraftStore((s) => s.mode);
  const planId = useCustomPlanDraftStore((s) => s.planId);
  const title = useCustomPlanDraftStore((s) => s.title);
  const blocks = useCustomPlanDraftStore((s) => s.blocks);
  const dirty = useCustomPlanDraftStore((s) => s.dirty);

  const startEdit = useCustomPlanDraftStore((s) => s.startEdit);
  const setTitle = useCustomPlanDraftStore((s) => s.setTitle);
  const addBlock = useCustomPlanDraftStore((s) => s.addBlock);
  const removeBlock = useCustomPlanDraftStore((s) => s.removeBlock);
  const renameBlock = useCustomPlanDraftStore((s) => s.renameBlock);
  const appendExercises = useCustomPlanDraftStore((s) => s.appendExercises);
  const updateExercise = useCustomPlanDraftStore((s) => s.updateExercise);
  const moveExercise = useCustomPlanDraftStore((s) => s.moveExercise);
  const removeExercise = useCustomPlanDraftStore((s) => s.removeExercise);
  const resetDraft = useCustomPlanDraftStore((s) => s.resetDraft);

  // 退回编辑器时兜底清理动作库选品残留（覆盖 iOS 侧滑返回 / 安卓物理返回）
  useEffect(() => {
    clearPlanPickerSelection();
  }, []);

  // iOS 后台回收刷新时若带 ?id= 且内存草稿丢失，自动拉取原计划回填，防静默变成新建重复计划
  const needHydrate = Boolean(urlEditId && (mode !== "edit" || planId !== urlEditId));
  const hydrateQuery = useQuery({
    queryKey: ["plan-detail", urlEditId],
    queryFn: () => fetchPlanDetail(urlEditId!),
    enabled: needHydrate,
    retry: false,
  });

  useEffect(() => {
    if (needHydrate && hydrateQuery.data) {
      startEdit(hydrateQuery.data);
    }
  }, [needHydrate, hydrateQuery.data, startEdit]);

  // 编辑单条动作的组数/次数/顺序抽屉
  const [editTarget, setEditTarget] = useState<EditingExTarget | null>(null);
  const [editSets, setEditSets] = useState(3);
  const [editReps, setEditReps] = useState("8-12");

  // 手写动作抽屉
  const [manualBlockUid, setManualBlockUid] = useState<string | null>(null);
  const [mName, setMName] = useState("");
  const [mMuscle, setMMuscle] = useState<string | null>(null);
  const [mSets, setMSets] = useState(3);
  const [mReps, setMReps] = useState("8-12");

  const editKbOffset = useVisualViewportBottom(Boolean(editTarget));
  const manualKbOffset = useVisualViewportBottom(Boolean(manualBlockUid));

  const stats = useMemo(() => {
    let totalEx = 0;
    let totalSets = 0;
    for (const b of blocks) {
      totalEx += b.exercises.length;
      for (const ex of b.exercises) {
        totalSets += ex.target_sets || 0;
      }
    }
    return { days: blocks.length, totalEx, totalSets };
  }, [blocks]);

  function invalidateAll(id?: string | null) {
    void qc.invalidateQueries({ queryKey: ["plans"] });
    void qc.invalidateQueries({ queryKey: ["plans-following"] });
    if (id) {
      void qc.invalidateQueries({ queryKey: ["plan-detail", id] });
    }
  }

  const saveMut = useMutation({
    mutationFn: async () => {
      const trimmedTitle = title.trim();
      if (!trimmedTitle) {
        titleInputRef.current?.focus();
        throw new Error("请先填写计划名称");
      }
      if (trimmedTitle.length > 60) {
        throw new Error("计划名称最多 60 字");
      }
      if (blocks.length === 0) {
        throw new Error("至少保留 1 个训练日");
      }
      for (let i = 0; i < blocks.length; i++) {
        const b = blocks[i];
        const bTitle = b.title.trim() || `第 ${i + 1} 天`;
        if (b.exercises.length === 0) {
          throw new Error(`「${bTitle}」还没有添加动作`);
        }
      }

      const payload: CustomPlanUpsertInput = {
        title: trimmedTitle,
        blocks: blocks.map((b, i) => ({
          id: b.id,
          title: b.title.trim().slice(0, 40) || `第 ${i + 1} 天`,
          exercises: b.exercises.map((ex) => ({
            exercise_id: ex.exercise_id,
            exercise_name: ex.exercise_name.trim().slice(0, 60),
            target_muscle: ex.target_muscle,
            target_sets: ex.target_sets,
            target_reps: ex.target_reps.trim() || "8-12",
          })),
        })),
      };

      if (mode === "edit" && planId) {
        return updateCustomPlan(planId, payload);
      }
      return createCustomPlan(payload);
    },
    onSuccess: (saved: PlanDetail) => {
      void hapticLight();
      clearPlanPickerSelection();
      qc.setQueryData<PlanDetail>(["plan-detail", saved.id], saved);
      invalidateAll(saved.id);
      const isNew = mode === "new";
      resetDraft();
      toast.ok(isNew ? "计划已创建" : "已保存修改");
      if (isNew) {
        navigate(`/plans/${encodeURIComponent(saved.id)}`, { replace: true });
      } else {
        goBackOr(navigate, "/plans?tab=mine");
      }
    },
    onError: (e) => toast.err(feedbackError(e)),
    onSettled: () => {
      submittingRef.current = false;
    },
  });

  const deleteMut = useMutation({
    mutationFn: async () => {
      if (!planId) return;
      await deleteCustomPlan(planId);
    },
    onSuccess: () => {
      void hapticLight();
      clearPlanPickerSelection();
      if (planId) {
        qc.removeQueries({ queryKey: ["plan-detail", planId] });
      }
      void qc.invalidateQueries({ queryKey: ["plans"] });
      void qc.invalidateQueries({ queryKey: ["plans-following"] });
      resetDraft();
      toast.ok("已删除计划");
      const historyIdx = (window.history.state as { idx?: unknown } | null)?.idx;
      if (fromPlanDetail && typeof historyIdx === "number" && historyIdx >= 2) {
        navigate(-2);
      } else if (fromPlanDetail) {
        navigate("/plans?tab=mine", { replace: true });
      } else {
        goBackOr(navigate, "/plans?tab=mine");
      }
    },
    onError: (e) => toast.err(feedbackError(e)),
    onSettled: () => {
      submittingRef.current = false;
    },
  });

  const isBusy = saveMut.isPending || deleteMut.isPending || (needHydrate && hydrateQuery.isLoading);

  function triggerSave() {
    if (submittingRef.current || isBusy) return;
    submittingRef.current = true;
    saveMut.mutate();
  }

  function triggerDelete() {
    if (submittingRef.current || isBusy) return;
    if (
      !window.confirm(
        `删除计划「${title.trim() || "当前计划"}」？以前的训练打卡记录仍会保留。`,
      )
    ) {
      return;
    }
    submittingRef.current = true;
    deleteMut.mutate();
  }

  function handleBack() {
    const hasContent = Boolean(title.trim() || stats.totalEx > 0);
    if (dirty && hasContent && !window.confirm("放弃当前未保存的修改？")) {
      return;
    }
    clearPlanPickerSelection();
    resetDraft();
    goBackOr(navigate, "/plans?tab=mine");
  }

  function openEditExercise(blockUid: string, ex: CustomPlanDraftExercise, index: number, total: number) {
    void hapticLight();
    setEditSets(ex.target_sets);
    setEditReps(ex.target_reps);
    setEditTarget({ blockUid, exUid: ex.uid, index, total, exercise: ex });
  }

  function saveEditExercise() {
    if (!editTarget) return;
    void hapticLight();
    updateExercise(editTarget.blockUid, editTarget.exUid, {
      target_sets: editSets,
      target_reps: editReps.trim() || "8-12",
    });
    setEditTarget(null);
  }

  function handleMoveFromDrawer(direction: "up" | "down") {
    if (!editTarget) return;
    const nextIdx = direction === "up" ? editTarget.index - 1 : editTarget.index + 1;
    if (nextIdx < 0 || nextIdx >= editTarget.total) return;
    void hapticLight();
    moveExercise(editTarget.blockUid, editTarget.exUid, direction);
    setEditTarget({ ...editTarget, index: nextIdx });
  }

  function openManualDrawer(blockUid: string) {
    const target = blocks.find((b) => b.uid === blockUid);
    if (target && target.exercises.length >= MAX_BLOCK_EXERCISES) {
      toast.info(`单天最多添加 ${MAX_BLOCK_EXERCISES} 个动作`);
      return;
    }
    void hapticLight();
    setMName("");
    setMMuscle(null);
    setMSets(3);
    setMReps("8-12");
    setManualBlockUid(blockUid);
  }

  function submitManualExercise() {
    if (!manualBlockUid) return;
    const cleanName = mName.trim();
    if (!cleanName) {
      toast.err("请填写动作名称");
      return;
    }
    void hapticLight();
    appendExercises(manualBlockUid, [
      {
        exercise_id: null,
        exercise_name: cleanName,
        target_muscle: mMuscle,
        target_sets: mSets,
        target_reps: mReps.trim() || "8-12",
      },
    ]);
    setManualBlockUid(null);
  }

  const manualBlockTitle =
    blocks.find((b) => b.uid === manualBlockUid)?.title.trim() || "当天";

  return (
    <div className="flex min-h-full flex-col pb-[max(36px,env(safe-area-inset-bottom))] rise-in">
      {/* 吸顶顶栏 */}
      <header className="sticky top-0 z-20 flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2.5">
          <BackButton variant="glass" onClick={handleBack} />
          <h1 className="font-display text-[18px] font-extrabold tracking-tight text-[var(--text-primary)]">
            {mode === "edit" ? "编辑计划" : "新建计划"}
          </h1>
        </div>
        <button
          type="button"
          disabled={isBusy}
          onClick={triggerSave}
          className="cta-primary pressable rounded-full px-4 py-1.5 text-[12.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
        >
          {saveMut.isPending ? "保存中…" : "保存"}
        </button>
      </header>

      {needHydrate && hydrateQuery.isLoading ? (
        <div className="px-4 py-12 text-center text-sm text-[var(--text-secondary)]">正在恢复计划…</div>
      ) : needHydrate && hydrateQuery.isError ? (
        <div className="px-4 py-12 text-center text-sm text-danger">计划不存在或已删除</div>
      ) : (
      <div className="flex-1 space-y-3.5 px-4 pt-3">
        {/* 计划名称 + 一行轻量统计 */}
        <div>
          <label className="smoked-glass flex items-center gap-2 rounded-2xl px-3.5 py-2.5">
            <input
              ref={titleInputRef}
              value={title}
              maxLength={60}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="计划名称（如：胸背腿三分化、今日练背）"
              className="w-full bg-transparent text-[16px] font-bold text-[var(--text-primary)] outline-none placeholder:font-normal placeholder:text-muted"
            />
            {title && (
              <button
                type="button"
                aria-label="清空名称"
                onClick={() => setTitle("")}
                className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-secondary)]"
              >
                <X size={12} strokeWidth={2.4} />
              </button>
            )}
          </label>
          <p className="num mt-1.5 px-1 text-[11.5px] font-medium text-muted">
            {stats.days === 1 ? "单日计划" : `${stats.days} 天分化`} · {stats.totalEx} 个动作 ·{" "}
            {stats.totalSets} 组
          </p>
        </div>

        {/* 训练日板块列表 */}
        <div className="space-y-3">
          {blocks.map((block, blockIdx) => {
            const blockSets = block.exercises.reduce((s, ex) => s + (ex.target_sets || 0), 0);
            return (
              <section key={block.uid} className="smoked-glass overflow-hidden rounded-[22px]">
                {/* 板块顶栏：序号 + 原地可改名 + 删该日 */}
                <div className="flex items-center gap-2.5 px-3.5 py-2.5">
                  <span className="font-num grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-[var(--surface-control)] text-[13px] font-extrabold text-[var(--text-primary)]">
                    {blockIdx + 1}
                  </span>
                  <input
                    value={block.title}
                    maxLength={40}
                    onChange={(e) => renameBlock(block.uid, e.target.value)}
                    placeholder={`第 ${blockIdx + 1} 天`}
                    aria-label={`第 ${blockIdx + 1} 天名称`}
                    className="min-w-0 flex-1 bg-transparent text-[16px] font-extrabold text-[var(--text-primary)] outline-none placeholder:font-semibold placeholder:text-muted"
                  />
                  {block.exercises.length > 0 && (
                    <span className="num shrink-0 text-[11px] font-semibold text-muted">
                      {block.exercises.length} 动 · {blockSets} 组
                    </span>
                  )}
                  {blocks.length > 1 && (
                    <button
                      type="button"
                      aria-label={`删除 ${block.title || `第 ${blockIdx + 1} 天`}`}
                      onClick={() => {
                        if (
                          block.exercises.length > 0 &&
                          !window.confirm(`删除「${block.title || `第 ${blockIdx + 1} 天`}」？`)
                        ) {
                          return;
                        }
                        void hapticLight();
                        removeBlock(block.uid);
                      }}
                      className="pressable grid h-7 w-7 shrink-0 place-items-center rounded-full text-muted"
                    >
                      <X size={15} />
                    </button>
                  )}
                </div>

                {/* 动作列表 */}
                {block.exercises.length > 0 && (
                  <ul className="divide-y divide-[var(--border-subtle)] border-t border-[var(--border-subtle)] px-3.5">
                    {block.exercises.map((ex, idx) => (
                      <li key={ex.uid} className="flex items-center gap-2.5 py-2.5">
                        <div className="grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-xl border border-[var(--glass-border)] bg-[var(--surface-control)] text-[11px] font-bold text-[var(--text-secondary)]">
                          {ex.thumb_url ? (
                            <img
                              src={resolveMediaUrl(ex.thumb_url)}
                              alt=""
                              className="h-full w-full object-cover"
                              loading="lazy"
                            />
                          ) : (
                            ex.exercise_name.slice(0, 2)
                          )}
                        </div>

                        <div className="min-w-0 flex-1">
                          <p className="truncate text-[13.5px] font-bold text-[var(--text-primary)]">
                            {ex.exercise_name}
                          </p>
                          {ex.target_muscle && (
                            <p className="text-[10.5px] text-[var(--text-secondary)]">
                              {ex.target_muscle}
                            </p>
                          )}
                        </div>

                        <button
                          type="button"
                          onClick={() =>
                            openEditExercise(block.uid, ex, idx, block.exercises.length)
                          }
                          className="pressable font-num shrink-0 rounded-full bg-[var(--surface-control)] px-2.5 py-1 text-[12px] font-extrabold text-[var(--text-primary)]"
                        >
                          {ex.target_sets} × {ex.target_reps}
                        </button>

                        <button
                          type="button"
                          aria-label={`删除 ${ex.exercise_name}`}
                          onClick={() => {
                            void hapticLight();
                            removeExercise(block.uid, ex.uid);
                          }}
                          className="pressable grid h-7 w-7 shrink-0 place-items-center rounded-full text-muted"
                        >
                          <X size={14} />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}

                {/* 底部简洁加动作条 */}
                <div className="flex items-center gap-2 border-t border-[var(--border-subtle)] px-3.5 py-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      if (block.exercises.length >= MAX_BLOCK_EXERCISES) {
                        toast.info(`单天最多添加 ${MAX_BLOCK_EXERCISES} 个动作`);
                        return;
                      }
                      void hapticLight();
                      navigate(`/exercises?pickFor=plan&blockUid=${encodeURIComponent(block.uid)}`);
                    }}
                    className="pressable inline-flex flex-1 items-center justify-center gap-1.5 rounded-full bg-[rgb(var(--accent-rgb)/0.14)] py-2 text-[12.5px] font-extrabold text-accent-text"
                  >
                    <BookOpen size={13} />
                    从动作库选
                  </button>
                  <button
                    type="button"
                    onClick={() => openManualDrawer(block.uid)}
                    className="pressable inline-flex items-center justify-center gap-1 rounded-full bg-[var(--surface-control)] px-3.5 py-2 text-[12.5px] font-bold text-[var(--text-secondary)]"
                  >
                    <PenLine size={13} />
                    手写
                  </button>
                </div>
              </section>
            );
          })}
        </div>

        {/* 扩为多分化 */}
        {blocks.length < MAX_CUSTOM_BLOCKS && (
          <button
            type="button"
            onClick={() => {
              void hapticLight();
              addBlock();
            }}
            className="smoked-glass pressable flex w-full items-center justify-center gap-1.5 rounded-2xl py-3 text-[13px] font-bold text-[var(--text-primary)]"
          >
            <Plus size={15} strokeWidth={2.4} />
            添加训练日（{blocks.length}/{MAX_CUSTOM_BLOCKS}）
          </button>
        )}

        {/* 编辑态底部克制删除入口 */}
        {mode === "edit" && planId && (
          <div className="pt-4 text-center">
            <button
              type="button"
              disabled={isBusy}
              onClick={triggerDelete}
              className="pressable inline-flex items-center gap-1.5 rounded-full px-4 py-2 text-[12.5px] font-bold text-danger disabled:opacity-50"
            >
              <Trash2 size={14} />
              {deleteMut.isPending ? "删除中…" : "删除此计划"}
            </button>
          </div>
        )}
      </div>
      )}

      {/* 极简调组数 / 次数 / 排序抽屉 */}
      <Drawer.Root
        open={Boolean(editTarget)}
        onOpenChange={(open) => {
          if (!open) setEditTarget(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              editKbOffset > 0
                ? { bottom: editKbOffset, maxHeight: `calc(100dvh - ${editKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[84dvh] max-w-md flex-col overflow-y-auto rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            {editTarget && (
              <div
                className="space-y-4 px-5 pb-[max(1.2rem,env(safe-area-inset-bottom))] pt-3"
                data-vaul-no-drag
              >
                <div className="flex items-center justify-between gap-2">
                  <Drawer.Title className="truncate text-[16px] font-extrabold text-[var(--text-primary)]">
                    {editTarget.exercise.exercise_name}
                  </Drawer.Title>
                  <Drawer.Description className="sr-only">调整该动作的组数、次数与顺序</Drawer.Description>
                  {editTarget.total > 1 && (
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        aria-label="上移"
                        disabled={editTarget.index <= 0}
                        onClick={() => handleMoveFromDrawer("up")}
                        className="pressable grid h-8 w-8 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-primary)] disabled:opacity-30"
                      >
                        <ArrowUp size={14} />
                      </button>
                      <button
                        type="button"
                        aria-label="下移"
                        disabled={editTarget.index >= editTarget.total - 1}
                        onClick={() => handleMoveFromDrawer("down")}
                        className="pressable grid h-8 w-8 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-primary)] disabled:opacity-30"
                      >
                        <ArrowDown size={14} />
                      </button>
                    </div>
                  )}
                </div>

                {/* 组数 */}
                <div className="flex items-center justify-between rounded-2xl bg-[var(--surface-control)] px-3.5 py-2.5">
                  <span className="text-[13px] font-bold text-[var(--text-secondary)]">目标组数</span>
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      aria-label="减少一组"
                      disabled={editSets <= 1}
                      onClick={() => {
                        void hapticLight();
                        setEditSets((v) => Math.max(1, v - 1));
                      }}
                      className="pressable grid h-8 w-8 place-items-center rounded-full bg-[var(--bg-canvas)] text-[var(--text-primary)] disabled:opacity-30"
                    >
                      <Minus size={15} />
                    </button>
                    <span className="font-num min-w-[2.5rem] text-center text-[18px] font-extrabold text-[var(--text-primary)]">
                      {editSets} 组
                    </span>
                    <button
                      type="button"
                      aria-label="增加一组"
                      disabled={editSets >= 10}
                      onClick={() => {
                        void hapticLight();
                        setEditSets((v) => Math.min(10, v + 1));
                      }}
                      className="pressable grid h-8 w-8 place-items-center rounded-full bg-[var(--bg-canvas)] text-[var(--text-primary)] disabled:opacity-30"
                    >
                      <Plus size={15} />
                    </button>
                  </div>
                </div>

                {/* 次数 / 时长 */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[13px] font-bold text-[var(--text-secondary)]">
                      每组次数 / 时长
                    </span>
                    <input
                      value={editReps}
                      maxLength={24}
                      onChange={(e) => setEditReps(e.target.value)}
                      placeholder="如 8-12"
                      className="w-28 rounded-xl bg-[var(--surface-control)] px-2.5 py-1.5 text-right font-num text-[16px] font-bold text-[var(--text-primary)] outline-none"
                    />
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {REP_PRESETS.map((preset) => {
                      const active = editReps.trim() === preset;
                      return (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => {
                            void hapticLight();
                            setEditReps(preset);
                          }}
                          className={`pressable font-num rounded-full px-3 py-1 text-[12px] font-bold ${
                            active
                              ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                              : "bg-[var(--surface-control)] text-[var(--text-secondary)]"
                          }`}
                        >
                          {preset}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <button
                  type="button"
                  onClick={saveEditExercise}
                  className="cta-primary pressable w-full rounded-full py-3 text-[13.5px] font-extrabold text-[var(--accent-ink)]"
                >
                  确定（{editSets} × {editReps.trim() || "8-12"}）
                </button>
              </div>
            )}
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>

      {/* 手写动作抽屉 */}
      <Drawer.Root
        open={Boolean(manualBlockUid)}
        onOpenChange={(open) => {
          if (!open) setManualBlockUid(null);
        }}
        shouldScaleBackground
        repositionInputs={false}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content
            style={
              manualKbOffset > 0
                ? { bottom: manualKbOffset, maxHeight: `calc(100dvh - ${manualKbOffset + 24}px)` }
                : undefined
            }
            className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[82dvh] max-w-md flex-col rounded-t-[28px] outline-none"
          >
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="px-5 pb-2 pt-3">
              <Drawer.Title className="text-[16px] font-extrabold text-[var(--text-primary)]">
                手写动作 · {manualBlockTitle}
              </Drawer.Title>
              <Drawer.Description className="mt-0.5 text-[12px] text-muted">
                动作库里没有的器械或自创变式，直接填名称即可
              </Drawer.Description>
            </div>

            <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto px-5 pb-3" data-vaul-no-drag>
              <label className="block space-y-1">
                <span className="text-[12px] font-bold text-[var(--text-secondary)]">动作名称</span>
                <input
                  value={mName}
                  maxLength={60}
                  onChange={(e) => setMName(e.target.value)}
                  placeholder="如：反握史密斯推胸、农夫行走"
                  className="w-full rounded-2xl bg-[var(--surface-control)] px-3.5 py-2.5 text-[16px] font-bold text-[var(--text-primary)] outline-none placeholder:font-normal placeholder:text-muted"
                />
              </label>

              <div className="space-y-1.5">
                <span className="text-[12px] font-bold text-[var(--text-secondary)]">
                  目标部位（可选）
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {PICKABLE_MUSCLES.map((m) => {
                    const active = mMuscle === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => {
                          void hapticLight();
                          setMMuscle(active ? null : m);
                        }}
                        className={`pressable rounded-full px-3 py-1 text-[12px] font-bold ${
                          active
                            ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                            : "bg-[var(--surface-control)] text-[var(--text-secondary)]"
                        }`}
                      >
                        {m}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-2xl bg-[var(--surface-control)] px-3.5 py-2.5">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    aria-label="减少一组"
                    disabled={mSets <= 1}
                    onClick={() => setMSets((v) => Math.max(1, v - 1))}
                    className="pressable grid h-7 w-7 place-items-center rounded-full bg-[var(--bg-canvas)] text-[var(--text-primary)] disabled:opacity-30"
                  >
                    <Minus size={13} />
                  </button>
                  <span className="font-num min-w-[2.4rem] text-center text-[15px] font-extrabold text-[var(--text-primary)]">
                    {mSets} 组
                  </span>
                  <button
                    type="button"
                    aria-label="增加一组"
                    disabled={mSets >= 10}
                    onClick={() => setMSets((v) => Math.min(10, v + 1))}
                    className="pressable grid h-7 w-7 place-items-center rounded-full bg-[var(--bg-canvas)] text-[var(--text-primary)] disabled:opacity-30"
                  >
                    <Plus size={13} />
                  </button>
                </div>

                <span className="text-[13px] font-bold text-muted">×</span>

                <input
                  value={mReps}
                  maxLength={24}
                  onChange={(e) => setMReps(e.target.value)}
                  placeholder="8-12"
                  className="w-24 rounded-xl bg-[var(--bg-canvas)] px-2.5 py-1.5 text-center font-num text-[16px] font-bold text-[var(--text-primary)] outline-none"
                />
              </div>
            </div>

            <div className="border-t border-[var(--border-subtle)] px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
              <button
                type="button"
                onClick={submitManualExercise}
                className="cta-primary pressable w-full rounded-full py-3 text-[13.5px] font-extrabold text-[var(--accent-ink)]"
              >
                加入「{manualBlockTitle}」
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}
