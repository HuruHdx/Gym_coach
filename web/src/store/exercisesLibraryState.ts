export type PickedExerciseItem = {
  id: string;
  name_zh: string;
  muscle: string | null;
  thumb_url: string | null;
};

export type ExercisesLibraryMode = "browse" | "plan";

export type SavedExercisesLibraryState = {
  draftQ: string;
  q: string;
  muscle: string;
  subRegion: string | null;
  gear: string | null;
  modality: string | null;
  mainScrollTop: number;
  asideScrollTop: number;
  lastUrlMuscle: string | null;
  blockUid: string | null;
  picked: PickedExerciseItem[];
};

function makeEmptyState(): SavedExercisesLibraryState {
  return {
    draftQ: "",
    q: "",
    muscle: "全部",
    subRegion: null,
    gear: null,
    modality: null,
    mainScrollTop: 0,
    asideScrollTop: 0,
    lastUrlMuscle: null,
    blockUid: null,
    picked: [],
  };
}

let browseState: SavedExercisesLibraryState = makeEmptyState();
let planPickerState: SavedExercisesLibraryState = makeEmptyState();

export function getExercisesSavedState(mode: ExercisesLibraryMode = "browse"): SavedExercisesLibraryState {
  return mode === "plan" ? planPickerState : browseState;
}

export function clearPlanPickerSelection() {
  planPickerState.picked = [];
  planPickerState.blockUid = null;
}

/** 切换账号或退出登录时清理双模式动作库状态，防串号 */
export function clearExercisesSavedState() {
  browseState = makeEmptyState();
  planPickerState = makeEmptyState();
}
