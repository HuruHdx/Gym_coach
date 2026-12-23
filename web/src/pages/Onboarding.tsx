import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  Building2,
  Dumbbell,
  Flame,
  Home,
  Loader,
  PersonStanding,
  Target,
  TrendingUp,
  Zap,
} from "lucide-react";
import { DateWheelPickerSheet, WheelPickerSheet, numberRange } from "../components/WheelPickerSheet";
import { api } from "../lib/api";
import {
  ACTIVITY_LEVELS,
  DAY_OPTIONS,
  EXPERIENCES,
  GOALS,
  INJURY_PRESETS,
  SCENES,
  inferActivityLevel,
  preferencesForScene,
  type SceneId,
} from "../lib/profileOptions";
import { formatBirthDateLabel } from "../lib/profileView";
import type { ActivityLevel, Experience, Goal } from "../types";

type Props = { onDone: () => void };
type Dir = "next" | "prev";

const TOTAL = 6;

/** 选完停一下再走，让人看清自己的选择落到了哪里。 */
const ADVANCE_MS = 220;

const THINKING_STEPS = ["读取你的画像", "从动作库里挑", "按目标排组次"];

const PAGE_EASE = [0.25, 1, 0.5, 1] as const;

const pageVariants = {
  enter: (d: Dir) => ({ x: d === "next" ? 24 : -24, opacity: 0 }),
  center: { x: 0, opacity: 1 },
  exit: (d: Dir) => ({ x: d === "next" ? -24 : 24, opacity: 0 }),
};

const titleVariants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.14, ease: PAGE_EASE } },
};

const cascadeList = {
  hidden: {},
  show: {
    transition: { staggerChildren: 0.045, delayChildren: 0.04 },
  },
};

const cascadeListTight = {
  hidden: {},
  show: {
    transition: { staggerChildren: 0.045, delayChildren: 0.03 },
  },
};

const cascadeItem = {
  hidden: { opacity: 0, y: 10 },
  show: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.12, ease: PAGE_EASE },
  },
};

const SELECTED_GLOW = {
  boxShadow:
    "inset 0 1px 0 rgb(var(--accent-rgb) / 0.22), inset 0 0 18px rgb(var(--accent-rgb) / 0.12), 0 0 12px var(--accent-glow)",
} as const;

function cardTone(selected: boolean) {
  return selected ? "border border-accent/50 bg-tint" : "smoked-glass";
}

export function Onboarding({ onDone }: Props) {
  const [step, setStep] = useState(0);
  const [dir, setDir] = useState<Dir>("next");

  const [goal, setGoal] = useState<Goal>("增肌");
  const [experience, setExperience] = useState<Experience>("进阶");
  const [days, setDays] = useState(4);
  const [activityLevel, setActivityLevel] = useState<ActivityLevel>("moderate");
  const [activityTouched, setActivityTouched] = useState(false);
  const [scene, setScene] = useState<SceneId>("gym");
  const [parts, setParts] = useState<string[]>([]);
  const [injuryNote, setInjuryNote] = useState("");
  const [weight, setWeight] = useState<number | null>(null);
  const [height, setHeight] = useState<number | null>(null);
  const [gender, setGender] = useState<string | null>(null);
  const [birthDate, setBirthDate] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [bodyPicker, setBodyPicker] = useState<"weight" | "height" | "birth" | null>(null);

  const weightOptions = useMemo(() => numberRange(40, 150, 0.5), []);
  const heightOptions = useMemo(() => numberRange(140, 210, 1), []);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );

  const go = useCallback(
    (to: number) => {
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = null;
      setDir(to > step ? "next" : "prev");
      setStep(Math.max(0, Math.min(TOTAL - 1, to)));
    },
    [step],
  );

  /** 单选：记下选择，短暂停顿后自己往前走。 */
  const pickAndAdvance = useCallback((apply: () => void) => {
    apply();
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      setDir("next");
      setStep((s) => Math.min(TOTAL - 1, s + 1));
      timer.current = null;
    }, ADVANCE_MS);
  }, []);

  function togglePart(tag: string) {
    setParts((prev) => (prev.includes(tag) ? prev.filter((x) => x !== tag) : [...prev, tag]));
  }

  async function saveDisplayName() {
    const nick = displayName.trim();
    if (!nick) return;
    await api("/api/auth/me", {
      method: "PATCH",
      body: JSON.stringify({ display_name: nick.slice(0, 40) }),
    });
  }

  async function submit(payload: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await api("/api/profile", { method: "POST", body: JSON.stringify(payload) });
      await saveDisplayName();
      onDone();
    } catch (e) {
      // 409 = 画像已存在（刷新重进），直接放行
      if (String(e).includes("409")) {
        try {
          await saveDisplayName();
        } catch {
          /* ignore */
        }
        onDone();
      } else {
        setError(String(e));
        setBusy(false);
      }
    }
  }

  function basePayload(includeBodyRequired: boolean) {
    const validWeight =
      weight != null && Number.isFinite(weight) && weight > 30 && weight < 300
        ? Math.round(weight * 10) / 10
        : null;
    const validHeight =
      height != null && Number.isFinite(height) && height > 100 && height < 250
        ? Math.round(height)
        : null;
    return {
      goal,
      experience,
      weight_kg: includeBodyRequired ? validWeight : validWeight,
      height_cm: includeBodyRequired ? validHeight : validHeight,
      gender,
      birth_date: birthDate,
      activity_level: activityLevel,
      days_per_week: days,
      session_minutes: null,
      preferences: preferencesForScene(scene),
      injuries: injuryNote.trim() ? [...parts, injuryNote.trim()] : parts,
    };
  }

  function finish() {
    if (busy) return;
    if (weight == null || !Number.isFinite(weight) || weight <= 30 || weight >= 300) {
      setError("请先选择体重");
      return;
    }
    if (height == null || !Number.isFinite(height) || height <= 100 || height >= 250) {
      setError("请先选择身高");
      return;
    }
    void submit(basePayload(true));
  }

  function skip() {
    if (busy) return;
    // 保留前面步骤已选的目标/经验/节奏/场地/避伤，不重置为默认模板
    void submit(basePayload(false));
  }

  return (
    <div className="noise canvas-ambient-top mx-auto flex h-dvh max-w-md flex-col bg-bg pt-[env(safe-area-inset-top)]">
      <div className="relative z-10 flex min-h-0 flex-1 flex-col">
        {/* ---- 顶部：进度 + 跳过 ---- */}
        <header className="shrink-0 px-page pt-5">
          <div className="flex items-center justify-between gap-3">
            <span className="num text-[10px] font-semibold tracking-[0.1em] text-soft">
              {String(step + 1).padStart(2, "0")} / {String(TOTAL).padStart(2, "0")}
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={skip}
              className="pressable -mr-1 px-1 py-1 text-[11px] font-semibold text-muted disabled:opacity-40"
            >
              跳过
            </button>
          </div>
          <div className="mt-2 flex gap-1" aria-hidden>
            {Array.from({ length: TOTAL }, (_, i) => {
              const on = i <= step;
              return (
                <span key={i} className="relative h-0.5 flex-1 rounded-full bg-line">
                  <motion.span
                    className="absolute inset-0 origin-left rounded-full bg-accent"
                    initial={false}
                    animate={{ scaleX: on ? 1 : 0 }}
                    transition={{ duration: 0.28, ease: PAGE_EASE }}
                    style={{
                      boxShadow: on ? "0 0 10px var(--accent-glow)" : "none",
                    }}
                  />
                </span>
              );
            })}
          </div>
        </header>

        {/* ---- 主内容：切屏时整屏滑入 ---- */}
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
          <AnimatePresence mode="wait" custom={dir}>
            <motion.div
              key={step}
              custom={dir}
              variants={pageVariants}
              initial="enter"
              animate="center"
              exit="exit"
              transition={{ duration: 0.22, ease: PAGE_EASE }}
              className="flex min-h-0 flex-1 flex-col"
            >
              {step === 0 && (
                <Question title="你的目标是？" sub="决定组次区间和强度，之后可以改">
                  {GOALS.map((item) => (
                    <OptionRow
                      key={item.value}
                      icon={<GoalIcon goal={item.value} />}
                      title={item.value}
                      sub={item.sub}
                      selected={goal === item.value}
                      onClick={() => pickAndAdvance(() => setGoal(item.value))}
                    />
                  ))}
                </Question>
              )}

              {step === 1 && (
                <Question title="练了多久了？" sub="决定每周容量和加重步进">
                  {EXPERIENCES.map((item) => (
                    <OptionRow
                      key={item.value}
                      icon={<LevelIcon level={item.value} />}
                      title={item.value}
                      sub={item.sub}
                      selected={experience === item.value}
                      onClick={() => pickAndAdvance(() => setExperience(item.value))}
                    />
                  ))}
                </Question>
              )}

              {step === 2 && (
                <Question title="你的训练节奏" sub="决定每周练几天和日常活动量，单次练多久排课时随时说" compact>
                  <motion.p variants={cascadeItem} className="text-[11px] font-semibold tracking-wide text-soft">
                    每周几天
                  </motion.p>
                  <motion.div variants={cascadeListTight} className="mt-2 grid grid-cols-3 gap-2">
                    {DAY_OPTIONS.map((item) => (
                      <NumberTile
                        key={item}
                        value={item}
                        unit="天"
                        selected={days === item}
                        onClick={() => {
                          setDays(item);
                          if (!activityTouched) setActivityLevel(inferActivityLevel(item));
                        }}
                      />
                    ))}
                  </motion.div>

                  <motion.p
                    variants={cascadeItem}
                    className="mt-5 text-[11px] font-semibold tracking-wide text-soft"
                  >
                    平时日常活动量（算每天热量参考用）
                  </motion.p>
                  <motion.div variants={cascadeList} className="mt-2 grid grid-cols-2 gap-2">
                    {ACTIVITY_LEVELS.map((item) => {
                      const on = activityLevel === item.value;
                      return (
                        <motion.button
                          key={item.value}
                          type="button"
                          variants={cascadeItem}
                          whileTap={{ scale: 0.98 }}
                          onClick={() => {
                            setActivityTouched(true);
                            setActivityLevel(item.value);
                          }}
                          style={on ? SELECTED_GLOW : undefined}
                          className={`rounded-2xl px-3 py-2.5 text-left ${cardTone(on)}`}
                        >
                          <span className={`block text-[12.5px] font-semibold ${on ? "text-accent-text" : "text-ink"}`}>
                            {item.label}
                          </span>
                          <span className="mt-0.5 block text-[10.5px] text-muted">{item.sub}</span>
                        </motion.button>
                      );
                    })}
                  </motion.div>
                </Question>
              )}

              {step === 3 && (
                <Question title="平时在哪儿练？" sub="决定能给你排哪些动作" tall>
                  {SCENES.map((item) => (
                    <SceneCard
                      key={item.id}
                      scene={item.id}
                      title={item.title}
                      sub={item.sub}
                      selected={scene === item.id}
                      onClick={() => pickAndAdvance(() => setScene(item.id))}
                    />
                  ))}
                </Question>
              )}

              {step === 4 && (
                <Question title="有要避开的部位吗？" sub="可多选。没有就往下走" compact>
                  <motion.div variants={cascadeListTight} className="flex flex-wrap gap-2">
                    {INJURY_PRESETS.map((tag) => (
                      <Pill key={tag} selected={parts.includes(tag)} onClick={() => togglePart(tag)}>
                        {tag}
                      </Pill>
                    ))}
                  </motion.div>
                  <motion.div variants={cascadeItem} className="mt-3 rounded-2xl p-1.5 smoked-glass">
                    <input
                      value={injuryNote}
                      onChange={(event) => setInjuryNote(event.target.value)}
                      placeholder="补充一句，例如「左膝术后半年」（可选）"
                      className="w-full rounded-xl bg-bg/70 px-3 py-2.5 text-base text-ink outline-none"
                      style={{ fontSize: 16 }}
                    />
                  </motion.div>
                  <motion.div
                    variants={cascadeItem}
                    className="mt-3 flex items-start gap-2 rounded-2xl bg-done-bg px-3 py-2.5"
                  >
                    <AlertCircle size={13} className="mt-0.5 shrink-0 text-ok" />
                    <p className="text-[11px] font-medium leading-relaxed text-ok">
                      排课时会自动避开相关高负荷动作，并优先安排低关节压力替代方案。
                    </p>
                  </motion.div>
                </Question>
              )}

              {step === 5 && (
                <Question title="最后，身体数据" sub="用于估算训练消耗与每日热量参考，之后也可在「我的」里修改" compact>
                  <motion.label variants={cascadeItem} className="mb-3 block rounded-2xl px-3.5 py-3 smoked-glass">
                    <span className="text-[12.5px] text-muted">
                      怎么称呼你
                      <i className="mt-0.5 block text-[10px] not-italic text-soft">可改；不填会给你一个好听的默认称呼</i>
                    </span>
                    <input
                      type="text"
                      maxLength={40}
                      value={displayName}
                      placeholder="例如：阿虎"
                      onChange={(e) => setDisplayName(e.target.value)}
                      className="mt-2 w-full rounded-xl border-0 bg-bg/70 px-3 py-2.5 font-semibold text-ink outline-none placeholder:text-soft"
                      style={{ fontSize: 16 }}
                    />
                  </motion.label>
                  <motion.div variants={cascadeItem} className="rounded-2xl px-3.5 smoked-glass">
                    <PickerRow
                      label="体重"
                      hint="点开滚动选择，用于算训练消耗与热量"
                      value={weight == null ? "未填" : `${weight.toFixed(1)} kg`}
                      onClick={() => setBodyPicker("weight")}
                    />
                    <PickerRow
                      label="身高"
                      hint="点开滚动选择，用于算基础代谢"
                      value={height == null ? "未填" : `${Math.round(height)} cm`}
                      onClick={() => setBodyPicker("height")}
                    />
                    <div className="flex items-center justify-between gap-3 border-b border-line/70 py-3">
                      <span className="text-[12.5px] text-muted">
                        性别
                        <i className="mt-0.5 block text-[10px] not-italic text-soft">用于计算基础代谢与热量参考</i>
                      </span>
                      <div className="flex gap-1">
                        {(["男", "女"] as const).map((item) => (
                          <Segment key={item} selected={gender === item} onClick={() => setGender(item)}>
                            {item}
                          </Segment>
                        ))}
                        <Segment selected={gender === null} onClick={() => setGender(null)}>
                          不填
                        </Segment>
                      </div>
                    </div>
                    <PickerRow
                      label="出生日期"
                      hint="算年龄，用于每日热量参考"
                      value={formatBirthDateLabel(birthDate)}
                      last
                      onClick={() => setBodyPicker("birth")}
                    />
                  </motion.div>

                  <WheelPickerSheet
                    open={bodyPicker === "weight"}
                    title="选择体重"
                    values={weightOptions}
                    value={weight}
                    unit="kg"
                    format={(v) => v.toFixed(1)}
                    onClose={() => setBodyPicker(null)}
                    onConfirm={(next) => {
                      if (next != null) setWeight(next);
                    }}
                  />
                  <WheelPickerSheet
                    open={bodyPicker === "height"}
                    title="选择身高"
                    values={heightOptions}
                    value={height}
                    unit="cm"
                    format={(v) => String(Math.round(v))}
                    onClose={() => setBodyPicker(null)}
                    onConfirm={(next) => {
                      if (next != null) setHeight(next);
                    }}
                  />
                  <DateWheelPickerSheet
                    open={bodyPicker === "birth"}
                    title="选择出生日期"
                    value={birthDate}
                    onClose={() => setBodyPicker(null)}
                    onConfirm={setBirthDate}
                  />
                </Question>
              )}
            </motion.div>
          </AnimatePresence>
        </div>

        {error && (
          <p className="mx-page mt-2 shrink-0 rounded-2xl px-3 py-2 text-[12px] text-danger smoked-glass">
            {error}
          </p>
        )}

        {/* ---- 底部：一屏一个主按钮 ---- */}
        <footer className="shrink-0 px-page pb-[max(12px,env(safe-area-inset-bottom))] pt-3">
          {step === 5 ? (
            <>
              <button
                type="button"
                disabled={busy}
                onClick={finish}
                className="cta-primary pressable flex w-full items-center justify-center gap-2 rounded-full py-3.5 font-display text-[15px] font-semibold disabled:opacity-60"
              >
                {busy ? (
                  <>
                    <Loader size={15} className="animate-spin" />
                    <ThinkingText />
                  </>
                ) : (
                  "完成，开始第一次训练"
                )}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={skip}
                className="pressable mt-1 w-full py-2.5 text-[12px] font-semibold text-muted disabled:opacity-40"
              >
                暂不填身体数据，直接开始
              </button>
            </>
          ) : (
            <div className="flex gap-2">
              {step > 0 && (
                <button
                  type="button"
                  onClick={() => go(step - 1)}
                  className="smoked-glass pressable w-[78px] shrink-0 rounded-full text-[12.5px] font-semibold text-muted"
                >
                  上一步
                </button>
              )}
              <button
                type="button"
                onClick={() => go(step + 1)}
                className="cta-primary pressable flex-1 rounded-full py-3.5 font-display text-[15px] font-semibold"
              >
                下一步
              </button>
            </div>
          )}
        </footer>

        <AnimatePresence>
          {busy && (
            <motion.div
              key="thinking"
              className="absolute inset-0 z-30 grid place-items-center bg-[var(--mask)] px-page"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
            >
              <ThinkingCard />
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}

/** 提交时的三步文案，只换字，不做位移动画。 */
function ThinkingText() {
  const [i, setI] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setI((n) => (n + 1) % THINKING_STEPS.length), 900);
    return () => window.clearInterval(id);
  }, []);
  return (
    <span key={i} className="ob-breathe">
      {THINKING_STEPS[i]}
    </span>
  );
}

/** 提交时的三步文案，依次亮起。 */
function ThinkingCard() {
  const [lit, setLit] = useState(0);
  useEffect(() => {
    const timers = THINKING_STEPS.map((_, i) =>
      window.setTimeout(() => setLit(i + 1), 220 + i * 480),
    );
    return () => timers.forEach((id) => window.clearTimeout(id));
  }, []);

  return (
    <motion.div
      className="hero-glass w-full max-w-[292px] rounded-[24px] px-5 py-5"
      initial={{ opacity: 0, y: 12, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      transition={{ duration: 0.22, ease: PAGE_EASE }}
    >
      <p className="text-center font-display text-[16px] font-semibold tracking-tight text-ink">
        AI 定制计划
      </p>
      <ul className="mt-4 space-y-2.5">
        {THINKING_STEPS.map((label, i) => {
          const done = lit > i;
          const current = lit === i;
          return (
            <li key={label} className="flex items-center gap-2.5">
              <motion.span
                className={`grid h-6 w-6 shrink-0 place-items-center rounded-full ${
                  done ? "bg-accent text-accent-ink" : "smoked-glass text-muted"
                }`}
                animate={
                  current
                    ? { scale: [1, 1.08, 1], opacity: [0.7, 1, 0.7] }
                    : { scale: 1, opacity: done ? 1 : 0.45 }
                }
                transition={
                  current
                    ? { duration: 0.9, repeat: Infinity, ease: "easeInOut" }
                    : { duration: 0.18 }
                }
                style={
                  done || current
                    ? { boxShadow: "0 0 10px var(--accent-glow)" }
                    : undefined
                }
              >
                {done ? <Tick size={13} /> : <span className="num text-[10px] font-semibold">{i + 1}</span>}
              </motion.span>
              <span
                className={`text-[13px] font-semibold ${
                  done || current ? "text-ink" : "text-muted"
                }`}
              >
                {label}
              </span>
            </li>
          );
        })}
      </ul>
    </motion.div>
  );
}

/* ============================ 零件 ============================ */

function Question({
  title,
  sub,
  children,
  tall,
  compact,
}: {
  title: string;
  sub: string;
  children: React.ReactNode;
  tall?: boolean;
  compact?: boolean;
}) {
  return (
    <motion.div
      className="flex h-full min-h-0 flex-col px-page"
      initial="hidden"
      animate="show"
      variants={{
        hidden: {},
        show: { transition: { staggerChildren: 0.045, delayChildren: 0.01 } },
      }}
    >
      <motion.div variants={titleVariants} className="shrink-0 pt-4">
        <h1 className="font-display text-[26px] font-semibold leading-[1.22] tracking-tight">
          {title}
        </h1>
        <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">{sub}</p>
      </motion.div>
      <motion.div
        variants={cascadeList}
        className={`min-h-0 flex-1 overflow-y-auto overscroll-contain pb-4 ${
          tall ? "mt-4 flex flex-col gap-2" : compact ? "mt-5" : "mt-4 flex flex-col gap-2"
        }`}
      >
        {children}
      </motion.div>
    </motion.div>
  );
}

function OptionRow({
  icon,
  title,
  sub,
  selected,
  onClick,
}: {
  icon: React.ReactNode;
  title: string;
  sub: string;
  selected: boolean;
  onClick: () => void;
}) {
  return (
    <motion.button
      type="button"
      variants={cascadeItem}
      whileTap={{ scale: 0.98 }}
      onClick={onClick}
      aria-pressed={selected}
      style={selected ? SELECTED_GLOW : undefined}
      className={`relative flex shrink-0 items-center gap-3 overflow-hidden rounded-2xl px-3 py-3 text-left ${cardTone(selected)}`}
    >
      {selected && <span className="absolute inset-y-0 left-0 w-[3px] bg-accent" aria-hidden />}
      <span
        className={`grid h-[34px] w-[34px] shrink-0 place-items-center rounded-xl transition-colors duration-state ${
          selected ? "bg-accent text-accent-ink" : "bg-tint text-accent-text"
        }`}
      >
        {selected ? <Tick /> : icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13.5px] font-semibold tracking-tight">{title}</span>
        <span className="mt-0.5 block text-[11px] leading-snug text-muted">{sub}</span>
      </span>
    </motion.button>
  );
}

function SceneCard({
  scene,
  title,
  sub,
  selected,
  onClick,
}: {
  scene: SceneId;
  title: string;
  sub: string;
  selected: boolean;
  onClick: () => void;
}) {
  const Glyph = scene === "gym" ? Dumbbell : scene === "home" ? Home : PersonStanding;
  return (
    <motion.button
      type="button"
      variants={cascadeItem}
      whileTap={{ scale: 0.98 }}
      onClick={onClick}
      aria-pressed={selected}
      style={selected ? SELECTED_GLOW : undefined}
      className={`relative flex flex-1 items-center gap-3 overflow-hidden rounded-2xl px-3.5 text-left ${cardTone(selected)}`}
    >
      <Glyph
        size={104}
        strokeWidth={1.2}
        aria-hidden
        className="ob-drift pointer-events-none absolute -bottom-5 -right-3 opacity-[0.06]"
      />
      <span
        className={`grid h-10 w-10 shrink-0 place-items-center rounded-full transition-colors duration-state ${
          selected ? "bg-accent text-accent-ink" : "smoked-glass text-muted"
        }`}
      >
        {selected ? <Tick size={16} /> : <Glyph size={17} strokeWidth={1.7} />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[14px] font-semibold tracking-tight">{title}</span>
        <span className="mt-0.5 block text-[11px] leading-snug text-muted">{sub}</span>
      </span>
    </motion.button>
  );
}

function NumberTile({
  value,
  unit,
  selected,
  onClick,
}: {
  value: number;
  unit: string;
  selected: boolean;
  onClick: () => void;
}) {
  return (
    <motion.button
      type="button"
      variants={cascadeItem}
      whileTap={{ scale: 0.98 }}
      onClick={onClick}
      aria-pressed={selected}
      style={selected ? SELECTED_GLOW : undefined}
      className={`flex h-[80px] flex-col items-center justify-center gap-0.5 rounded-2xl ${cardTone(selected)}`}
    >
      <b className="num font-num text-[27px] font-semibold leading-none tracking-tight">{value}</b>
      <span className={`text-[10px] font-medium ${selected ? "text-accent-text" : "text-muted"}`}>
        {unit}
      </span>
    </motion.button>
  );
}

function Pill({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <motion.button
      type="button"
      variants={cascadeItem}
      whileTap={{ scale: 0.98 }}
      onClick={onClick}
      aria-pressed={selected}
      style={selected ? SELECTED_GLOW : undefined}
      className={`rounded-full px-3.5 py-2 text-[12.5px] font-semibold ${
        selected ? "border border-accent/50 bg-tint text-accent-text" : "smoked-glass text-ink"
      }`}
    >
      {children}
    </motion.button>
  );
}

function Segment({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <motion.button
      type="button"
      whileTap={{ scale: 0.98 }}
      onClick={onClick}
      aria-pressed={selected}
      style={selected ? SELECTED_GLOW : undefined}
      className={`rounded-full px-2.5 py-1.5 text-[12px] font-semibold ${
        selected ? "border border-accent/50 bg-tint text-accent-text" : "smoked-glass text-ink"
      }`}
    >
      {children}
    </motion.button>
  );
}

function PickerRow({
  label,
  hint,
  value,
  last,
  onClick,
}: {
  label: string;
  hint: string;
  value: string;
  last?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`pressable flex w-full items-center justify-between gap-3 py-3 text-left ${
        last ? "" : "border-b border-line/70"
      }`}
    >
      <span className="text-[12.5px] text-muted">
        {label}
        <i className="mt-0.5 block text-[10px] not-italic text-soft">{hint}</i>
      </span>
      <span className="flex items-center gap-1.5">
        <span className="rounded-xl bg-bg/70 px-2.5 py-1 num font-num text-[15px] font-semibold text-ink">
          {value}
        </span>
        <span className="text-[13px] text-muted" aria-hidden>
          ›
        </span>
      </span>
    </button>
  );
}

/** 描出来的勾，不是淡入 */
function Tick({ size = 15 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M5 12.5 10 17.5 19 7"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="ob-tick"
      />
    </svg>
  );
}

function GoalIcon({ goal }: { goal: Goal }) {
  const Icon = goal === "增肌" ? Dumbbell : goal === "减脂" ? Flame : goal === "力量" ? Zap : Target;
  return <Icon size={17} strokeWidth={1.7} />;
}

function LevelIcon({ level }: { level: Experience }) {
  const Icon = level === "新手" ? Target : level === "进阶" ? TrendingUp : Building2;
  return <Icon size={17} strokeWidth={1.7} />;
}
