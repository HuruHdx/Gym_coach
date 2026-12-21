import { useEffect, useRef } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { CalendarCheck, Dumbbell, MessageSquare, User } from "lucide-react";
import { toast } from "../feedback";
import { getPlatform, hapticLight, initNativeShell, isNative } from "../lib/native";
import { ThemeSwitcherDrawer } from "./ThemeSwitcherDrawer";
import { NutritionSheetHost } from "./today/NutritionDetailSheet";

const tabs = [
  { to: "/", label: "今日", end: true, icon: CalendarCheck },
  { to: "/coach", label: "教练", end: false, icon: MessageSquare },
  { to: "/training", label: "训练", end: false, icon: Dumbbell },
  { to: "/me", label: "我的", end: false, icon: User },
] as const;

/** 一级主 Tab：物理返回走双击退出，其余二级页 navigate(-1) */
const PRIMARY_TABS = new Set(["/", "/coach", "/training", "/me"]);

export function AppShell() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const onCoach = pathname.startsWith("/coach");
  const onExercisesList = pathname === "/exercises";
  const onRecap = pathname.startsWith("/recap");
  const onReview = pathname.startsWith("/coach/review/");
  const onPlanDetail = /^\/plans\/[^/]+/.test(pathname);
  const onExercise =
    pathname.startsWith("/training/exercise") || pathname.startsWith("/exercises/");
  const showTabBar = !onRecap && !onExercise && !onReview && !onPlanDetail;
  const innerScroll = onCoach || onExercisesList;
  // 低版本 Android WebView 在 overlay 后可能拿不到 safe-area-inset-top，保底状态栏高度
  const androidTopFallback = isNative() && getPlatform() === "android";

  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;

  useEffect(() => {
    return initNativeShell({
      canGoBack: () => !PRIMARY_TABS.has(pathnameRef.current),
      goBack: () => navigate(-1),
      onExitHint: () => toast.info("再按一次退出"),
    });
  }, [navigate]);

  return (
    <div
      vaul-drawer-wrapper=""
      className={[
        "noise mx-auto flex h-dvh max-w-md flex-col bg-[var(--bg-canvas)]",
        androidTopFallback
          ? "pt-[max(24px,env(safe-area-inset-top))]"
          : "pt-[env(safe-area-inset-top)]",
      ].join(" ")}
    >
      <main
        className={[
          "relative z-10 min-h-0 flex-1 overscroll-contain",
          // 教练页和动作库列表页自己管内部滚动，避免套两层滚动条
          innerScroll ? "overflow-hidden" : "overflow-y-auto",
          showTabBar && !innerScroll
            ? "pb-[calc(88px+env(safe-area-inset-bottom))]"
            : "",
        ].join(" ")}
      >
        <Outlet />
      </main>

      {showTabBar && (
        <div className="pointer-events-none fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-30 mx-auto max-w-md px-4">
          <nav className="pointer-events-auto grid grid-cols-4 rounded-full border border-[var(--border-subtle)] bg-[#131316]/85 p-1.5 shadow-float backdrop-blur-md">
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
                        "relative flex flex-col items-center justify-center gap-0.5 rounded-full px-1 py-2 text-[11px]",
                        isActive
                          ? "font-semibold text-[var(--accent-primary)]"
                          : "font-medium text-[#71717A]",
                      ].join(" ")}
                    >
                      {isActive ? (
                        <motion.span
                          layoutId="nav-active-pill"
                          className="absolute inset-0 rounded-full bg-[var(--accent-soft)]"
                          transition={{ type: "spring", stiffness: 380, damping: 30 }}
                        />
                      ) : null}
                      <Icon
                        size={20}
                        strokeWidth={1.75}
                        className="relative z-10"
                        aria-hidden
                      />
                      <span className="relative z-10">{t.label}</span>
                    </motion.span>
                  )}
                </NavLink>
              );
            })}
          </nav>
        </div>
      )}

      <ThemeSwitcherDrawer />
      <NutritionSheetHost />
    </div>
  );
}
