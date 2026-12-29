import { useEffect, useRef } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { CalendarCheck, Dumbbell, Sparkles, User, Utensils } from "lucide-react";
import { toast } from "../feedback";
import {
  flushRestNotification,
  getPlatform,
  hapticLight,
  initNativeShell,
  isNative,
} from "../lib/native";
import { useRestTimerStore } from "../store/restTimer";
import { goBackOr } from "./BackButton";
import { ThemeSwitcherDrawer } from "./ThemeSwitcherDrawer";
import { NutritionSheetHost } from "./today/NutritionDetailSheet";

const tabs = [
  { to: "/", label: "今日", end: true, icon: CalendarCheck },
  { to: "/training", label: "训练", end: false, icon: Dumbbell },
  { to: "/nutrition", label: "饮食", end: false, icon: Utensils },
  { to: "/me", label: "我的", end: false, icon: User },
] as const;

/** 一级主 Tab：物理返回走双击退出，其余二级页 navigate(-1) */
const PRIMARY_TABS = new Set(["/", "/coach", "/training", "/nutrition", "/me"]);

export function AppShell() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const onCoach = pathname.startsWith("/coach");
  const onExercisesList = pathname === "/exercises";
  const onFoodsList = pathname === "/nutrition/foods";
  // 底部主 TabBar 仅在 5 个一级主 Tab（4+1）展示，全站所有二级内页统一隐藏
  const showTabBar = PRIMARY_TABS.has(pathname);
  const innerScroll = onCoach || onExercisesList || onFoodsList;
  // 低版本 Android WebView 在 overlay 后可能拿不到 safe-area-inset-top，保底状态栏高度
  const androidTopFallback = isNative() && getPlatform() === "android";

  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;

  const restPhase = useRestTimerStore((s) => s.phase);
  const syncRestTick = useRestTimerStore((s) => s.syncTick);

  // 切去教练/动作库等非今日页时继续监听倒计时归零，前台到点照常震动并轻提示；切后台暂停轮询并冲刷挂起通知
  useEffect(() => {
    if (restPhase === "idle" || pathname === "/") return;
    let id: number | null = null;

    const stopPolling = () => {
      if (id != null) {
        window.clearInterval(id);
        id = null;
      }
    };

    const check = () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") {
        return;
      }
      const justFinished = syncRestTick(Date.now(), true);
      if (justFinished) {
        toast.ok("组间休息结束，准备下一组");
      }
    };

    const startPolling = () => {
      stopPolling();
      check();
      id = window.setInterval(check, 500);
    };

    if (typeof document === "undefined" || document.visibilityState === "visible") {
      startPolling();
    }
    const onVis = () => {
      if (document.visibilityState === "visible") {
        startPolling();
      } else {
        stopPolling();
        flushRestNotification();
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      stopPolling();
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [restPhase, pathname, syncRestTick]);

  useEffect(() => {
    return initNativeShell({
      canGoBack: () => !PRIMARY_TABS.has(pathnameRef.current),
      goBack: () => goBackOr(navigate, "/"),
      onExitHint: () => toast.info("再按一次退出"),
    });
  }, [navigate]);

  return (
    <div
      className={[
        "noise canvas-ambient-top mx-auto flex h-dvh w-full max-w-md flex-col overflow-x-hidden bg-[var(--bg-canvas)]",
        androidTopFallback
          ? "pt-[max(24px,env(safe-area-inset-top))]"
          : "pt-[env(safe-area-inset-top)]",
      ].join(" ")}
    >
      <main
        style={{ overscrollBehaviorX: "none" }}
        className={[
          "relative z-10 min-h-0 flex-1 overscroll-contain",
          // 教练页和动作库列表页自己管内部滚动，避免套两层滚动条；普通页显式锁死 overflow-x-hidden 防 iOS 横向拖偏
          innerScroll ? "overflow-hidden" : "overflow-x-hidden overflow-y-auto",
          showTabBar && !innerScroll
            ? "pb-[calc(92px+env(safe-area-inset-bottom))]"
            : "",
        ].join(" ")}
      >
        <Outlet />
      </main>

      {showTabBar && (
        <div className="pointer-events-none fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-30 mx-auto flex max-w-md items-center gap-2.5 px-4">
          <nav className="smoked-glass-float pointer-events-auto grid h-[54px] flex-1 grid-cols-4 rounded-full p-0.5">
            {tabs.map((t) => {
              const Icon = t.icon;
              return (
                <NavLink
                  key={t.to}
                  to={t.to}
                  end={t.end}
                  onClick={() => {
                    void hapticLight();
                  }}
                  className="relative"
                >
                  {({ isActive }) => (
                    <motion.span
                      whileTap={{ scale: 0.97 }}
                      className={[
                        "relative flex h-full flex-col items-center justify-center gap-0.5 rounded-full px-0.5 text-[10px]",
                        isActive
                          ? "font-semibold text-[var(--accent-primary)]"
                          : "font-medium text-[var(--text-secondary)]",
                      ].join(" ")}
                    >
                      {isActive ? (
                        <motion.span
                          layoutId="nav-active-pill"
                          className="absolute inset-0 rounded-full bg-[var(--nav-pill-bg)]"
                          transition={{ type: "spring", stiffness: 380, damping: 30 }}
                        />
                      ) : null}
                      <Icon
                        size={17}
                        strokeWidth={1.75}
                        className="relative z-10"
                        aria-hidden
                      />
                      <span className="relative z-10 leading-none">{t.label}</span>
                      {isActive ? (
                        <span
                          className="absolute bottom-[2px] left-1/2 z-10 h-[3px] w-[3px] -translate-x-1/2 rounded-full bg-[var(--accent-primary)]"
                          aria-hidden
                        />
                      ) : null}
                    </motion.span>
                  )}
                </NavLink>
              );
            })}
          </nav>

          <NavLink
            to="/coach"
            onClick={() => {
              void hapticLight();
            }}
            className="pointer-events-auto shrink-0"
          >
            {({ isActive }) => (
              <motion.span
                whileTap={{ scale: 0.97 }}
                className={[
                  "smoked-glass-float pointer-events-auto relative flex h-[54px] items-center gap-1.5 overflow-hidden whitespace-nowrap rounded-full px-4 text-[13px] font-semibold",
                  isActive
                    ? "coach-tab-active text-[var(--accent-primary)]"
                    : "text-[var(--text-secondary)]",
                ].join(" ")}
              >
                {isActive ? (
                  <span
                    className="pointer-events-none absolute inset-0 rounded-full bg-[var(--accent-soft)]"
                    aria-hidden
                  />
                ) : null}
                <Sparkles
                  size={18}
                  strokeWidth={1.75}
                  className="relative z-10"
                  aria-hidden
                />
                <span className="relative z-10">教练</span>
              </motion.span>
            )}
          </NavLink>
        </div>
      )}

      <ThemeSwitcherDrawer />
      <NutritionSheetHost />
    </div>
  );
}
