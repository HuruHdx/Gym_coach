import { forwardRef, useEffect, useMemo, useRef, useState } from "react";
import { normalizeBodyMuscle } from "./BodyAnatomySvg";
import { usePreferencesStore, weightUnitLabel } from "../store/preferences";
import { useSkinStore } from "../store/skin";
import type { TrainingPeriodReport, TrainingSession } from "../types";

const WEEK_LABELS = ["一", "二", "三", "四", "五", "六", "日"] as const;

export type ReportPosterMuscle = {
  muscle: string;
  count: number;
  pct: number;
};

type Props = {
  report: TrainingPeriodReport;
  sessions: TrainingSession[];
  periodVolumeKg: number;
  sortedMuscles: ReportPosterMuscle[];
};

function md(iso: string): string {
  const parts = iso.split("-");
  if (parts.length < 3) return iso;
  return `${parts[1]}.${parts[2]}`;
}

function addDays(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  date.setDate(date.getDate() + days);
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function inPeriod(session: TrainingSession, report: TrainingPeriodReport): boolean {
  if ((session.status !== "done" && session.status !== "active") || session.source === "rest") {
    return false;
  }
  return session.session_date >= report.start_date && session.session_date <= report.end_date;
}

function leadMuscleChar(daySessions: TrainingSession[]): string | null {
  const counts = new Map<string, number>();
  for (const session of daySessions) {
    for (const set of session.sets) {
      if (!set.completed || set.is_warmup) continue;
      const muscle = normalizeBodyMuscle(set.muscle);
      if (!muscle) continue;
      counts.set(muscle, (counts.get(muscle) || 0) + 1);
    }
    if (counts.size === 0) {
      const split = normalizeBodyMuscle(session.split_label);
      if (split) counts.set(split, (counts.get(split) || 0) + 1);
    }
  }
  let best = "";
  let bestCount = 0;
  for (const [muscle, count] of counts) {
    if (count > bestCount) {
      best = muscle;
      bestCount = count;
    }
  }
  return best ? best.slice(0, 1) : null;
}

function quoteLine(report: TrainingPeriodReport): string | null {
  const raw = (report.ai_summary?.headline || report.ai_summary?.next_period_focus || "")
    .replace(/\*\*/g, "")
    .trim();
  if (raw) return raw.length > 42 ? `${raw.slice(0, 42)}…` : raw;
  if (report.stats.sessions > 0) return "本期训练已入账，下期把节奏继续稳住。";
  return null;
}

function formatDelta(pct: number): string {
  const rounded = Math.round(pct);
  if (rounded > 0) return `+${rounded}%`;
  return `${rounded}%`;
}

export const ReportPoster = forwardRef<HTMLDivElement, Props>(function ReportPoster(
  { report, sessions, periodVolumeKg, sortedMuscles },
  ref,
) {
  const frameRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  const { weightUnit } = usePreferencesStore();
  const skin = useSkinStore((s) => s.skin);
  const unitLabel = weightUnitLabel(weightUnit);
  const weightFactor = weightUnit === "jin" ? 2 : 1;
  const lightViolet = skin === "light-violet";
  const accent = lightViolet ? "#8B5CF6" : "var(--accent)";
  const accentSoft = lightViolet ? "#A78BFA" : "var(--accent-text)";

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    const apply = () => setScale(frame.clientWidth / 360);
    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(frame);
    return () => observer.disconnect();
  }, []);

  const periodSessions = useMemo(
    () => sessions.filter((session) => inPeriod(session, report)),
    [sessions, report],
  );

  const weekDays = useMemo(() => {
    return WEEK_LABELS.map((label, index) => {
      const date = addDays(report.start_date, index);
      const daySessions = periodSessions.filter((session) => session.session_date === date);
      return {
        label,
        date,
        trained: daySessions.length > 0,
        mark: leadMuscleChar(daySessions),
      };
    });
  }, [periodSessions, report.start_date]);

  const muscleShare = useMemo(() => {
    const top = sortedMuscles.filter((item) => item.count > 0).slice(0, 5);
    const total = top.reduce((sum, item) => sum + item.count, 0);
    return top.map((item) => ({
      ...item,
      share: total > 0 ? Math.max(6, Math.round((item.count / total) * 100)) : 0,
    }));
  }, [sortedMuscles]);

  const topPr = useMemo(() => {
    const prs = (report.key_lifts || []).filter((lift) => lift.is_pr);
    if (prs.length === 0) return null;
    return [...prs].sort((a, b) => (b.weight ?? 0) - (a.weight ?? 0) || b.delta_kg - a.delta_kg)[0];
  }, [report.key_lifts]);

  const volumeText =
    periodVolumeKg > 0
      ? Math.round(periodVolumeKg * weightFactor).toLocaleString("zh-CN")
      : "—";
  const delta = report.stats.volume_delta_pct;
  const hasDelta = delta != null && Number.isFinite(delta);
  const statBits = [
    report.stats.sessions > 0 ? `${report.stats.sessions} 场训练` : null,
    report.stats.total_sets > 0 ? `${report.stats.total_sets} 组` : null,
    report.stats.total_minutes > 0 ? `${report.stats.total_minutes} 分钟` : null,
  ].filter(Boolean);
  const quote = quoteLine(report);
  const monthTarget = Math.max(report.stats.target_days || 0, 1);
  const monthDone = report.stats.trained_days || report.stats.sessions || 0;
  const monthPct = Math.min(100, Math.round((monthDone / monthTarget) * 100));
  const badge =
    report.is_sealed
      ? "已封板"
      : report.stats.target_days > 0 && report.stats.sessions >= report.stats.target_days
        ? "已达成"
        : "进行中";
  const showPr = Boolean(topPr) || report.stats.pr_count > 0;

  return (
    <div ref={frameRef} style={{ width: "100%", maxWidth: 360, height: 480 * scale, margin: "0 auto" }}>
      <div style={{ width: 360, height: 480, transform: `scale(${scale})`, transformOrigin: "top left" }}>
        <div
          ref={ref}
          className="report-poster-canvas"
          style={{
            width: 360,
            height: 480,
            borderRadius: 20,
            overflow: "hidden",
            position: "relative",
            color: "#F4F4F5",
            background: "#09090B",
            fontFamily: "var(--font-sans)",
            border: "1px solid rgba(255, 255, 255, 0.1)",
            boxShadow: "0 18px 44px rgba(0, 0, 0, 0.65)",
          }}
        >
          <img
            src="/poster/weekly-report-bg.webp"
            alt=""
            loading="eager"
            decoding="sync"
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              objectPosition: "center",
              pointerEvents: "none",
              userSelect: "none",
            }}
          />

          <div
            style={{
              position: "absolute",
              inset: 0,
              pointerEvents: "none",
              background: `radial-gradient(ellipse 58% 42% at 86% 8%, ${
                lightViolet ? "rgba(139, 92, 246, 0.22)" : "rgb(var(--accent-rgb) / 0.20)"
              }, transparent 68%)`,
            }}
          />

          <div
            style={{
              position: "absolute",
              inset: 0,
              pointerEvents: "none",
              background:
                "linear-gradient(180deg, rgba(9,9,11,0.18) 0%, rgba(9,9,11,0) 22%, rgba(9,9,11,0.08) 58%, rgba(9,9,11,0.55) 100%)",
            }}
          />

          <div
            style={{
              position: "relative",
              zIndex: 2,
              display: "flex",
              flexDirection: "column",
              height: "100%",
              padding: "16px 14px 16px",
              boxSizing: "border-box",
            }}
          >
            <div style={{ padding: "0 4px", maxWidth: 220 }}>
              <div
                style={{
                  fontSize: 8.5,
                  fontWeight: 800,
                  letterSpacing: "0.12em",
                  color: "rgba(244, 244, 245, 0.78)",
                  textShadow: "0 2px 10px rgba(0, 0, 0, 0.8)",
                  whiteSpace: "nowrap",
                }}
              >
                GYM COACH · {report.period === "month" ? "MONTHLY REPORT" : "WEEKLY REPORT"}
              </div>
              <div
                style={{
                  marginTop: 6,
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                }}
              >
                <div
                  className="num"
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    letterSpacing: "0.08em",
                    color: "#FAFAFA",
                    textShadow: "0 2px 8px rgba(0, 0, 0, 0.75)",
                  }}
                >
                  {md(report.start_date)} — {md(report.end_date)}
                </div>
                <div
                  style={{
                    flexShrink: 0,
                    padding: "4px 8px 5px",
                    borderRadius: 7,
                    background:
                      "linear-gradient(145deg, rgba(228, 228, 231, 0.22) 0%, rgba(82, 82, 91, 0.42) 46%, rgba(24, 24, 27, 0.78) 100%)",
                    border: `1px solid ${lightViolet ? "rgba(167, 139, 250, 0.55)" : "rgba(255, 255, 255, 0.28)"}`,
                    boxShadow:
                      "inset 0 1px 0 rgba(255, 255, 255, 0.38), 0 6px 14px rgba(0, 0, 0, 0.45)",
                  }}
                >
                  <div
                    style={{
                      fontSize: 9,
                      fontWeight: 800,
                      letterSpacing: "0.12em",
                      color: "#F4F4F5",
                      lineHeight: 1,
                    }}
                  >
                    {badge}
                  </div>
                </div>
              </div>
            </div>

            <div
              style={{
                marginTop: 14,
                padding: "0 4px",
                width: 204,
              }}
            >
              <div
                style={{
                  fontSize: 9,
                  fontWeight: 700,
                  letterSpacing: "0.16em",
                  color: "rgba(212, 212, 216, 0.72)",
                }}
              >
                周期总容量
              </div>
              <div style={{ marginTop: 4, display: "flex", alignItems: "flex-end", gap: 8 }}>
                <div
                  className="font-num"
                  style={{
                    fontSize: volumeText.length > 6 ? 30 : 36,
                    fontWeight: 800,
                    lineHeight: 0.92,
                    letterSpacing: "-0.03em",
                    color: "#F8FAFC",
                    textShadow:
                      "0 1px 0 rgba(255,255,255,0.28), 0 8px 22px rgba(0,0,0,0.72)",
                  }}
                >
                  {volumeText}
                  {periodVolumeKg > 0 ? (
                    <span
                      style={{
                        marginLeft: 4,
                        fontSize: 12,
                        fontWeight: 700,
                        letterSpacing: "0.04em",
                        color: "rgba(244, 244, 245, 0.78)",
                      }}
                    >
                      {unitLabel}
                    </span>
                  ) : null}
                </div>
                {hasDelta ? (
                  <span
                    className="num"
                    style={{
                      marginBottom: 3,
                      padding: "2px 7px 3px",
                      borderRadius: 999,
                      fontSize: 10,
                      fontWeight: 800,
                      color: (delta ?? 0) >= 0 ? "#6EE7B7" : "#FCA5A5",
                      background:
                        (delta ?? 0) >= 0 ? "rgba(16, 185, 129, 0.18)" : "rgba(248, 113, 113, 0.16)",
                      border:
                        (delta ?? 0) >= 0
                          ? "1px solid rgba(52, 211, 153, 0.38)"
                          : "1px solid rgba(248, 113, 113, 0.32)",
                    }}
                  >
                    {formatDelta(delta ?? 0)}
                  </span>
                ) : null}
              </div>
              {statBits.length > 0 ? (
                <div
                  style={{
                    marginTop: 8,
                    fontSize: 10.5,
                    fontWeight: 650,
                    color: "rgba(228, 228, 231, 0.78)",
                    textShadow: "0 2px 8px rgba(0, 0, 0, 0.7)",
                  }}
                >
                  {statBits.join(" · ")}
                </div>
              ) : null}
            </div>

            <div
              style={{
                marginTop: "auto",
                display: "flex",
                flexDirection: "column",
                gap: 8,
              }}
            >
              <div
                style={{
                  borderRadius: 14,
                  padding: "10px 12px 11px",
                  background: "rgba(12, 12, 16, 0.72)",
                  border: "1px solid rgba(255, 255, 255, 0.12)",
                  boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.10), 0 10px 24px rgba(0, 0, 0, 0.38)",
                }}
              >
                <div
                  style={{
                    fontSize: 9,
                    fontWeight: 800,
                    letterSpacing: "0.14em",
                    color: accentSoft,
                  }}
                >
                  {report.period === "month" ? "本月频率" : "本周节奏"}
                </div>

                {report.period === "week" ? (
                  <div
                    style={{
                      marginTop: 7,
                      display: "grid",
                      gridTemplateColumns: "repeat(7, 1fr)",
                      gap: 5,
                    }}
                  >
                    {weekDays.map((day) => (
                      <div key={day.date} style={{ textAlign: "center" }}>
                        <div
                          style={{
                            height: 32,
                            borderRadius: 999,
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "center",
                            background: day.trained
                              ? lightViolet
                                ? "rgba(139, 92, 246, 0.28)"
                                : "rgb(var(--accent-rgb) / 0.26)"
                              : "rgba(255, 255, 255, 0.05)",
                            border: day.trained
                              ? `1px solid ${lightViolet ? "rgba(167, 139, 250, 0.55)" : "rgb(var(--accent-rgb) / 0.48)"}`
                              : "1px solid rgba(255, 255, 255, 0.08)",
                            boxShadow: day.trained
                              ? `0 0 12px ${lightViolet ? "rgba(139, 92, 246, 0.35)" : "rgb(var(--accent-rgb) / 0.28)"}`
                              : "none",
                            color: day.trained ? "#FAFAFA" : "rgba(161, 161, 170, 0.7)",
                            fontSize: day.mark ? 12 : 11,
                            fontWeight: 800,
                          }}
                        >
                          {day.trained ? day.mark || "·" : "·"}
                        </div>
                        <div
                          style={{
                            marginTop: 3,
                            fontSize: 8.5,
                            fontWeight: 700,
                            color: day.trained ? "rgba(244, 244, 245, 0.82)" : "rgba(161, 161, 170, 0.62)",
                          }}
                        >
                          {day.label}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ marginTop: 8 }}>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "baseline",
                        justifyContent: "space-between",
                        gap: 8,
                      }}
                    >
                      <span className="num" style={{ fontSize: 12, fontWeight: 800, color: "#FAFAFA" }}>
                        {monthDone}/{report.stats.target_days || monthTarget} 天
                      </span>
                      <span className="num" style={{ fontSize: 10, fontWeight: 700, color: "rgba(212,212,216,0.72)" }}>
                        打卡 {report.stats.sessions} 场
                      </span>
                    </div>
                    <div
                      style={{
                        marginTop: 7,
                        height: 7,
                        borderRadius: 999,
                        overflow: "hidden",
                        background: "rgba(255, 255, 255, 0.08)",
                      }}
                    >
                      <div
                        style={{
                          width: `${monthPct}%`,
                          height: "100%",
                          borderRadius: 999,
                          background: `linear-gradient(90deg, ${accent} 0%, ${accentSoft} 100%)`,
                          boxShadow: `0 0 10px ${lightViolet ? "rgba(139, 92, 246, 0.45)" : "rgb(var(--accent-rgb) / 0.40)"}`,
                        }}
                      />
                    </div>
                  </div>
                )}

                <div
                  style={{
                    marginTop: 10,
                    fontSize: 9,
                    fontWeight: 800,
                    letterSpacing: "0.14em",
                    color: accentSoft,
                  }}
                >
                  肌群分布
                </div>
                {muscleShare.length > 0 ? (
                  <>
                    <div
                      style={{
                        marginTop: 6,
                        display: "flex",
                        gap: 2,
                        height: 8,
                        overflow: "hidden",
                        borderRadius: 999,
                        background: "rgba(255, 255, 255, 0.06)",
                        boxShadow: `0 0 12px ${lightViolet ? "rgba(139, 92, 246, 0.22)" : "rgb(var(--accent-rgb) / 0.18)"}`,
                      }}
                    >
                      {muscleShare.map((item, index) => (
                        <div
                          key={item.muscle}
                          style={{
                            width: `${item.share}%`,
                            height: "100%",
                            background: index % 2 === 0 ? accent : accentSoft,
                            opacity: 1 - index * 0.16,
                          }}
                        />
                      ))}
                    </div>
                    <div
                      style={{
                        marginTop: 5,
                        display: "flex",
                        flexWrap: "wrap",
                        gap: "2px 8px",
                        fontSize: 8.5,
                        fontWeight: 700,
                        color: "rgba(212, 212, 216, 0.78)",
                      }}
                    >
                      {muscleShare.map((item) => (
                        <span key={item.muscle} className="num">
                          {item.muscle} {item.share}%
                        </span>
                      ))}
                    </div>
                  </>
                ) : (
                  <div style={{ marginTop: 6, fontSize: 10, color: "rgba(161, 161, 170, 0.72)" }}>
                    本期还没有可汇总的部位记录
                  </div>
                )}
              </div>

              {showPr ? (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    padding: "8px 10px",
                    borderRadius: 12,
                    background: "rgba(12, 12, 16, 0.78)",
                    border: `1px solid ${lightViolet ? "rgba(167, 139, 250, 0.42)" : "rgb(var(--accent-rgb) / 0.36)"}`,
                    boxShadow: `0 0 16px ${lightViolet ? "rgba(139, 92, 246, 0.18)" : "rgb(var(--accent-rgb) / 0.16)"}`,
                  }}
                >
                  <span
                    style={{
                      flexShrink: 0,
                      padding: "3px 6px",
                      borderRadius: 6,
                      fontSize: 8.5,
                      fontWeight: 900,
                      letterSpacing: "0.08em",
                      color: "#09090B",
                      background: accentSoft,
                    }}
                  >
                    NEW PR
                  </span>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        fontSize: 11.5,
                        fontWeight: 800,
                        color: "#FAFAFA",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {topPr?.exercise_name || "本期突破"}
                    </div>
                    <div
                      className="num"
                      style={{
                        marginTop: 1,
                        fontSize: 9.5,
                        fontWeight: 700,
                        color: "rgba(212, 212, 216, 0.78)",
                      }}
                    >
                      {topPr
                        ? `${topPr.load}${topPr.delta_label ? ` · ${topPr.delta_label}` : ""}`
                        : `${report.stats.pr_count} 项突破`}
                    </div>
                  </div>
                </div>
              ) : null}

              {quote ? (
                <div
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 8,
                    padding: "9px 11px",
                    borderRadius: 13,
                    background: "rgba(8, 8, 11, 0.82)",
                    border: "1px solid rgba(255, 255, 255, 0.12)",
                    boxShadow: "inset 0 1px 0 rgba(255, 255, 255, 0.10)",
                  }}
                >
                  <SparkleIcon color={accentSoft} />
                  <div
                    style={{
                      flex: 1,
                      minWidth: 0,
                      fontSize: 11,
                      fontWeight: 700,
                      lineHeight: 1.4,
                      color: "#F4F4F5",
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                    }}
                  >
                    {quote}
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
});

function SparkleIcon({ color }: { color: string }) {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" style={{ flexShrink: 0, marginTop: 1 }} aria-hidden="true">
      <path d="M12 2L14.3 9.7L22 12L14.3 14.3L12 22L9.7 14.3L2 12L9.7 9.7L12 2Z" fill={color} />
    </svg>
  );
}
