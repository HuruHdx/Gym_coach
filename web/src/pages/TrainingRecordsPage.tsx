import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, MessageSquare, Sparkles } from "lucide-react";
import { api } from "../lib/api";
import { SessionExerciseList } from "../components/training/SessionExerciseList";
import {
  primaryMuscle,
  sessionResultLine,
  volumeTrend,
} from "../components/training/sessionStats";
import { TrendMark } from "../components/training/TrendMark";
import {
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import type { TrainingSession } from "../types";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"] as const;
const DAY_NAMES = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"] as const;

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

function formatWeekday(isoDate: string): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  if (!y || !m || !d) return "";
  return DAY_NAMES[new Date(y, m - 1, d).getDay()] || "";
}

function sessionVolumeKg(s: TrainingSession): number {
  let vol = 0;
  for (const set of s.sets) {
    if (!set.completed || set.is_warmup) continue;
    const w = set.actual_weight ?? set.target_weight ?? 0;
    const r = set.actual_reps ?? 0;
    if (w > 0 && r > 0) vol += w * r;
  }
  return Math.round(vol);
}

function shortCalendarTag(s: TrainingSession): string {
  const label = (s.split_label || "").replace(/训$/, "").trim();
  if (label.startsWith("热身")) return "热";
  if (label.startsWith("全身")) return "全";
  const m = primaryMuscle(s);
  if (m === "核心") return "核";
  if (m === "全身") return "全";
  return m.slice(0, 1) || "练";
}

function sessionHeadline(s: TrainingSession): string {
  const label = (s.split_label || "").replace(/训$/, "").trim();
  return label || primaryMuscle(s);
}

export function TrainingRecordsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);
  const weightFactor = weightUnit === "jin" ? 2 : 1;

  const todayKey = useMemo(() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
      now.getDate(),
    ).padStart(2, "0")}`;
  }, []);
  const currentMonthKey = useMemo(() => todayKey.slice(0, 7), [todayKey]);

  const [monthKey, setMonthKey] = useState(currentMonthKey);
  const [selectedDate, setSelectedDate] = useState<string>(todayKey);
  const [initialized, setInitialized] = useState(false);

  const { data: sessions = [], isLoading } = useQuery({
    queryKey: ["training-sessions", "records-150"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=150"),
  });

  const validSessions = useMemo(
    () =>
      sessions.filter(
        (s) =>
          (s.status === "done" || s.status === "active") && s.source !== "rest",
      ),
    [sessions],
  );

  // 按日期聚合当天的训练场次
  const sessionsByDate = useMemo(() => {
    const map = new Map<string, TrainingSession[]>();
    for (const s of validSessions) {
      const list = map.get(s.session_date);
      if (list) list.push(s);
      else map.set(s.session_date, [s]);
    }
    return map;
  }, [validSessions]);

  // 首次数据加载后：优先选中本月最近一个训练日；本月没练则留今天
  useEffect(() => {
    if (initialized || isLoading) return;
    const latestInMonth = validSessions.find((s) =>
      s.session_date.startsWith(currentMonthKey),
    );
    if (latestInMonth) {
      setSelectedDate(latestInMonth.session_date);
    }
    setInitialized(true);
  }, [initialized, isLoading, validSessions, currentMonthKey]);

  const latestOverallDate = validSessions[0]?.session_date ?? null;

  const monthSessions = useMemo(
    () => validSessions.filter((s) => s.session_date.startsWith(monthKey)),
    [validSessions, monthKey],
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
    const offset = (firstDay.getDay() + 6) % 7;
    const cells: ({ day: number; date: string } | null)[] = [];
    for (let i = 0; i < offset; i += 1) cells.push(null);
    for (let day = 1; day <= daysInMonth; day += 1) {
      const date = `${monthKey}-${String(day).padStart(2, "0")}`;
      cells.push({ day, date });
    }
    return cells;
  }, [monthKey]);

  function changeMonth(delta: number) {
    const next = shiftMonth(monthKey, delta);
    if (next > currentMonthKey) return;
    setMonthKey(next);
    const latestInNext = validSessions.find((s) => s.session_date.startsWith(next));
    if (latestInNext) {
      setSelectedDate(latestInNext.session_date);
    } else if (next === currentMonthKey) {
      setSelectedDate(todayKey);
    } else {
      setSelectedDate(`${next}-01`);
    }
  }

  function jumpToLatestMonth() {
    if (!latestOverallDate) return;
    setMonthKey(latestOverallDate.slice(0, 7));
    setSelectedDate(latestOverallDate);
  }

  const daySessions = useMemo(
    () => sessionsByDate.get(selectedDate) ?? [],
    [sessionsByDate, selectedDate],
  );

  const selectedLabel = `${selectedDate.slice(5)} ${formatWeekday(selectedDate)}`;

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3 rise-in">
      {/* 顶栏 */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() =>
              window.history.length > 1 ? navigate(-1) : navigate("/training")
            }
            aria-label="返回"
            className="pressable grid h-9 w-9 place-items-center rounded-md border border-line bg-elevated text-ink"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <h1 className="font-display text-lg font-bold tracking-tight">训练日历</h1>
        </div>

        {selectedDate !== todayKey && (
          <button
            type="button"
            onClick={() => {
              setMonthKey(currentMonthKey);
              setSelectedDate(todayKey);
            }}
            className="pressable rounded-lg bg-tint px-2.5 py-1 text-[11px] font-bold text-accent-text"
          >
            回今天
          </button>
        )}
      </div>

      {/* 上半屏：带部位标签的紧凑训练月历 */}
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
          <div className="text-center">
            <p className="text-[14.5px] font-extrabold text-ink">
              {formatMonthTitle(monthKey)}
            </p>
            <p className="num mt-0.5 text-[10.5px] font-medium text-muted">
              {monthOverview.sessions > 0 ? (
                <>
                  {monthOverview.sessions} 场
                  {monthOverview.minutes > 0 ? ` · ${monthOverview.minutes} 分` : ""}
                  {monthOverview.volumeKg > 0
                    ? ` · ${Math.round(monthOverview.volumeKg * weightFactor).toLocaleString("zh-CN")} ${unitLabel}`
                    : ""}
                </>
              ) : (
                "本月暂无记录"
              )}
            </p>
          </div>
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

        {/* 日期格子（带部位微标 & 多场角标） */}
        <div className="mt-1.5 grid grid-cols-7 gap-y-1 text-center">
          {calendarCells.map((cell, idx) => {
            if (!cell) return <span key={`empty-${idx}`} />;
            const list = sessionsByDate.get(cell.date);
            const hasTrain = Boolean(list && list.length > 0);
            const isSelected = selectedDate === cell.date;
            const isToday = cell.date === todayKey;
            const tag = list?.[0] ? shortCalendarTag(list[0]) : null;
            const count = list?.length ?? 0;

            return (
              <button
                key={cell.date}
                type="button"
                onClick={() => setSelectedDate(cell.date)}
                className="pressable relative mx-auto flex h-11 w-10 flex-col items-center justify-center rounded-xl"
              >
                <span
                  className={`num relative grid h-7 w-7 place-items-center rounded-full text-[12px] font-semibold ${
                    isSelected
                      ? "bg-accent font-bold text-accent-ink"
                      : hasTrain
                        ? "bg-tint font-bold text-accent-text"
                        : isToday
                          ? "border border-line font-bold text-ink"
                          : "text-muted"
                  }`}
                >
                  {cell.day}
                  {count > 1 && (
                    <span className="num absolute -right-1 -top-0.5 grid h-3.5 min-w-3.5 place-items-center rounded-full bg-ink px-0.5 text-[8px] font-extrabold text-bg">
                      {count}
                    </span>
                  )}
                </span>
                <span
                  className={`mt-1 h-2.5 text-[9px] font-bold leading-none ${
                    isSelected && hasTrain
                      ? "text-accent-text"
                      : hasTrain
                        ? "text-accent-text/80"
                        : "text-transparent"
                  }`}
                >
                  {tag || "·"}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* 下半屏：直接展开选中日期的训练详情 */}
      <section className="mt-4 flex-1">
        <div className="flex items-center justify-between px-0.5">
          <p className="num text-[12.5px] font-extrabold text-ink">{selectedLabel}</p>
          {daySessions.length > 1 && (
            <span className="num text-[11px] font-semibold text-muted">
              共 {daySessions.length} 场
            </span>
          )}
        </div>

        {isLoading ? (
          <p className="mt-6 text-center text-sm text-muted">加载中…</p>
        ) : daySessions.length === 0 ? (
          <div className="mt-2.5 rounded-2xl border border-line bg-elevated px-4 py-6 text-center">
            <p className="text-[13.5px] font-semibold text-muted">
              {selectedDate === todayKey ? "今天还没开练" : "这天没有训练记录"}
            </p>
            <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
              {selectedDate === todayKey && (
                <Link
                  to="/"
                  className="pressable rounded-xl bg-accent px-4 py-2 text-[12.5px] font-extrabold text-accent-ink"
                >
                  去今日页开练 ›
                </Link>
              )}
              {monthSessions.length === 0 && latestOverallDate && (
                <button
                  type="button"
                  onClick={jumpToLatestMonth}
                  className="pressable rounded-xl border border-line bg-bg px-3.5 py-2 text-[12px] font-bold text-ink"
                >
                  跳到最近训练日（{latestOverallDate.slice(5)}）›
                </button>
              )}
            </div>
          </div>
        ) : (
          <div className="mt-2.5 space-y-3.5">
            {daySessions.map((session) => {
              const vol = sessionVolumeKg(session);
              const moves = new Set(
                session.sets
                  .filter((s) => s.completed)
                  .map((s) => s.exercise_name),
              ).size;
              const result = sessionResultLine(session, sessions, weightUnit);
              const trend = volumeTrend(session, sessions);
              const isActive = session.status === "active";

              return (
                <div key={session.id} className="space-y-2.5">
                  {/* 场次摘要卡 */}
                  <div className="rounded-2xl border border-line bg-elevated px-4 py-3.5">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <h2 className="truncate font-display text-[17px] font-extrabold text-ink">
                            {sessionHeadline(session)}
                          </h2>
                          {isActive && (
                            <span className="shrink-0 rounded bg-tint px-1.5 py-0.5 text-[10px] font-bold text-accent-text">
                              进行中 {session.progress.done}/{session.progress.total}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 whitespace-nowrap text-[11.5px] text-muted">
                          <span className="num">{moves}</span> 个动作 ·{" "}
                          <span className="num">{session.progress.done}</span> 组
                          {vol > 0 &&
                          session.duration_minutes != null &&
                          session.duration_minutes >= 1
                            ? ` · ${session.duration_minutes} 分钟`
                            : ""}
                        </p>
                      </div>

                      <div className="shrink-0 text-right">
                        {vol > 0 ? (
                          <div className="flex items-center justify-end gap-1">
                            <span className="num text-[17px] font-extrabold text-ink">
                              {Math.round(vol * weightFactor).toLocaleString("zh-CN")}
                            </span>
                            <span className="text-[11px] font-bold text-muted">
                              {unitLabel}
                            </span>
                            {(trend === "up" || trend === "down") && (
                              <TrendMark trend={trend} />
                            )}
                          </div>
                        ) : (
                          <span className="num text-[13px] font-bold text-muted">
                            {session.duration_minutes != null && session.duration_minutes >= 1
                              ? `${session.duration_minutes} 分钟`
                              : `${session.progress.done} 组`}
                          </span>
                        )}
                      </div>
                    </div>

                    {result && (
                      <div className="mt-2.5 flex items-center gap-1.5 rounded-xl bg-tint/70 px-3 py-1.5 text-[11.5px] font-bold text-accent-text">
                        <Sparkles className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{result}</span>
                      </div>
                    )}

                    {/* 动作与组次明细（无内框平铺） */}
                    <div className="mt-2.5">
                      <SessionExerciseList
                        session={session}
                        sessions={sessions}
                        variant="flat"
                        onOpenExercise={(exName) =>
                          navigate(`/training/exercise/${encodeURIComponent(exName)}`)
                        }
                      />
                    </div>

                    {/* 底部操作 */}
                    <div className="mt-2 flex items-center justify-end gap-2 border-t border-line pt-2.5">
                      {isActive ? (
                        <Link
                          to="/"
                          className="pressable rounded-lg bg-accent px-3 py-1.5 text-[12px] font-extrabold text-accent-ink"
                        >
                          回到今日继续打卡 ›
                        </Link>
                      ) : (
                        <button
                          type="button"
                          onClick={() =>
                            navigate(`/coach/review/${session.id}`, {
                              state: { from: location.pathname },
                            })
                          }
                          className="pressable inline-flex items-center gap-1.5 rounded-lg bg-tint px-3 py-1.5 text-[12px] font-bold text-accent-text"
                        >
                          <MessageSquare className="h-3.5 w-3.5" />
                          找教练深聊这场
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
