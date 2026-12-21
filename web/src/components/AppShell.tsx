import { useEffect, useRef } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "../feedback";
import { initNativeShell } from "../lib/native";

const tabs = [
  { to: "/", label: "今日", end: true },
  { to: "/coach", label: "教练", end: false },
  { to: "/training", label: "训练", end: false },
  { to: "/me", label: "我的", end: false },
];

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
    <div className="noise mx-auto flex h-dvh max-w-md flex-col bg-bg pt-[env(safe-area-inset-top)]">
      <main
        className={[
          "relative z-10 min-h-0 flex-1 overscroll-contain",
          // 教练页和动作库列表页自己管内部滚动，避免套两层滚动条
          onCoach || onExercisesList ? "overflow-hidden" : "overflow-y-auto",
        ].join(" ")}
      >
        <Outlet />
      </main>

      {!onRecap && !onExercise && !onReview && !onPlanDetail && (
        <footer className="relative z-20 shrink-0 border-t border-line bg-bg/95 pb-[max(8px,env(safe-area-inset-bottom))] pt-1 backdrop-blur-sm">
          <nav className="grid grid-cols-4 bg-elevated">
            {tabs.map((t) => (
              <NavLink
                key={t.to}
                to={t.to}
                end={t.end}
                className={({ isActive }) =>
                  [
                    "pressable relative px-1 py-3.5 text-center text-meta transition-colors duration-state",
                    isActive ? "font-semibold text-ink" : "font-medium text-muted",
                  ].join(" ")
                }
              >
                {({ isActive }) => (
                  <>
                    {t.label}
                    <span className={`tab-indicator ${isActive ? "on" : ""}`} aria-hidden />
                  </>
                )}
              </NavLink>
            ))}
          </nav>
        </footer>
      )}
    </div>
  );
}
