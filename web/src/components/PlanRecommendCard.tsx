import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { followPlan, fetchFollowing, resolveMediaUrl } from "../lib/api";
import { toast } from "../feedback";
import type { CardBlock, FollowingProgress } from "../types";

type Props = {
  card: CardBlock;
};

function planIdOf(item: CardBlock["items"][number]): string | null {
  const meta = item.meta || {};
  if (typeof meta.plan_id === "string" && meta.plan_id.trim()) return meta.plan_id.trim();
  const raw = String(item.id || "");
  if (raw.startsWith("plan-")) return raw.slice(5) || null;
  return raw || null;
}

/**
 * 荐计划卡：未跟练时可加入；一旦已有跟练，本卡只留查看（标明哪套是当前），
 * 不再在聊天气泡里切换——换计划去计划库/详情。
 */
export function PlanRecommendCard({ card }: Props) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [busyId, setBusyId] = useState<string | null>(null);
  const followingQuery = useQuery({
    queryKey: ["plans-following"],
    queryFn: fetchFollowing,
  });
  const activePlanId = followingQuery.data?.active_plan_id ?? null;
  /** 已选过跟练：本张推荐卡结束加入流程，仅可查看 */
  const cardSpent = Boolean(activePlanId);
  const isAttached =
    Boolean(card.meta?.attached) || card.meta?.source === "plan_recommend_attach";

  if (isAttached) {
    return (
      <div className="rounded-xl border border-line bg-bg/85 px-3 py-2">
        <ul className="divide-y divide-line">
          {card.items.map((item) => {
            const planId = planIdOf(item);
            return (
              <li key={item.id} className="flex items-center justify-between gap-2 py-1.5 first:pt-0 last:pb-0">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[12px] font-bold text-ink">
                    <span className="mr-1.5 text-[10.5px] font-semibold text-muted">参考单日计划</span>
                    {item.title}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={!planId}
                  onClick={() => {
                    if (planId) {
                      navigate(`/plans/${encodeURIComponent(planId)}`, {
                        state: { from: "coach" },
                      });
                    }
                  }}
                  className="pressable shrink-0 text-[11.5px] font-bold text-accent-text disabled:opacity-40"
                >
                  查看 ›
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    );
  }

  async function onFollow(planId: string, title: string) {
    if (!planId || busyId || cardSpent) return;
    setBusyId(planId);
    try {
      const next = await followPlan(planId);
      qc.setQueryData<FollowingProgress>(["plans-following"], next);
      void qc.invalidateQueries({ queryKey: ["plans"] });
      void qc.invalidateQueries({ queryKey: ["plan-detail", planId] });
      toast.ok(`已加入「${title}」`);
    } catch (e) {
      alert(e instanceof Error ? e.message : "加入跟练失败");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="rounded-lg border border-line bg-elevated p-3.5 shadow-card">
      <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-muted">可跟计划</p>
      <h3 className="mt-1 font-display text-[17px] font-extrabold tracking-tight text-ink">
        {card.title || "为你挑了几套计划"}
      </h3>
      {cardSpent ? (
        <p className="mt-1 text-[11.5px] leading-relaxed text-muted">
          已选定跟练计划，这张推荐只可查看。要换计划去计划库或详情页。
        </p>
      ) : null}
      <ul className="mt-3 space-y-2.5">
        {card.items.map((item) => {
          const planId = planIdOf(item);
          const cover =
            typeof item.meta?.cover_url === "string" ? item.meta.cover_url : null;
          const scene =
            typeof item.meta?.scene_tag === "string" ? item.meta.scene_tag : null;
          const isCurrent = Boolean(planId && activePlanId && planId === activePlanId);
          return (
            <li
              key={item.id}
              className={`overflow-hidden rounded-[14px] border bg-bg ${
                isCurrent ? "border-accent" : "border-line"
              } ${cardSpent && !isCurrent ? "opacity-70" : ""}`}
            >
              <div className="flex gap-3 p-2.5">
                <div className="h-16 w-16 shrink-0 overflow-hidden rounded-xl bg-gradient-to-br from-[var(--hero-a)] to-elevated">
                  {cover ? (
                    <img src={resolveMediaUrl(cover)} alt="" className="h-full w-full object-cover" />
                  ) : null}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-2">
                    <p className="truncate text-[14px] font-extrabold text-ink">{item.title}</p>
                    {isCurrent ? (
                      <span className="shrink-0 rounded-md bg-tint px-1.5 py-0.5 text-[10px] font-extrabold text-accent-text">
                        ✓ 跟练中
                      </span>
                    ) : null}
                  </div>
                  {item.subtitle ? (
                    <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-relaxed text-muted">
                      {item.subtitle}
                    </p>
                  ) : null}
                  {scene ? (
                    <p className="mt-1 text-[10.5px] font-bold text-accent-text">{scene}</p>
                  ) : null}
                </div>
              </div>
              <div className="flex gap-2 border-t border-line px-2.5 py-2">
                <button
                  type="button"
                  disabled={!planId || Boolean(busyId)}
                  className={`pressable rounded-[10px] border border-line bg-elevated py-2 text-[12px] font-bold text-ink disabled:opacity-50 ${
                    cardSpent ? "w-full" : "flex-1"
                  }`}
                  onClick={() => {
                    if (planId) {
                      navigate(`/plans/${encodeURIComponent(planId)}`, {
                        state: { from: "coach" },
                      });
                    }
                  }}
                >
                  查看详情
                </button>
                {!cardSpent ? (
                  <button
                    type="button"
                    disabled={!planId || Boolean(busyId)}
                    className="pressable flex-1 rounded-[10px] bg-accent py-2 text-[12px] font-extrabold text-accent-ink disabled:opacity-50"
                    onClick={() => {
                      if (planId) void onFollow(planId, item.title);
                    }}
                  >
                    {busyId === planId ? "加入中…" : "加入跟练"}
                  </button>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
