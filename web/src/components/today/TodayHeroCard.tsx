import { memo, type ReactNode } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { hapticLight } from "../../lib/native";
import { SKIN_META, useSkinStore } from "../../store/skin";
import { useNutritionSheetStore } from "../../store/nutritionSheet";
import { useThemeDrawerStore } from "../../store/themeDrawer";

type Props = {
  showPortrait: boolean;
  children: ReactNode;
};

export const TodayHeroCard = memo(function TodayHeroCard({ showPortrait, children }: Props) {
  const skin = useSkinStore((s) => s.skin);
  const meta = SKIN_META[skin];

  return (
    <div className="smoked-glass relative mt-6 overflow-visible rounded-[24px] p-4">
      <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-[24px]">
        <motion.div
          key={`glow-${skin}`}
          className="absolute inset-0"
          initial={{ opacity: 0.35, scale: 0.92 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.45 }}
          style={{
            background:
              "radial-gradient(circle at 82% 55%, var(--accent-glow), transparent 68%)",
          }}
        />
      </div>

      {showPortrait ? (
        <div
          className="pointer-events-none absolute inset-0 z-10 select-none"
          style={{ clipPath: "inset(-120px 0px 0px 0px round 0px 0px 24px 24px)" }}
        >
          <AnimatePresence mode="wait">
            <motion.img
              key={skin}
              src={meta.imageSrc}
              alt=""
              initial={{ y: "75%", opacity: 0, scale: 0.96 }}
              animate={{ y: 0, opacity: 1, scale: 1 }}
              exit={{
                y: "40%",
                opacity: 0,
                scale: 0.96,
                transition: { duration: 0.16, ease: "easeIn" },
              }}
              transition={{ type: "spring", stiffness: 240, damping: 22, mass: 0.9 }}
              className={[
                "pointer-events-none absolute bottom-0 w-auto max-w-none select-none object-contain object-bottom",
                meta.heroImgClass || "h-[108%] right-[-16px]",
              ].join(" ")}
            />
          </AnimatePresence>
        </div>
      ) : null}

      {showPortrait ? (
        <div
          className="pointer-events-none absolute inset-0 z-[15] overflow-hidden rounded-[24px]"
          style={{
            background: "var(--hero-mask)",
          }}
        />
      ) : null}

      {showPortrait ? (
        <div
          className="pointer-events-none absolute inset-0 z-[16] overflow-hidden rounded-[24px]"
          style={{
            background: "var(--hero-bottom-fade)",
          }}
        />
      ) : null}

      <div className="relative z-20">
        <TodaySeg />
        {children}
      </div>
    </div>
  );
});

function TodaySeg() {
  const openNutrition = useNutritionSheetStore((s) => s.openSheet);

  return (
    <div className="inline-flex w-fit rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-0.5">
      <span className="relative rounded-full px-3 py-1.5 text-[12px] font-bold text-[var(--accent-ink)]">
        <motion.span
          layoutId="today-seg-pill"
          className="absolute inset-0 rounded-full bg-[var(--accent-primary)]"
          transition={{ type: "spring", stiffness: 380, damping: 30 }}
        />
        <span className="relative z-10">训练</span>
      </span>
      <button
        type="button"
        onClick={() => {
          void hapticLight();
          openNutrition();
        }}
        className="relative rounded-full px-3 py-1.5 text-[12px] font-bold text-[var(--text-secondary)]"
      >
        饮食
      </button>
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
