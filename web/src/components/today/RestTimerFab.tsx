import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "framer-motion";
import { Check } from "lucide-react";
import { flushRestNotification, hapticLight } from "../../lib/native";
import { formatRestClock, useRestTimerStore } from "../../store/restTimer";

const FAB_SIZE = 56;
const RING_R = 24;
const RING_C = 2 * Math.PI * RING_R;
const AUTO_COLLAPSE_MS = 3500;

/**
 * 今日页右下角 56×56px 液态玻璃组间倒计时圆球：
 * - 平时隐藏占 0px，勾完正式组自动弹出；
 * - 点一下圆球向左展开「-15s / +30s / 跳过」胶囊，3.5s 无操作自动缩回；
 * - 归零轻震 + 绿闪「到点」后自动平滑消失。
 */
export function RestTimerFab() {
  const phase = useRestTimerStore((s) => s.phase);
  const totalSec = useRestTimerStore((s) => s.totalSec);
  const targetEndMs = useRestTimerStore((s) => s.targetEndMs);
  const doneUntilMs = useRestTimerStore((s) => s.doneUntilMs);
  const adjust = useRestTimerStore((s) => s.adjust);
  const dismiss = useRestTimerStore((s) => s.dismiss);
  const syncTick = useRestTimerStore((s) => s.syncTick);

  const [now, setNow] = useState(() => Date.now());
  const [expanded, setExpanded] = useState(false);
  const collapseTimerRef = useRef<number | null>(null);

  const clearCollapseTimer = () => {
    if (collapseTimerRef.current != null) {
      window.clearTimeout(collapseTimerRef.current);
      collapseTimerRef.current = null;
    }
  };

  const bumpCollapseTimer = () => {
    clearCollapseTimer();
    collapseTimerRef.current = window.setTimeout(() => {
      setExpanded(false);
    }, AUTO_COLLAPSE_MS);
  };

  useEffect(() => {
    if (phase !== "running") {
      setExpanded(false);
      clearCollapseTimer();
    }
  }, [phase]);

  useEffect(() => () => clearCollapseTimer(), []);

  useEffect(() => {
    if (phase === "idle") return;
    let timerId: number | null = null;

    const clearTimer = () => {
      if (timerId != null) {
        window.clearTimeout(timerId);
        timerId = null;
      }
    };

    const scheduleNext = () => {
      clearTimer();
      if (typeof document !== "undefined" && document.visibilityState !== "visible") {
        return;
      }
      const t = Date.now();
      syncTick(t, true);
      setNow(t);

      const st = useRestTimerStore.getState();
      if (st.phase === "idle") return;
      if (st.phase === "done" && st.doneUntilMs != null) {
        const waitMs = Math.max(50, st.doneUntilMs - t);
        timerId = window.setTimeout(scheduleNext, waitMs);
        return;
      }
      if (st.phase === "running" && st.targetEndMs != null) {
        const remMs = st.targetEndMs - t;
        // 最后 1.5s 加密至 200ms 保证提前撤原生通知与准点归零；其余时间按秒对齐大幅降耗电与重渲染
        const delayMs = remMs <= 1500 ? Math.min(200, Math.max(40, remMs)) : (remMs % 1000) || 1000;
        timerId = window.setTimeout(scheduleNext, Math.max(40, delayMs));
      }
    };

    scheduleNext();
    const onVis = () => {
      if (document.visibilityState === "visible") {
        scheduleNext();
      } else {
        clearTimer();
        flushRestNotification();
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearTimer();
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [phase, targetEndMs, doneUntilMs, syncTick]);

  const remainingMs =
    phase === "running" && targetEndMs != null ? Math.max(0, targetEndMs - now) : 0;
  const remainingSec = Math.ceil(remainingMs / 1000);
  const totalMs = Math.max(1000, totalSec * 1000);
  const progress = phase === "done" ? 1 : Math.max(0, Math.min(1, remainingMs / totalMs));
  const dashOffset = RING_C * (1 - progress);
  const isDone = phase === "done";

  if (typeof document === "undefined") return null;

  return createPortal(
    <AnimatePresence>
      {phase !== "idle" && (
        <motion.div
          key="rest-timer-fab"
          initial={{ opacity: 0, scale: 0.72, y: 12 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.72, y: 10 }}
          transition={{ type: "spring", stiffness: 420, damping: 30 }}
          className="pointer-events-none fixed right-4 bottom-[calc(86px+env(safe-area-inset-bottom))] z-30 flex items-center justify-end gap-2"
        >
          {/* 点圆球后向左平滑展开的快捷调节胶囊 */}
          <AnimatePresence>
            {expanded && phase === "running" && (
              <motion.div
                key="rest-controls"
                initial={{ opacity: 0, x: 14, scale: 0.92 }}
                animate={{ opacity: 1, x: 0, scale: 1 }}
                exit={{ opacity: 0, x: 12, scale: 0.92 }}
                transition={{ duration: 0.18, ease: "easeOut" }}
                className="smoked-glass-float pointer-events-auto flex h-11 items-center gap-1 rounded-full px-1.5"
              >
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    adjust(-15);
                    bumpCollapseTimer();
                  }}
                  className="num pressable rounded-full px-2.5 py-1.5 text-[12px] font-bold text-[var(--text-primary)]"
                >
                  -15s
                </button>
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    adjust(30);
                    bumpCollapseTimer();
                  }}
                  className="num pressable rounded-full bg-[var(--accent-soft)] px-2.5 py-1.5 text-[12px] font-bold text-accent-text"
                >
                  +30s
                </button>
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    setExpanded(false);
                    dismiss();
                  }}
                  className="pressable rounded-full px-2.5 py-1.5 text-[12px] font-semibold text-muted"
                >
                  跳过
                </button>
              </motion.div>
            )}
          </AnimatePresence>

          {/* 56×56px 纯圆悬浮球 + 细 SVG 进度环 */}
          <motion.button
            type="button"
            whileTap={{ scale: 0.94 }}
            aria-label={isDone ? "组间休息结束" : "组间休息计时，点击调节或跳过"}
            onClick={() => {
              if (isDone) {
                dismiss();
                return;
              }
              void hapticLight();
              const next = !expanded;
              setExpanded(next);
              if (next) bumpCollapseTimer();
              else clearCollapseTimer();
            }}
            className="smoked-glass-float pressable pointer-events-auto relative grid h-14 w-14 place-items-center rounded-full"
            style={{
              borderColor: isDone
                ? "rgb(var(--done-rgb) / 0.55)"
                : "rgb(var(--accent-rgb) / 0.30)",
              boxShadow: isDone
                ? "0 0 20px rgb(var(--done-rgb) / 0.42), var(--glass-float-shadow)"
                : "var(--glass-float-shadow)",
            }}
          >
            <svg
              width={FAB_SIZE}
              height={FAB_SIZE}
              viewBox={`0 0 ${FAB_SIZE} ${FAB_SIZE}`}
              className="pointer-events-none absolute inset-0 -rotate-90"
              aria-hidden
            >
              <circle
                cx={FAB_SIZE / 2}
                cy={FAB_SIZE / 2}
                r={RING_R}
                fill="none"
                stroke="var(--line)"
                strokeWidth="2.8"
              />
              <circle
                cx={FAB_SIZE / 2}
                cy={FAB_SIZE / 2}
                r={RING_R}
                fill="none"
                stroke={isDone ? "var(--done)" : "var(--accent-primary)"}
                strokeWidth="3"
                strokeLinecap="round"
                strokeDasharray={RING_C}
                strokeDashoffset={dashOffset}
                style={{ transition: "stroke-dashoffset 280ms linear, stroke 200ms ease" }}
              />
            </svg>

            {isDone ? (
              <div className="relative z-10 flex flex-col items-center justify-center leading-none text-ok">
                <Check className="h-4 w-4" strokeWidth={2.8} />
                <span className="mt-0.5 text-[9.5px] font-extrabold">到点</span>
              </div>
            ) : (
              <div
                aria-live="off"
                className="relative z-10 flex flex-col items-center justify-center leading-none"
              >
                <span className="num font-num text-[13.5px] font-extrabold tracking-tight text-[var(--text-primary)]">
                  {formatRestClock(remainingSec)}
                </span>
                <span className="mt-0.5 text-[8.5px] font-semibold text-muted">休息</span>
              </div>
            )}
          </motion.button>
        </motion.div>
      )}
    </AnimatePresence>,
    document.body,
  );
}
