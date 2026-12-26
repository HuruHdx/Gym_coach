import type { CSSProperties } from "react";
import { Link, useNavigate, type NavigateFunction } from "react-router-dom";
import { ChevronLeft } from "lucide-react";

/**
 * 判断当前是否存在「站内上一页」可回退。
 * React Router v6 会在 history.state.idx 维护站内步数（0 = 首屏/深链进入），
 * 比 window.history.length > 1 更准（不会误把浏览器站外历史当成站内可回退）。
 */
export function canGoBackInApp(): boolean {
  if (typeof window === "undefined") return false;
  const idx = (window.history.state as { idx?: unknown } | null)?.idx;
  // 缺 idx 视为外链/冷启动进入，不冒然退回站外，交由 fallback 兜底站内落地
  return typeof idx === "number" && idx > 0;
}

/** 优先回退到站内真实来源页；冷启动/深链无上一页时用 replace 落回 fallback */
export function goBackOr(navigate: NavigateFunction, fallback = "/") {
  if (canGoBackInApp()) {
    navigate(-1);
  } else {
    navigate(fallback, { replace: true });
  }
}

type BackButtonProps = {
  onClick?: () => void;
  /** 兜底返回路径：有站内上一页时优先 navigate(-1)，无上一页才跳到 to（除非 forceTo=true） */
  to?: string;
  /** 极少数场景强制固定跳到 to，忽略真实来源页 */
  forceTo?: boolean;
  ariaLabel?: string;
  className?: string;
  variant?: "glass" | "ghost";
};

const VARIANT_CLASS: Record<NonNullable<BackButtonProps["variant"]>, string> = {
  glass:
    "h-9 w-9 rounded-full smoked-glass-float grid place-items-center text-[var(--text-primary)] pressable",
  ghost: "h-9 w-9 grid place-items-center text-[var(--text-primary)] pressable",
};

const GLASS_STYLE: CSSProperties = {
  borderColor: "rgb(var(--accent-rgb) / 0.22)",
  background:
    "linear-gradient(rgb(var(--accent-rgb) / 0.10), rgb(var(--accent-rgb) / 0.10)), var(--glass-float-bg)",
};

export function BackButton({
  onClick,
  to,
  forceTo = false,
  ariaLabel = "返回",
  className = "",
  variant = "glass",
}: BackButtonProps) {
  const navigate = useNavigate();
  const cls = [VARIANT_CLASS[variant], "shrink-0", className].filter(Boolean).join(" ");
  const icon = <ChevronLeft size={20} strokeWidth={2.2} aria-hidden />;
  const style = variant === "glass" ? GLASS_STYLE : undefined;

  if (to && forceTo) {
    return (
      <Link to={to} aria-label={ariaLabel} className={cls} style={style} onClick={onClick}>
        {icon}
      </Link>
    );
  }

  const handleClick = () => {
    onClick?.();
    if (to || !onClick) {
      goBackOr(navigate, to || "/");
    }
  };

  return (
    <button
      type="button"
      onClick={handleClick}
      aria-label={ariaLabel}
      className={cls}
      style={style}
    >
      {icon}
    </button>
  );
}
