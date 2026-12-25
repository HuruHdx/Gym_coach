import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Drawer } from "vaul";
import { motion } from "framer-motion";
import { Trash2 } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { hapticLight } from "../lib/native";
import { toast } from "../feedback";

type TaskItem = {
  id: string;
  status: string;
  exercise_mode: string;
  exercise_name: string | null;
  weight_kg: number | null;
  created_at: string | null;
  precheck_level: string | null;
  error_message: string | null;
};

type TimeFilter = "all" | "7d" | "30d" | "older";

const TIME_FILTERS: readonly { id: TimeFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "7d", label: "近 7 天" },
  { id: "30d", label: "近 30 天" },
  { id: "older", label: "更早" },
];

const MODE_LABEL: Record<string, string> = {
  squat: "深蹲",
  deadlift: "硬拉",
  bench: "卧推",
  lat_pulldown: "高位下拉",
};

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };
const DAY_MS = 24 * 60 * 60 * 1000;

function statusLabel(status: string): string {
  return (
    {
      uploading: "未完成",
      queued: "排队中",
      running: "分析中",
      rendering: "渲染中",
      needs_confirm: "待确认",
      done: "已完成",
      rejected: "未通过",
      failed: "失败",
    }[status] || status
  );
}

function statusBadgeClass(status: string): string {
  if (status === "done") return "bg-done-bg text-ok";
  if (status === "rejected" || status === "uploading" || status === "needs_confirm") {
    return "bg-warn/15 text-warn";
  }
  if (status === "failed") return "bg-danger/15 text-danger";
  return "bg-[var(--accent-soft)] text-accent-text";
}

function formatLocalTime(iso: string | null): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso.replace("T", " ").replace("Z", "");
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function apiErrorMessage(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  const jsonStart = raw.indexOf("{");
  if (jsonStart >= 0) {
    try {
      const parsed = JSON.parse(raw.slice(jsonStart)) as { detail?: string };
      if (parsed.detail) return parsed.detail;
    } catch {
      /* ignore */
    }
  }
  return raw.replace(/^\d+:\s*/, "") || "操作失败，请稍后重试";
}

function matchesTime(iso: string | null, filter: TimeFilter, nowMs: number): boolean {
  if (filter === "all") return true;
  if (!iso) return filter === "older";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return filter === "older";
  const diff = Math.max(0, nowMs - ms);
  if (filter === "7d") return diff <= 7 * DAY_MS;
  if (filter === "30d") return diff <= 30 * DAY_MS;
  return diff > 30 * DAY_MS;
}

export function FormCheckHistoryPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [timeFilter, setTimeFilter] = useState<TimeFilter>("all");
  const [modeFilter, setModeFilter] = useState<string>("all");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<TaskItem | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["form-check-tasks"],
    queryFn: () => api<{ items: TaskItem[] }>("/api/form-check/tasks?limit=50"),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    refetchInterval: (query) => {
      const list = query.state.data?.items ?? [];
      const hasActive = list.some(
        (it) => it.status === "queued" || it.status === "running" || it.status === "rendering",
      );
      return hasActive ? 2000 : false;
    },
  });

  const items = data?.items ?? [];

  const availableModes = useMemo(() => {
    const seen = new Set<string>();
    const list: { id: string; label: string }[] = [];
    for (const it of items) {
      if (!it.exercise_mode || seen.has(it.exercise_mode)) continue;
      seen.add(it.exercise_mode);
      list.push({
        id: it.exercise_mode,
        label: MODE_LABEL[it.exercise_mode] || it.exercise_name || it.exercise_mode,
      });
    }
    return list;
  }, [items]);

  const filtered = useMemo(() => {
    const nowMs = Date.now();
    return items.filter((it) => {
      if (!matchesTime(it.created_at, timeFilter, nowMs)) return false;
      if (modeFilter !== "all" && it.exercise_mode !== modeFilter) return false;
      return true;
    });
  }, [items, timeFilter, modeFilter]);

  function requestDelete(e: React.MouseEvent, item: TaskItem) {
    e.stopPropagation();
    if (deletingId) return;
    void hapticLight();
    setDeleteTarget(item);
  }

  async function confirmDelete() {
    if (!deleteTarget || deletingId) return;
    const taskId = deleteTarget.id;
    setDeletingId(taskId);
    try {
      await api(`/api/form-check/tasks/${taskId}`, { method: "DELETE" });
      qc.setQueryData<{ items: TaskItem[] }>(["form-check-tasks"], (prev) =>
        prev ? { ...prev, items: prev.items.filter((x) => x.id !== taskId) } : prev,
      );
      await qc.invalidateQueries({ queryKey: ["form-check-tasks"] });
      toast.ok("已删除记录");
      setDeleteTarget(null);
    } catch (err) {
      toast.err(apiErrorMessage(err));
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 吸顶顶栏 + 时间/动作筛选 */}
      <header className="sticky top-0 z-20 -mx-4 border-b border-line/40 bg-[var(--bg-canvas)] px-4 pb-3 pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BackButton variant="glass" to="/training/form-check" />
            <h1 className="font-display text-[19px] font-bold tracking-tight text-ink">
              分析记录
            </h1>
          </div>
          <span className="num rounded-full bg-[var(--bg-elevated)] px-2.5 py-0.5 text-[11px] font-semibold text-muted">
            {filtered.length} / {items.length} 条
          </span>
        </div>

        {/* 时间筛选分段胶囊 */}
        <div className="mt-3 grid grid-cols-4 gap-1 rounded-2xl bg-[var(--bg-elevated)] p-1">
          {TIME_FILTERS.map((f) => {
            const active = timeFilter === f.id;
            return (
              <button
                key={f.id}
                type="button"
                onClick={() => {
                  setTimeFilter(f.id);
                  void hapticLight();
                }}
                className={`pressable relative rounded-xl py-1.5 text-[12px] font-bold transition-colors ${
                  active ? "text-accent-ink" : "text-muted"
                }`}
              >
                {active ? (
                  <motion.span
                    layoutId="fc-history-time-pill"
                    className="absolute inset-0 rounded-xl bg-[var(--accent-primary)]"
                    transition={PILL_SPRING}
                  />
                ) : null}
                <span className="relative z-10">{f.label}</span>
              </button>
            );
          })}
        </div>

        {/* 仅当存在多种动作时露出轻量动作筛选条 */}
        {availableModes.length > 1 && (
          <div className="no-scrollbar mt-2 flex gap-1.5 overflow-x-auto pb-0.5">
            <button
              type="button"
              onClick={() => {
                setModeFilter("all");
                void hapticLight();
              }}
              className={`pressable shrink-0 rounded-full px-3 py-1 text-[11.5px] font-bold transition-colors ${
                modeFilter === "all"
                  ? "bg-[var(--accent-soft)] text-accent-text"
                  : "smoked-glass text-muted"
              }`}
            >
              全部动作
            </button>
            {availableModes.map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => {
                  setModeFilter(m.id);
                  void hapticLight();
                }}
                className={`pressable shrink-0 rounded-full px-3 py-1 text-[11.5px] font-bold transition-colors ${
                  modeFilter === m.id
                    ? "bg-[var(--accent-soft)] text-accent-text"
                    : "smoked-glass text-muted"
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>
        )}
      </header>

      <div className="mt-3 grid gap-2">
        {!isLoading && filtered.length === 0 && (
          <div className="smoked-glass rounded-2xl px-4 py-10 text-center text-[13px] text-muted">
            {items.length === 0 ? "暂无分析记录" : "当前筛选条件下暂无记录"}
          </div>
        )}
        {filtered.map((item) => (
          <div
            key={item.id}
            onClick={() =>
              navigate(`/training/form-check/${item.id}`, {
                state: { from: "/training/form-check/history" },
              })
            }
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                navigate(`/training/form-check/${item.id}`, {
                  state: { from: "/training/form-check/history" },
                });
              }
            }}
            className="pressable smoked-glass flex cursor-pointer items-center justify-between gap-2 rounded-2xl px-3.5 py-3 text-left"
          >
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <p className="truncate text-[14px] font-bold text-ink">
                  {item.exercise_name || MODE_LABEL[item.exercise_mode] || "动作分析"}
                </p>
                <span
                  className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusBadgeClass(item.status)}`}
                >
                  {statusLabel(item.status)}
                </span>
              </div>
              <p className="num mt-1 text-[12px] text-muted">
                {item.weight_kg != null ? `${item.weight_kg}kg · ` : ""}
                {formatLocalTime(item.created_at)}
              </p>
              {item.error_message &&
                (item.status === "rejected" || item.status === "failed") && (
                  <p className="mt-1 line-clamp-1 text-[11px] text-danger">
                    {item.error_message}
                  </p>
                )}
            </div>
            <button
              type="button"
              disabled={deletingId === item.id}
              onClick={(e) => requestDelete(e, item)}
              className="pressable flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-muted disabled:opacity-40"
              aria-label="删除记录"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          </div>
        ))}
      </div>

      {/* 删除二次确认抽屉 */}
      <Drawer.Root
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !deletingId) setDeleteTarget(null);
        }}
      >
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
            <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
            <Drawer.Title className="text-[17px] font-bold text-[var(--text-primary)]">
              {deleteTarget &&
              (deleteTarget.status === "queued" ||
                deleteTarget.status === "running" ||
                deleteTarget.status === "rendering")
                ? "取消分析并删除？"
                : "删除分析记录？"}
            </Drawer.Title>
            <Drawer.Description className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-secondary)]">
              {deleteTarget
                ? `删除「${deleteTarget.exercise_name || MODE_LABEL[deleteTarget.exercise_mode] || "动作分析"}」后，对应的回放视频与诊断数据将同步清除且不可恢复。`
                : ""}
            </Drawer.Description>
            <div className="mt-4 flex gap-2.5">
              <button
                type="button"
                disabled={Boolean(deletingId)}
                onClick={() => setDeleteTarget(null)}
                className="smoked-glass pressable flex-1 rounded-full py-3 text-[14px] font-semibold text-ink disabled:opacity-50"
              >
                暂不删除
              </button>
              <button
                type="button"
                disabled={Boolean(deletingId)}
                onClick={() => void confirmDelete()}
                className="pressable flex-1 rounded-full bg-danger py-3 text-[14px] font-bold text-bg disabled:opacity-50"
              >
                {deletingId ? "删除中…" : "确认删除"}
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}
