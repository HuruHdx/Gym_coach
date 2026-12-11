import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../lib/api";
import { feedbackError, toast } from "../feedback";
import type { CardBlock, Profile } from "../types";

type MemoryConfirmOut = {
  ok: boolean;
  action: "confirm" | "dismiss";
  updated_fields: string[];
  profile?: Profile | null;
};

type Props = {
  card: CardBlock;
  turnId?: number | null;
  onResolved: (next: CardBlock) => void;
};

function pendingIdsOf(card: CardBlock): number[] {
  const fromMeta = Array.isArray(card.meta?.pending_ids)
    ? (card.meta.pending_ids as unknown[])
    : [];
  const ids = fromMeta
    .map((x) => Number(x))
    .filter((n) => Number.isFinite(n) && n > 0);
  if (ids.length) return [...new Set(ids)];
  return [
    ...new Set(
      card.items
        .map((it) => Number(it.meta?.pending_id))
        .filter((n) => Number.isFinite(n) && n > 0),
    ),
  ];
}

function settledSummary(card: CardBlock): string {
  const labels = card.items
    .map((it) => {
      const display = String(it.meta?.new_display || it.subtitle || it.title || "").trim();
      return display;
    })
    .filter(Boolean);
  if (card.status === "confirmed") {
    if (labels.length === 1) return `✓ 已更新档案：${labels[0]}`;
    if (labels.length > 1) return `✓ 已更新档案：${labels.join("、")}`;
    return "✓ 已更新档案";
  }
  if (card.status === "dismissed") return "已保留原设置";
  if (card.status === "expired") return "确认已过期";
  return "";
}

export function ProfileConfirmCard({ card, turnId, onResolved }: Props) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState<"confirm" | "dismiss" | null>(null);
  const settled = card.status === "confirmed" || card.status === "dismissed" || card.status === "expired";

  if (settled) {
    return (
      <div className="mt-3 border-t border-line pt-2.5">
        <p className="text-micro text-muted">{settledSummary(card)}</p>
      </div>
    );
  }

  async function act(action: "confirm" | "dismiss") {
    if (busy) return;
    const pendingIds = pendingIdsOf(card);
    if (!pendingIds.length) {
      toast.err("缺少待确认项");
      return;
    }
    setBusy(action);
    try {
      const res = await api<MemoryConfirmOut>("/api/chat/memory-confirm", {
        method: "POST",
        body: JSON.stringify({
          pending_ids: pendingIds,
          action,
          turn_id: turnId ?? undefined,
        }),
      });
      onResolved({ ...card, status: action === "confirm" ? "confirmed" : "dismissed", actions: [] });
      await qc.invalidateQueries({ queryKey: ["profile"] });
      if (res.action === "confirm") {
        toast.ok("训练档案已更新");
      } else {
        toast.info("已保留原设置");
      }
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mt-3 border-t border-line pt-3">
      <p className="text-meta font-semibold text-ink">{card.title || "同步更新训练档案？"}</p>
      <ul className="mt-2 space-y-1.5">
        {card.items.map((it) => {
          const oldDisplay = String(it.meta?.old_display || "").trim();
          const newDisplay = String(it.meta?.new_display || "").trim();
          const line = oldDisplay
            ? `${oldDisplay} → ${newDisplay || it.subtitle || ""}`
            : `设为 ${newDisplay || it.subtitle || it.title}`;
          return (
            <li key={it.id} className="text-meta text-muted">
              <span className="font-medium text-ink">{it.title}</span>
              <span className="mx-1.5 text-line">·</span>
              <span>{line}</span>
            </li>
          );
        })}
      </ul>
      <div className="mt-3 flex gap-2">
        <button
          type="button"
          disabled={Boolean(busy)}
          className="pressable flex-1 rounded-lg border border-line bg-bg px-3 py-2 text-meta font-semibold text-ink disabled:opacity-60"
          onClick={() => void act("dismiss")}
        >
          {busy === "dismiss" ? "处理中…" : "暂不修改"}
        </button>
        <button
          type="button"
          disabled={Boolean(busy)}
          className="pressable flex-1 rounded-lg bg-accent px-3 py-2 text-meta font-semibold text-accent-text disabled:opacity-60"
          onClick={() => void act("confirm")}
        >
          {busy === "confirm" ? "更新中…" : "确认更新"}
        </button>
      </div>
    </div>
  );
}
