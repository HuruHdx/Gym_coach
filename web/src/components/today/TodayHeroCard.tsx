import { memo, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import NumberFlow from "@number-flow/react";
import { ChevronRight, UtensilsCrossed } from "lucide-react";
import { hapticLight } from "../../lib/native";
import {
  defaultMealTypeByHour,
  fetchNutritionDay,
  todayCnDateKey,
} from "../../lib/nutritionApi";
import { SKIN_META, useSkinStore } from "../../store/skin";
import { useThemeDrawerStore } from "../../store/themeDrawer";
import { GlowingCalorieBar } from "../nutrition/GlowingCalorieBar";
import {
  MACRO_COLOR_CARBS,
  MACRO_COLOR_FAT,
  MACRO_COLOR_PROTEIN,
} from "../nutrition/MacroRing";

type HeroMode = "training" | "nutrition";

type Props = {
  showPortrait: boolean;
  children: ReactNode;
};

const HEIGHT_SPRING = { type: "spring" as const, stiffness: 320, damping: 32, mass: 0.85 };
const EASE_OUT = [0.22, 1, 0.36, 1] as const;

/**
 * 首页液态玻璃 Hero 卡：
 * - 训练/饮食双面板常驻挂载于 CSS Grid 同一单元格（self-start 独立测高），
 *   彻底杜绝 AnimatePresence unmount 导致的 1 帧高度塌陷闪烁与底部按钮溢出；
 * - 外层 .hero-glass 随内容自然撑开，仅对正文区做单调平滑高度过渡；
 * - 立绘、遮罩与双层氛围光斑同步渐隐渐显，iOS Safari / 微信 WebView 零闪屏。
 */
export const TodayHeroCard = memo(function TodayHeroCard({ showPortrait, children }: Props) {
  const skin = useSkinStore((s) => s.skin);
  const meta = SKIN_META[skin];
  const navigate = useNavigate();
  const segId = useId();
  const [mode, setMode] = useState<HeroMode>("training");
  const todayKey = todayCnDateKey();

  const trainRef = useRef<HTMLDivElement>(null);
  const dietRef = useRef<HTMLDivElement>(null);
  const [panelHeights, setPanelHeights] = useState<{ train: number; diet: number }>({
    train: 0,
    diet: 0,
  });
  const readyRef = useRef(false);

  useEffect(() => {
    const tEl = trainRef.current;
    const dEl = dietRef.current;
    if (!tEl || !dEl || typeof ResizeObserver === "undefined") return;

    const measure = () => {
      // offsetHeight 不受祖先 Vaul shouldScaleBackground CSS scale 缩放影响，防止关闭抽屉后底部被截断
      const tH = tEl.offsetHeight;
      const dH = dEl.offsetHeight;
      setPanelHeights((prev) =>
        prev.train === tH && prev.diet === dH ? prev : { train: tH, diet: dH },
      );
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(tEl);
    ro.observe(dEl);
    // 下一帧再开启高度弹簧，避免首帧从 0 动画
    const raf = window.requestAnimationFrame(() => {
      readyRef.current = true;
    });
    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, []);

  const { data: dayNutrition } = useQuery({
    queryKey: ["nutrition-day", todayKey],
    queryFn: () => fetchNutritionDay(todayKey),
    staleTime: 30_000,
  });

  const isDiet = mode === "nutrition";
  const showChar = showPortrait && !isDiet;
  const loggedMeals = (dayNutrition?.meals || []).filter((g) => g.entries.length > 0).length;
  const consumed = dayNutrition?.consumed;
  const targets = dayNutrition?.targets;
  const remaining = dayNutrition?.remaining;
  const over = remaining != null && remaining.kcal < 0;

  const targetBodyHeight = isDiet ? panelHeights.diet : panelHeights.train;

  return (
    <div className="hero-glass relative mt-6 overflow-visible rounded-[24px] p-4">
      {/* 双层常驻流光交错淡化 */}
      <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-[24px]">
        <motion.div
          className="absolute inset-0"
          initial={false}
          animate={{ opacity: isDiet ? 0 : 1 }}
          transition={{ duration: 0.28, ease: "easeOut" }}
          style={{
            background:
              "radial-gradient(circle at 80% 48%, var(--accent-glow), transparent 66%)",
          }}
        />
        <motion.div
          className="absolute inset-0"
          initial={false}
          animate={{ opacity: isDiet ? 1 : 0 }}
          transition={{ duration: 0.28, ease: "easeOut" }}
          style={{
            background: [
              "radial-gradient(90% 70% at 18% 12%, var(--accent-glow), transparent 68%)",
              "radial-gradient(70% 55% at 82% 96%, rgb(var(--accent-rgb) / 0.14), transparent 72%)",
            ].join(", "),
          }}
        />
      </div>

      {/* 破框人物立绘：常驻挂载、仅动画 transform/opacity；overflow-x-clip 截断右侧负偏移布局溢出，保留顶部破框 */}
      {showPortrait ? (
        <div
          className="pointer-events-none absolute inset-0 z-10 select-none overflow-x-clip"
          style={{ clipPath: "inset(-120px 0px 0px 0px round 0px 0px 24px 24px)" }}
        >
          <motion.img
            key={skin}
            src={meta.imageSrc}
            alt=""
            initial={false}
            animate={
              showChar
                ? { y: 0, opacity: 1, scale: 1 }
                : { y: 18, opacity: 0, scale: 0.97 }
            }
            transition={{ duration: 0.24, ease: EASE_OUT }}
            className={[
              "pointer-events-none absolute bottom-0 w-auto max-w-none select-none object-contain object-bottom",
              meta.heroImgClass || "h-[108%] right-[-16px]",
            ].join(" ")}
          />
        </div>
      ) : null}

      {/* 立绘渐变遮罩与立绘同步淡入淡出 */}
      {showPortrait ? (
        <>
          <motion.div
            className="pointer-events-none absolute inset-0 z-[15] overflow-hidden rounded-[24px]"
            initial={false}
            animate={{ opacity: showChar ? 1 : 0 }}
            transition={{ duration: 0.24, ease: EASE_OUT }}
            style={{ background: "var(--hero-mask)" }}
          />
          <motion.div
            className="pointer-events-none absolute inset-0 z-[16] overflow-hidden rounded-[24px]"
            initial={false}
            animate={{ opacity: showChar ? 1 : 0 }}
            transition={{ duration: 0.24, ease: EASE_OUT }}
            style={{ background: "var(--hero-bottom-fade)" }}
          />
        </>
      ) : null}

      <div className="relative z-20">
        {/* 顶行：左 [ 训练 | 饮食 ] + 饮食态右侧「记一餐」 */}
        <div className="flex items-center justify-between gap-2">
          <TodaySeg mode={mode} onChange={setMode} layoutId={`today-seg-pill-${segId}`} />
          <motion.div
            initial={false}
            animate={{ opacity: isDiet ? 1 : 0, y: isDiet ? 0 : 2 }}
            transition={{ duration: 0.18, ease: EASE_OUT }}
            className={isDiet ? "" : "pointer-events-none"}
          >
            <button
              type="button"
              tabIndex={isDiet ? 0 : -1}
              onClick={() => {
                void hapticLight();
                navigate(
                  `/nutrition/foods?date=${encodeURIComponent(todayKey)}&meal=${encodeURIComponent(defaultMealTypeByHour())}`,
                );
              }}
              className="pressable inline-flex items-center gap-1 rounded-full bg-[rgb(var(--accent-rgb)/0.16)] px-3 py-1.5 text-[11.5px] font-bold text-accent-text"
            >
              <UtensilsCrossed size={12.5} strokeWidth={2.1} />
              记一餐
            </button>
          </motion.div>
        </div>

        {/* 双面板常驻叠层 + 单调高度过渡（零塌陷、零闪屏、绝不溢出外框） */}
        <motion.div
          className="relative overflow-hidden"
          initial={false}
          animate={targetBodyHeight > 0 ? { height: targetBodyHeight } : undefined}
          transition={readyRef.current ? HEIGHT_SPRING : { duration: 0 }}
        >
          <div className="grid items-start">
            <motion.div
              ref={trainRef}
              initial={false}
              animate={{ opacity: isDiet ? 0 : 1, y: isDiet ? -4 : 0 }}
              transition={{ duration: 0.2, ease: EASE_OUT }}
              aria-hidden={isDiet}
              className={`col-start-1 row-start-1 self-start ${isDiet ? "pointer-events-none select-none" : ""}`}
            >
              {children}
            </motion.div>

            <motion.div
              ref={dietRef}
              initial={false}
              animate={{ opacity: isDiet ? 1 : 0, y: isDiet ? 0 : 4 }}
              transition={{ duration: 0.2, ease: EASE_OUT }}
              aria-hidden={!isDiet}
              className={`col-start-1 row-start-1 self-start ${!isDiet ? "pointer-events-none select-none" : ""}`}
            >
              <button
                type="button"
                tabIndex={isDiet ? 0 : -1}
                onClick={() => {
                  void hapticLight();
                  navigate("/nutrition");
                }}
                className="pressable block w-full pt-4 text-left"
              >
                <div className="flex items-end justify-between gap-3">
                  <div>
                    <div className="flex items-baseline gap-1.5">
                      <span className="num font-display text-[38px] font-extrabold leading-none tracking-tight text-[var(--text-primary)]">
                        <NumberFlow value={Math.round(consumed?.kcal ?? 0)} />
                      </span>
                      <span className="text-[13px] font-semibold text-muted">kcal</span>
                    </div>
                    <p className="mt-1.5 text-[11.5px] font-medium text-muted">
                      {loggedMeals > 0 ? `今日已记录 ${loggedMeals} 餐` : "今日暂未记餐 · 点击查看饮食"}
                    </p>
                  </div>

                  {targets?.targets_ready && remaining ? (
                    <div className="pb-0.5 text-right">
                      <p
                        className={`text-[10.5px] font-semibold ${
                          over ? "text-danger" : "text-muted"
                        }`}
                      >
                        {over ? "已超出" : "还可吃"}
                      </p>
                      <p
                        className={`num mt-0.5 text-[18px] font-extrabold leading-none tracking-tight ${
                          over ? "text-danger" : "text-accent-text"
                        }`}
                      >
                        <NumberFlow value={Math.round(Math.abs(remaining.kcal))} />
                        <span className="ml-0.5 text-[10.5px] font-semibold text-muted">kcal</span>
                      </p>
                    </div>
                  ) : null}
                </div>

                <div className="mt-4">
                  <GlowingCalorieBar
                    consumed={consumed?.kcal ?? 0}
                    target={targets?.calorie_target}
                    compact
                  />
                </div>

                <div className="mt-4 grid grid-cols-3 gap-2">
                  <HeroMacroStat
                    label="蛋白质"
                    grams={consumed?.protein_g ?? 0}
                    color={MACRO_COLOR_PROTEIN}
                  />
                  <HeroMacroStat
                    label="碳水"
                    grams={consumed?.carb_g ?? 0}
                    color={MACRO_COLOR_CARBS}
                    align="center"
                  />
                  <HeroMacroStat
                    label="脂肪"
                    grams={consumed?.fat_g ?? 0}
                    color={MACRO_COLOR_FAT}
                    align="right"
                  />
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-[var(--border-subtle)] pt-2.5 text-[11.5px]">
                  <span className="num text-muted">
                    {targets?.targets_ready && targets.calorie_target != null
                      ? `目标 ${targets.calorie_target} kcal`
                      : "完善资料可解锁每日热量目标"}
                  </span>
                  <span className="inline-flex items-center gap-0.5 font-bold text-accent-text">
                    进入饮食
                    <ChevronRight size={13} />
                  </span>
                </div>
              </button>
            </motion.div>
          </div>
        </motion.div>
      </div>
    </div>
  );
});

function HeroMacroStat({
  label,
  grams,
  color,
  align = "left",
}: {
  label: string;
  grams: number;
  color: string;
  align?: "left" | "center" | "right";
}) {
  const justifyCls =
    align === "center" ? "justify-center" : align === "right" ? "justify-end" : "justify-start";
  const textCls =
    align === "center" ? "text-center" : align === "right" ? "text-right" : "text-left";
  return (
    <div className={textCls}>
      <p className={`flex items-center gap-1 text-[10.5px] font-medium text-muted ${justifyCls}`}>
        <span
          className="h-1.5 w-1.5 shrink-0 rounded-full"
          style={{ backgroundColor: color }}
          aria-hidden
        />
        {label}
      </p>
      <p className="num mt-0.5 text-[18px] font-extrabold leading-tight tracking-tight text-[var(--text-primary)]">
        <NumberFlow value={Math.round(grams)} />
        <span className="ml-0.5 text-[11px] font-semibold text-muted">g</span>
      </p>
    </div>
  );
}

function TodaySeg({
  mode,
  onChange,
  layoutId,
}: {
  mode: HeroMode;
  onChange: (next: HeroMode) => void;
  layoutId: string;
}) {
  return (
    <div className="inline-flex w-fit rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] p-0.5">
      {(
        [
          { key: "training", label: "训练" },
          { key: "nutrition", label: "饮食" },
        ] as const
      ).map((item) => {
        const active = mode === item.key;
        return (
          <button
            key={item.key}
            type="button"
            onClick={() => {
              if (active) return;
              void hapticLight();
              onChange(item.key);
            }}
            className={`relative rounded-full px-3 py-1.5 text-[12px] font-bold transition-colors ${
              active ? "text-[var(--accent-ink)]" : "text-[var(--text-secondary)]"
            }`}
          >
            {active ? (
              <motion.span
                layoutId={layoutId}
                className="absolute inset-0 rounded-full bg-[var(--accent-primary)]"
                transition={{ type: "spring", stiffness: 420, damping: 32 }}
              />
            ) : null}
            <span className="relative z-10">{item.label}</span>
          </button>
        );
      })}
    </div>
  );
}

export function TodayThemeButton() {
  const skin = useSkinStore((s) => s.skin);
  const openDrawer = useThemeDrawerStore((s) => s.openDrawer);
  return (
    <button
      type="button"
      aria-label="切换外观主题"
      onClick={() => {
        void hapticLight();
        openDrawer();
      }}
      className="smoked-glass pressable grid h-9 w-9 place-items-center rounded-full"
    >
      <span
        className="h-3 w-3 rounded-full border border-[var(--border-subtle)]"
        style={{ backgroundColor: SKIN_META[skin].accentHex }}
      />
    </button>
  );
}
