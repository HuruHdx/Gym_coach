import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { ChevronLeft, ChevronRight, Sparkles } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { SessionDetailSheet } from "../components/training/SessionDetailSheet";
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
const DAY_PILL_SPRING = { type: "spring" as const, stiffness: 380, damping: 32 };
const DAY_SESSION_PREVIEW = 2;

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
  const [monthDir, setMonthDir] = useState(0);
  const [selectedDate, setSelectedDate] = useState<string>(todayKey);
  const [initialized, setInitialized] = useState(false);
  const [showAllDaySessions, setShowAllDaySessions] = useState(false);
  const [detailSession, setDetailSession] = useState<TrainingSession | null>(null);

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

  useEffect(() => {
    setShowAllDaySessions(false);
  }, [selectedDate]);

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
    setMonthDir(delta);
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
    const nextMonth = latestOverallDate.slice(0, 7);
    setMonthDir(nextMonth >= monthKey ? 1 : -1);
    setMonthKey(nextMonth);
    setSelectedDate(latestOverallDate);
  }

  function goToday() {
    setMonthDir(currentMonthKey >= monthKey ? 1 : -1);
    setMonthKey(currentMonthKey);
    setSelectedDate(todayKey);
  }

  const daySessions = useMemo(
    () => sessionsByDate.get(selectedDate) ?? [],
    [sessionsByDate, selectedDate],
  );
  const visibleDaySessions = showAllDaySessions
    ? daySessions
    : daySessions.slice(0, DAY_SESSION_PREVIEW);
  const hiddenDayCount = Math.max(0, daySessions.length - DAY_SESSION_PREVIEW);

  const selectedLabel = `${selectedDate.slice(5)} ${formatWeekday(selectedDate)}`;

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 吸顶极简顶栏（月历本体保持可滚动，避免挤压下方记录） */}
      <header className="sticky top-0 z-20 -mx-4 flex items-center justify-between gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2">
          <BackButton
            variant="glass"
            onClick={() =>
              window.history.length > 1 ? navigate(-1) : navigate("/training")
            }
          />
          <h1 className="font-display text-lg font-bold tracking-tight text-[var(--text-primary)]">
            训练日历
          </h1>
        </div>

        {selectedDate !== todayKey && (
          <button
            type="button"
            onClick={goToday}
            className="pressable rounded-full border border-[var(--glass-border)] bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-bold text-[var(--accent-text)]"
          >
            回今天
          </button>
        )}
      </header>

      {/* 上半屏：带部位标签的紧凑训练月历 */}
      <section className="smoked-glass mt-1.5 rounded-[22px] p-4">
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={() => changeMonth(-1)}
            aria-label="上一月"
            className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--glass-border)] bg-[var(--surface-control)] text-[var(--text-primary)]"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <div className="text-center">
            <p className="text-[14.5px] font-extrabold text-[var(--text-primary)]">
              {formatMonthTitle(monthKey)}
            </p>
            <p className="font-num mt-0.5 text-[10.5px] font-medium text-[var(--accent-text)]">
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
            className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--glass-border)] bg-[var(--surface-control)] text-[var(--text-primary)] disabled:opacity-30"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>

        {/* 星期头 */}
        <div className="mt-3 grid grid-cols-7 text-center text-[10.5px] font-semibold text-[var(--text-secondary)]">
          {WEEKDAYS.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>

        {/* 日期格子（数字 + 部位合入微光圆圈） */}
        <motion.div
          key={monthKey}
          initial={{ opacity: 0, x: monthDir * 18 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: 0.18 }}
          className="mt-2 grid grid-cols-7 gap-y-1.5 text-center"
        >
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
                className="pressable relative mx-auto grid h-10 w-10 place-items-center"
              >
                {isSelected ? (
                  <motion.span
                    layoutId="calendar-day-pill"
                    className="absolute inset-0 rounded-full bg-[var(--accent-primary)] shadow-[0_0_12px_var(--accent-glow)]"
                    transition={DAY_PILL_SPRING}
                  />
                ) : (
                  <span
                    className={`absolute inset-0 rounded-full ${
                      hasTrain
                        ? "border border-[rgb(var(--accent-rgb)/0.26)] bg-[var(--accent-soft)]"
                        : isToday
                          ? "border border-[var(--border-subtle)]"
                          : ""
                    }`}
                  />
                )}
                <span
                  className={`relative z-10 flex h-10 w-10 flex-col items-center justify-center ${
                    isSelected
                      ? "text-[var(--accent-ink)]"
                      : hasTrain || isToday
                        ? "text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)]"
                  }`}
                >
                  <span className="font-num text-[12px] font-semibold leading-none">
                    {cell.day}
                  </span>
                  {hasTrain && (
                    <span
                      className={`mt-0.5 text-[9px] font-bold leading-none ${
                        isSelected
                          ? "text-[var(--accent-ink)]"
                          : "text-[var(--accent-text)]"
                      }`}
                    >
                      {tag}
                    </span>
                  )}
                </span>
                {count > 1 && (
                  <span className="font-num absolute -right-0.5 -top-0.5 z-20 grid h-3.5 min-w-3.5 place-items-center rounded-full bg-[var(--text-primary)] px-0.5 text-[8px] font-extrabold text-[var(--bg-canvas)]">
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </motion.div>
      </section>

      {/* 下半屏：极薄战报摘要卡，点击打开场次抽屉 */}
      <section className="mt-4 flex-1">
        <motion.div
          key={selectedDate}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.16 }}
        >
          <div className="flex items-center justify-between px-0.5">
            <p className="font-num text-[12.5px] font-extrabold text-[var(--text-primary)]">
              {selectedLabel}
            </p>
            {daySessions.length > 1 && (
              <span className="font-num text-[11px] font-semibold text-[var(--text-secondary)]">
                共 {daySessions.length} 场
              </span>
            )}
          </div>

          {isLoading ? (
            <p className="mt-6 text-center text-sm text-[var(--text-secondary)]">加载中…</p>
          ) : daySessions.length === 0 ? (
            <div className="smoked-glass mt-2.5 rounded-[20px] px-4 py-5 text-center">
              <p className="text-[13.5px] font-semibold text-[var(--text-secondary)]">
                {selectedDate === todayKey ? "今天还没开练" : "这天没有训练记录"}
              </p>
              <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
                {selectedDate === todayKey && (
                  <Link
                    to="/"
                    className="cta-primary pressable rounded-full px-4 py-2 text-[12.5px] font-extrabold"
                  >
                    去今日页开练
                  </Link>
                )}
                {monthSessions.length === 0 && latestOverallDate && (
                  <button
                    type="button"
                    onClick={jumpToLatestMonth}
                    className="pressable smoked-glass rounded-full px-3.5 py-2 text-[12px] font-bold text-[var(--text-primary)]"
                  >
                    跳到最近训练日
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="mt-2.5 space-y-2">
              {visibleDaySessions.map((session) => {
                const vol = sessionVolumeKg(session);
                const moves = new Set(
                  session.sets
                    .filter((s) => s.completed)
                    .map((s) => s.exercise_name),
                ).size;
                const result = sessionResultLine(session, sessions, weightUnit);
                const trend = volumeTrend(session, sessions);
                const isActive = session.status === "active";
                const minutes =
                  session.duration_minutes != null && session.duration_minutes >= 1
                    ? session.duration_minutes
                    : null;

                return (
                  <button
                    key={session.id}
                    type="button"
                    onClick={() => setDetailSession(session)}
                    className="pressable smoked-glass w-full rounded-[20px] px-3.5 py-3 text-left"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <h2 className="truncate font-display text-[15.5px] font-extrabold text-[var(--text-primary)]">
                            {sessionHeadline(session)}
                          </h2>
                          {isActive && (
                            <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--accent-text)]">
                              进行中 {session.progress.done}/{session.progress.total}
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 whitespace-nowrap text-[11.5px] text-[var(--text-secondary)]">
                          <span className="font-num">{moves}</span> 个动作 ·{" "}
                          <span className="font-num">{session.progress.done}</span> 组
                          {minutes != null ? (
                            <>
                              {" · "}
                              <span className="font-num">{minutes}</span> 分钟
                            </>
                          ) : null}
                        </p>
                      </div>

                      <div className="flex shrink-0 items-center gap-1">
                        <div className="text-right">
                          {vol > 0 ? (
                            <div className="flex items-center justify-end gap-1">
                              <span className="font-num text-[17px] font-extrabold text-[var(--text-primary)]">
                                {Math.round(vol * weightFactor).toLocaleString("zh-CN")}
                              </span>
                              <span className="text-[11px] font-bold text-[var(--text-secondary)]">
                                {unitLabel}
                              </span>
                              {(trend === "up" || trend === "down") && (
                                <TrendMark trend={trend} />
                              )}
                            </div>
                          ) : (
                            <span className="font-num text-[13px] font-bold text-[var(--text-secondary)]">
                              {minutes != null ? `${minutes} 分钟` : `${session.progress.done} 组`}
                            </span>
                          )}
                        </div>
                        <ChevronRight
                          size={16}
                          className="shrink-0 text-[var(--text-secondary)]"
                        />
                      </div>
                    </div>

                    {result && (
                      <div className="mt-2 flex items-center gap-1.5 rounded-full bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-bold text-[var(--accent-text)]">
                        <Sparkles className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{result}</span>
                      </div>
                    )}
                  </button>
                );
              })}

              {hiddenDayCount > 0 && (
                <button
                  type="button"
                  onClick={() => setShowAllDaySessions((open) => !open)}
                  className="pressable mx-auto flex rounded-full border border-[var(--glass-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-[11.5px] font-bold text-[var(--accent-text)]"
                >
                  {showAllDaySessions
                    ? "收起当天其余场次 ⌃"
                    : `查看当天其余 ${hiddenDayCount} 场 ⌄`}
                </button>
              )}
            </div>
          )}
        </motion.div>
      </section>

      {detailSession &&
        createPortal(
          <SessionDetailSheet
            session={detailSession}
            sessions={sessions}
            onClose={() => setDetailSession(null)}
            onOpenExercise={(name) => {
              setDetailSession(null);
              navigate(`/training/exercise/${encodeURIComponent(name)}`);
            }}
          />,
          document.body,
        )}
    </div>
  );
}
