import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  Activity,
  Calculator,
  ChevronRight,
  ClipboardList,
  Palette,
  SlidersHorizontal,
  UserCog,
} from "lucide-react";
import { api, fetchFollowing } from "../lib/api";
import { displayNameOf, type AuthUser } from "../lib/profileView";
import { hapticLight } from "../lib/native";
import { SKIN_META, useSkinStore, type Skin } from "../store/skin";
import { useThemeDrawerStore } from "../store/themeDrawer";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import type { Profile, TrainingSession } from "../types";

const SKIN_LABEL: Record<Skin, string> = {
  shadow: SKIN_META.shadow.label,
  emerald: SKIN_META.emerald.label,
  crimson: SKIN_META.crimson.label,
  "light-violet": SKIN_META["light-violet"].label,
};

type Props = {
  profile: Profile;
  onUpdated: () => void;
  onLogout: () => void;
};

const ME_CARD_ENTER = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0 },
};

function meCardTransition(index: number) {
  return { duration: 0.24, delay: index * 0.04 };
}

export function MePage({ profile, onLogout }: Props) {
  const { skin } = useSkinStore();
  const openThemeDrawer = useThemeDrawerStore((s) => s.openDrawer);
  const { weightUnit } = usePreferencesStore();
  const [logoutAsk, setLogoutAsk] = useState(false);

  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<AuthUser>("/api/auth/me"),
  });
  const name = displayNameOf(me);
  const letter = name.slice(0, 1);

  const { data: sessions = [] } = useQuery({
    queryKey: ["training-sessions", me?.id, "me-200"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=200&exclude_rest=true"),
    enabled: Boolean(me?.id),
  });
  const { data: following } = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });

  const monthsTraining = useMemo(() => monthsSinceFirst(sessions), [sessions]);
  const doneCount = useMemo(
    () => sessions.filter((s) => s.status === "done" && s.source !== "rest").length,
    [sessions],
  );

  const injuryCount =
    (profile.injuries || []).length + (profile.avoid_exercises || []).length;
  const profileSummary = useMemo(() => {
    const bits = [profile.goal, `每周${profile.days_per_week}练`];
    if (injuryCount > 0) bits.push(`${injuryCount}项避伤`);
    return bits.join(" · ");
  }, [profile.goal, profile.days_per_week, injuryCount]);

  const bodySummary =
    profile.weight_kg != null
      ? `${formatDisplayWeight(profile.weight_kg, weightUnit)} ${weightUnitLabel(weightUnit)}`
      : "未记录";

  const planTo = following?.active_plan_id
    ? `/plans/${encodeURIComponent(following.active_plan_id)}`
    : "/plans";
  const planSummary =
    following?.active_plan_id && following.plan
      ? `${following.plan.title}${
          following.week.total_blocks
            ? ` · ${following.week.completed_count}/${following.week.total_blocks}`
            : ""
        }`
      : "去挑一套";

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3">
      <p className="font-display text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
        Gym Coach
      </p>

      {/* 顶部个人名片卡 */}
      <motion.div {...ME_CARD_ENTER} transition={meCardTransition(0)}>
        <Link
          to="/me/settings"
          className="hero-glass pressable mt-3 flex items-center gap-3 rounded-2xl px-3.5 py-3.5"
        >
          <div className="grid h-12 w-12 shrink-0 place-items-center rounded-full border border-[var(--accent)]/25 bg-[var(--tint)] text-base font-semibold text-accent-text">
            {letter}
          </div>
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{name}</h1>
            <p className="mt-0.5 text-[11.5px] text-muted">
              {monthsTraining != null ? `训练第 ${monthsTraining} 个月 · ` : ""}
              累计 {doneCount} 练 · 每周 {profile.days_per_week} 练
            </p>
          </div>
          <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden />
        </Link>
      </motion.div>

      {/* 第 1 组：身体与教练档案 */}
      <motion.section
        {...ME_CARD_ENTER}
        transition={meCardTransition(1)}
        className="smoked-glass mt-4 divide-y divide-line/70 overflow-hidden rounded-2xl"
      >
        <MenuRow
          to="/me/body"
          icon={<Activity className="h-4 w-4 text-accent-text" />}
          title="身体数据"
          value={bodySummary}
        />
        <MenuRow
          to="/me/settings"
          icon={<UserCog className="h-4 w-4 text-accent-text" />}
          title="训练画像"
          value={profileSummary}
        />
        <MenuRow
          to={planTo}
          icon={<ClipboardList className="h-4 w-4 text-accent-text" />}
          title="我的计划"
          value={planSummary}
        />
      </motion.section>

      {/* 第 2 组：实用小工具 */}
      <motion.section
        {...ME_CARD_ENTER}
        transition={meCardTransition(2)}
        className="smoked-glass mt-3.5 divide-y divide-line/70 overflow-hidden rounded-2xl"
      >
        <MenuRow
          to="/me/rm-calc"
          icon={<Calculator className="h-4 w-4 text-accent-text" />}
          title="1RM / 配重计算器"
          value="极限与训练重量"
        />
      </motion.section>

      {/* 第 3 组：偏好与账号 */}
      <motion.section
        {...ME_CARD_ENTER}
        transition={meCardTransition(3)}
        className="smoked-glass mt-3.5 divide-y divide-line/70 overflow-hidden rounded-2xl"
      >
        <button
          type="button"
          onClick={() => {
            void hapticLight();
            openThemeDrawer();
          }}
          className="pressable flex w-full items-center gap-3 px-3.5 py-3.5 text-left"
        >
          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-tint">
            <Palette className="h-4 w-4 text-accent-text" />
          </span>
          <span className="min-w-0 flex-1 text-[14px] font-semibold text-ink">外观主题</span>
          <span className="flex max-w-[48%] items-center gap-1.5 truncate text-[12px] text-muted">
            <span className="h-2 w-2 shrink-0 rounded-full bg-accent" aria-hidden />
            {SKIN_LABEL[skin]}
          </span>
          <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden />
        </button>
        <MenuRow
          to="/me/preferences"
          icon={<SlidersHorizontal className="h-4 w-4 text-accent-text" />}
          title="偏好设置"
        />
        {!logoutAsk ? (
          <button
            type="button"
            onClick={() => setLogoutAsk(true)}
            className="pressable w-full px-3.5 py-3.5 text-left text-[13.5px] font-bold text-danger"
          >
            退出登录
          </button>
        ) : (
          <div className="flex items-center gap-2 px-3.5 py-3">
            <p className="flex-1 text-[12px] text-muted">确定退出当前账号？</p>
            <button
              type="button"
              className="rounded-md border border-line px-3 py-1.5 text-[12px] font-bold"
              onClick={() => setLogoutAsk(false)}
            >
              取消
            </button>
            <button
              type="button"
              className="rounded-md bg-danger px-3 py-1.5 text-[12px] font-bold text-white"
              onClick={onLogout}
            >
              退出
            </button>
          </div>
        )}
      </motion.section>
    </div>
  );
}

function MenuRow({
  to,
  icon,
  title,
  value,
}: {
  to: string;
  icon: ReactNode;
  title: string;
  value?: string;
}) {
  return (
    <Link
      to={to}
      className="pressable flex items-center gap-3 px-3.5 py-3.5"
    >
      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-tint">
        {icon}
      </span>
      <span className="min-w-0 flex-1 text-[14px] font-semibold text-ink">{title}</span>
      {value ? (
        <span className="max-w-[48%] truncate text-[12px] text-muted">{value}</span>
      ) : null}
      <ChevronRight className="h-4 w-4 shrink-0 text-muted" aria-hidden />
    </Link>
  );
}

function monthsSinceFirst(sessions: TrainingSession[]): number | null {
  const dates = sessions
    .filter((s) => (s.status === "done" || s.status === "active") && s.source !== "rest")
    .map((s) => s.session_date)
    .filter(Boolean)
    .sort();
  if (!dates.length) return null;
  const first = new Date(`${dates[0]}T00:00:00`);
  const now = new Date();
  const months =
    (now.getFullYear() - first.getFullYear()) * 12 + (now.getMonth() - first.getMonth()) + 1;
  return Math.max(1, months);
}
