import { useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, clearAuth, getToken, isAuthed, subscribeAuthInvalidated } from "./lib/api";
import { useChatPendingStore } from "./store/chatPending";
import type { Profile } from "./types";
import { AppShell } from "./components/AppShell";
import { LoginPage } from "./pages/LoginPage";
import { Onboarding } from "./pages/Onboarding";
import { TodayPage } from "./pages/TodayPage";
import { CoachPage } from "./pages/CoachPage";
import { TrainingPage } from "./pages/TrainingPage";
import { TrainingRecordsPage } from "./pages/TrainingRecordsPage";
import { TrainingReportPage } from "./pages/TrainingReportPage";
import { TrainingLiftsPage } from "./pages/TrainingLiftsPage";
import { ExerciseTrendPage } from "./pages/ExerciseTrendPage";
import { ExercisesPage, clearExercisesSavedState } from "./pages/ExercisesPage";
import { ExerciseDetailPage } from "./pages/ExerciseDetailPage";
import { PlansPage } from "./pages/PlansPage";
import { PlanDetailPage } from "./pages/PlanDetailPage";
import { MePage } from "./pages/MePage";
import { BodyDataPage } from "./pages/BodyDataPage";
import { RmCalculatorPage } from "./pages/RmCalculatorPage";
import { PreferencesPage } from "./pages/PreferencesPage";
import { ProfileEditPage } from "./pages/ProfileEditPage";
import { ProfileSettingsPage } from "./pages/ProfileSettingsPage";
import { FormCheckPage } from "./pages/FormCheckPage";
import { RecapPage } from "./pages/RecapPage";
import { DebugPage } from "./pages/DebugPage";
import { PageState } from "./feedback";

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
    useChatPendingStore.getState().resetAll();
    void qc.clear();
    setAuthed(true);
  }

  function leaveAuthed() {
    const token = getToken();
    if (token) {
      void fetch("/api/auth/logout", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
    }
    clearAuth();
    clearExercisesSavedState();
    useChatPendingStore.getState().resetAll();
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
        <Route path="/coach" element={<CoachPage profile={data} />} />
        <Route path="/coach/review/:sessionId" element={<CoachPage profile={data} />} />
        <Route path="/training" element={<TrainingPage />} />
        <Route path="/training/report" element={<TrainingReportPage />} />
        <Route path="/training/records" element={<TrainingRecordsPage />} />
        <Route path="/training/lifts" element={<TrainingLiftsPage />} />
        <Route path="/training/form-check" element={<FormCheckPage />} />
        <Route path="/training/exercise/:name" element={<ExerciseTrendPage />} />
        <Route path="/exercises" element={<ExercisesPage />} />
        <Route path="/exercises/plan-row/:rowId" element={<ExerciseDetailPage />} />
        <Route path="/exercises/:id" element={<ExerciseDetailPage />} />
        <Route path="/plans" element={<PlansPage />} />
        <Route path="/plans/:id" element={<PlanDetailPage />} />
        <Route path="/recap" element={<RecapPage />} />
        <Route
          path="/me"
          element={
            <MePage profile={data} onUpdated={() => refetch()} onLogout={leaveAuthed} />
          }
        />
        <Route
          path="/me/body"
          element={<BodyDataPage profile={data} onUpdated={() => refetch()} />}
        />
        <Route path="/me/rm-calc" element={<RmCalculatorPage />} />
        <Route
          path="/me/preferences"
          element={<PreferencesPage onResetOnboarding={() => refetch()} />}
        />
        <Route
          path="/me/edit"
          element={<ProfileEditPage profile={data} onUpdated={() => refetch()} />}
        />
        <Route
          path="/me/settings"
          element={
            <ProfileSettingsPage
              profile={data}
              onUpdated={() => refetch()}
              onResetOnboarding={() => refetch()}
            />
          }
        />
        <Route path="/debug" element={<DebugPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
