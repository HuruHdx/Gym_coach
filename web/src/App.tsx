import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, apiUrl, clearAuth, getToken, isAuthed, subscribeAuthInvalidated } from "./lib/api";
import { useChatPendingStore } from "./store/chatPending";
import { useRestTimerStore } from "./store/restTimer";
import type { Profile } from "./types";
import { AppShell } from "./components/AppShell";
import { LoginPage } from "./pages/LoginPage";
import { Onboarding } from "./pages/Onboarding";
import { TodayPage } from "./pages/TodayPage";
import { CoachPage } from "./pages/CoachPage";
import { ExercisesPage, clearExercisesSavedState } from "./pages/ExercisesPage";
import { clearFoodsSavedState } from "./store/foodsLibraryState";
import {
  clearNutritionMigrationCache,
  useNutritionPlanDraftStore,
} from "./store/nutritionPlansStore";
import { useCustomPlanDraftStore } from "./store/customPlanDraftStore";
import { MePage } from "./pages/MePage";
import { PlanDetailPage } from "./pages/PlanDetailPage";
import { PageState } from "./feedback";

const TrainingPage = lazy(() =>
  import("./pages/TrainingPage").then((m) => ({ default: m.TrainingPage })),
);
const TrainingReportPage = lazy(() =>
  import("./pages/TrainingReportPage").then((m) => ({ default: m.TrainingReportPage })),
);
const TrainingRecordsPage = lazy(() =>
  import("./pages/TrainingRecordsPage").then((m) => ({ default: m.TrainingRecordsPage })),
);
const TrainingLiftsPage = lazy(() =>
  import("./pages/TrainingLiftsPage").then((m) => ({ default: m.TrainingLiftsPage })),
);
const ExerciseTrendPage = lazy(() =>
  import("./pages/ExerciseTrendPage").then((m) => ({ default: m.ExerciseTrendPage })),
);
const ExerciseDetailPage = lazy(() =>
  import("./pages/ExerciseDetailPage").then((m) => ({ default: m.ExerciseDetailPage })),
);
const PlansPage = lazy(() =>
  import("./pages/PlansPage").then((m) => ({ default: m.PlansPage })),
);
const CustomPlanEditorPage = lazy(() =>
  import("./pages/CustomPlanEditorPage").then((m) => ({ default: m.CustomPlanEditorPage })),
);
const BodyDataPage = lazy(() =>
  import("./pages/BodyDataPage").then((m) => ({ default: m.BodyDataPage })),
);
const RmCalculatorPage = lazy(() =>
  import("./pages/RmCalculatorPage").then((m) => ({ default: m.RmCalculatorPage })),
);
const PreferencesPage = lazy(() =>
  import("./pages/PreferencesPage").then((m) => ({ default: m.PreferencesPage })),
);
const ProfileEditPage = lazy(() =>
  import("./pages/ProfileEditPage").then((m) => ({ default: m.ProfileEditPage })),
);
const ProfileSettingsPage = lazy(() =>
  import("./pages/ProfileSettingsPage").then((m) => ({ default: m.ProfileSettingsPage })),
);
const FormCheckPage = lazy(() =>
  import("./pages/FormCheckPage").then((m) => ({ default: m.FormCheckPage })),
);
const FormCheckHistoryPage = lazy(() =>
  import("./pages/FormCheckHistoryPage").then((m) => ({ default: m.FormCheckHistoryPage })),
);
const FormCheckDetailPage = lazy(() =>
  import("./pages/FormCheckDetailPage").then((m) => ({ default: m.FormCheckDetailPage })),
);
const RecapPage = lazy(() =>
  import("./pages/RecapPage").then((m) => ({ default: m.RecapPage })),
);
const NutritionPage = lazy(() =>
  import("./pages/NutritionPage").then((m) => ({ default: m.NutritionPage })),
);
const FoodsLibraryPage = lazy(() =>
  import("./pages/FoodsLibraryPage").then((m) => ({ default: m.FoodsLibraryPage })),
);
const NutritionPlansPage = lazy(() =>
  import("./pages/NutritionPlansPage").then((m) => ({ default: m.NutritionPlansPage })),
);
const NutritionPlanEditorPage = lazy(() =>
  import("./pages/NutritionPlansPage").then((m) => ({ default: m.NutritionPlanEditorPage })),
);
const NutritionAnalyticsPage = lazy(() =>
  import("./pages/NutritionAnalyticsPage").then((m) => ({ default: m.NutritionAnalyticsPage })),
);
const FoodDetailPage = lazy(() =>
  import("./pages/FoodDetailPage").then((m) => ({ default: m.FoodDetailPage })),
);
const DebugPage = lazy(() =>
  import("./pages/DebugPage").then((m) => ({ default: m.DebugPage })),
);

function LazyFallback() {
  return (
    <div className="noise flex h-dvh items-center justify-center bg-bg">
      <PageState kind="loading" title="加载中…" />
    </div>
  );
}

function LazyRoute({ children }: { children: ReactNode }) {
  return <Suspense fallback={<LazyFallback />}>{children}</Suspense>;
}

export default function App() {
  const qc = useQueryClient();
  const [authed, setAuthed] = useState(() => isAuthed());

  const { data, isLoading, isError, refetch, error } = useQuery({
    queryKey: ["profile", authed],
    queryFn: () => api<Profile | null>("/api/profile"),
    enabled: authed,
    retry: false,
  });

  useEffect(() => {
    return subscribeAuthInvalidated(() => {
      useChatPendingStore.getState().resetAll();
      useRestTimerStore.getState().dismiss({ clearSeen: true });
      clearExercisesSavedState();
      clearFoodsSavedState();
      clearNutritionMigrationCache();
      useNutritionPlanDraftStore.getState().resetDraft();
      useCustomPlanDraftStore.getState().resetDraft();
      void qc.clear();
      setAuthed(false);
    });
  }, [qc]);

  function enterAuthed() {
    // 换账号必须清缓存，否则「我的」/教练会闪旧用户数据
    try {
      sessionStorage.removeItem("last_reply");
      sessionStorage.removeItem("coach_prefill");
    } catch {
      /* ignore */
    }
    clearExercisesSavedState();
    clearFoodsSavedState();
    clearNutritionMigrationCache();
    useNutritionPlanDraftStore.getState().resetDraft();
    useCustomPlanDraftStore.getState().resetDraft();
    useChatPendingStore.getState().resetAll();
    useRestTimerStore.getState().dismiss({ clearSeen: true });
    void qc.clear();
    setAuthed(true);
  }

  function leaveAuthed() {
    const token = getToken();
    if (token) {
      // fire-and-forget：不走 api()，避免 401 触发死循环
      void fetch(apiUrl("/api/auth/logout"), {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
    }
    clearAuth();
    clearExercisesSavedState();
    clearFoodsSavedState();
    clearNutritionMigrationCache();
    useNutritionPlanDraftStore.getState().resetDraft();
    useCustomPlanDraftStore.getState().resetDraft();
    useChatPendingStore.getState().resetAll();
    useRestTimerStore.getState().dismiss({ clearSeen: true });
    void qc.clear();
    setAuthed(false);
  }

  if (!authed) {
    return <LoginPage onDone={enterAuthed} />;
  }

  if (isLoading) {
    return (
      <div className="noise flex h-dvh items-center justify-center bg-bg">
        <PageState kind="loading" title="加载中…" />
      </div>
    );
  }

  if (isError) {
    const msg = error instanceof Error ? error.message : String(error);
    const authFail = /(^|:\s*)(401|403)\b/.test(msg);
    return (
      <div className="noise flex h-dvh flex-col items-center justify-center gap-3 bg-bg px-6 text-center">
        <p className="font-display text-xl text-ink">
          {authFail ? "登录已失效" : "后端还没连上"}
        </p>
        <p className="text-sm text-muted">
          {authFail ? "请重新登录。" : "先确认 api 的 uvicorn 在跑，再点重试。"}
        </p>
        <div className="flex gap-2">
          {authFail && (
            <button
              className="rounded-md border border-line px-4 py-2 text-sm font-bold"
              onClick={leaveAuthed}
            >
              重新登录
            </button>
          )}
          <button
            className="rounded-md bg-accent px-4 py-2 font-display font-bold text-accent-ink"
            onClick={() => refetch()}
          >
            重试
          </button>
        </div>
      </div>
    );
  }

  if (!data) {
    return <Onboarding onDone={() => refetch()} />;
  }

  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<TodayPage />} />
        <Route
          path="/nutrition"
          element={
            <LazyRoute>
              <NutritionPage />
            </LazyRoute>
          }
        />
        <Route
          path="/nutrition/foods"
          element={
            <LazyRoute>
              <FoodsLibraryPage />
            </LazyRoute>
          }
        />
        <Route
          path="/nutrition/plans"
          element={
            <LazyRoute>
              <NutritionPlansPage />
            </LazyRoute>
          }
        />
        <Route
          path="/nutrition/plans/edit"
          element={
            <LazyRoute>
              <NutritionPlanEditorPage />
            </LazyRoute>
          }
        />
        <Route
          path="/nutrition/analytics"
          element={
            <LazyRoute>
              <NutritionAnalyticsPage />
            </LazyRoute>
          }
        />
        <Route
          path="/nutrition/foods/:id"
          element={
            <LazyRoute>
              <FoodDetailPage />
            </LazyRoute>
          }
        />
        <Route path="/coach" element={<CoachPage profile={data} />} />
        <Route path="/coach/review/:sessionId" element={<CoachPage profile={data} />} />
        <Route
          path="/training"
          element={
            <LazyRoute>
              <TrainingPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/report"
          element={
            <LazyRoute>
              <TrainingReportPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/records"
          element={
            <LazyRoute>
              <TrainingRecordsPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/lifts"
          element={
            <LazyRoute>
              <TrainingLiftsPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/form-check"
          element={
            <LazyRoute>
              <FormCheckPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/form-check/history"
          element={
            <LazyRoute>
              <FormCheckHistoryPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/form-check/:id"
          element={
            <LazyRoute>
              <FormCheckDetailPage />
            </LazyRoute>
          }
        />
        <Route
          path="/training/exercise/:name"
          element={
            <LazyRoute>
              <ExerciseTrendPage />
            </LazyRoute>
          }
        />
        <Route path="/exercises" element={<ExercisesPage />} />
        <Route
          path="/exercises/plan-row/:rowId"
          element={
            <LazyRoute>
              <ExerciseDetailPage />
            </LazyRoute>
          }
        />
        <Route
          path="/exercises/:id"
          element={
            <LazyRoute>
              <ExerciseDetailPage />
            </LazyRoute>
          }
        />
        <Route
          path="/plans"
          element={
            <LazyRoute>
              <PlansPage />
            </LazyRoute>
          }
        />
        <Route
          path="/plans/custom/edit"
          element={
            <LazyRoute>
              <CustomPlanEditorPage />
            </LazyRoute>
          }
        />
        <Route path="/plans/:id" element={<PlanDetailPage />} />
        <Route
          path="/recap"
          element={
            <LazyRoute>
              <RecapPage />
            </LazyRoute>
          }
        />
        <Route
          path="/me"
          element={
            <MePage profile={data} onUpdated={() => refetch()} onLogout={leaveAuthed} />
          }
        />
        <Route
          path="/me/body"
          element={
            <LazyRoute>
              <BodyDataPage profile={data} onUpdated={() => refetch()} />
            </LazyRoute>
          }
        />
        <Route
          path="/me/rm-calc"
          element={
            <LazyRoute>
              <RmCalculatorPage />
            </LazyRoute>
          }
        />
        <Route
          path="/me/preferences"
          element={
            <LazyRoute>
              <PreferencesPage onResetOnboarding={() => refetch()} />
            </LazyRoute>
          }
        />
        <Route
          path="/me/edit"
          element={
            <LazyRoute>
              <ProfileEditPage profile={data} onUpdated={() => refetch()} />
            </LazyRoute>
          }
        />
        <Route
          path="/me/settings"
          element={
            <LazyRoute>
              <ProfileSettingsPage
                profile={data}
                onUpdated={() => refetch()}
                onResetOnboarding={() => refetch()}
              />
            </LazyRoute>
          }
        />
        <Route
          path="/debug"
          element={
            <LazyRoute>
              <DebugPage />
            </LazyRoute>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
