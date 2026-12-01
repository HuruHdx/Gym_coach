import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ArrowLeft, Search, SlidersHorizontal, X } from "lucide-react";
import { api } from "../lib/api";
import { MUSCLE_OPTIONS } from "../types";

type CatalogItem = {
  id: string;
  name_zh: string;
  name_en: string | null;
  muscle: string | null;
  sub_region: string | null;
  gear: string | null;
  modality: string | null;
  coach_core: boolean;
  thumb_url: string | null;
};

type CatalogPage = {
  total: number;
  page: number;
  page_size: number;
  items: CatalogItem[];
};

const PAGE_SIZE = 24;
const GEAR_OPTIONS = [
  "杠铃",
  "哑铃",
  "壶铃",
  "史密斯",
  "固定器械",
  "绳索",
  "自重",
  "弹力带与小器械",
  "有氧器械",
] as const;
const MODALITY_OPTIONS = ["抗阻", "有氧", "HIIT", "灵活性"] as const;
const SUB_REGIONS: Record<string, string[]> = {
  胸: ["上胸", "中胸", "下胸", "胸中缝/内侧"],
  背: ["背阔肌/背宽", "中上背/背厚", "下背/竖脊肌", "斜方肌"],
  肩: ["肩前束", "肩中束", "肩后束"],
  臀: ["臀大肌(丰满)", "臀中肌/臀上侧"],
  腿: ["股四头肌(前侧)", "腘绳肌(后侧)", "内收肌", "小腿"],
  臂: ["肱二头肌", "肱三头肌", "前臂"],
  核心: ["腹直肌(上/下腹)", "腹斜肌(侧腹)", "核心抗旋/稳定"],
};

export function ExercisesPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const muscleFromUrl = searchParams.get("muscle");
  const initialMuscle =
    muscleFromUrl && (MUSCLE_OPTIONS as readonly string[]).includes(muscleFromUrl)
      ? muscleFromUrl
      : "全部";
  const [draftQ, setDraftQ] = useState("");
  const [q, setQ] = useState("");
  const [muscle, setMuscle] = useState(initialMuscle);
  const [subRegion, setSubRegion] = useState<string | null>(null);
  const [gear, setGear] = useState<string | null>(null);
  const [modality, setModality] = useState<string | null>(null);
  const [coreOnly, setCoreOnly] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setQ(draftQ.trim()), 280);
    return () => window.clearTimeout(timer);
  }, [draftQ]);

  const query = useInfiniteQuery({
    queryKey: ["catalog-exercises", q, muscle, subRegion, gear, modality, coreOnly],
    initialPageParam: 1,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams();
      params.set("page", String(pageParam));
      params.set("page_size", String(PAGE_SIZE));
      if (q) params.set("q", q);
      if (muscle !== "全部") params.set("muscle", muscle);
      if (subRegion) params.set("sub_region", subRegion);
      if (gear) params.set("gear", gear);
      if (modality) params.set("modality", modality);
      if (coreOnly) params.set("coach_core", "true");
      return api<CatalogPage>(`/api/exercises?${params}`);
    },
    getNextPageParam: (last) => {
      const loaded = last.page * last.page_size;
      return loaded < last.total ? last.page + 1 : undefined;
    },
  });

  const items = useMemo(
    () => query.data?.pages.flatMap((page) => page.items) ?? [],
    [query.data],
  );
  const total = query.data?.pages[0]?.total ?? 0;
  const filterCount = (gear ? 1 : 0) + (modality ? 1 : 0) + (coreOnly ? 1 : 0);
  const subOpts = muscle !== "全部" ? SUB_REGIONS[muscle] ?? [] : [];

  return (
    <div className="flex min-h-full flex-col px-4 pb-6 pt-3 rise-in">
      <button
        type="button"
        onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/training"))}
        className="pressable -ml-1 mb-1 inline-flex h-9 w-fit items-center gap-1 rounded-lg px-1 text-[13px] font-bold text-ink"
        aria-label="返回"
      >
        <ArrowLeft size={18} strokeWidth={2.25} />
        返回
      </button>
      <h1 className="font-display text-[26px] font-extrabold tracking-tight">动作库</h1>
      <p className="mt-1 text-[12px] text-muted">{query.isLoading ? "加载中…" : `${total} 个动作`}</p>

      <div className="mt-3 flex items-center gap-2">
        <label className="flex flex-1 items-center gap-2 rounded-xl border border-line bg-elevated px-3.5 py-2.5">
          <Search size={16} className="shrink-0 text-muted" />
          <input
            value={draftQ}
            onChange={(e) => setDraftQ(e.target.value)}
            placeholder="搜中文名 / 英文 / 别名"
            className="w-full bg-transparent text-sm outline-none placeholder:text-muted"
          />
          {draftQ && (
            <button type="button" onClick={() => setDraftQ("")} aria-label="清空" className="text-muted">
              <X size={14} />
            </button>
          )}
        </label>
        <button
          type="button"
          onClick={() => setSheetOpen(true)}
          className={`pressable relative inline-flex h-[42px] shrink-0 items-center gap-1.5 rounded-xl border px-3 text-[12.5px] font-bold ${
            filterCount > 0
              ? "border-[color-mix(in_srgb,var(--accent)_40%,transparent)] bg-tint text-accent-text"
              : "border-line bg-elevated text-ink"
          }`}
        >
          <SlidersHorizontal size={15} />
          筛选
          {filterCount > 0 && (
            <span className="grid h-4 min-w-4 place-items-center rounded-full bg-accent px-1 text-[10px] font-extrabold text-accent-ink">
              {filterCount}
            </span>
          )}
        </button>
      </div>

      <div className="no-scrollbar mt-3 flex gap-1.5 overflow-x-auto pb-1">
        {["全部", ...MUSCLE_OPTIONS.filter((m) => m !== "全身")].map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => {
              setMuscle(item);
              setSubRegion(null);
            }}
            className={`shrink-0 rounded-lg px-3 py-1.5 text-[11.5px] font-bold ${
              muscle === item
                ? "bg-ink text-[color:var(--accent-ink,#fff)]"
                : "border border-line bg-elevated text-muted"
            }`}
          >
            {item}
          </button>
        ))}
      </div>

      {subOpts.length > 0 && (
        <div className="no-scrollbar mt-1.5 flex items-center gap-3 overflow-x-auto border-b border-line pb-2 text-[11.5px]">
          <button
            type="button"
            onClick={() => setSubRegion(null)}
            className={`shrink-0 font-bold ${!subRegion ? "text-accent-text" : "text-muted"}`}
          >
            全部{muscle}
          </button>
          {subOpts.map((sub) => (
            <button
              key={sub}
              type="button"
              onClick={() => setSubRegion(subRegion === sub ? null : sub)}
              className={`shrink-0 font-bold ${subRegion === sub ? "text-accent-text" : "text-muted"}`}
            >
              {sub}
            </button>
          ))}
        </div>
      )}

      {query.isError && <p className="mt-4 text-sm text-danger">加载失败，请稍后重试。</p>}
      {!query.isLoading && !query.isError && items.length === 0 && (
        <p className="mt-8 text-center text-sm text-muted">没有符合条件的动作</p>
      )}

      <div className="mt-4 grid grid-cols-2 gap-2.5">
        {items.map((item) => (
          <Link
            key={item.id}
            to={`/exercises/${encodeURIComponent(item.id)}`}
            state={{ fromCatalog: true }}
            className="pressable overflow-hidden rounded-2xl border border-line bg-elevated"
          >
            <div className="relative aspect-[4/3] bg-tint">
              {item.thumb_url ? (
                <img src={item.thumb_url} alt="" className="h-full w-full object-cover" loading="lazy" />
              ) : (
                <div className="grid h-full place-items-center text-muted">🏋️</div>
              )}
              {item.coach_core && (
                <span className="absolute left-2 top-2 rounded bg-ink/85 px-1.5 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
                  主力
                </span>
              )}
            </div>
            <div className="px-2.5 py-2">
              <p className="truncate text-[13px] font-bold">{item.name_zh}</p>
              <p className="mt-0.5 truncate text-[10.5px] text-muted">
                {[item.muscle, item.sub_region, item.gear].filter(Boolean).join(" · ") || "—"}
              </p>
            </div>
          </Link>
        ))}
      </div>

      {query.hasNextPage && (
        <button
          type="button"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
          className="pressable mt-4 w-full rounded-xl border border-line py-2.5 text-sm font-bold disabled:opacity-60"
        >
          {query.isFetchingNextPage ? "加载中…" : "加载更多"}
        </button>
      )}

      {sheetOpen &&
        createPortal(
          <div className="fixed inset-0 z-[80] flex flex-col justify-end">
            <button
              type="button"
              aria-label="关闭筛选"
              className="absolute inset-0 bg-scrim"
              onClick={() => setSheetOpen(false)}
            />
            <div className="relative z-[1] max-h-[82dvh] overflow-y-auto rounded-t-2xl border border-line bg-bg px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3 shadow-lg">
              <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-line" />
              <div className="mb-3 flex items-center justify-between">
                <span className="font-display text-base font-extrabold">筛选条件</span>
                <button type="button" onClick={() => setSheetOpen(false)} className="text-muted">
                  <X size={18} />
                </button>
              </div>

              <div className="space-y-4">
                <div>
                  <p className="mb-2 text-[12px] font-bold text-muted">器械</p>
                  <div className="grid grid-cols-3 gap-2">
                    {GEAR_OPTIONS.map((item) => (
                      <button
                        key={item}
                        type="button"
                        onClick={() => setGear(gear === item ? null : item)}
                        className={`rounded-xl border px-2 py-2 text-[12px] font-bold ${
                          gear === item
                            ? "border-[color-mix(in_srgb,var(--accent)_40%,transparent)] bg-tint text-accent-text"
                            : "border-line bg-elevated text-ink"
                        }`}
                      >
                        {item}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <p className="mb-2 text-[12px] font-bold text-muted">训练类型</p>
                  <div className="grid grid-cols-4 gap-2">
                    {MODALITY_OPTIONS.map((item) => (
                      <button
                        key={item}
                        type="button"
                        onClick={() => setModality(modality === item ? null : item)}
                        className={`rounded-xl border px-2 py-2 text-[12px] font-bold ${
                          modality === item
                            ? "border-[color-mix(in_srgb,var(--accent)_40%,transparent)] bg-tint text-accent-text"
                            : "border-line bg-elevated text-ink"
                        }`}
                      >
                        {item}
                      </button>
                    ))}
                  </div>
                </div>

                <label className="flex items-center justify-between rounded-xl border border-line bg-elevated px-3.5 py-3">
                  <div>
                    <p className="text-[13px] font-bold text-ink">只看精选主力动作</p>
                    <p className="text-[11px] text-muted">优先展示教练团队打磨的常用核心动作</p>
                  </div>
                  <input
                    type="checkbox"
                    checked={coreOnly}
                    onChange={(e) => setCoreOnly(e.target.checked)}
                    className="h-4 w-4 accent-[var(--accent)]"
                  />
                </label>
              </div>

              <div className="mt-5 flex gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setGear(null);
                    setModality(null);
                    setCoreOnly(false);
                  }}
                  className="pressable flex-1 rounded-xl border border-line py-2.5 text-sm font-bold text-ink"
                >
                  重置
                </button>
                <button
                  type="button"
                  onClick={() => setSheetOpen(false)}
                  className="pressable flex-1 rounded-xl bg-accent py-2.5 text-sm font-extrabold text-accent-ink"
                >
                  查看 {total} 个动作
                </button>
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
