import { forwardRef, useEffect, useRef, useState } from "react";
import type { SetLog, TrainingSession } from "../types";

export type PosterRecord = { name: string; detail: string };

export type PosterModel = {
  dateLabel: string;
  tag: string;
  heroLine1: string;
  heroLine2: string;
  subtitle: string;
  stampMain: string;
  stampSub: string;
  sets: number;
  minutes: number | null;
  kcal: string | null;
  records: PosterRecord[];
  streak: number;
  quote: string;
};

const WEEK = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

function leadName(session: TrainingSession): string {
  const counts = new Map<string, number>();
  for (const set of session.sets) {
    if (!set.completed) continue;
    const muscle = (set.muscle || "").trim();
    if (!muscle) continue;
    counts.set(muscle, (counts.get(muscle) || 0) + 1);
  }
  let best = "";
  let bestCount = 0;
  for (const [muscle, count] of counts) {
    if (count > bestCount) {
      best = muscle;
      bestCount = count;
    }
  }
  const split = (session.split_label || "").replace(/训$/, "").trim();
  return (best || split || "今日").replace(/部$/, "");
}

function dateLabel(iso: string): string {
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return iso;
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${month}·${day} ${WEEK[date.getDay()]}`;
}

function isEarlier(a: TrainingSession, b: TrainingSession): boolean {
  if (a.session_date !== b.session_date) return a.session_date < b.session_date;
  return a.id < b.id;
}

type Effort = { weight: number; reps: number; score: number };

function bestEffort(sets: SetLog[], name: string): Effort | null {
  let best: Effort | null = null;
  for (const set of sets) {
    if (!set.completed || set.is_warmup || set.exercise_name !== name) continue;
    const reps = set.actual_reps ?? 0;
    const weight = set.actual_weight != null && set.actual_weight > 0 ? set.actual_weight : 0;
    const score = weight > 0 && reps > 0 ? weight * (1 + reps / 30) : reps;
    if (score <= 0) continue;
    if (!best || ((weight > 0) === (best.weight > 0) ? score > best.score : weight > 0)) {
      best = { weight, reps, score };
    }
  }
  return best;
}

function num(value: number): string {
  const rounded = Math.round(value * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : String(rounded);
}

function effortDetail(prev: Effort, current: Effort): string {
  if (prev.weight > 0 && current.weight > 0) {
    return `${num(prev.weight)}kg×${prev.reps} → ${num(current.weight)}kg×${current.reps}`;
  }
  if (current.reps > prev.reps) return `+${current.reps - prev.reps}次`;
  return "新高";
}

function breakthroughs(current: TrainingSession, history: TrainingSession[] | undefined): PosterRecord[] {
  const older = (history || []).filter(
    (item) => item.id !== current.id && item.status === "done" && isEarlier(item, current),
  );
  const names = [...new Set(current.sets.filter((set) => set.completed).map((set) => set.exercise_name))];
  const found: PosterRecord[] = [];
  for (const name of names) {
    const now = bestEffort(current.sets, name);
    if (!now) continue;
    let prev: Effort | null = null;
    for (const item of older) {
      const best = bestEffort(item.sets, name);
      if (best && (best.weight > 0) === (now.weight > 0) && (!prev || best.score > prev.score)) {
        prev = best;
      }
    }
    if (!prev || now.score <= prev.score) continue;
    found.push({ name, detail: effortDetail(prev, now) });
  }
  return found;
}

function dominantFeeling(session: TrainingSession): string | null {
  const rank: Record<string, number> = { 力竭: 3, 合适: 2, 轻松: 1 };
  let best: string | null = null;
  for (const set of session.sets) {
    if (!set.completed || !set.feeling || !(set.feeling in rank)) continue;
    if (!best || rank[set.feeling] > rank[best]) best = set.feeling;
  }
  return best;
}

function quoteLine(
  headline?: string | null,
  comment?: string | null,
  coach?: string,
  summary?: string | null,
): string {
  const raw =
    (headline || "").trim() ||
    (comment || "").trim() ||
    (coach || "").trim() ||
    (summary || "").trim();
  const clean = raw.replace(/\*\*/g, "").trim();
  if (!clean) return "今天按计划稳稳拿下，继续保持这份节奏。";
  const sentence = clean.split(/[。！？\n]/).map((part) => part.trim()).find(Boolean) || clean;
  return sentence.length > 34 ? `${sentence.slice(0, 34)}…` : sentence;
}

function resolveKcal(session: TrainingSession, fallbackKcal?: number | null): string | null {
  const min = session.estimated_kcal_min;
  const max = session.estimated_kcal_max;
  if (min != null && max != null && min > 0 && max > 0) {
    return String(Math.round((min + max) / 2));
  }
  if (min != null && min > 0) return String(Math.round(min));
  if (max != null && max > 0) return String(Math.round(max));
  if (fallbackKcal != null && fallbackKcal > 0) return String(Math.round(fallbackKcal));
  return null;
}

export function buildPosterModel(
  current: TrainingSession,
  history: TrainingSession[] | undefined,
  streak: number,
  coach: string,
  fallbackKcal?: number | null,
): PosterModel {
  const muscle = leadName(current);
  const records = breakthroughs(current, history);
  const feeling = dominantFeeling(current);
  const tagName = (current.split_label || muscle).replace(/训$/, "").trim() || muscle;

  let heroLine1 = "IRON";
  let heroLine2 = "VICTORY";
  let subtitle = `${tagName}训完胜 · 计划达成`;
  let stampMain = "VICTORY";
  let stampSub = "大获全胜";

  if (records.length > 0) {
    heroLine1 = "LIMIT";
    heroLine2 = "BROKEN";
    subtitle = `${tagName}训突破 · ${records[0].name}新高`;
    stampMain = `PR +${records.length}`;
    stampSub = "限界突破";
  } else if (current.session_outcome === "有突破") {
    heroLine1 = "LIMIT";
    heroLine2 = "BROKEN";
    subtitle = `${tagName}训突破 · 状态在线`;
    stampMain = "NEW PR";
    stampSub = "限界突破";
  } else if (feeling === "力竭") {
    heroLine1 = "MAX";
    heroLine2 = "EFFORT";
    subtitle = `${tagName}训力竭 · 强度拉满`;
    stampMain = "ALL OUT";
    stampSub = "力竭完胜";
  } else if (current.session_outcome === "偏吃力") {
    heroLine1 = "GRIT";
    heroLine2 = "DONE";
    subtitle = `${tagName}训硬扛 · 咬牙拿下`;
    stampMain = "FINISH";
    stampSub = "硬扛到底";
  }

  return {
    dateLabel: dateLabel(current.session_date),
    tag: `${tagName} · ${current.status === "done" ? "已完成" : "进行中"}`,
    heroLine1,
    heroLine2,
    subtitle,
    stampMain,
    stampSub,
    sets: current.sets.filter((set) => set.completed).length,
    minutes: current.duration_minutes != null && current.duration_minutes >= 1 ? current.duration_minutes : null,
    kcal: resolveKcal(current, fallbackKcal),
    records,
    streak,
    quote: quoteLine(current.insight?.headline, current.insight?.comment, coach, current.summary),
  };
}

export const TrainingPoster = forwardRef<HTMLDivElement, { model: PosterModel }>(function TrainingPoster(
  { model },
  ref,
) {
  const frameRef = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    const apply = () => setScale(frame.clientWidth / 360);
    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(frame);
    return () => observer.disconnect();
  }, []);

  const topPr = model.records[0] ?? null;

  return (
    <div ref={frameRef} style={{ width: "100%", maxWidth: 360, height: 480 * scale, margin: "0 auto" }}>
      <div style={{ width: 360, height: 480, transform: `scale(${scale})`, transformOrigin: "top left" }}>
        <div
          ref={ref}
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
          {/* 固定招牌底图（保留 Olympia 聚光灯舞台 + 人物 + 烟雾火花） */}
          <img
            src="/poster/olympia-victory.jpg"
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

          {/* 轻度左底暗角兜底，确保左侧文字与底部玻璃卡在任意截图场景都高对比 */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              pointerEvents: "none",
              background:
                "linear-gradient(180deg, rgba(9,9,11,0.12) 0%, rgba(9,9,11,0) 24%, rgba(9,9,11,0) 58%, rgba(9,9,11,0.62) 100%)",
            }}
          />

          {/* 左上：品牌 + 日期状态条（避开顶部正中 OLYMPIA 徽标） */}
          <div
            style={{
              position: "absolute",
              top: 19,
              left: 20,
              maxWidth: 146,
              zIndex: 2,
            }}
          >
            <div
              style={{
                fontSize: 15,
                fontWeight: 800,
                letterSpacing: "0.07em",
                color: "#FAFAFA",
                lineHeight: 1.05,
                textShadow: "0 2px 10px rgba(0, 0, 0, 0.8)",
              }}
            >
              GYM COACH
            </div>
            <div
              style={{
                marginTop: 5,
                display: "flex",
                alignItems: "center",
                gap: 5,
                fontSize: 8.5,
                fontWeight: 600,
                letterSpacing: "0.04em",
                color: "rgba(244, 244, 245, 0.72)",
              }}
            >
              <span
                style={{
                  width: 5,
                  height: 5,
                  borderRadius: "50%",
                  background: "#E11D48",
                  boxShadow: "0 0 6px rgba(225, 29, 72, 0.85)",
                  flexShrink: 0,
                }}
              />
              <span style={{ whiteSpace: "nowrap" }}>
                {model.dateLabel} · {model.tag}
              </span>
            </div>
          </div>

          {/* 左侧主视觉：大字报标题 + 中文副标 + 斜红橡胶印章 */}
          <div
            style={{
              position: "absolute",
              top: 84,
              left: 20,
              width: 162,
              zIndex: 2,
            }}
          >
            <div
              style={{
                fontFamily: '"Arial Narrow", "Impact", "Helvetica Neue", var(--font-sans)',
                fontSize: 39,
                fontWeight: 900,
                lineHeight: 0.94,
                letterSpacing: "-0.02em",
                color: "#FFFFFF",
                textTransform: "uppercase",
                textShadow: "0 4px 18px rgba(0, 0, 0, 0.88)",
              }}
            >
              <div>{model.heroLine1}</div>
              <div style={{ marginTop: 2 }}>{model.heroLine2}</div>
            </div>

            <div
              style={{
                marginTop: 8,
                fontSize: 13,
                fontWeight: 800,
                letterSpacing: "0.03em",
                color: "#F4F4F5",
                lineHeight: 1.25,
                textShadow: "0 2px 10px rgba(0, 0, 0, 0.9)",
              }}
            >
              {model.subtitle}
            </div>

            {/* 斜盖喜报赤红印章 */}
            <div
              style={{
                marginTop: 12,
                display: "inline-flex",
                alignItems: "center",
                padding: "4px 9px 5px 10px",
                borderRadius: 6,
                background:
                  "linear-gradient(145deg, rgba(220, 38, 38, 0.94) 0%, rgba(153, 27, 27, 0.94) 100%)",
                border: "1.5px solid rgba(254, 202, 202, 0.72)",
                boxShadow:
                  "0 0 0 1.5px rgba(185, 28, 28, 0.85), 0 8px 18px rgba(0, 0, 0, 0.65)",
                transform: "rotate(-4.5deg)",
                transformOrigin: "left center",
              }}
            >
              <span
                className="num"
                style={{
                  fontFamily: '"Arial Narrow", "Impact", "Helvetica Neue", var(--font-sans)',
                  fontSize: model.stampMain.length > 6 ? 17 : 21,
                  fontWeight: 900,
                  letterSpacing: "0.01em",
                  color: "#FFFFFF",
                  lineHeight: 1,
                }}
              >
                {model.stampMain}
              </span>
              <span
                style={{
                  marginLeft: 6,
                  paddingLeft: 5,
                  borderLeft: "1px solid rgba(255, 255, 255, 0.3)",
                  writingMode: "vertical-rl",
                  fontSize: 7.5,
                  fontWeight: 700,
                  letterSpacing: "0.08em",
                  color: "rgba(255, 255, 255, 0.94)",
                  lineHeight: 1.05,
                }}
              >
                {model.stampSub}
              </span>
            </div>
          </div>

          {/* 底部熏黑网格玻璃数据面板 + 教练总结金框 + 跨边连胜胶囊 */}
          <div
            style={{
              position: "absolute",
              left: 16,
              right: 16,
              bottom: 24,
              zIndex: 3,
              borderRadius: 15,
              padding: "14px 12px 24px",
              backgroundColor: "rgba(14, 14, 18, 0.88)",
              backgroundImage: [
                "linear-gradient(rgba(255, 255, 255, 0.032) 1px, transparent 1px)",
                "linear-gradient(90deg, rgba(255, 255, 255, 0.032) 1px, transparent 1px)",
                "linear-gradient(165deg, rgba(255, 255, 255, 0.06) 0%, rgba(14, 14, 18, 0.88) 46%, rgba(9, 9, 12, 0.96) 100%)",
              ].join(", "),
              backgroundSize: "14px 14px, 14px 14px, 100% 100%",
              border: "1px solid rgba(255, 255, 255, 0.14)",
              boxShadow:
                "inset 0 1px 0 rgba(255, 255, 255, 0.16), 0 14px 32px rgba(0, 0, 0, 0.72)",
            }}
          >
            {/* 3 核心数据格：完成组数 / 训练时长 / 热量消耗 */}
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr 1fr",
                gap: 6,
                textAlign: "center",
              }}
            >
              <MetricCell value={String(model.sets)} unit="SETS" label="完成组数" />
              <MetricCell
                value={model.minutes != null ? String(model.minutes) : "—"}
                unit={model.minutes != null ? "MIN" : ""}
                label="训练时长"
              />
              <MetricCell
                value={model.kcal ?? "—"}
                unit={model.kcal != null ? "KCAL" : ""}
                label="热量消耗"
              />
            </div>

            {/* 中间微金描边框：AI 教练总结话术 */}
            <div
              style={{
                marginTop: 12,
                display: "flex",
                alignItems: "center",
                gap: 8,
                padding: "8px 11px",
                borderRadius: 9,
                background:
                  "linear-gradient(90deg, rgba(217, 165, 76, 0.12) 0%, rgba(16, 16, 20, 0.78) 22%, rgba(16, 16, 20, 0.78) 78%, rgba(217, 165, 76, 0.12) 100%)",
                border: "1px solid rgba(217, 165, 76, 0.42)",
                boxShadow: "inset 0 0 12px rgba(217, 165, 76, 0.08)",
              }}
            >
              <SparkleIcon />
              <div
                style={{
                  flex: 1,
                  minWidth: 0,
                  textAlign: "center",
                  paddingRight: 14,
                }}
              >
                <div
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    color: "#FAFAFA",
                    lineHeight: 1.4,
                    display: "-webkit-box",
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: "vertical",
                    overflow: "hidden",
                  }}
                >
                  {model.quote}
                </div>
                <div
                  style={{
                    marginTop: 2.5,
                    fontSize: 8,
                    fontWeight: 600,
                    letterSpacing: topPr ? "0.03em" : "0.1em",
                    color: topPr ? "#E7C582" : "rgba(212, 212, 216, 0.52)",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {topPr ? `PR · ${topPr.name} ${topPr.detail}` : "COACH SUMMARY // GYM COACH"}
                </div>
              </div>
            </div>

            {/* 跨底边悬浮连胜胶囊 */}
            <div
              style={{
                position: "absolute",
                left: "50%",
                bottom: -16,
                transform: "translateX(-50%)",
                display: "inline-flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                padding: "4px 16px 5px",
                borderRadius: 999,
                background: "linear-gradient(180deg, #1E1E24 0%, #101014 100%)",
                border: "1px solid rgba(255, 255, 255, 0.16)",
                boxShadow:
                  "inset 0 1px 0 rgba(255, 255, 255, 0.14), 0 6px 16px rgba(0, 0, 0, 0.78)",
                whiteSpace: "nowrap",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 5,
                  fontSize: 10,
                  fontWeight: 800,
                  letterSpacing: "0.06em",
                  color: "#FAFAFA",
                  lineHeight: 1.15,
                }}
              >
                <FlameIcon />
                <span className="num">{model.streak} DAYS STREAK</span>
              </div>
              <div
                style={{
                  marginTop: 1.5,
                  fontSize: 7.5,
                  fontWeight: 600,
                  letterSpacing: "0.08em",
                  color: "#8E8E98",
                  lineHeight: 1.1,
                }}
              >
                已连续打卡 {model.streak} 天 // GYM COACH
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
});

function MetricCell({ value, unit, label }: { value: string; unit: string; label: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center" }}>
      <div
        style={{
          display: "inline-flex",
          alignItems: "baseline",
          justifyContent: "center",
          gap: 2,
          lineHeight: 1,
        }}
      >
        <span
          className="num"
          style={{
            fontFamily: '"Arial Narrow", "Impact", "Helvetica Neue", var(--font-sans)',
            fontSize: 25,
            fontWeight: 900,
            color: "#FFFFFF",
            letterSpacing: "-0.01em",
            textShadow: "0 0 14px rgba(239, 68, 68, 0.3)",
          }}
        >
          {value}
        </span>
        {unit ? (
          <span
            style={{
              fontFamily: '"Arial Narrow", "Helvetica Neue", var(--font-sans)',
              fontSize: 10.5,
              fontWeight: 800,
              color: "#E4E4E7",
              letterSpacing: "0.02em",
            }}
          >
            {unit}
          </span>
        ) : null}
      </div>
      <div
        style={{
          marginTop: 5,
          fontSize: 9,
          fontWeight: 600,
          letterSpacing: "0.06em",
          color: "#9A9AA6",
        }}
      >
        {label}
      </div>
    </div>
  );
}

function SparkleIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      style={{ flexShrink: 0 }}
      aria-hidden="true"
    >
      <path
        d="M12 2L14.3 9.7L22 12L14.3 14.3L12 22L9.7 14.3L2 12L9.7 9.7L12 2Z"
        fill="#F5C56B"
      />
    </svg>
  );
}

function FlameIcon() {
  return (
    <svg
      width="10"
      height="11"
      viewBox="0 0 20 22"
      fill="none"
      style={{ flexShrink: 0 }}
      aria-hidden="true"
    >
      <path
        d="M11.6 1.2C11.9 5.1 9.2 6.9 7.8 8.7C6.8 9.9 6.5 11.4 7.1 12.6C5.6 11.7 5.2 9.9 5.5 8.2C2.9 10.1 1.6 12.9 2.2 15.8C2.9 19 5.9 21 9.6 21C14.3 21 18 17.5 18 12.8C18 8.3 15.4 3.8 11.6 1.2Z"
        fill="#F97316"
      />
      <path
        d="M10.4 10.4C10.4 12.4 9 13.4 8.3 14.5C7.6 15.6 8 17.2 9.4 17.8C11.5 18.6 13.8 17.1 13.8 14.8C13.8 12.9 12.4 11.3 10.4 10.4Z"
        fill="#FDE047"
      />
    </svg>
  );
}
