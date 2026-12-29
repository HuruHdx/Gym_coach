import { create } from "zustand";
import type { PlanDetail } from "../types";

export const MAX_CUSTOM_BLOCKS = 7;
export const MAX_BLOCK_EXERCISES = 20;

export type CustomPlanDraftExercise = {
  uid: string;
  exercise_id: string | null;
  exercise_name: string;
  target_muscle: string | null;
  thumb_url: string | null;
  target_sets: number;
  target_reps: string;
};

export type CustomPlanDraftBlock = {
  uid: string;
  /** 编辑已有计划时保留后端 block.id，便于原地更新不丢跟练进度 */
  id: number | null;
  title: string;
  exercises: CustomPlanDraftExercise[];
};

export type IncomingCustomExercise = {
  exercise_id?: string | null;
  exercise_name: string;
  target_muscle?: string | null;
  thumb_url?: string | null;
  target_sets?: number;
  target_reps?: string;
};

function makeUid(prefix: string): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function createEmptyBlock(index: number): CustomPlanDraftBlock {
  return {
    uid: makeUid("blk"),
    id: null,
    title: `第 ${index} 天`,
    exercises: [],
  };
}

function clampSets(sets: number | undefined | null): number {
  const n = Math.round(Number(sets));
  if (!Number.isFinite(n) || n < 1) return 3;
  return Math.min(10, n);
}

function cleanReps(reps: string | undefined | null): string {
  const trimmed = (reps || "").trim().slice(0, 24);
  return trimmed || "8-12";
}

type CustomPlanDraftState = {
  mode: "new" | "edit";
  planId: string | null;
  title: string;
  blocks: CustomPlanDraftBlock[];
  dirty: boolean;
  startNew: () => void;
  startEdit: (detail: PlanDetail) => void;
  setTitle: (title: string) => void;
  addBlock: () => string | null;
  removeBlock: (blockUid: string) => void;
  renameBlock: (blockUid: string, title: string) => void;
  appendExercises: (blockUid: string, incoming: IncomingCustomExercise[]) => number;
  updateExercise: (
    blockUid: string,
    exUid: string,
    patch: Partial<Pick<CustomPlanDraftExercise, "exercise_name" | "target_muscle" | "target_sets" | "target_reps">>,
  ) => void;
  moveExercise: (blockUid: string, exUid: string, direction: "up" | "down") => void;
  removeExercise: (blockUid: string, exUid: string) => void;
  resetDraft: () => void;
};

export const useCustomPlanDraftStore = create<CustomPlanDraftState>()((set, get) => ({
  mode: "new",
  planId: null,
  title: "",
  blocks: [createEmptyBlock(1)],
  dirty: false,

  startNew: () =>
    set({
      mode: "new",
      planId: null,
      title: "",
      blocks: [createEmptyBlock(1)],
      dirty: false,
    }),

  startEdit: (detail) => {
    const blocks: CustomPlanDraftBlock[] = (detail.blocks || []).map((b, idx) => ({
      uid: makeUid("blk"),
      id: b.id,
      title: (b.title || "").trim() || `第 ${idx + 1} 天`,
      exercises: (b.exercises || []).map((ex) => ({
        uid: makeUid("ex"),
        exercise_id: ex.exercise_id ?? null,
        exercise_name: (ex.exercise_name || "").trim() || "未命名动作",
        target_muscle: ex.target_muscle ?? null,
        thumb_url: ex.thumb_url ?? null,
        target_sets: clampSets(ex.target_sets),
        target_reps: cleanReps(ex.target_reps),
      })),
    }));
    set({
      mode: "edit",
      planId: detail.id,
      title: detail.title || "",
      blocks: blocks.length > 0 ? blocks : [createEmptyBlock(1)],
      dirty: false,
    });
  },

  setTitle: (title) => set({ title, dirty: true }),

  addBlock: () => {
    const current = get().blocks;
    if (current.length >= MAX_CUSTOM_BLOCKS) return null;
    const next = createEmptyBlock(current.length + 1);
    set({ blocks: [...current, next], dirty: true });
    return next.uid;
  },

  removeBlock: (blockUid) =>
    set((state) => {
      if (state.blocks.length <= 1) return state;
      return {
        blocks: state.blocks.filter((b) => b.uid !== blockUid),
        dirty: true,
      };
    }),

  renameBlock: (blockUid, title) =>
    set((state) => ({
      blocks: state.blocks.map((b) => (b.uid === blockUid ? { ...b, title } : b)),
      dirty: true,
    })),

  appendExercises: (blockUid, incoming) => {
    let addedCount = 0;
    set((state) => ({
      blocks: state.blocks.map((b) => {
        if (b.uid !== blockUid) return b;
        const remain = Math.max(0, MAX_BLOCK_EXERCISES - b.exercises.length);
        if (remain === 0) return b;
        const slice = incoming.slice(0, remain);
        addedCount = slice.length;
        const added: CustomPlanDraftExercise[] = slice.map((it) => ({
          uid: makeUid("ex"),
          exercise_id: it.exercise_id ?? null,
          exercise_name: it.exercise_name.trim().slice(0, 60),
          target_muscle: it.target_muscle ?? null,
          thumb_url: it.thumb_url ?? null,
          target_sets: clampSets(it.target_sets),
          target_reps: cleanReps(it.target_reps),
        }));
        return { ...b, exercises: [...b.exercises, ...added] };
      }),
      dirty: addedCount > 0 ? true : state.dirty,
    }));
    return addedCount;
  },

  updateExercise: (blockUid, exUid, patch) =>
    set((state) => ({
      blocks: state.blocks.map((b) =>
        b.uid !== blockUid
          ? b
          : {
              ...b,
              exercises: b.exercises.map((ex) =>
                ex.uid !== exUid
                  ? ex
                  : {
                      ...ex,
                      exercise_name:
                        patch.exercise_name !== undefined
                          ? patch.exercise_name.trim().slice(0, 60) || ex.exercise_name
                          : ex.exercise_name,
                      target_muscle:
                        patch.target_muscle !== undefined ? patch.target_muscle : ex.target_muscle,
                      target_sets:
                        patch.target_sets !== undefined
                          ? clampSets(patch.target_sets)
                          : ex.target_sets,
                      target_reps:
                        patch.target_reps !== undefined
                          ? cleanReps(patch.target_reps)
                          : ex.target_reps,
                    },
              ),
            },
      ),
      dirty: true,
    })),

  moveExercise: (blockUid, exUid, direction) =>
    set((state) => ({
      blocks: state.blocks.map((b) => {
        if (b.uid !== blockUid) return b;
        const idx = b.exercises.findIndex((ex) => ex.uid === exUid);
        if (idx < 0) return b;
        const targetIdx = direction === "up" ? idx - 1 : idx + 1;
        if (targetIdx < 0 || targetIdx >= b.exercises.length) return b;
        const next = [...b.exercises];
        const [moved] = next.splice(idx, 1);
        next.splice(targetIdx, 0, moved);
        return { ...b, exercises: next };
      }),
      dirty: true,
    })),

  removeExercise: (blockUid, exUid) =>
    set((state) => ({
      blocks: state.blocks.map((b) =>
        b.uid !== blockUid
          ? b
          : { ...b, exercises: b.exercises.filter((ex) => ex.uid !== exUid) },
      ),
      dirty: true,
    })),

  resetDraft: () =>
    set({
      mode: "new",
      planId: null,
      title: "",
      blocks: [createEmptyBlock(1)],
      dirty: false,
    }),
}));
