import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { RotateCw, X } from "lucide-react";
import { api, resolveMediaUrl } from "../lib/api";
import { estimateDraftSummary } from "../lib/draftDuration";
import type { AgentReply, CardBlock, CardItem, TrainingSession } from "../types";
import { MUSCLE_OPTIONS, rebuildSubtitle } from "../types";
import { ReorderItem, ReorderList } from "./ReorderList";
import { DraftTuneDrawer, type DraftTuneValue } from "./DraftTuneDrawer";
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

function formatSetsLabel(meta: Record<string, unknown>): string {
  const sets = meta.sets;
  const reps = String(meta.reps || "-");
  const weight = meta.weight;
  const timed = /分钟|秒/.test(reps) || meta.no_load === true;
  if (timed) return reps;
  const base = sets != null ? `${sets}×${reps}` : reps;
  if (weight != null && weight !== "") return `${base} · ${weight}kg`;
  return base;
}

function DraftThumb({
  src,
  onClick,
  disabled,
  title,
}: {
  src?: string | null;
  onClick: () => void;
  disabled: boolean;
  title: string;
}) {
  const [imgError, setImgError] = useState(false);
  useEffect(() => {
    setImgError(false);
  }, [src]);
  const showImg = Boolean(src) && !imgError;
  return (
    <button
      type="button"
      className="pressable mt-0.5 h-10 w-10 shrink-0 overflow-hidden rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
      onClick={onClick}
      title={title}
      disabled={disabled}
    >
      {showImg ? (
        <img
          src={resolveMediaUrl(src)}
          alt=""
          className="h-full w-full object-cover"
          onError={() => setImgError(true)}
        />
      ) : (
        <span className="grid h-full place-items-center text-[var(--text-secondary)]">
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden
          >
            <path d="M6.5 6.5v11M17.5 6.5v11M4 9.5v5M20 9.5v5M6.5 12h11" />
          </svg>
        </span>
      )}
    </button>
  );
}

export function DraftCard({ card, onChange, onAdopted, todayStatus = null, todayDoneCount = 0 }: Props) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [newMuscle, setNewMuscle] = useState<string>("胸");
  const [tuneId, setTuneId] = useState<string | null>(null);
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
    if (tuneId === id) setTuneId(null);
    onChange({ ...card, items: card.items.filter((it) => it.id !== id) });
  }

  function applyTune(id: string, next: DraftTuneValue) {
    onChange({
      ...card,
      items: card.items.map((it) => {
        if (it.id !== id) return it;
        const meta = { ...it.meta, sets: next.sets, reps: next.reps } as Record<string, unknown>;
        if (next.weight == null) delete meta.weight;
        else meta.weight = next.weight;
        return { ...it, meta, subtitle: rebuildSubtitle(meta) };
      }),
    });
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
    setTuneId(null);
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
    const selected = card.items.map((item) => ({ ...item, selected: true }));
    if (!selected.length) {
      alert("至少保留一个动作再采纳");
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
    const displayItems = card.items;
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
        className={`smoked-glass rounded-xl transition-opacity ${
          isExpired ? "opacity-70" : "opacity-95"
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
                isExpired ? "text-[var(--text-secondary)] line-through decoration-[var(--border-subtle)]" : "text-[var(--text-primary)]"
              }`}
            >
              {card.title}
            </h2>
            <p className="num mt-0.5 truncate text-[11px] font-medium text-[var(--text-secondary)]">{summaryText}</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span
              className={`rounded px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wider ${
                isExpired ? "bg-[var(--bg-elevated)] text-[var(--text-secondary)]" : "bg-[var(--accent-soft)] text-[var(--accent-primary)]"
              }`}
            >
              {label}
            </span>
            <span className="text-[11px] font-semibold text-[var(--text-secondary)]">
              {lockedExpanded ? "收起" : "明细"}
            </span>
          </div>
        </button>

        {lockedExpanded && (
          <div className="border-t border-[var(--border-subtle)] px-4 pb-3.5 pt-2.5">
            <ul className="space-y-1 text-xs text-[var(--text-secondary)]">
              {displayItems.slice(0, 12).map((it) => (
                <li key={it.id}>
                  · {it.title}
                  {` · ${rebuildSubtitle(it.meta)}`}
                </li>
              ))}
            </ul>
            <p className="mt-2 text-[11px] text-[var(--text-secondary)]">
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
      <div className="smoked-glass rounded-xl p-4 pb-5 pop-in">
        <div className="flex items-center gap-2">
          <span className="h-2 w-2 shrink-0 rounded-full bg-[var(--accent-primary)] animate-pulse" />
          <h2 className="font-display text-lg font-bold text-[var(--text-primary)]">{card.title}</h2>
        </div>
        {draftSummary && (
          <p className="num mt-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
            {draftSummary.label}
          </p>
        )}

        <ReorderList
          ids={card.items.map((it) => it.id)}
          labelOf={(id) => card.items.find((it) => it.id === id)?.title ?? ""}
          onReorder={reorderItems}
          className="mt-3 divide-y divide-[var(--border-subtle)]"
        >
          {card.items.map((it) => {
            const thumbSrc =
              (typeof it.meta?.thumb_url === "string" && it.meta.thumb_url) ||
              thumbs[it.title]?.thumb_url ||
              null;
            return (
              <ReorderItem
                key={it.id}
                id={it.id}
                className="py-3"
                handleClassName="mt-1 text-[var(--text-secondary)]"
              >
                <div className="min-w-0">
                  <div className="flex items-start gap-2">
                    <DraftThumb
                      src={thumbSrc}
                      onClick={() => openDetail(it.title)}
                      disabled={!thumbs[it.title]?.id}
                      title={thumbs[it.title]?.id ? "查看动作详情" : "暂无动作库匹配"}
                    />

                    <div className="min-w-0 flex-1">
                      <div className="flex items-start gap-1.5">
                        {thumbs[it.title]?.id ? (
                          <button
                            type="button"
                            className="pressable min-w-0 text-left font-display text-sm font-bold leading-snug text-[var(--text-primary)]"
                            onClick={() => openDetail(it.title)}
                          >
                            {it.title}
                          </button>
                        ) : (
                          <span className="min-w-0 font-display text-sm font-bold leading-snug text-[var(--text-primary)]">{it.title}</span>
                        )}
                        <span className="mt-0.5 shrink-0 rounded-full bg-[var(--bg-elevated)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                          {String(it.meta.muscle || "常用")}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="mt-1.5 inline-flex max-w-full items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-left"
                        onClick={() => setTuneId(it.id)}
                      >
                        <span className="num truncate text-[11px] font-medium text-[var(--text-secondary)]">
                          {formatSetsLabel(it.meta)}
                        </span>
                      </button>
                    </div>

                    <div className="flex shrink-0 items-center gap-1 pt-0.5">
                      <button
                        type="button"
                        title="在动作库中挑选替换"
                        aria-label="换动作"
                        className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                        onClick={() => handleSwap(it)}
                      >
                        <RotateCw className="h-3.5 w-3.5" strokeWidth={1.75} />
                      </button>
                      <button
                        type="button"
                        title="移除此动作"
                        aria-label="删除动作"
                        className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                        onClick={() => removeItem(it.id)}
                      >
                        <X className="h-3.5 w-3.5" strokeWidth={1.75} />
                      </button>
                    </div>
                  </div>
                </div>
              </ReorderItem>
            );
          })}
        </ReorderList>

        {adding ? (
          <div className="mt-3 space-y-2">
            <input
              className="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3 py-2 text-[16px] text-[var(--text-primary)] outline-none"
              placeholder="输入自定义动作名..."
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && addCustom()}
              autoFocus
            />
            <p className="text-[11px] font-bold text-[var(--text-secondary)]">部位</p>
            <div className="flex flex-wrap gap-1.5">
              {MUSCLE_OPTIONS.map((m) => (
                <button
                  key={m}
                  type="button"
                  className={`rounded-md border px-2 py-1 text-[11px] font-bold ${
                    newMuscle === m
                      ? "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-primary)]"
                  }`}
                  onClick={() => setNewMuscle(m)}
                >
                  {m}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="rounded-md bg-[var(--accent-primary)] px-3 py-2 font-display text-xs font-bold text-[var(--accent-ink)]"
              onClick={addCustom}
            >
              添加
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="mt-3 flex items-center gap-1 text-xs font-bold text-[var(--text-secondary)]"
            onClick={() => setAdding(true)}
          >
            <span>＋</span>
            <span>添加自定义动作</span>
          </button>
        )}

        {isTomorrow ? (
          <div className="mt-4 space-y-2 pb-1">
            <button
              type="button"
              disabled={busy || card.items.length === 0}
              onClick={() => void adopt({ targetDateOffset: 1 })}
              className="pressable w-full rounded-full bg-[var(--accent-primary)] py-3.5 font-display text-sm font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
            >
              {busy ? "正在保存明日待练…" : editingTomorrow ? "保存明日待练修改" : "设为明日待练"}
            </button>
            {!editingTomorrow && (
              <button
                type="button"
                disabled={busy || card.items.length === 0}
                onClick={() =>
                  void adopt(todayDone ? { appendToday: true, targetDateOffset: 0 } : { targetDateOffset: 0 })
                }
                className="w-full py-1 text-center text-[11.5px] font-semibold text-[var(--text-secondary)] underline-offset-2 hover:text-[var(--text-primary)] hover:underline disabled:opacity-50"
              >
                {todayDone ? "今天有空？作为今日第 2 练开练" : "今天有空？直接采纳到今日开练"}
              </button>
            )}
          </div>
        ) : todayDone ? (
          <div className="mt-4 space-y-2 pb-1">
            <p className="text-center text-[11px] text-[var(--text-secondary)]">
              今日已完成 <span className="num">{Math.max(todayDoneCount, 1)}</span> 练 · 开启后将保留已有记录
            </p>
            {todayDoneCount >= 2 ? (
              <>
                <button
                  type="button"
                  disabled={busy || card.items.length === 0}
                  onClick={() => void adopt({ targetDateOffset: 1 })}
                  className="pressable w-full rounded-full bg-[var(--accent-primary)] py-3.5 font-display text-sm font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                >
                  {busy ? "处理中…" : "设为明日待练"}
                </button>
                <button
                  type="button"
                  disabled={busy || card.items.length === 0}
                  onClick={() => void adopt({ appendToday: true })}
                  className="w-full py-1 text-center text-[11.5px] font-semibold text-[var(--text-secondary)] underline-offset-2 hover:text-[var(--text-primary)] hover:underline disabled:opacity-50"
                >
                  仍要作为今日第 {Math.max(todayDoneCount, 1) + 1} 练开练
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  disabled={busy || card.items.length === 0}
                  onClick={() => void adopt({ appendToday: true })}
                  className="pressable w-full rounded-full bg-[var(--accent-primary)] py-3.5 font-display text-sm font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
                >
                  {busy ? "处理中…" : "作为今日第 2 练开练"}
                </button>
                <button
                  type="button"
                  disabled={busy || card.items.length === 0}
                  onClick={() => void adopt({ targetDateOffset: 1 })}
                  className="w-full py-1 text-center text-[11.5px] font-semibold text-[var(--text-secondary)] underline-offset-2 hover:text-[var(--text-primary)] hover:underline disabled:opacity-50"
                >
                  改为明日待练
                </button>
              </>
            )}
          </div>
        ) : (
          <button
            type="button"
            disabled={busy || card.items.length === 0}
            onClick={() => void adopt()}
            className="pressable mt-4 w-full rounded-full bg-[var(--accent-primary)] py-3.5 font-display text-sm font-extrabold text-[var(--accent-ink)] disabled:opacity-50"
          >
            {busy
              ? "正在采纳生成今日日程…"
              : todayStatus === "active"
                ? "取消当前训练并重新开练"
                : "采纳 · 进入今日执行"}
          </button>
        )}
      </div>

      {(() => {
        const tuneItem = card.items.find((it) => it.id === tuneId) ?? null;
        if (!tuneItem) return null;
        const reps = String(tuneItem.meta.reps ?? "10");
        const modality = String(tuneItem.meta.modality || "");
        const noLoad =
          Boolean(tuneItem.meta.no_load) ||
          modality === "有氧" ||
          modality === "HIIT" ||
          modality === "灵活性" ||
          /分钟|RPE|rpe|秒/.test(reps);
        return (
          <DraftTuneDrawer
            isOpen
            title={tuneItem.title}
            muscle={String(tuneItem.meta.muscle || "常用")}
            value={{
              sets: Number(tuneItem.meta.sets ?? 3),
              reps,
              weight: tuneItem.meta.weight != null ? Number(tuneItem.meta.weight) : null,
            }}
            showWeight={!noLoad}
            onClose={() => setTuneId(null)}
            onCommit={(next) => applyTune(tuneItem.id, next)}
          />
        );
      })()}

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
