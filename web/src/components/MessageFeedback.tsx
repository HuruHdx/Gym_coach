import { useState } from "react";
import { Check, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { api } from "../lib/api";

const DOWN_TAGS: { id: string; label: string }[] = [
  { id: "bad_answer", label: "答非所问" },
  { id: "bad_plan", label: "课表不合理" },
  { id: "slow", label: "回复太慢" },
  { id: "multi_turn_lost", label: "忘上下文" },
  { id: "other", label: "其他" },
];

type Props = {
  traceId?: number | null;
  turnId?: number | null;
};

export function MessageFeedback({ traceId, turnId }: Props) {
  const [rating, setRating] = useState<"up" | "down" | null>(null);
  const [openDown, setOpenDown] = useState(false);
  const [tags, setTags] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  if (traceId == null && turnId == null) return null;

  async function send(
    next: "up" | "down",
    nextTags: string[],
    nextNote: string,
    opts?: { closePanelOnSuccess?: boolean; openPanelOnSuccess?: boolean },
  ) {
    setBusy(true);
    setError("");
    try {
      await api("/api/feedback", {
        method: "POST",
        body: JSON.stringify({
          rating: next,
          tags: next === "down" ? nextTags : [],
          note: next === "down" ? nextNote : "",
          ...(traceId != null ? { trace_id: traceId } : {}),
          ...(turnId != null ? { assistant_turn_id: turnId } : {}),
        }),
      });
      setRating(next);
      setSaved(true);
      if (next === "up") {
        setOpenDown(false);
        setTags([]);
        setNote("");
      } else if (opts?.closePanelOnSuccess) {
        setOpenDown(false);
      } else if (opts?.openPanelOnSuccess) {
        setOpenDown(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交失败，请重试");
    } finally {
      setBusy(false);
    }
  }

  function onUp() {
    void send("up", [], "");
  }

  function onDownClick() {
    if (rating === "down") {
      // 已点过差评：点按钮可展开或收起补充原因面板
      setOpenDown((prev) => !prev);
      setError("");
      return;
    }
    // 首次点差评：一键即落库，同时展开可选补充面板
    setOpenDown(true);
    void send("down", tags, note.trim(), { openPanelOnSuccess: true });
  }

  function toggleTag(id: string) {
    setTags((prev) => (prev.includes(id) ? prev.filter((t) => t !== id) : [...prev, id]));
  }

  function onSubmitDown() {
    const cleanNote = note.trim();
    if (!tags.length && !cleanNote) {
      // 已在点击「不好」时落库，未填额外内容直接收起即可
      if (rating === "down" && saved) {
        setOpenDown(false);
        setError("");
        return;
      }
    }
    void send("down", tags, cleanNote, { closePanelOnSuccess: true });
  }

  const hasExtraDetail = tags.length > 0 || note.trim().length > 0;

  return (
    <div className="mt-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={busy}
          aria-label="有用"
          onClick={onUp}
          className={`pressable inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[12px] font-bold transition-colors ${
            rating === "up"
              ? "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
              : "border-line bg-elevated text-ink"
          }`}
        >
          <ThumbsUp size={14} strokeWidth={2.25} />
          有用
        </button>
        <button
          type="button"
          disabled={busy}
          aria-label="不好"
          onClick={onDownClick}
          className={`pressable inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[12px] font-bold transition-colors ${
            rating === "down"
              ? "border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
              : "border-line bg-elevated text-ink"
          }`}
        >
          <ThumbsDown size={14} strokeWidth={2.25} />
          不好
        </button>
        {saved && !openDown && (
          <span className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[11px] font-bold text-[var(--accent-primary)]">
            <Check size={12} strokeWidth={2.75} />
            感谢反馈
          </span>
        )}
      </div>

      {openDown && (
        <div className="mt-2 space-y-2 rounded-xl border border-line bg-elevated p-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-semibold text-muted">
              {saved && rating === "down" ? "已记下差评，可选补充原因" : "哪里不太满意？（可选）"}
            </span>
            <button
              type="button"
              aria-label="关闭反馈面板"
              onClick={() => {
                setOpenDown(false);
                setError("");
              }}
              className="pressable inline-flex h-6 w-6 items-center justify-center rounded-md text-muted hover:text-ink"
            >
              <X size={14} strokeWidth={2.25} />
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {DOWN_TAGS.map((tag) => {
              const on = tags.includes(tag.id);
              return (
                <button
                  key={tag.id}
                  type="button"
                  disabled={busy}
                  onClick={() => toggleTag(tag.id)}
                  className={`pressable rounded-full px-2.5 py-1 text-[11px] font-bold transition-colors ${
                    on
                      ? "border border-[var(--accent-primary)] bg-[var(--accent-soft)] text-[var(--accent-primary)]"
                      : "border border-line bg-bg text-muted hover:border-ink hover:text-ink"
                  }`}
                >
                  {tag.label}
                </button>
              );
            })}
          </div>
          <input
            className="w-full rounded-lg border border-line bg-bg px-2.5 py-1.5 text-[12px] text-ink outline-none placeholder:text-muted focus:border-[var(--accent-primary)]"
            placeholder="可选：补充一句哪里不对"
            value={note}
            disabled={busy}
            onChange={(e) => setNote(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && onSubmitDown()}
          />
          <div className="flex items-center justify-between gap-2">
            {error ? (
              <span className="text-[11px] font-medium text-red-500">{error}</span>
            ) : (
              <span className="text-[10px] text-muted">不填也可直接关闭</span>
            )}
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setOpenDown(false);
                  setError("");
                }}
                className="pressable rounded-lg border border-line px-2.5 py-1 text-[11px] font-bold text-muted hover:text-ink"
              >
                跳过
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={onSubmitDown}
                className="pressable rounded-lg bg-accent px-3 py-1 text-[11px] font-extrabold text-accent-ink disabled:opacity-40"
              >
                {busy ? "提交中…" : hasExtraDetail ? "提交补充" : "完成"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
