import { MALE_ANATOMY, type AnatomySlug } from "./bodyAnatomyData";

export const BODY_MUSCLES = ["胸", "背", "肩", "臀", "腿", "臂", "核心"] as const;
export type BodyMuscle = (typeof BODY_MUSCLES)[number];
export type BodyFace = "front" | "back";
export type BodyAnatomyMode = "heatmap" | "focus";

const SLUG_TO_MUSCLE: Partial<Record<AnatomySlug, BodyMuscle>> = {
  chest: "胸",
  "upper-back": "背",
  "lower-back": "背",
  trapezius: "背",
  deltoids: "肩",
  gluteal: "臀",
  quadriceps: "腿",
  hamstring: "腿",
  adductors: "腿",
  calves: "腿",
  tibialis: "腿",
  biceps: "臂",
  triceps: "臂",
  forearm: "臂",
  abs: "核心",
  obliques: "核心",
};

const MUSCLE_TO_SLUGS: Record<BodyMuscle, AnatomySlug[]> = {
  胸: ["chest"],
  背: ["upper-back", "lower-back", "trapezius"],
  肩: ["deltoids"],
  臀: ["gluteal"],
  腿: ["quadriceps", "hamstring", "adductors", "calves", "tibialis"],
  臂: ["biceps", "triceps", "forearm"],
  核心: ["abs", "obliques"],
};

export function slugsForFocus(
  muscle: string | null | undefined,
  subRegion?: string | null,
): AnatomySlug[] {
  const sub = (subRegion || "").trim();
  if (sub) {
    const picked = new Set<AnatomySlug>();
    if (/上胸|中胸|下胸|胸中缝/.test(sub)) picked.add("chest");
    if (/背阔|中上背/.test(sub)) picked.add("upper-back");
    if (/下背|竖脊/.test(sub)) picked.add("lower-back");
    if (/斜方/.test(sub)) picked.add("trapezius");
    if (/三角|肩前|肩中|肩后|肩部|肩袖/.test(sub)) picked.add("deltoids");
    if (/臀/.test(sub)) picked.add("gluteal");
    if (/股四/.test(sub)) picked.add("quadriceps");
    if (/腘绳/.test(sub)) picked.add("hamstring");
    if (/内收|外展/.test(sub)) picked.add("adductors");
    if (/小腿/.test(sub)) picked.add("calves");
    if (/二头/.test(sub)) picked.add("biceps");
    if (/三头/.test(sub)) picked.add("triceps");
    if (/前臂/.test(sub)) picked.add("forearm");
    if (/腹直/.test(sub)) picked.add("abs");
    if (/腹斜/.test(sub)) picked.add("obliques");
    if (/核心/.test(sub)) {
      picked.add("abs");
      picked.add("obliques");
    }
    if (picked.size > 0) return Array.from(picked);
  }
  const canonical = normalizeBodyMuscle(muscle);
  return canonical ? MUSCLE_TO_SLUGS[canonical] : [];
}

/** 将中文肌群 / 别名归一到七大类 */
export function normalizeBodyMuscle(raw: string | null | undefined): BodyMuscle | null {
  const t = (raw || "").trim();
  if (!t) return null;
  if ((BODY_MUSCLES as readonly string[]).includes(t)) return t as BodyMuscle;
  if (/胸|pec/i.test(t)) return "胸";
  if (/背|阔背|斜方|竖脊|lat|rhomboid/i.test(t)) return "背";
  if (/肩|三角|delt|rotator/i.test(t)) return "肩";
  if (/臀|glute|abductor/i.test(t)) return "臀";
  if (/腿|股|腘|小腿|内收|quad|hamstring|calf|calves|adductor|shin/i.test(t)) return "腿";
  if (/臂|二头|三头|前臂|肱|bicep|tricep|forearm|brachialis/i.test(t)) return "臂";
  if (/核心|腹|腰|ab|oblique|core/i.test(t)) return "核心";
  return null;
}

export function preferredFaceForMuscle(muscle: BodyMuscle | null): BodyFace {
  if (muscle === "背" || muscle === "臀") return "back";
  return "front";
}

type Props = {
  mode: BodyAnatomyMode;
  face: BodyFace;
  /** heatmap: 各肌群热度 0～1；focus: 主练 1 / 协同 ~0.45 */
  levels: Partial<Record<BodyMuscle, number>>;
  /** focus 模式精细肌群覆盖（按 AnatomySlug 独立点亮） */
  slugLevels?: Partial<Record<AnatomySlug, number>>;
  active?: string | null;
  onSelect?: (muscle: BodyMuscle) => void;
  className?: string;
  /** 紧凑双小人用更小尺寸 */
  compact?: boolean;
};

function paintFor(
  level: number,
  isActive: boolean,
  mode: BodyAnatomyMode,
  isMuscle: boolean,
): { fill: string; opacity: number; stroke: string; strokeOpacity: number } {
  if (!isMuscle) {
    return {
      fill: "var(--line-strong)",
      opacity: 0.25,
      stroke: "var(--surface)",
      strokeOpacity: 0.6,
    };
  }
  if (level <= 0) {
    return {
      fill: "var(--line-strong)",
      opacity: isActive ? 0.55 : 0.36,
      stroke: isActive ? "var(--accent)" : "var(--surface)",
      strokeOpacity: isActive ? 0.9 : 0.7,
    };
  }
  if (mode === "focus") {
    if (isActive || level >= 0.8) {
      return {
        fill: "var(--accent)",
        opacity: 0.94,
        stroke: "var(--surface)",
        strokeOpacity: 0.75,
      };
    }
    return {
      fill: "var(--macro-carbs, #d97e14)",
      opacity: 0.68,
      stroke: "var(--surface)",
      strokeOpacity: 0.75,
    };
  }
  let opacity = 0.28;
  if (isActive) opacity = 0.98;
  else if (level >= 0.75) opacity = 0.92;
  else if (level >= 0.45) opacity = 0.68;
  else if (level >= 0.2) opacity = 0.46;

  return {
    fill: "var(--accent)",
    opacity,
    stroke: isActive ? "var(--accent)" : "var(--surface)",
    strokeOpacity: isActive ? 1 : 0.7,
  };
}

export function BodyAnatomySvg({
  mode,
  face,
  levels,
  slugLevels,
  active,
  onSelect,
  className,
  compact,
}: Props) {
  const sideData = MALE_ANATOMY[face];
  const clickable = Boolean(onSelect);
  const sizeClass =
    className || (compact ? "h-[168px] w-auto" : "h-[216px] w-auto");

  return (
    <svg
      viewBox={sideData.vb}
      className={`${sizeClass} select-none`}
      aria-hidden={mode === "focus" ? true : undefined}
      aria-label={mode === "heatmap" ? `人体${face === "front" ? "正面" : "背面"}热力` : undefined}
    >
      {/* 外轮廓剪影 */}
      {sideData.o.map((d, idx) => (
        <path
          key={`outline-${face}-${idx}`}
          d={d}
          fill="var(--surface)"
          stroke="var(--line-strong)"
          strokeWidth={3}
          strokeOpacity={0.75}
          strokeLinejoin="round"
        />
      ))}

      {/* 精细肌群分块 */}
      {sideData.m.map((part) => {
        const mappedMuscle = SLUG_TO_MUSCLE[part.s];
        const isMuscle = Boolean(mappedMuscle);
        const level = slugLevels
          ? (slugLevels[part.s] ?? 0)
          : mappedMuscle
            ? (levels[mappedMuscle] ?? 0)
            : 0;
        const isActive = Boolean(mappedMuscle && active === mappedMuscle);
        const paint = paintFor(level, isActive, mode, isMuscle);
        const canTap = clickable && Boolean(mappedMuscle);

        return (
          <g
            key={`${face}-${part.s}`}
            className={canTap ? "cursor-pointer" : undefined}
            role={canTap ? "button" : undefined}
            tabIndex={canTap ? 0 : undefined}
            aria-label={canTap && mappedMuscle ? mappedMuscle : undefined}
            onClick={
              canTap && mappedMuscle
                ? (e) => {
                    e.stopPropagation();
                    onSelect?.(mappedMuscle);
                  }
                : undefined
            }
            onKeyDown={
              canTap && mappedMuscle
                ? (e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelect?.(mappedMuscle);
                    }
                  }
                : undefined
            }
          >
            {part.p.map((d, idx) => (
              <path
                key={`${part.s}-${idx}`}
                d={d}
                fill={paint.fill}
                fillOpacity={paint.opacity}
                stroke={paint.stroke}
                strokeOpacity={paint.strokeOpacity}
                strokeWidth={1.6}
                strokeLinejoin="round"
                className="transition-[fill-opacity,fill] duration-state"
              />
            ))}
          </g>
        );
      })}
    </svg>
  );
}
