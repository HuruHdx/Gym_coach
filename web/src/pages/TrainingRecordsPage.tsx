import { useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { api } from "../lib/api";
import { SessionDetailSheet } from "../components/training/SessionDetailSheet";
import {
  sessionFacts,
  sessionResultLine,
  sessionTitle,
  volumeTrend,
} from "../components/training/sessionStats";
import { TrendMark } from "../components/training/TrendMark";
import { MUSCLE_OPTIONS, type TrainingSession } from "../types";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"] as const;

function monthKeyOf(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function shiftMonth(monthKey: string, delta: number): string {
  const [y, m] = monthKey.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return monthKeyOf(d);
}

function formatMonthTitle(monthKey: string): string {
  const [y, m] = monthKey.split("-").map(Number);
  return `${y}年${m}月`;
}

function sessionVolumeKg(s: TrainingSession): number {
  let vol = 0;
  for (const set of s.sets) {
    if (!set.completed) continue;
    const w = set.actual_weight ?? set.target_weight ?? 0;
    const r = set.actual_reps ?? 0;
    if (w > 0 && r > 0) vol += w * r;
  }
  return Math.round(vol);
}

function sessionPreviewMoves(s: TrainingSession): string {
  const names: string[] = [];
  const seen = new Set<string>();
  for (const set of s.sets) {
    if (!set.exercise_name || seen.has(set.exercise_name)) continue;
    seen.add(set.exercise_name);
    names.push(set.exercise_name);
    if (names.length >= 3) break;
  }
  return names.join(" · ");
}

function sessionMatchesMuscle(s: TrainingSession, muscle: string): boolean {
  if (muscle === "全部") return true;
  if (sessionTitle(s).includes(muscle)) return true;
  return s.sets.some((set) => (set.muscle || "").includes(muscle));
}

export function TrainingRecordsPage() {
  const navigate = useNavigate();
  const currentMonthKey = useMemo(() => monthKeyOf(new Date()), []);
  const [monthKey, setMonthKey] = useState(currentMonthKey);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [muscleFilter, setMuscleFilter] = useState("全部");
  const [detailId, setDetailId] = useState<number | null>(null);

  const { data: sessions = [], isLoading } = useQuery({
    queryKey: ["training-sessions", "records-150"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=150"),
  });

  const trainedDateSet = useMemo(() => {
    const set = new Set<string>();
    for (const s of sessions) {
      if (s.status === "done" || s.status === "active") set.add(s.session_date);
    }
    return set;
  }, [sessions]);

  const monthSessions = useMemo(
    () => sessions.filter((s) => s.session_date.startsWith(monthKey)),
    [sessions, monthKey],
  );

  const monthOverview = useMemo(() => {
    const done = monthSessions.filter((s) => s.status === "done");
    const minutes = done.reduce(
      (sum, s) =>
        sum +
        (s.duration_minutes != null && s.duration_minutes >= 1
          ? s.duration_minutes
          : 0),
      0,
    );
    const volumeKg = done.reduce((sum, s) => sum + sessionVolumeKg(s), 0);
    return {
      sessions: done.length,
      minutes,
      volumeKg,
    };
  }, [monthSessions]);

  const calendarCells = useMemo(() => {
    const [y, m] = monthKey.split("-").map(Number);
    const firstDay = new Date(y, m - 1, 1);
    const daysInMonth = new Date(y, m, 0).getDate();
    // Monday=0 ... Sunday=6
    const offset = (firstDay.getDay() + 6) % 7;
    const cells: ({ day: number; date: string } | null)[] = [];
    for (let i = 0; i < offset; i += 1) cells.push(null);
    for (let day = 1; day <= daysInMonth; day += 1) {
      const date = `${monthKey}-${String(day).padStart(2, "0")}`;
      cells.push({ day, date });
    }
    return cells;
  }, [monthKey]);

  const filteredList = useMemo(() => {
    return monthSessions.filter((s) => {
      if (selectedDate && s.session_date !== selectedDate) return false;
      if (!sessionMatchesMuscle(s, muscleFilter)) return false;
      return true;
    });
  }, [monthSessions, selectedDate, muscleFilter]);

  const detailSession = useMemo(
    () => sessions.find((item) => item.id === detailId) ?? null,
    [sessions, detailId],
  );

  const todayKey = useMemo(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
      now.getDate(),
    ).padStart(2, "0")}`;
  }, []);

  function changeMonth(delta: number) {
    const next = shiftMonth(monthKey, delta);
    if (next > currentMonthKey) return;
    setMonthKey(next);
    setSelectedDate(null);
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/training"))}
            aria-label="返回"
            className="pressable grid h-9 w-9 place-items-center rounded-md border border-line bg-elevated text-ink"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h1 className="font-display text-lg font-bold tracking-tight">训练记录</h1>
        </div>
        {selectedDate && (
          <button
            type="button"
            onClick={() => setSelectedDate(null)}
            className="pressable rounded-lg bg-tint px-2.5 py-1 text-[11px] font-bold text-accent-text"
          >
            看整月
          </button>
        )}
      </div>

      {/* 训练月历卡片 */}
      <section className="mt-3.5 rounded-2xl border border-line bg-elevated p-3.5">
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={() => changeMonth(-1)}
            aria-label="上一月"
            className="pressable grid h-8 w-8 place-items-center rounded-lg border border-line bg-bg text-ink"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <p className="text-[14px] font-bold text-ink">{formatMonthTitle(monthKey)}</p>
          <button
            type="button"
            disabled={monthKey >= currentMonthKey}
            onClick={() => changeMonth(1)}
            aria-label="下一月"
            className="pressable grid h-8 w-8 place-items-center rounded-lg border border-line bg-bg text-ink disabled:opacity-30"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>

        {/* 星期头 */}
        <div className="mt-3 grid grid-cols-7 text-center text-[10.5px] font-semibold text-muted">
          {WEEKDAYS.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>

        {/* 日期格子 */}
        <div className="mt-1.5 grid grid-cols-7 gap-y-1 text-center">
          {calendarCells.map((cell, idx) => {
            if (!cell) return <span key={`empty-${idx}`} />;
            const hasTrain = trainedDateSet.has(cell.date);
            const isSelected = selectedDate === cell.date;
            const isToday = cell.date === todayKey;
            return (
              <button
                key={cell.date}
                type="button"
                onClick={() =>
                  setSelectedDate((prev) => (prev === cell.date ? null : cell.date))
                }
                className="pressable relative mx-auto flex h-8 w-8 flex-col items-center justify-center rounded-full"
              >
                <span
                  className={`num grid h-7 w-7 place-items-center rounded-full text-[12px] font-semibold ${
                    isSelected
                      ? "bg-accent text-accent-ink font-bold"
                      : hasTrain
                        ? "bg-tint text-accent-text font-bold"
                        : isToday
                          ? "border border-line text-ink"
                          : "text-muted"
                  }`}
                >
                  {cell.day}
                </span>
              </button>
            );
          })}
        </div>

        {/* 本月 3 格统计 */}
        <div className="mt-3 grid grid-cols-3 border-t border-line pt-2.5 text-center">
          <div>
            <p className="text-[10.5px] text-muted">本月训练</p>
            <p className="num mt-0.5 text-[15px] font-bold text-ink">
              {monthOverview.sessions}
              <small className="ml-0.5 text-[10px] font-medium text-muted">场</small>
            </p>
          </div>
          <div className="border-l border-line">
            <p className="text-[10.5px] text-muted">总时长</p>
            <p className="num mt-0.5 text-[15px] font-bold text-ink">
              {monthOverview.minutes > 0 ? monthOverview.minutes : "—"}
              {monthOverview.minutes > 0 && (
                <small className="ml-0.5 text-[10px] font-medium text-muted">分</small>
              )}
            </p>
          </div>
          <div className="border-l border-line">
            <p className="text-[10.5px] text-muted">总容量</p>
            <p className="num mt-0.5 text-[15px] font-bold text-ink">
              {monthOverview.volumeKg > 0
                ? monthOverview.volumeKg.toLocaleString("zh-CN")
                : "—"}
              {monthOverview.volumeKg > 0 && (
                <small className="ml-0.5 text-[10px] font-medium text-muted">kg</small>
              )}
            </p>
          </div>
        </div>
      </section>

      {/* 部位筛选条 */}
      <div className="no-scrollbar mt-3 flex gap-1.5 overflow-x-auto pb-0.5">
        {["全部", ...MUSCLE_OPTIONS.filter((m) => m !== "全身")].map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => setMuscleFilter(item)}
            className={`pressable shrink-0 rounded-lg px-2.5 py-1 text-[11.5px] font-bold ${
              muscleFilter === item
                ? "bg-tint text-accent-text"
                : "border border-line bg-elevated text-muted"
            }`}
          >
            {item}
          </button>
        ))}
      </div>

      {/* 场次列表 */}
      {isLoading && <p className="mt-6 text-center text-sm text-muted">加载中…</p>}
      {!isLoading && filteredList.length === 0 && (
        <div className="mt-4 rounded-2xl border border-line bg-elevated p-6 text-center">
          <p className="text-sm text-muted">
            {selectedDate
              ? `${selectedDate.slice(5)} 没有符合条件的训练记录`
              : `${formatMonthTitle(monthKey)}暂无符合条件的训练记录`}
          </p>
          {sessions.length === 0 && (
            <Link
              to="/"
              className="pressable mt-2 inline-block text-sm font-bold text-accent-text"
            >
              去今日页开始第一场 ›
            </Link>
          )}
        </div>
      )}

      {!isLoading && filteredList.length > 0 && (
        <div className="mt-3 space-y-2.5">
          {filteredList.map((session) => {
            const result = sessionResultLine(session, sessions);
            const vol = sessionVolumeKg(session);
            const preview = sessionPreviewMoves(session);
            const progress =
              session.progress?.total != null
                ? `${session.progress.done}/${session.progress.total} 组`
                : null;
            return (
              <button
                key={session.id}
                type="button"
                onClick={() => setDetailId(session.id)}
                className="pressable w-full rounded-2xl border border-line bg-elevated p-3.5 text-left"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <p className="truncate text-[14.5px] font-bold text-ink">
                      {sessionTitle(session)}
                    </p>
                    <span className="num shrink-0 text-[11.5px] text-muted">
                      {session.session_date.slice(5)}
                    </span>
                  </div>
                  {progress && (
                    <span className="num shrink-0 rounded-md bg-bg px-2 py-0.5 text-[10.5px] font-bold text-muted">
                      {progress}
                    </span>
                  )}
                </div>

                {preview && (
                  <p className="mt-1 truncate text-[11.5px] text-muted">{preview}</p>
                )}

                <div className="mt-2 flex items-center justify-between gap-2 border-t border-line pt-2 text-[11px]">
                  <div className="flex items-center gap-1.5 text-muted">
                    <span>{sessionFacts(session)}</span>
                    {vol > 0 && (
                      <span className="num">· {vol.toLocaleString("zh-CN")} kg</span>
                    )}
                    <TrendMark trend={volumeTrend(session, sessions)} />
                  </div>
                  {result && (
                    <span className="truncate font-bold text-accent-text">{result}</span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      )}

      {detailSession &&
        createPortal(
          <SessionDetailSheet
            session={detailSession}
            sessions={sessions}
            onClose={() => setDetailId(null)}
            onOpenExercise={(name) => {
              setDetailId(null);
              navigate(`/training/exercise/${encodeURIComponent(name)}`);
            }}
          />,
          document.body,
        )}
    </div>
  );
}
