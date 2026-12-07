import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronDown, ChevronRight, Search, SlidersHorizontal, Sparkles, X } from "lucide-react";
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

const PAGE_SIZE = 60;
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

function groupByGear(items: CatalogItem[]): { gear: string; items: CatalogItem[] }[] {
  const buckets = new Map<string, CatalogItem[]>();
  for (const item of items) {
    const key = (item.gear || "").trim() || "其他";
    const list = buckets.get(key);
    if (list) list.push(item);
    else buckets.set(key, [item]);
  }
  const order = new Map<string, number>(GEAR_OPTIONS.map((g, i) => [g, i]));
  return Array.from(buckets.entries())
    .sort(([a], [b]) => (order.get(a) ?? 99) - (order.get(b) ?? 99))
    .map(([g, list]) => ({ gear: g, items: list }));
}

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
  const [sheetOpen, setSheetOpen] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setQ(draftQ.trim()), 280);
    return () => window.clearTimeout(timer);
  }, [draftQ]);

  const query = useInfiniteQuery({
    queryKey: ["catalog-exercises", q, muscle, subRegion, gear, modality],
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
  const featuredItems = useMemo(
    () => items.filter((item) => item.coach_core),
    [items],
  );
  const gearGroups = useMemo(() => groupByGear(items), [items]);
  const total = query.data?.pages[0]?.total ?? 0;
  const filterCount = (gear ? 1 : 0) + (modality ? 1 : 0);
  const treeMuscles = useMemo(
    () => ["全部", ...MUSCLE_OPTIONS.filter((m) => m !== "全身")],
    [],
  );

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-bg rise-in">
      <header className="shrink-0 border-b border-line bg-bg px-4 pb-3 pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => (window.history.length > 1 ? navigate(-1) : navigate("/training"))}
              className="pressable -ml-1 inline-flex h-8 items-center gap-1 rounded-lg px-1 text-[13px] font-bold text-ink"
              aria-label="返回"
            >
              <ArrowLeft size={18} strokeWidth={2.25} />
              返回
            </button>
            <h1 className="font-display text-[20px] font-extrabold tracking-tight">动作库</h1>
          </div>
          <span className="font-num text-[11.5px] font-bold text-muted">
            {query.isLoading ? "加载中…" : `${total} 个动作`}
          </span>
        </div>

        <div className="mt-2.5 flex items-center gap-2">
          <label className="flex flex-1 items-center gap-2 rounded-xl border border-line bg-elevated px-3 py-2">
            <Search size={16} className="shrink-0 text-muted" />
            <input
              value={draftQ}
              onChange={(e) => setDraftQ(e.target.value)}
              placeholder="搜中文名 / 英文 / 别名"
              className="w-full bg-transparent text-base outline-none placeholder:text-muted"
            />
            {draftQ && (
              <button type="button" onClick={() => setDraftQ("")} aria-label="清空" className="text-muted">
                <X size={15} />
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
              <span className="font-num grid h-4 min-w-4 place-items-center rounded-full bg-accent px-1 text-[10px] font-extrabold text-accent-ink">
                {filterCount}
              </span>
            )}
          </button>
        </div>

        {(gear || modality) && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {gear && (
              <button
                type="button"
                onClick={() => setGear(null)}
                className="inline-flex items-center gap-1 rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text"
              >
                {gear}
                <X size={11} />
              </button>
            )}
            {modality && (
              <button
                type="button"
                onClick={() => setModality(null)}
                className="inline-flex items-center gap-1 rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text"
              >
                {modality}
                <X size={11} />
              </button>
            )}
          </div>
        )}
      </header>

      <div className="flex min-h-0 flex-1">
        {/* 左栏：部位树（选中后展开细分） */}
        <aside className="no-scrollbar w-[88px] shrink-0 overflow-y-auto border-r border-line bg-bg py-2">
          {treeMuscles.map((item) => {
            const active = muscle === item;
            const subs = SUB_REGIONS[item] ?? [];
            return (
              <div key={item}>
                <button
                  type="button"
                  onClick={() => {
                    setMuscle(item);
                    setSubRegion(null);
                  }}
                  className={`relative flex w-full items-center justify-between px-2.5 py-2.5 text-left text-[12.5px] transition-colors ${
                    active ? "bg-elevated font-extrabold text-accent-text" : "font-semibold text-muted"
                  }`}
                >
                  {active && <span className="absolute bottom-1.5 left-0 top-1.5 w-[3px] rounded-r bg-accent" />}
                  <span className="truncate">{item}</span>
                  {subs.length > 0 && (
                    active ? <ChevronDown size={12} className="shrink-0 opacity-70" /> : <ChevronRight size={12} className="shrink-0 opacity-45" />
                  )}
                </button>
                {active && subs.length > 0 && (
                  <div className="border-b border-line/60 bg-elevated/55 py-1">
                    <button
                      type="button"
                      onClick={() => setSubRegion(null)}
                      className={`flex w-full items-center gap-1.5 py-1.5 pl-3 pr-1.5 text-left text-[11px] ${
                        !subRegion ? "font-extrabold text-accent-text" : "text-muted"
                      }`}
                    >
                      <span className={`h-1 w-1 shrink-0 rounded-full ${!subRegion ? "bg-accent" : "bg-transparent"}`} />
                      <span className="truncate">全部{item}</span>
                    </button>
                    {subs.map((sub) => {
                      const subActive = subRegion === sub;
                      return (
                        <button
                          key={sub}
                          type="button"
                          onClick={() => setSubRegion(subActive ? null : sub)}
                          className={`flex w-full items-center gap-1.5 py-1.5 pl-3 pr-1.5 text-left text-[11px] ${
                            subActive ? "font-extrabold text-accent-text" : "text-muted"
                          }`}
                        >
                          <span className={`h-1 w-1 shrink-0 rounded-full ${subActive ? "bg-accent" : "bg-transparent"}`} />
                          <span className="truncate">{sub}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </aside>

        {/* 右栏：精选动作横滑 + 按器械分组网格 */}
        <main className="min-w-0 flex-1 overflow-y-auto px-3 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-3">
          {query.isError && <p className="text-sm text-danger">加载失败，请稍后重试。</p>}
          {!query.isLoading && !query.isError && items.length === 0 && (
            <p className="mt-10 text-center text-sm text-muted">没有符合条件的动作</p>
          )}

          {!q && featuredItems.length > 0 && (
            <section className="mb-4">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="inline-flex items-center gap-1 text-[12.5px] font-extrabold text-ink">
                  <Sparkles size={13} className="text-accent-text" />
                  精选动作
                </h2>
                <span className="font-num text-[11px] text-muted">{featuredItems.length}</span>
              </div>
              <div className="no-scrollbar flex gap-2 overflow-x-auto pb-1">
                {featuredItems.map((item) => (
                  <Link
                    key={`featured-${item.id}`}
                    to={`/exercises/${encodeURIComponent(item.id)}`}
                    state={{ fromCatalog: true }}
                    className="pressable w-[126px] shrink-0 overflow-hidden rounded-xl border border-line bg-elevated"
                  >
                    <div className="relative aspect-[4/3] bg-tint">
                      {item.thumb_url ? (
                        <img src={item.thumb_url} alt="" className="h-full w-full object-cover" loading="lazy" />
                      ) : (
                        <div className="grid h-full place-items-center text-muted">🏋️</div>
                      )}
                      <span className="absolute left-1.5 top-1.5 rounded bg-ink/85 px-1.5 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
                        主力
                      </span>
                    </div>
                    <div className="px-2 py-1.5">
                      <p className="truncate text-[12px] font-bold text-ink">{item.name_zh}</p>
                      <p className="mt-0.5 truncate text-[10px] text-muted">
                        {[item.gear, item.sub_region || item.muscle].filter(Boolean).join(" · ") || "—"}
                      </p>
                    </div>
                  </Link>
                ))}
              </div>
            </section>
          )}

          <div className="space-y-4">
            {gearGroups.map((group) => (
              <section key={group.gear}>
                <div className="mb-2 flex items-center justify-between">
                  <h2 className="text-[12.5px] font-extrabold text-ink">{group.gear}</h2>
                  <span className="font-num text-[11px] text-muted">{group.items.length}</span>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {group.items.map((item) => (
                    <Link
                      key={item.id}
                      to={`/exercises/${encodeURIComponent(item.id)}`}
                      state={{ fromCatalog: true }}
                      className="pressable overflow-hidden rounded-xl border border-line bg-elevated"
                    >
                      <div className="relative aspect-[4/3] bg-tint">
                        {item.thumb_url ? (
                          <img src={item.thumb_url} alt="" className="h-full w-full object-cover" loading="lazy" />
                        ) : (
                          <div className="grid h-full place-items-center text-muted">🏋️</div>
                        )}
                        {item.coach_core && (
                          <span className="absolute left-1.5 top-1.5 rounded bg-ink/85 px-1.5 py-0.5 text-[9px] font-extrabold text-[color:var(--accent-ink,#ece7fb)]">
                            主力
                          </span>
                        )}
                      </div>
                      <div className="px-2 py-1.5">
                        <p className="truncate text-[12.5px] font-bold text-ink">{item.name_zh}</p>
                        <p className="mt-0.5 truncate text-[10px] text-muted">
                          {[item.muscle, item.sub_region].filter(Boolean).join(" · ") || "—"}
                        </p>
                      </div>
                    </Link>
                  ))}
                </div>
              </section>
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
        </main>
      </div>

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
              </div>

              <div className="mt-5 flex gap-2.5">
                <button
                  type="button"
                  onClick={() => {
                    setGear(null);
                    setModality(null);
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
