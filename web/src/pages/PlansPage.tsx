import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Dumbbell, Pencil, Plus, Search } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { PlanDetailView } from "../components/PlanDetailView";
import { feedbackError, toast } from "../feedback";
import {
  fetchFollowing,
  fetchPlanDetail,
  fetchPlans,
  resolveMediaUrl,
} from "../lib/api";
import { getPlatform, hapticLight, isNative } from "../lib/native";
import {
  planCadenceLabel,
  planCornerBadge,
  planCredit,
  planMuscleLine,
} from "../lib/planCardMeta";
import { useCustomPlanDraftStore } from "../store/customPlanDraftStore";
import type { PlanTemplateCard } from "../types";

const STACK_SPRING = { type: "spring" as const, stiffness: 320, damping: 32, mass: 0.9 };
const TAB_SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };
const OVERLAY_STATE_KEY = "gymPlanOverlay";

type PlanScopeTab = "official" | "mine";

export function PlansPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();

  const initialTab: PlanScopeTab = searchParams.get("tab") === "mine" ? "mine" : "official";
  const [tab, setTab] = useState<PlanScopeTab>(initialTab);
  const [scene, setScene] = useState("全部");
  const [q, setQ] = useState("");
  const [activeOverlay, setActiveOverlay] = useState<PlanTemplateCard | null>(null);
  const [loadingEditId, setLoadingEditId] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const editReqIdRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      editReqIdRef.current += 1;
    };
  }, []);

  const startNew = useCustomPlanDraftStore((s) => s.startNew);
  const startEdit = useCustomPlanDraftStore((s) => s.startEdit);

  useEffect(() => {
    const paramTab = searchParams.get("tab");
    if (paramTab === "mine" && tab !== "mine") setTab("mine");
    else if (paramTab === "official" && tab !== "official") setTab("official");
  }, [searchParams, tab]);

  function switchTab(next: PlanScopeTab) {
    if (next === tab) return;
    void hapticLight();
    setTab(next);
    const nextParams = new URLSearchParams(searchParams);
    if (next === "mine") nextParams.set("tab", "mine");
    else nextParams.delete("tab");
    setSearchParams(nextParams, { replace: true });
  }

  const officialQuery = useQuery({
    queryKey: ["plans", "official"],
    queryFn: () => fetchPlans({ scope: "official" }),
    enabled: tab === "official",
  });

  const mineQuery = useQuery({
    queryKey: ["plans", "mine"],
    queryFn: () => fetchPlans({ scope: "mine" }),
    enabled: tab === "mine",
  });

  const followingQuery = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
    enabled: tab === "mine",
  });

  const officialItems = officialQuery.data?.items ?? [];
  const mineItems = mineQuery.data?.items ?? [];
  const activePlanId = followingQuery.data?.active_plan_id ?? null;

  const sceneChips = useMemo(() => {
    const tags = new Set<string>();
    for (const plan of officialItems) {
      if (plan.scene_tag) tags.add(plan.scene_tag);
    }
    return ["全部", ...Array.from(tags)];
  }, [officialItems]);

  const filteredOfficial = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return officialItems.filter((plan) => {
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
  }, [officialItems, scene, q]);

  const groups = useMemo(() => groupPlans(filteredOfficial), [filteredOfficial]);
  const overlayOpen = Boolean(activeOverlay);

  function prefetchPlan(planId: string) {
    void qc.prefetchQuery({
      queryKey: ["plan-detail", planId],
      queryFn: () => fetchPlanDetail(planId),
    });
  }

  function openPlan(plan: PlanTemplateCard) {
    editReqIdRef.current += 1;
    setLoadingEditId(null);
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

  function handleCreatePlan() {
    editReqIdRef.current += 1;
    setLoadingEditId(null);
    void hapticLight();
    startNew();
    navigate("/plans/custom/edit");
  }

  async function handleEditPlan(plan: PlanTemplateCard) {
    if (loadingEditId) return;
    void hapticLight();
    const reqId = ++editReqIdRef.current;
    setLoadingEditId(plan.id);
    try {
      const detail = await qc.fetchQuery({
        queryKey: ["plan-detail", plan.id],
        queryFn: () => fetchPlanDetail(plan.id),
      });
      if (!mountedRef.current || editReqIdRef.current !== reqId) return;
      startEdit(detail);
      navigate(`/plans/custom/edit?id=${encodeURIComponent(detail.id)}`);
    } catch (e) {
      if (!mountedRef.current || editReqIdRef.current !== reqId) return;
      toast.err(feedbackError(e));
    } finally {
      if (mountedRef.current && editReqIdRef.current === reqId) {
        setLoadingEditId(null);
      }
    }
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
        {/* 吸顶顶栏：返回 + 训记风无框大字号切换 + 新建 */}
        <div className="sticky top-0 z-20 -mx-4 border-b border-line/40 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-3">
              <BackButton variant="glass" to="/training" />
              <div className="flex items-baseline gap-4">
                {(
                  [
                    { key: "official" as const, label: "官方计划" },
                    { key: "mine" as const, label: "我的计划" },
                  ] as const
                ).map((item) => {
                  const active = tab === item.key;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => switchTab(item.key)}
                      className="pressable relative pb-1 text-left"
                    >
                      <span
                        className={`transition-all ${
                          active
                            ? "font-display text-[19px] font-extrabold tracking-tight text-[var(--text-primary)]"
                            : "text-[14.5px] font-semibold text-muted"
                        }`}
                      >
                        {item.label}
                      </span>
                      {active ? (
                        <motion.span
                          layoutId="plans-scope-underline"
                          transition={TAB_SPRING}
                          className="absolute bottom-0 left-1/2 h-[3px] w-5 -translate-x-1/2 rounded-full bg-[var(--accent-primary)]"
                        />
                      ) : null}
                    </button>
                  );
                })}
              </div>
            </div>

            <button
              type="button"
              onClick={handleCreatePlan}
              className="cta-primary pressable inline-flex shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-[12px] font-extrabold text-[var(--accent-ink)]"
            >
              <Plus size={14} strokeWidth={2.6} />
              新建
            </button>
          </div>

          {/* 仅官方计划展示搜索与栏目筛选，保持我的计划极简 */}
          {tab === "official" && (
            <>
              <label className="smoked-glass mt-2.5 flex items-center gap-2 rounded-full px-3.5 py-2">
                <Search size={16} className="shrink-0 text-[var(--text-secondary)]" />
                <input
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  placeholder="搜索训练计划"
                  className="w-full bg-transparent text-[16px] outline-none placeholder:text-[var(--text-secondary)]"
                />
              </label>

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
            </>
          )}
        </div>

        {/* 官方计划视图 */}
        {tab === "official" ? (
          <>
            {officialQuery.isLoading && (
              <p className="mt-4 text-sm text-[var(--text-secondary)]">加载中…</p>
            )}
            {officialQuery.isError && (
              <p className="mt-4 text-sm text-danger">加载失败，请稍后重试。</p>
            )}
            {!officialQuery.isLoading &&
              !officialQuery.isError &&
              filteredOfficial.length === 0 && (
                <p className="mt-8 text-center text-sm text-[var(--text-secondary)]">
                  {officialItems.length === 0 ? "暂无已发布计划" : "没有符合条件的计划"}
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
                    transition: { staggerChildren: 0.045, delayChildren: 0.02 },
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
        ) : (
          /* 我的计划视图：极简纵向列表 */
          <div className="mt-3.5 space-y-2.5">
            {mineQuery.isLoading && (
              <p className="text-sm text-[var(--text-secondary)]">加载中…</p>
            )}
            {mineQuery.isError && (
              <p className="text-sm text-danger">加载失败，请稍后重试。</p>
            )}
            {!mineQuery.isLoading && !mineQuery.isError && mineItems.length === 0 && (
              <div className="smoked-glass mt-4 flex flex-col items-center rounded-[24px] px-6 py-10 text-center">
                <span className="grid h-14 w-14 place-items-center rounded-2xl bg-[var(--surface-control)] text-accent-text">
                  <Dumbbell size={26} strokeWidth={1.7} />
                </span>
                <p className="mt-4 text-[16px] font-extrabold text-[var(--text-primary)]">
                  还没有自建计划
                </p>
                <p className="mt-1.5 text-[12.5px] leading-relaxed text-muted">
                  从动作库连选或手写动作，拼出专属的单日训练或三分化课表，一键跟练打卡
                </p>
                <button
                  type="button"
                  onClick={handleCreatePlan}
                  className="cta-primary pressable mt-5 inline-flex items-center gap-1.5 rounded-full px-5 py-3 text-[13px] font-extrabold text-[var(--accent-ink)]"
                >
                  <Plus size={15} strokeWidth={2.5} />
                  创建第一个计划
                </button>
              </div>
            )}

            {mineItems.map((plan) => {
              const isFollowing = activePlanId === plan.id;
              const muscles = planMuscleLine(plan, 5);
              const cadence = planCadenceLabel(plan);
              const blockNames = (plan.block_titles || []).filter(Boolean).slice(0, 4).join(" / ");
              return (
                <div
                  key={plan.id}
                  onPointerDown={() => prefetchPlan(plan.id)}
                  onClick={() => openPlan(plan)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      openPlan(plan);
                    }
                  }}
                  className="smoked-glass pressable flex cursor-pointer items-center gap-3 rounded-[22px] p-3.5 text-left"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-[15.5px] font-extrabold text-[var(--text-primary)]">
                        {plan.title}
                      </p>
                      {isFollowing && (
                        <span className="shrink-0 rounded-full bg-[rgb(var(--accent-rgb)/0.16)] px-2 py-0.5 text-[10px] font-extrabold text-accent-text">
                          跟练中
                        </span>
                      )}
                    </div>
                    <p className="mt-1 truncate text-[12px] text-[var(--text-secondary)]">
                      <NumText text={cadence} />
                      {muscles ? ` · ${muscles}` : ""}
                    </p>
                    {blockNames && (plan.block_count ?? 0) > 1 && (
                      <p className="mt-0.5 truncate text-[11px] text-muted">{blockNames}</p>
                    )}
                  </div>

                  <button
                    type="button"
                    aria-label={`编辑 ${plan.title}`}
                    disabled={loadingEditId === plan.id}
                    onClick={(e) => {
                      e.stopPropagation();
                      void handleEditPlan(plan);
                    }}
                    className="pressable grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-secondary)] disabled:opacity-40"
                  >
                    <Pencil size={15} />
                  </button>
                </div>
              );
            })}
          </div>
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
                    onEditNavigate={() => {
                      const current = window.history.state as { [OVERLAY_STATE_KEY]?: boolean } | null;
                      const editUrl = `/plans/custom/edit?id=${encodeURIComponent(activeOverlay.id)}`;
                      setActiveOverlay(null);
                      // 若当前栈顶是 openPlan 推入的假 overlay 帧，用 replace 原地替换，避免返回多点一次
                      navigate(editUrl, { replace: Boolean(current?.[OVERLAY_STATE_KEY]) });
                    }}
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
