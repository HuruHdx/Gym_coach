import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Drawer } from "vaul";
import { X } from "lucide-react";
import { api, resolveMediaUrl } from "../lib/api";
import type { AlternativesResponse } from "../types";

type Props = {
  isOpen: boolean;
  currentTitle: string;
  muscle: string;
  onClose: () => void;
  onSelect: (newTitle: string, category?: string) => void;
};

const CATEGORIES = [
  "全部",
  "杠铃",
  "哑铃",
  "壶铃",
  "史密斯",
  "固定器械",
  "绳索",
  "自重",
  "弹力带与小器械",
  "有氧器械",
];

export function SwapExerciseModal({
  isOpen,
  currentTitle,
  muscle,
  onClose,
  onSelect,
}: Props) {
  const navigate = useNavigate();
  const [data, setData] = useState<AlternativesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [activeCategory, setActiveCategory] = useState("全部");
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (!isOpen) return;
    setLoading(true);
    setQuery("");
    setActiveCategory("全部");

    api<AlternativesResponse>(
      `/api/training/alternatives?muscle=${encodeURIComponent(muscle)}&exclude=${encodeURIComponent(currentTitle)}`,
    )
      .then((res) => setData(res))
      .catch((err) => console.error("fetch alternatives err", err))
      .finally(() => setLoading(false));
  }, [isOpen, muscle, currentTitle]);

  const filteredItems = useMemo(() => {
    if (!data?.items) return [];
    return data.items.filter((item) => {
      const matchCat = activeCategory === "全部" || item.category === activeCategory;
      const q = query.trim().toLowerCase();
      const matchQuery =
        !q ||
        item.name.toLowerCase().includes(q) ||
        (item.tips && item.tips.toLowerCase().includes(q));
      return matchCat && matchQuery;
    });
  }, [data, activeCategory, query]);

  return (
    <Drawer.Root
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      repositionInputs={false}
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-[190] bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-[200] mx-auto flex max-h-[85dvh] w-full max-w-md flex-col rounded-t-[28px] pb-[max(16px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />

          <div className="flex shrink-0 items-center justify-between px-5">
            <div>
              <Drawer.Title className="text-lg font-semibold text-[var(--text-primary)]">替换动作</Drawer.Title>
              <Drawer.Description className="mt-0.5 text-xs text-muted">
                当前：<span className="font-medium text-ink line-through">{currentTitle}</span>
              </Drawer.Description>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭"
              className="pressable grid h-8 w-8 place-items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] text-[var(--text-secondary)]"
            >
              <X size={16} strokeWidth={1.75} />
            </button>
          </div>

          {data?.banned_injuries && data.banned_injuries.length > 0 && (
            <div className="mx-5 mt-3 shrink-0 rounded-lg bg-tint px-3 py-1.5 text-[11px] font-medium text-accent-text">
              伤痛防护：已按「{data.banned_injuries.join("、")}」剔除高风险动作
            </div>
          )}

          <div className="shrink-0 px-5 pt-3">
            <input
              type="text"
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[16px] outline-none placeholder:text-muted focus:border-ink"
              placeholder={`搜索${muscle}部替代动作，或输入新动作名…`}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>

          <div className="chipbar shrink-0 py-2.5" data-vaul-no-drag>
            {CATEGORIES.map((cat) => (
              <button
                key={cat}
                type="button"
                className="chip"
                aria-pressed={activeCategory === cat}
                onClick={() => setActiveCategory(cat)}
              >
                {cat}
              </button>
            ))}
          </div>

          <div
            className="min-h-[220px] flex-1 divide-y divide-line overflow-y-auto overscroll-contain px-5"
            data-vaul-no-drag
          >
            {loading && (
              <div className="flex h-36 items-center justify-center text-xs text-muted">
                加载动作库中…
              </div>
            )}

            {!loading && filteredItems.length === 0 && (
              <div className="flex flex-col items-center justify-center py-8 text-center">
                <p className="text-sm font-semibold text-muted">未找到匹配动作</p>
                {query.trim() && (
                  <button
                    type="button"
                    className="pressable mt-3 rounded-md bg-accent px-4 py-2 text-xs font-bold text-accent-ink"
                    onClick={() => {
                      onSelect(query.trim());
                      onClose();
                    }}
                  >
                    直接使用「{query.trim()}」
                  </button>
                )}
              </div>
            )}

            {!loading &&
              filteredItems.map((item) => (
                <div key={item.name} className="flex w-full items-center gap-3 py-3">
                  <div className="h-12 w-12 shrink-0 overflow-hidden rounded-lg border border-line bg-bg">
                    {item.thumb_url ? (
                      <img src={resolveMediaUrl(item.thumb_url)} alt="" className="h-full w-full object-contain" />
                    ) : (
                      <div className="grid h-full place-items-center text-[9px] font-bold text-muted">
                        无图
                      </div>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-semibold text-ink">{item.name}</span>
                      <span className="rounded bg-line/60 px-1.5 py-0.5 text-[10px] font-medium text-muted">
                        {item.category}
                      </span>
                    </div>
                    {item.tips && (
                      <p className="mt-0.5 line-clamp-1 text-xs text-muted">{item.tips}</p>
                    )}
                    <div className="mt-2 flex gap-2">
                      {item.id ? (
                        <button
                          type="button"
                          className="pressable rounded-md border border-line bg-bg px-2.5 py-1 text-xs font-bold text-muted"
                          onClick={() => {
                            navigate(`/exercises/${encodeURIComponent(item.id!)}`, {
                              state: { from: "coach" },
                            });
                          }}
                        >
                          详情
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="pressable rounded-md bg-tint px-2.5 py-1 text-xs font-bold text-accent-text"
                        onClick={() => {
                          onSelect(item.name, item.category);
                          onClose();
                        }}
                      >
                        替换
                      </button>
                    </div>
                  </div>
                </div>
              ))}
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
