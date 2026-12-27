import { useState } from "react";
import { motion } from "framer-motion";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { SKIN_LIST, SKIN_META, useSkinStore, type Skin } from "../store/skin";
import {
  REST_PRESETS,
  usePreferencesStore,
  type WeightUnit,
} from "../store/preferences";
import { useRestTimerStore } from "../store/restTimer";
import { feedbackError, toast } from "../feedback";

const THEMES: { id: Skin; label: string; sub: string }[] = SKIN_LIST.map((id) => ({
  id,
  label: SKIN_META[id].label,
  sub: SKIN_META[id].subtitle,
}));

const CASCADE = {
  hidden: {},
  show: { transition: { staggerChildren: 0.035 } },
};

const ITEM = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.22, ease: "easeOut" as const } },
};

const SELECTED_GLOW = {
  boxShadow: "0 0 10px var(--accent-glow)",
  borderColor: "rgb(var(--accent-rgb) / 0.45)",
} as const;

type Props = {
  onResetOnboarding: () => void;
};

export function PreferencesPage({ onResetOnboarding }: Props) {
  const { skin, setSkin } = useSkinStore();
  const {
    weightUnit,
    setWeightUnit,
    defaultRestSec,
    setDefaultRestSec,
    autoRestTimer,
    setAutoRestTimer,
  } = usePreferencesStore();
  const [resetAsk, setResetAsk] = useState(false);
  const [busy, setBusy] = useState(false);

  async function handleResetOnboarding() {
    setBusy(true);
    try {
      await api("/api/profile", { method: "DELETE" });
      onResetOnboarding();
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      <header className="sticky top-0 z-20 -mx-4 flex items-center gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <BackButton variant="glass" to="/me" />
        <h1 className="font-display text-lg font-bold tracking-tight">偏好设置</h1>
      </header>

      <motion.div initial="hidden" animate="show" variants={CASCADE}>
        {/* 外观主题 */}
        <motion.section variants={ITEM} className="smoked-glass mt-4 rounded-2xl p-3.5">
          <p className="text-[11px] font-bold text-muted">外观主题</p>
          <div className="mt-2.5 grid grid-cols-2 gap-2">
            {THEMES.map((item) => {
              const active = skin === item.id;
              return (
                <motion.button
                  key={item.id}
                  type="button"
                  whileTap={{ scale: 0.98 }}
                  onClick={() => setSkin(item.id)}
                  style={active ? SELECTED_GLOW : undefined}
                  className={`rounded-xl border px-3 py-2.5 text-left ${
                    active ? "border-accent/50 bg-tint" : "smoked-glass"
                  }`}
                >
                  <p
                    className={`text-[13px] font-bold ${
                      active ? "text-accent-text" : "text-ink"
                    }`}
                  >
                    {item.label}
                  </p>
                  <p className="mt-0.5 text-[10.5px] text-muted">{item.sub}</p>
                </motion.button>
              );
            })}
          </div>
        </motion.section>

        {/* 默认重量单位 */}
        <motion.section variants={ITEM} className="smoked-glass mt-3.5 rounded-2xl p-3.5">
          <p className="text-[11px] font-bold text-muted">身体与工具默认单位</p>
          <p className="mt-1 text-[11px] text-muted">用于身体数据与 1RM 计算器展示</p>
          <div className="mt-2.5 grid grid-cols-2 gap-2">
            {(
              [
                { id: "kg", label: "公斤 (kg)" },
                { id: "jin", label: "市斤 (斤)" },
              ] as { id: WeightUnit; label: string }[]
            ).map((u) => {
              const active = weightUnit === u.id;
              return (
                <motion.button
                  key={u.id}
                  type="button"
                  whileTap={{ scale: 0.98 }}
                  onClick={() => setWeightUnit(u.id)}
                  style={active ? SELECTED_GLOW : undefined}
                  className={`rounded-xl border px-3 py-2.5 text-[13px] font-bold ${
                    active
                      ? "border-accent/50 bg-tint text-accent-text"
                      : "smoked-glass text-ink"
                  }`}
                >
                  {u.label}
                </motion.button>
              );
            })}
          </div>
        </motion.section>

        {/* 默认组间休息时长与自动倒计时 */}
        <motion.section variants={ITEM} className="smoked-glass mt-3.5 rounded-2xl p-3.5">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-[11px] font-bold text-muted">组间休息倒计时</p>
              <p className="mt-1 text-[11px] text-muted">
                训练中勾选正式组后，右下角自动弹出悬浮倒计时
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={autoRestTimer}
              aria-label="自动开启组间倒计时"
              onClick={() => {
                const next = !autoRestTimer;
                setAutoRestTimer(next);
                if (!next) {
                  useRestTimerStore.getState().dismiss();
                }
              }}
              className={`pressable relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
                autoRestTimer
                  ? "border-accent/60 bg-[var(--accent-primary)]"
                  : "border-line bg-[var(--surface-control)]"
              }`}
            >
              <span
                className={`inline-block h-4 w-4 rounded-full bg-[var(--bg-card)] shadow transition-transform ${
                  autoRestTimer ? "translate-x-5" : "translate-x-1"
                }`}
              />
            </button>
          </div>
          <div className={`mt-3 grid grid-cols-4 gap-2 ${autoRestTimer ? "" : "opacity-50"}`}>
            {REST_PRESETS.map((item) => {
              const active = defaultRestSec === item.value;
              return (
                <motion.button
                  key={item.value}
                  type="button"
                  whileTap={{ scale: 0.98 }}
                  onClick={() => setDefaultRestSec(item.value)}
                  style={active ? SELECTED_GLOW : undefined}
                  className={`num font-num rounded-xl border py-2.5 text-[12.5px] font-bold ${
                    active
                      ? "border-accent/50 bg-tint text-accent-text"
                      : "smoked-glass text-ink"
                  }`}
                >
                  {item.label}
                </motion.button>
              );
            })}
          </div>
        </motion.section>

        {/* 重置新手引导 */}
        <motion.section variants={ITEM} className="smoked-glass mt-3.5 rounded-2xl p-3.5">
          {!resetAsk ? (
            <button
              type="button"
              onClick={() => setResetAsk(true)}
              className="pressable flex w-full items-center justify-between text-left"
            >
              <div>
                <p className="text-[13px] font-bold text-ink">重新建训练画像</p>
                <p className="mt-0.5 text-[11px] text-muted">清空当前档案并重新走一遍新手引导</p>
              </div>
              <span className="text-sm text-muted">›</span>
            </button>
          ) : (
            <div className="flex items-center gap-2">
              <p className="flex-1 text-[12px] text-muted">确认清除画像并重走引导？</p>
              <button
                type="button"
                disabled={busy}
                onClick={() => setResetAsk(false)}
                className="smoked-glass pressable rounded-full px-3 py-1.5 text-[12px] font-bold"
              >
                取消
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleResetOnboarding()}
                className="rounded-full bg-danger px-3 py-1.5 text-[12px] font-bold text-white disabled:opacity-50"
              >
                确定
              </button>
            </div>
          )}
        </motion.section>
      </motion.div>
    </div>
  );
}
