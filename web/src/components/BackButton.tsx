import type { CSSProperties } from "react";
import { Link } from "react-router-dom";
import { ChevronLeft } from "lucide-react";

type BackButtonProps = {
  onClick?: () => void;
  to?: string;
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
  backgroundImage:
    "linear-gradient(rgb(var(--accent-rgb) / 0.10), rgb(var(--accent-rgb) / 0.10)), var(--glass-float-bg)",
};

export function BackButton({
  onClick,
  to,
  ariaLabel = "返回",
  className = "",
  variant = "glass",
}: BackButtonProps) {
  const cls = [VARIANT_CLASS[variant], "shrink-0", className].filter(Boolean).join(" ");
  const icon = <ChevronLeft size={20} strokeWidth={2.2} aria-hidden />;
  const style = variant === "glass" ? GLASS_STYLE : undefined;

  if (to) {
    return (
      <Link to={to} aria-label={ariaLabel} className={cls} style={style} onClick={onClick}>
        {icon}
      </Link>
    );
  }

  return (
    <button type="button" onClick={onClick} aria-label={ariaLabel} className={cls} style={style}>
      {icon}
    </button>
  );
}
