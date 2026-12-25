import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Search } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { PlanDetailView } from "../components/PlanDetailView";
import { fetchPlanDetail, fetchPlans, resolveMediaUrl } from "../lib/api";
import { getPlatform, isNative } from "../lib/native";
import {
  planCadenceLabel,
  planCornerBadge,
  planCredit,
  planMuscleLine,
} from "../lib/planCardMeta";
import type { PlanTemplateCard } from "../types";

const STACK_SPRING = { type: "spring" as const, stiffness: 320, damping: 32, mass: 0.9 };
const OVERLAY_STATE_KEY = "gymPlanOverlay";

export function PlansPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"train" | "nutrition">("train");
  const [scene, setScene] = useState("全部");
  const [q, setQ] = useState("");
  const [activeOverlay, setActiveOverlay] = useState<PlanTemplateCard | null>(null);

  const query = useQuery({
    queryKey: ["plans", "all"],
    queryFn: () => fetchPlans({}),
  });

  const allItems = query.data?.items ?? [];
  const sceneChips = useMemo(() => {
    const tags = new Set<string>();
    for (const plan of allItems) {
      if (plan.scene_tag) tags.add(plan.scene_tag);
    }
    return ["全部", ...Array.from(tags)];
  }, [allItems]);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return allItems.filter((plan) => {
      if (scene !== "全部" && plan.scene_tag !== scene) return false;
      if (!needle) return true;
      const hay = [
        plan.title,
        plan.subtitle,
        plan.split_summary,
        plan.badge_label,
        plan.scene_tag,
        ...(plan.muscle_tags || []),
        ...(plan.block_titles || []),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return hay.includes(needle);
    });
  }, [allItems, scene, q]);

  const groups = useMemo(() => groupPlans(filtered), [filtered]);
  const overlayOpen = Boolean(activeOverlay);

  function prefetchPlan(planId: string) {
    void qc.prefetchQuery({
      queryKey: ["plan-detail", planId],
      queryFn: () => fetchPlanDetail(planId),
    });
  }

  function openPlan(plan: PlanTemplateCard) {
    prefetchPlan(plan.id);
    setActiveOverlay(plan);
    const current = window.history.state as { [OVERLAY_STATE_KEY]?: boolean } | null;
    if (!current?.[OVERLAY_STATE_KEY]) {
      window.history.pushState({ ...(current || {}), [OVERLAY_STATE_KEY]: true }, "");
    }
  }

  function closePlan() {
    const current = window.history.state as { [OVERLAY_STATE_KEY]?: boolean } | null;
    if (current?.[OVERLAY_STATE_KEY]) {
      window.history.back();
      return;
    }
    setActiveOverlay(null);
  }

  useEffect(() => {
    const onPopState = () => {
      setActiveOverlay(null);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    if (!overlayOpen) return;
    const main = document.querySelector("main");
    const prevMain = main instanceof HTMLElement ? main.style.overflow : "";
    const prevBody = document.body.style.overflow;
    if (main instanceof HTMLElement) main.style.overflow = "hidden";
    document.body.style.overflow = "hidden";
    return () => {
      if (main instanceof HTMLElement) main.style.overflow = prevMain;
      document.body.style.overflow = prevBody;
    };
  }, [overlayOpen]);

  return (
    <>
      <motion.div
        className={`flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))] ${overlayOpen ? "pointer-events-none" : ""}`}
        animate={
          overlayOpen
            ? { scale: 0.94, opacity: 0.55, borderRadius: 24, y: 8 }
            : { scale: 1, opacity: 1, borderRadius: 0, y: 0 }
        }
        transition={STACK_SPRING}
        style={{ transformOrigin: "50% 12%" }}
      >
        {/* 吸顶顶栏 + 搜索 + 栏目筛选 */}
        <div className="sticky top-0 z-20 -mx-4 border-b border-line/40 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
          <div className="flex items-center gap-1">
            <BackButton variant="glass" onClick={() => navigate(-1)} />
            <div className="flex min-w-0 flex-1 justify-center">
              <div className="smoked-glass inline-flex max-w-full rounded-full p-0.5">
                <SegTab
                  active={tab === "train"}
                  onClick={() => setTab("train")}
                  label="锻炼"
                />
                <SegTab
                  active={tab === "nutrition"}
                  onClick={() => setTab("nutrition")}
                  label="营养计划"
                  later
                />
              </div>
            </div>
            <span className="h-9 w-9 shrink-0" aria-hidden />
          </div>

          <label className="smoked-glass mt-2.5 flex items-center gap-2 rounded-full px-3.5 py-2">
            <Search size={16} className="shrink-0 text-[var(--text-secondary)]" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索训练计划"
              className="w-full bg-transparent text-[16px] outline-none placeholder:text-[var(--text-secondary)]"
            />
          </label>

          {tab === "train" && (
            <div className="no-scrollbar mt-2.5 flex gap-1.5 overflow-x-auto pb-0.5">
              {sceneChips.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => setScene(item)}
                  className={`pressable shrink-0 whitespace-nowrap rounded-full px-3 py-1.5 text-[12px] font-bold ${
                    scene === item
                      ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                      : "smoked-glass text-[var(--text-secondary)]"
                  }`}
                >
                  {item}
                </button>
              ))}
            </div>
          )}
        </div>

        {tab === "nutrition" ? (
          <p className="mt-8 text-center text-sm text-[var(--text-secondary)]">
            营养计划后期再接，饮食问答先走教练页。
          </p>
        ) : (
          <>
            {query.isLoading && (
              <p className="mt-4 text-sm text-[var(--text-secondary)]">加载中…</p>
            )}
            {query.isError && <p className="mt-4 text-sm text-danger">加载失败，请稍后重试。</p>}
            {!query.isLoading && !query.isError && filtered.length === 0 && (
              <p className="mt-8 text-center text-sm text-[var(--text-secondary)]">
                {allItems.length === 0 ? "暂无已发布计划" : "没有符合条件的计划"}
              </p>
            )}

            <AnimatePresence mode="wait">
              <motion.div
                key={scene}
                className="mt-4 space-y-5"
                initial="hidden"
                animate="show"
                exit="hidden"
                variants={{
                  hidden: { opacity: 0 },
                  show: {
                    opacity: 1,
                    transition: { staggerChildren: 0.05, delayChildren: 0.02 },
                  },
                }}
              >
                {groups.map((group) => (
                  <motion.section
                    key={group.title}
                    variants={{
                      hidden: { opacity: 0, y: 10 },
                      show: { opacity: 1, y: 0, transition: { duration: 0.22, ease: "easeOut" } },
                    }}
                  >
                    <p className="mb-2 text-[16px] font-bold text-[var(--text-primary)]">
                      {group.title}
                    </p>
                    <div
                      className="no-scrollbar -mx-4 flex gap-2.5 overflow-x-auto px-4 pb-0.5"
                      style={{ scrollSnapType: "x proximity" }}
                    >
                      {group.items.map((plan, index) => (
                        <motion.div
                          key={plan.id}
                          className="snap-start shrink-0"
                          variants={{
                            hidden: { opacity: 0, y: 10 },
                            show: {
                              opacity: 1,
                              y: 0,
                              transition: {
                                duration: 0.22,
                                ease: "easeOut",
                                delay: Math.min(index, 6) * 0.03,
                              },
                            },
                          }}
                        >
                          <PlanCard
                            plan={plan}
                            onPrefetch={() => prefetchPlan(plan.id)}
                            onOpen={() => openPlan(plan)}
                          />
                        </motion.div>
                      ))}
                    </div>
                  </motion.section>
                ))}
              </motion.div>
            </AnimatePresence>
          </>
        )}
      </motion.div>

      {createPortal(
        <AnimatePresence>
          {activeOverlay ? (
            <motion.div
              key="plan-detail-overlay"
              className="fixed inset-0 z-[60] mx-auto max-w-md"
              initial={{ opacity: 1 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 1 }}
            >
              <motion.button
                type="button"
                aria-label="关闭计划详情"
                className="absolute inset-0 bg-scrim"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.22 }}
                onClick={closePlan}
              />
              <motion.div
                className={[
                  "absolute inset-0 flex flex-col overflow-hidden bg-[var(--bg-canvas)]",
                  isNative() && getPlatform() === "android"
                    ? "pt-[max(24px,env(safe-area-inset-top))]"
                    : "pt-[env(safe-area-inset-top)]",
                ].join(" ")}
                initial={{ y: "100%", borderRadius: 28, opacity: 0.94 }}
                animate={{ y: 0, borderRadius: 0, opacity: 1 }}
                exit={{ y: "100%", borderRadius: 28, opacity: 0.94 }}
                transition={STACK_SPRING}
                style={{ willChange: "transform, opacity" }}
              >
                <div className="min-h-0 flex-1 overflow-y-auto">
                  <PlanDetailView
                    planId={activeOverlay.id}
                    previewPlan={activeOverlay}
                    onClose={closePlan}
                  />
                </div>
              </motion.div>
            </motion.div>
          ) : null}
        </AnimatePresence>,
        document.body,
      )}
    </>
  );
}

function SegTab({
  active,
  onClick,
  label,
  later,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  later?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`pressable relative whitespace-nowrap rounded-full px-2.5 py-1.5 text-[12px] font-bold ${
        active ? "text-[var(--accent-ink)]" : "text-[var(--text-secondary)]"
      }`}
    >
      {active ? (
        <motion.span
          layoutId="plans-top-seg"
          className="absolute inset-0 rounded-full bg-[var(--accent-primary)]"
          transition={{ type: "spring", stiffness: 380, damping: 30 }}
        />
      ) : null}
      <span className="relative z-10 inline-flex items-center">
        {label}
        {later ? (
          <span
            className={`ml-1 rounded-full px-1 py-0.5 text-[9px] font-bold ${
              active
                ? "bg-[var(--accent-ink)]/15 text-[var(--accent-ink)]"
                : "text-[var(--text-secondary)]"
            }`}
          >
            后期
          </span>
        ) : null}
      </span>
    </button>
  );
}

function PlanCard({
  plan,
  onPrefetch,
  onOpen,
}: {
  plan: PlanTemplateCard;
  onPrefetch: () => void;
  onOpen: () => void;
}) {
  const badge = planCornerBadge(plan);
  const muscles = planMuscleLine(plan);
  const cadence = planCadenceLabel(plan);
  const source = planCredit(plan) || "官方";
  const meta = `${source} · ${cadence}`;
  const hasCover = Boolean(plan.cover_url);

  return (
    <button
      type="button"
      onPointerDown={onPrefetch}
      onClick={() => onOpen()}
      className="pressable block w-[160px] text-left"
    >
      <div
        className={`relative h-[184px] w-[160px] overflow-hidden rounded-[20px] ${
          hasCover ? "" : "smoked-glass"
        }`}
      >
        {hasCover ? (
          <>
            <div
              className="absolute inset-0 bg-cover bg-center"
              style={{ backgroundImage: `url("${resolveMediaUrl(plan.cover_url)}")` }}
            />
            <div
              className="absolute inset-0"
              style={{
                background:
                  "linear-gradient(180deg, rgba(0,0,0,0.08) 0%, rgba(0,0,0,0.18) 42%, rgba(0,0,0,0.78) 100%)",
              }}
            />
          </>
        ) : (
          <div
            className="pointer-events-none absolute inset-0"
            style={{
              background:
                "radial-gradient(120% 90% at 86% 14%, var(--accent-soft) 0%, transparent 62%), var(--hero-glass-bg)",
            }}
          />
        )}

        <div className="relative z-10 flex h-full flex-col p-3">
          {badge ? (
            <span
              className={`max-w-full self-start truncate rounded-full px-2 py-[3px] text-[10px] font-bold leading-none ${
                hasCover
                  ? "bg-white/16 text-white"
                  : "bg-[var(--surface-control)] text-[var(--text-secondary)]"
              }`}
            >
              {badge}
            </span>
          ) : (
            <span className="h-[18px]" aria-hidden />
          )}
          <div className="mt-auto min-w-0">
            <p
              className={`line-clamp-2 text-[17px] font-extrabold leading-snug tracking-tight ${
                hasCover ? "text-white" : "text-[var(--text-primary)]"
              }`}
            >
              {plan.title}
            </p>
            {muscles ? (
              <p
                className={`mt-1 line-clamp-1 text-[11px] font-medium ${
                  hasCover ? "text-white/75" : "text-[var(--text-secondary)]"
                }`}
              >
                {muscles}
              </p>
            ) : null}
          </div>
        </div>
      </div>

      <div className="mt-2 min-w-0 px-0.5">
        <p className="flex items-center gap-1.5 truncate text-[11px] text-[var(--text-secondary)]">
          <span
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--accent-primary)]"
            style={{ boxShadow: "0 0 8px var(--accent-glow)" }}
            aria-hidden
          />
          <NumText text={meta} />
        </p>
      </div>
    </button>
  );
}

function NumText({ text }: { text: string }) {
  const parts = text.split(/(\d+(?:[./-]\d+)?)/g);
  return (
    <span className="truncate">
      {parts.map((part, index) =>
        /^\d/.test(part) ? (
          <span key={`${part}-${index}`} className="font-num">
            {part}
          </span>
        ) : (
          <span key={`${part}-${index}`}>{part}</span>
        ),
      )}
    </span>
  );
}

function groupPlans(items: PlanTemplateCard[]) {
  const map = new Map<string, PlanTemplateCard[]>();
  for (const plan of items) {
    const key = plan.scene_tag || "热门计划";
    const list = map.get(key) || [];
    list.push(plan);
    map.set(key, list);
  }
  return Array.from(map.entries()).map(([title, groupItems]) => ({ title, items: groupItems }));
}
