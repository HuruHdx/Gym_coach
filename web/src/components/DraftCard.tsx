import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { api, resolveMediaUrl } from "../lib/api";
import { estimateDraftSummary } from "../lib/draftDuration";
import type { AgentReply, CardBlock, CardItem, TrainingSession } from "../types";
import { MUSCLE_OPTIONS, rebuildSubtitle } from "../types";
import { ReorderItem, ReorderList } from "./ReorderList";
import { WeightStepper } from "./WeightStepper";
import { SwapExerciseModal } from "./SwapExerciseModal";

type ResolvedThumb = { id: string; name_zh: string; thumb_url: string | null };

type Props = {
  card: CardBlock;
  onChange: (card: CardBlock) => void;
  onAdopted: (session: TrainingSession, confirmedCard: CardBlock) => void;
  /** 今日场次状态：已完成时默认不能再采纳 */
  todayStatus?: "none" | "active" | "done" | null;
  /** 今日已完成的非休息场次数，用来决定第 N 练文案 */
  todayDoneCount?: number;
};

function isLocked(status: string | undefined) {
  return status === "confirmed" || status === "expired";
}

export function DraftCard({ card, onChange, onAdopted, todayStatus = null, todayDoneCount = 0 }: Props) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [newMuscle, setNewMuscle] = useState<string>("胸");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [lockedExpanded, setLockedExpanded] = useState(false);
  const [thumbs, setThumbs] = useState<Record<string, ResolvedThumb>>({});
  const locked = isLocked(card.status);
  const todayDone = todayStatus === "done";
  const isTomorrow = Number(card.meta?.target_date_offset || 0) === 1;
  const editingTomorrow = Boolean(card.meta?.editing_tomorrow);
  const adoptedForTomorrow = Boolean(card.meta?.adopted_for_tomorrow);

  // 替换动作弹窗状态
  const [swapTarget, setSwapTarget] = useState<CardItem | null>(null);

  const titleKey = useMemo(
    () => card.items.map((it) => it.title.trim()).filter(Boolean).join("|"),
    [card.items],
  );
  const draftSummary = useMemo(() => estimateDraftSummary(card.items), [card.items]);

  useEffect(() => {
    const titles = card.items.map((it) => it.title.trim()).filter(Boolean);
    if (!titles.length) {
      setThumbs({});
      return;
    }
    let alive = true;
    const params = new URLSearchParams();
    params.set("names", titles.join(","));
    api<{ items: Record<string, ResolvedThumb> }>(`/api/exercises/resolve?${params}`)
      .then((res) => {
        if (alive) setThumbs(res.items || {});
      })
      .catch(() => {
        if (alive) setThumbs({});
      });
    return () => {
      alive = false;
    };
    // titleKey 变化即重拉
  }, [titleKey, card.items]);

  function openDetail(title: string) {
    const hit = thumbs[title];
    if (!hit?.id) return;
    navigate(`/exercises/${encodeURIComponent(hit.id)}`, { state: { from: "coach" } });
  }

  function updateItem(id: string, patch: Partial<CardItem>) {
    onChange({
      ...card,
      items: card.items.map((it) => {
        if (it.id !== id) return it;
        const next = { ...it, ...patch, meta: { ...it.meta, ...(patch.meta || {}) } };
        next.subtitle = rebuildSubtitle(next.meta);
        return next;
      }),
    });
  }

  function removeItem(id: string) {
    onChange({ ...card, items: card.items.filter((it) => it.id !== id) });
  }

  function reorderItems(ids: string[]) {
    const byId = new Map(card.items.map((it) => [it.id, it]));
    onChange({
      ...card,
      items: ids.flatMap((id) => {
        const row = byId.get(id);
        return row ? [row] : [];
      }),
    });
  }

  function handleSwap(item: CardItem) {
    setSwapTarget(item);
  }

  function onSelectReplacement(newTitle: string) {
    if (!swapTarget) return;
    updateItem(swapTarget.id, {
      title: newTitle,
      meta: { ...swapTarget.meta, exercise: newTitle },
    });
    setSwapTarget(null);
  }

  function addCustom() {
    const name = newName.trim();
    if (!/^[\u4e00-\u9fffA-Za-z].{0,20}$/.test(name) || !/[\u4e00-\u9fffA-Za-z]{2,}/.test(name)) {
      alert("动作名用中文或英文，至少两个字，不要只填数字。");
      return;
    }
    const id = `custom-${Date.now()}`;
    const meta = { sets: 3, reps: "10", muscle: newMuscle };
    onChange({
      ...card,
      items: [
        ...card.items,
        { id, title: name, subtitle: rebuildSubtitle(meta), meta, selected: true },
      ],
    });
    setNewName("");
    setAdding(false);
  }

  async function adopt(opts?: {
    forceReplaceDone?: boolean;
    appendToday?: boolean;
    targetDateOffset?: 0 | 1;
  }) {
    const forceReplaceDone = Boolean(opts?.forceReplaceDone);
    const appendToday = Boolean(opts?.appendToday);
    const targetDateOffset = opts?.targetDateOffset ?? 0;
    const selected = card.items.filter((i) => i.selected);
    if (!selected.length) {
      alert("至少勾选一个动作再采纳");
      return;
    }
    if (targetDateOffset === 1 && !editingTomorrow) {
      let existingTmr = qc.getQueryData<TrainingSession | null>(["training-tomorrow"]);
      if (existingTmr === undefined) {
        try {
          existingTmr = await api<TrainingSession | null>("/api/training/tomorrow");
        } catch {
          existingTmr = null;
        }
      }
      if (existingTmr) {
        const label = existingTmr.split_label ? `（${existingTmr.split_label}）` : "";
        const ok = confirm(`明天已有一份待练计划${label}，确定替换成这套吗？`);
        if (!ok) return;
      }
    }
    if (targetDateOffset === 0) {
      if (todayDone && !forceReplaceDone && !appendToday) {
        return;
      }
      if (todayDone && appendToday) {
        const ok = confirm(
          "今天已完成过训练。将保留刚才的记录，再开一场新的训练，确定吗？",
        );
        if (!ok) return;
      }
      if (todayDone && forceReplaceDone) {
        const ok = confirm(
          "确定要取消今天已完成的训练记录并重新开练吗？原场次会作废，统计里不再计入。",
        );
        if (!ok) return;
      }
      if (todayStatus === "active" && !appendToday) {
        const ok = confirm(
          "当前还有未完成的训练。确定取消这场并重新开练吗？未完成的进度会作废。",
        );
        if (!ok) return;
      }
    }
    setBusy(true);
    try {
      const planTemplateId =
        typeof card.meta?.plan_template_id === "string" ? card.meta.plan_template_id : null;
      const planBlockId =
        typeof card.meta?.plan_block_id === "number" ? card.meta.plan_block_id : null;
      const planType = typeof card.meta?.plan_type === "string" ? card.meta.plan_type : null;
      const splitFromMeta =
        typeof card.meta?.split_label === "string" ? card.meta.split_label : null;
      const coachQuote = extractCoachQuote(card, planType, planTemplateId);
      const session = await api<TrainingSession>("/api/training/adopt", {
        method: "POST",
        body: JSON.stringify({
          title: card.title,
          split_label:
            splitFromMeta ||
            (card.title.includes("·")
              ? card.title.split("·").pop()?.trim()
              : card.title.replace(/训$/, "") || null),
          items: selected,
          replace_today: targetDateOffset === 1 ? true : !appendToday,
          append_today: targetDateOffset === 1 ? false : appendToday,
          force_replace_done: targetDateOffset === 1 ? false : forceReplaceDone,
          target_date_offset: targetDateOffset,
          plan_template_id: planTemplateId,
          plan_block_id: planBlockId,
          plan_type: planType,
          coach_quote: coachQuote,
        }),
      });
      sessionStorage.removeItem("last_reply");
      const confirmedCard: CardBlock = {
        ...card,
        status: "confirmed",
        actions: [],
        meta: {
          ...card.meta,
          adopted_at: new Date().toISOString(),
          adopted_session_id: session.id,
          adopted_for_tomorrow: targetDateOffset === 1,
        },
      };
      onAdopted(session, confirmedCard);
    } catch (e) {
      alert(String(e));
    } finally {
      setBusy(false);
    }
  }

  if (locked) {
    const selected = card.items.filter((i) => i.selected);
    const displayItems = selected.length ? selected : card.items;
    const isExpired = card.status === "expired";
    const expiredReason = String(card.meta?.expired_reason || "");
    const label = isExpired
      ? expiredReason === "superseded"
        ? "已更新"
        : "已失效"
      : adoptedForTomorrow
        ? "已设为明日"
        : "已采纳";
    const summaryText = draftSummary?.label || `${displayItems.length} 个动作`;
    return (
      <div
        className={`rounded-xl border transition-opacity ${
          isExpired
            ? "border-line/70 bg-bg/60 opacity-70"
            : "border-line bg-elevated/85 opacity-95"
        }`}
      >
        <button
          type="button"
          onClick={() => setLockedExpanded((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left"
        >
          <div className="min-w-0 flex-1">
            <h2
              className={`truncate font-display text-sm font-bold ${
                isExpired ? "text-muted line-through decoration-line" : "text-ink"
              }`}
            >
              {card.title}
            </h2>
            <p className="num mt-0.5 truncate text-[11px] font-medium text-muted">{summaryText}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span
              className={`rounded px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wider ${
                isExpired ? "bg-line/80 text-muted" : "bg-tint text-accent-text"
              }`}
            >
              {label}
            </span>
            <span className="text-[11px] font-semibold text-muted">
              {lockedExpanded ? "收起" : "明细"}
            </span>
          </div>
        </button>

        {lockedExpanded && (
          <div className="border-t border-line/60 px-4 pb-3.5 pt-2.5">
            <ul className="space-y-1 text-xs text-muted">
              {displayItems.slice(0, 12).map((it) => (
                <li key={it.id}>
                  · {it.title}
                  {` · ${rebuildSubtitle(it.meta)}`}
                </li>
              ))}
            </ul>
            <p className="mt-2 text-[11px] text-muted">
              {isExpired
                ? expiredReason === "superseded"
                  ? "已有新版或已采纳其他方案，本草稿不再作为当前训练计划。"
                  : "旧草稿已失效，请重新跟教练说今天想练什么。"
                : adoptedForTomorrow
                  ? "已设为明日待练；明天打开「今日」即可直接开练。"
                  : "已进入今日执行；如需改计划，请直接告诉教练或新开一版草稿。"}
            </p>
          </div>
        )}
      </div>
    );
  }

  return (
    <>
      <div className="rounded-xl border border-line bg-elevated p-4 shadow-[0_12px_40px_rgba(18,20,15,0.08)] pop-in">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full bg-accent animate-pulse" />
          <h2 className="font-display text-lg font-bold">{card.title}</h2>
        </div>
        {draftSummary && (
          <p className="num mt-1.5 inline-flex items-center rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text">
            {draftSummary.label}
          </p>
        )}
        <p className="mt-1 text-xs text-muted">拖动排序 · 点组次调重量/组数 · 点 ⟳ 换动作</p>

        <ReorderList
          ids={card.items.map((it) => it.id)}
          labelOf={(id) => card.items.find((it) => it.id === id)?.title ?? ""}
          onReorder={reorderItems}
          className="mt-3 divide-y divide-line"
        >
          {card.items.map((it) => {
            const sets = Number(it.meta.sets ?? 3);
            const reps = String(it.meta.reps ?? "10");
            const weight = it.meta.weight != null ? Number(it.meta.weight) : null;
            const modality = String(it.meta.modality || "");
            const noLoad =
              Boolean(it.meta.no_load) ||
              modality === "有氧" ||
              modality === "HIIT" ||
              modality === "灵活性" ||
              /分钟|RPE|rpe|秒/.test(reps);
            const minuteMatch = reps.match(/(\d+)\s*分钟/);
            const minutes = minuteMatch ? Number(minuteMatch[1]) : null;
            const open = editingId === it.id;
            return (
              <ReorderItem key={it.id} id={it.id} className="py-3">
                <div className="min-w-0">
                  <div className="flex items-start gap-2.5">
                    <button
                      type="button"
                      aria-label="选入计划"
                      className={`mt-1 grid h-5 w-5 shrink-0 place-items-center rounded-[4px] border-[1.5px] transition-colors ${
                        it.selected ? "border-accent-ink bg-accent text-accent-ink font-bold text-xs" : "border-line bg-bg"
                      }`}
                      onClick={() => updateItem(it.id, { selected: !it.selected })}
                    >
                      {it.selected ? "✓" : ""}
                    </button>

                    <button
                      type="button"
                      className="pressable mt-0.5 h-10 w-10 shrink-0 overflow-hidden rounded-lg border border-line bg-bg"
                      onClick={() => openDetail(it.title)}
                      title={thumbs[it.title]?.id ? "查看动作详情" : "暂无动作库匹配"}
                      disabled={!thumbs[it.title]?.id}
                    >
                      {(typeof it.meta?.thumb_url === "string" && it.meta.thumb_url) ||
                      thumbs[it.title]?.thumb_url ? (
                        <img
                          src={resolveMediaUrl(
                            (typeof it.meta?.thumb_url === "string" && it.meta.thumb_url) ||
                              thumbs[it.title]!.thumb_url!,
                          )}
                          alt=""
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span className="grid h-full place-items-center text-[9px] font-bold text-muted">
                          无图
                        </span>
                      )}
                    </button>

                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        {thumbs[it.title]?.id ? (
                          <button
                            type="button"
                            className="pressable truncate text-left font-display text-sm font-bold text-ink underline-offset-2 hover:underline"
                            onClick={() => openDetail(it.title)}
                          >
                            {it.title}
                          </button>
                        ) : (
                          <span className="truncate font-display text-sm font-bold text-ink">{it.title}</span>
                        )}
                        <span className="shrink-0 rounded bg-bg px-1.5 py-0.5 text-[10px] text-muted">
                          {String(it.meta.muscle || "常用")}
                        </span>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1 pt-0.5">
                      <button
                        type="button"
                        title="在动作库中挑选替换"
                        className="pressable flex items-center gap-0.5 rounded-md border border-line bg-bg px-2 py-1 text-xs font-bold text-ink hover:bg-elevated"
                        onClick={() => handleSwap(it)}
                      >
                        <span>⟳</span>
                        <span className="text-[10px]">换</span>
                      </button>
                      <button
                        type="button"
                        title="移除此动作"
                        className="pressable rounded-md border border-line bg-bg px-2 py-1 text-xs font-bold text-muted hover:text-danger"
                        onClick={() => removeItem(it.id)}
                      >
                        ✕
                      </button>
                    </div>
                  </div>

                  <button
                    type="button"
                    className="mt-1 flex w-full min-w-0 items-start gap-1 pl-[30px] text-left text-xs font-semibold text-muted hover:text-ink"
                    onClick={() => setEditingId(open ? null : it.id)}
                  >
                    <span className="num min-w-0 flex-1 leading-relaxed">
                      {rebuildSubtitle(it.meta)}
                    </span>
                    <span className="shrink-0 whitespace-nowrap text-[10px] font-semibold text-accent-text">
                      {open ? "▲ 收起" : minutes != null ? "▼ 调时长" : noLoad ? "▼ 调轮数" : "▼ 调重量/组数"}
                    </span>
                  </button>

                  {open && (
                    <div className="mt-2.5 space-y-3 rounded-xl border border-line bg-bg p-3">
                      {!noLoad && (
                        <div>
                          <div className="mb-1.5 text-[11px] font-bold text-muted">目标重量</div>
                          <WeightStepper
                            wide
                            value={weight}
                            step={2.5}
                            emptyLabel={it.meta.bodyweight ? "自重" : "未设"}
                            label={`${it.title} 目标重量`}
                            onChange={(val) => {
                              const meta = { ...it.meta } as Record<string, unknown>;
                              if (val == null) delete meta.weight;
                              else meta.weight = val;
                              updateItem(it.id, { meta });
                            }}
                          />
                        </div>
                      )}

                      <div>
                        <div className="mb-1.5 text-[11px] font-bold text-muted">
                          {minutes != null ? "时长" : noLoad ? "轮数" : "计划组数"}
                        </div>
                        <div className="flex items-center rounded-lg border border-line bg-elevated p-0.5">
                          <button
                            type="button"
                            onClick={() => {
                              if (minutes != null) {
                                const next = Math.max(5, minutes - 5);
                                updateItem(it.id, {
                                  meta: { ...it.meta, reps: reps.replace(/(\d+)(\s*分钟)/, `${next}$2`) },
                                });
                                return;
                              }
                              updateItem(it.id, {
                                meta: { ...it.meta, sets: Math.max(1, sets - 1) },
                              });
                            }}
                            className="pressable grid h-9 w-9 shrink-0 place-items-center rounded-md text-base font-black text-ink"
                            aria-label="减少"
                          >
                            −
                          </button>
                          <span className="min-w-0 flex-1 text-center font-display text-sm font-bold">
                            {minutes != null ? `${minutes} 分钟` : noLoad ? `${sets} 轮` : `${sets} 组`}
                          </span>
                          <button
                            type="button"
                            onClick={() => {
                              if (minutes != null) {
                                const next = Math.min(90, minutes + 5);
                                updateItem(it.id, {
                                  meta: { ...it.meta, reps: reps.replace(/(\d+)(\s*分钟)/, `${next}$2`) },
                                });
                                return;
                              }
                              updateItem(it.id, {
                                meta: { ...it.meta, sets: Math.min(10, sets + 1) },
                              });
                            }}
                            className="pressable grid h-9 w-9 shrink-0 place-items-center rounded-md text-base font-black text-ink"
                            aria-label="增加"
                          >
                            +
                          </button>
                        </div>
                      </div>

                      {!noLoad && (
                        <div>
                          <div className="mb-1.5 text-[11px] font-bold text-muted">每组次数</div>
                          <div className="flex flex-wrap gap-1.5">
                            {["6-8", "8-10", "10-12", "12-15", "力竭"].map((r) => (
                              <button
                                key={r}
                                type="button"
                                className={`pressable min-h-9 min-w-[30%] flex-1 rounded-lg px-2 py-2 text-center text-xs font-bold ${
                                  reps === r
                                    ? "bg-accent font-extrabold text-accent-ink"
                                    : "border border-line bg-elevated text-ink"
                                }`}
                                onClick={() =>
                                  updateItem(it.id, {
                                    meta: { ...it.meta, reps: r },
                                  })
                                }
                              >
                                {r}
                              </button>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </ReorderItem>
            );
          })}
        </ReorderList>

        {adding ? (
          <div className="mt-3 space-y-2">
            <input
              className="w-full rounded-md border border-line bg-bg px-3 py-2 text-xs outline-none"
              placeholder="输入自定义动作名..."
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && addCustom()}
              autoFocus
            />
            <p className="text-[11px] font-bold text-muted">部位</p>
            <div className="flex flex-wrap gap-1.5">
              {MUSCLE_OPTIONS.map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`rounded-md border px-2 py-1 text-[11px] font-bold ${
                    newMuscle === m ? "border-ink bg-ink text-bg" : "border-line bg-bg text-ink"
                  }`}
                  onClick={() => setNewMuscle(m)}
                >
                  {m}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="rounded-md bg-accent px-3 py-2 font-display text-xs font-bold text-accent-ink"
              onClick={addCustom}
            >
              添加
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="mt-3 flex items-center gap-1 text-xs font-bold text-muted hover:text-ink"
            onClick={() => setAdding(true)}
          >
            <span>＋</span>
            <span>添加自定义动作</span>
          </button>
        )}

        {isTomorrow ? (
          <div className="mt-4 space-y-2">
            <button
              type="button"
              disabled={busy || !card.items.some((i) => i.selected)}
              onClick={() => void adopt({ targetDateOffset: 1 })}
              className="pressable w-full rounded-lg bg-accent py-3.5 font-display text-sm font-extrabold text-accent-ink shadow-md disabled:opacity-50"
            >
              {busy ? "正在保存明日待练…" : editingTomorrow ? "保存明日待练修改" : "设为明日待练"}
            </button>
            {!editingTomorrow && (
              <button
                type="button"
                disabled={busy || !card.items.some((i) => i.selected)}
                onClick={() =>
                  void adopt(todayDone ? { appendToday: true, targetDateOffset: 0 } : { targetDateOffset: 0 })
                }
                className="w-full py-1 text-center text-[11.5px] font-semibold text-muted underline-offset-2 hover:text-ink hover:underline disabled:opacity-50"
              >
                {todayDone ? "今天有空？作为今日第 2 练开练" : "今天有空？直接采纳到今日开练"}
              </button>
            )}
          </div>
        ) : todayDone ? (
          <div className="mt-4 space-y-2">
            <p className="text-center text-[11px] text-muted">
              今日已完成 <span className="num">{Math.max(todayDoneCount, 1)}</span> 练 · 开启后将保留已有记录
            </p>
            {todayDoneCount >= 2 ? (
              <>
                <button
                  type="button"
                  disabled={busy || !card.items.some((i) => i.selected)}
                  onClick={() => void adopt({ targetDateOffset: 1 })}
                  className="pressable w-full rounded-lg bg-accent py-3.5 font-display text-sm font-extrabold text-accent-ink shadow-md disabled:opacity-50"
                >
                  {busy ? "处理中…" : "设为明日待练"}
                </button>
                <button
                  type="button"
                  disabled={busy || !card.items.some((i) => i.selected)}
                  onClick={() => void adopt({ appendToday: true })}
                  className="w-full py-1 text-center text-[11.5px] font-semibold text-muted underline-offset-2 hover:text-ink hover:underline disabled:opacity-50"
                >
                  仍要作为今日第 {Math.max(todayDoneCount, 1) + 1} 练开练
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={busy || !card.items.some((i) => i.selected)}
                  onClick={() => void adopt({ appendToday: true })}
                  className="pressable w-full rounded-lg bg-accent py-3.5 font-display text-sm font-extrabold text-accent-ink shadow-md disabled:opacity-50"
                >
                  {busy ? "处理中…" : "作为今日第 2 练开练"}
                </button>
                <button
                  type="button"
                  disabled={busy || !card.items.some((i) => i.selected)}
                  onClick={() => void adopt({ targetDateOffset: 1 })}
                  className="w-full py-1 text-center text-[11.5px] font-semibold text-muted underline-offset-2 hover:text-ink hover:underline disabled:opacity-50"
                >
                  改为明日待练
                </button>
              </>
            )}
          </div>
        ) : (
          <button
            type="button"
            disabled={busy || !card.items.some((i) => i.selected)}
            onClick={() => void adopt()}
            className="pressable mt-4 w-full rounded-lg bg-accent py-3.5 font-display text-sm font-extrabold text-accent-ink shadow-md disabled:opacity-50"
          >
            {busy
              ? "正在采纳生成今日日程…"
              : todayStatus === "active"
                ? "取消当前训练并重新开练"
                : "采纳 · 进入今日执行"}
          </button>
        )}
      </div>

      {/* 换动作抽屉弹窗 */}
      {swapTarget && (
        <SwapExerciseModal
          isOpen={Boolean(swapTarget)}
          currentTitle={swapTarget.title}
          muscle={String(swapTarget.meta.muscle || "胸")}
          onClose={() => setSwapTarget(null)}
          onSelect={onSelectReplacement}
        />
      )}
    </>
  );
}

/** B2 引语：优先 meta，其次教练回复首句；模板场次不写。 */
function extractCoachQuote(
  card: CardBlock,
  planType: string | null,
  planTemplateId: string | null,
): string | null {
  if (planTemplateId || planType === "framework" || planType === "fixed") return null;
  const fromMeta = card.meta?.coach_quote ?? card.meta?.quote ?? card.meta?.rationale;
  if (typeof fromMeta === "string" && fromMeta.trim()) {
    return fromMeta.trim().slice(0, 200);
  }
  try {
    const raw = sessionStorage.getItem("last_reply");
    if (!raw) return null;
    const reply = JSON.parse(raw) as AgentReply;
    const text = (reply.blocks || [])
      .filter((b): b is { kind: "text"; text: string } => b.kind === "text")
      .map((b) => b.text.trim())
      .filter(Boolean)
      .join(" ");
    if (!text) return null;
    const first = text.split(/[。！？\n]/)[0]?.trim() || text;
    return first.slice(0, 200);
  } catch {
    return null;
  }
}
