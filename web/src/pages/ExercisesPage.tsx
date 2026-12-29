import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useInfiniteQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { Drawer } from "vaul";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Dumbbell,
  Info,
  PenLine,
  Search,
  SearchX,
  Trash2,
  X,
} from "lucide-react";
import { BackButton, goBackOr } from "../components/BackButton";
import { toast } from "../feedback";
import { api, resolveMediaUrl } from "../lib/api";
import { hapticLight } from "../lib/native";
import {
  MAX_BLOCK_EXERCISES,
  useCustomPlanDraftStore,
} from "../store/customPlanDraftStore";
import {
  clearExercisesSavedState,
  clearPlanPickerSelection,
  getExercisesSavedState,
  type PickedExerciseItem,
} from "../store/exercisesLibraryState";
import { MUSCLE_OPTIONS } from "../types";

export { clearExercisesSavedState };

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
const ASIDE_BAR_SPRING = { type: "spring" as const, stiffness: 380, damping: 32 };

const GEAR_PILLS: { value: string | null; label: string }[] = [
  { value: null, label: "全部器械" },
  { value: "杠铃", label: "杠铃" },
  { value: "哑铃", label: "哑铃" },
  { value: "绳索", label: "绳索" },
  { value: "固定器械", label: "固定器械" },
  { value: "自重", label: "自重" },
  { value: "史密斯", label: "史密斯" },
  { value: "壶铃", label: "壶铃" },
  { value: "弹力带与小器械", label: "弹力带" },
  { value: "有氧器械", label: "有氧器械" },
];

const GEAR_ORDER = new Map<string, number>(
  GEAR_PILLS.filter((g) => g.value).map((g, i) => [g.value!, i]),
);

const SUB_REGIONS: Record<string, string[]> = {
  胸: ["上胸", "中胸", "下胸", "胸中缝/内侧"],
  背: ["背阔肌/背宽", "中上背/背厚", "下背/竖脊肌", "斜方肌"],
  肩: ["肩前束", "肩中束", "肩后束"],
  臀: ["臀大肌(丰满)", "臀中肌/臀上侧"],
  腿: ["股四头肌(前侧)", "腘绳肌(后侧)", "内收肌", "小腿"],
  臂: ["肱二头肌", "肱三头肌", "前臂"],
  核心: ["腹直肌(上/下腹)", "腹斜肌(侧腹)", "核心抗旋/稳定"],
};

const EXTRA_MODALITIES = [
  { key: "灵活性", label: "拉伸/灵活" },
  { key: "有氧,HIIT", label: "有氧/HIIT" },
] as const;

function groupByGear(items: CatalogItem[]): { gear: string; items: CatalogItem[] }[] {
  const buckets = new Map<string, CatalogItem[]>();
  for (const item of items) {
    const key = (item.gear || "").trim() || "其他";
    const list = buckets.get(key);
    if (list) list.push(item);
    else buckets.set(key, [item]);
  }
  return Array.from(buckets.entries())
    .sort(([a], [b]) => (GEAR_ORDER.get(a) ?? 99) - (GEAR_ORDER.get(b) ?? 99))
    .map(([g, list]) => ({ gear: g, items: list }));
}

function AsideBar() {
  return (
    <motion.span
      layoutId="exercises-aside-bar"
      className="absolute bottom-1.5 left-0 top-1.5 w-[3px] rounded-r bg-[var(--accent-primary)]"
      transition={ASIDE_BAR_SPRING}
    />
  );
}

function ExerciseCard({
  item,
  pickMode,
  pickedIndex,
  alreadyInBlock,
  onTogglePick,
  onOpenDetail,
}: {
  item: CatalogItem;
  pickMode: boolean;
  pickedIndex: number;
  alreadyInBlock: boolean;
  onTogglePick?: (item: CatalogItem) => void;
  onOpenDetail?: (item: CatalogItem) => void;
}) {
  const [imgFailed, setImgFailed] = useState(false);
  const showImg = Boolean(item.thumb_url && !imgFailed);
  const selected = pickedIndex >= 0;

  const content = (
    <>
      <div className="relative aspect-[4/3] bg-[var(--bg-canvas)]">
        {showImg ? (
          <img
            src={resolveMediaUrl(item.thumb_url!)}
            alt=""
            className="h-full w-full object-cover"
            loading="lazy"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <div className="relative flex h-full w-full items-center justify-center bg-[var(--surface-subtle)]">
            <div
              className="pointer-events-none absolute inset-0"
              style={{
                background:
                  "radial-gradient(120% 90% at 86% 14%, var(--accent-soft) 0%, transparent 62%)",
              }}
            />
            <Dumbbell
              size={20}
              strokeWidth={1.5}
              className="relative text-[var(--text-secondary)] opacity-60"
            />
          </div>
        )}

        {item.coach_core && (
          <span className="absolute left-1.5 top-1.5 rounded border border-[var(--glass-border)] bg-[var(--accent-soft)] px-1.5 py-0.5 text-[9px] font-extrabold text-[var(--accent-text)]">
            主力
          </span>
        )}

        {pickMode ? (
          <>
            {selected ? (
              <span className="font-num absolute right-1.5 top-1.5 grid h-6 min-w-[24px] place-items-center rounded-full bg-[var(--accent-primary)] px-1 text-[11px] font-extrabold text-[var(--accent-ink)] shadow-sm">
                {pickedIndex + 1}
              </span>
            ) : (
              <span
                className="absolute right-1.5 top-1.5 grid h-6 w-6 place-items-center rounded-full border border-[var(--border-subtle)] bg-[rgb(var(--bg-rgb)/0.7)]"
                aria-hidden
              />
            )}
            {alreadyInBlock && !selected && (
              <span className="absolute bottom-1.5 left-1.5 rounded-full bg-[rgb(var(--bg-rgb)/0.85)] px-1.5 py-0.5 text-[9.5px] font-bold text-[var(--text-secondary)]">
                已在当日
              </span>
            )}
            <button
              type="button"
              aria-label={`查看 ${item.name_zh} 详情`}
              onClick={(e) => {
                e.stopPropagation();
                onOpenDetail?.(item);
              }}
              className="pressable absolute bottom-1.5 right-1.5 grid h-6 w-6 place-items-center rounded-full bg-[rgb(var(--bg-rgb)/0.8)] text-[var(--text-secondary)]"
            >
              <Info size={13} strokeWidth={2.2} />
            </button>
          </>
        ) : null}
      </div>
      <div className="px-2.5 py-2 text-left">
        <p className="truncate text-[12.5px] font-bold text-[var(--text-primary)]">{item.name_zh}</p>
        <p className="mt-0.5 truncate text-[10.5px] text-[var(--text-secondary)]">
          {[item.muscle, item.sub_region || item.gear].filter(Boolean).join(" · ") || "—"}
        </p>
      </div>
    </>
  );

  if (pickMode) {
    return (
      <div
        role="button"
        tabIndex={0}
        onClick={() => onTogglePick?.(item)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onTogglePick?.(item);
          }
        }}
        className={`pressable smoked-glass cursor-pointer overflow-hidden rounded-[16px] transition-[border-color,box-shadow] ${
          selected ? "ring-2 ring-[var(--accent-primary)]" : ""
        }`}
      >
        {content}
      </div>
    );
  }

  return (
    <Link
      to={`/exercises/${encodeURIComponent(item.id)}`}
      state={{ fromCatalog: true }}
      className="pressable smoked-glass overflow-hidden rounded-[16px]"
    >
      {content}
    </Link>
  );
}

export function ExercisesPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const pickForPlan = searchParams.get("pickFor") === "plan";
  const blockUid = searchParams.get("blockUid") || "";
  const savedState = getExercisesSavedState(pickForPlan ? "plan" : "browse");

  const draftBlocks = useCustomPlanDraftStore((s) => s.blocks);
  const appendExercises = useCustomPlanDraftStore((s) => s.appendExercises);

  const targetBlock = useMemo(() => {
    if (!pickForPlan) return null;
    return draftBlocks.find((b) => b.uid === blockUid) ?? draftBlocks[0] ?? null;
  }, [pickForPlan, draftBlocks, blockUid]);

  const effectiveBlockUid = targetBlock?.uid ?? blockUid;
  const blockLabel = (targetBlock?.title || "").trim() || "当天";
  const existingIds = useMemo(() => {
    const set = new Set<string>();
    for (const ex of targetBlock?.exercises ?? []) {
      if (ex.exercise_id) set.add(ex.exercise_id);
    }
    return set;
  }, [targetBlock]);
  const remainingSlots = Math.max(
    0,
    MAX_BLOCK_EXERCISES - (targetBlock?.exercises.length ?? 0),
  );

  const muscleFromUrl = searchParams.get("muscle");
  const qFromUrl = searchParams.get("q")?.trim() || "";
  const validUrlMuscle =
    muscleFromUrl && (MUSCLE_OPTIONS as readonly string[]).includes(muscleFromUrl)
      ? muscleFromUrl
      : null;

  const isFreshUrlMuscle = Boolean(
    !pickForPlan && validUrlMuscle && validUrlMuscle !== savedState.lastUrlMuscle,
  );

  const [draftQ, setDraftQ] = useState(() =>
    qFromUrl ? qFromUrl : isFreshUrlMuscle ? "" : savedState.draftQ,
  );
  const [q, setQ] = useState(() =>
    qFromUrl ? qFromUrl : isFreshUrlMuscle ? "" : savedState.q,
  );
  const [muscle, setMuscle] = useState(() =>
    qFromUrl
      ? "全部"
      : isFreshUrlMuscle && validUrlMuscle
        ? validUrlMuscle
        : savedState.muscle,
  );
  const [subRegion, setSubRegion] = useState<string | null>(() =>
    isFreshUrlMuscle ? null : savedState.subRegion,
  );
  const [gear, setGear] = useState<string | null>(() =>
    isFreshUrlMuscle ? null : savedState.gear,
  );
  const [modality, setModality] = useState<string | null>(() =>
    isFreshUrlMuscle ? null : savedState.modality,
  );
  const [picked, setPicked] = useState<PickedExerciseItem[]>(() => {
    if (!pickForPlan) return [];
    if (savedState.blockUid && savedState.blockUid === effectiveBlockUid) {
      return savedState.picked.slice(0, remainingSlots);
    }
    return [];
  });
  const [bagOpen, setBagOpen] = useState(false);

  const mainRef = useRef<HTMLElement>(null);
  const asideRef = useRef<HTMLElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);
  const restoredScrollRef = useRef(false);
  const prevDraftEmptyRef = useRef(!draftQ.trim());

  useEffect(() => {
    if (isFreshUrlMuscle) {
      savedState.mainScrollTop = 0;
      savedState.asideScrollTop = 0;
    }
    savedState.lastUrlMuscle = validUrlMuscle;
  }, [isFreshUrlMuscle, validUrlMuscle, savedState]);

  useEffect(() => {
    savedState.draftQ = draftQ;
    savedState.q = q;
    savedState.muscle = muscle;
    savedState.subRegion = subRegion;
    savedState.gear = gear;
    savedState.modality = modality;
    if (pickForPlan) {
      savedState.blockUid = effectiveBlockUid || null;
      savedState.picked = picked;
    }
  }, [draftQ, q, muscle, subRegion, gear, modality, pickForPlan, effectiveBlockUid, picked, savedState]);

  useEffect(() => {
    const timer = window.setTimeout(() => setQ(draftQ.trim()), 260);
    return () => window.clearTimeout(timer);
  }, [draftQ]);

  function handleSearchChange(val: string) {
    const wasEmpty = prevDraftEmptyRef.current;
    const isNowNonEmpty = val.trim().length > 0;
    prevDraftEmptyRef.current = !isNowNonEmpty;
    setDraftQ(val);
    if (wasEmpty && isNowNonEmpty) {
      setMuscle("全部");
      setSubRegion(null);
      setModality(null);
      resetMainScroll();
    }
  }

  function clearSearch() {
    prevDraftEmptyRef.current = true;
    setDraftQ("");
    setQ("");
    resetMainScroll();
  }

  function resetMainScroll() {
    savedState.mainScrollTop = 0;
    if (mainRef.current) mainRef.current.scrollTop = 0;
  }

  function togglePick(item: CatalogItem) {
    void hapticLight();
    setPicked((prev) => {
      const idx = prev.findIndex((p) => p.id === item.id);
      if (idx >= 0) {
        return prev.filter((p) => p.id !== item.id);
      }
      if (prev.length >= remainingSlots) {
        toast.info(`单天最多添加 ${MAX_BLOCK_EXERCISES} 个动作`);
        return prev;
      }
      return [
        ...prev,
        {
          id: item.id,
          name_zh: item.name_zh,
          muscle: item.muscle,
          thumb_url: item.thumb_url,
        },
      ];
    });
  }

  function confirmPicked() {
    if (!effectiveBlockUid || picked.length === 0) return;
    void hapticLight();
    const added = appendExercises(
      effectiveBlockUid,
      picked.map((p) => ({
        exercise_id: p.id,
        exercise_name: p.name_zh,
        target_muscle: p.muscle,
        thumb_url: p.thumb_url,
      })),
    );
    clearPlanPickerSelection();
    if (added > 0) {
      toast.ok(`已加入「${blockLabel}」${added} 个动作`);
    }
    goBackOr(navigate, "/plans/custom/edit");
  }

  function addSearchTermAsCustom() {
    const customName = (draftQ.trim() || q.trim());
    if (!customName || !effectiveBlockUid) return;
    if (picked.length >= remainingSlots) {
      toast.info(`单天最多添加 ${MAX_BLOCK_EXERCISES} 个动作`);
      return;
    }
    void hapticLight();
    const batch = [
      ...picked.map((p) => ({
        exercise_id: p.id,
        exercise_name: p.name_zh,
        target_muscle: p.muscle,
        thumb_url: p.thumb_url,
      })),
      {
        exercise_id: null,
        exercise_name: customName,
        target_muscle: muscle !== "全部" ? muscle : null,
      },
    ];
    const added = appendExercises(effectiveBlockUid, batch);
    clearPlanPickerSelection();
    if (picked.length > 0) {
      toast.ok(`已一并加入「${blockLabel}」${added} 个动作`);
    } else {
      toast.ok(`已手写加入「${customName}」`);
    }
    goBackOr(navigate, "/plans/custom/edit");
  }

  const query = useInfiniteQuery({
    queryKey: ["catalog-exercises", q, muscle, subRegion, gear, modality],
    initialPageParam: 1,
    staleTime: 5 * 60 * 1000,
    gcTime: 15 * 60 * 1000,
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
  const gearGroups = useMemo(() => groupByGear(items), [items]);
  const treeMuscles = useMemo(
    () => ["全部", ...MUSCLE_OPTIONS.filter((m) => m !== "全身")],
    [],
  );

  const pickedIndexMap = useMemo(() => {
    const map = new Map<string, number>();
    picked.forEach((p, idx) => map.set(p.id, idx));
    return map;
  }, [picked]);

  useLayoutEffect(() => {
    if (restoredScrollRef.current) return;
    if (query.isLoading) return;
    restoredScrollRef.current = true;
    if (asideRef.current && savedState.asideScrollTop > 0) {
      asideRef.current.scrollTop = savedState.asideScrollTop;
    }
    if (mainRef.current && savedState.mainScrollTop > 0) {
      mainRef.current.scrollTop = savedState.mainScrollTop;
    }
  }, [query.isLoading, items.length, savedState]);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = mainRef.current;
    if (!sentinel || !root) return;
    if (!query.hasNextPage || query.isFetchingNextPage || query.isFetchNextPageError) return;

    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          void query.fetchNextPage();
        }
      },
      { root, rootMargin: "240px" },
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [
    query.hasNextPage,
    query.isFetchingNextPage,
    query.isFetchNextPageError,
    query.fetchNextPage,
    items.length,
  ]);

  const isSearching = q.length > 0;
  const hasFilters = Boolean(q || muscle !== "全部" || subRegion || gear || modality);
  const gridMotionKey = `${muscle}-${subRegion ?? ""}-${gear ?? ""}-${modality ?? ""}-${isSearching ? "s" : "b"}`;

  function resetAllFilters() {
    prevDraftEmptyRef.current = true;
    setDraftQ("");
    setQ("");
    setMuscle("全部");
    setSubRegion(null);
    setGear(null);
    setModality(null);
    resetMainScroll();
  }

  function openDetail(item: CatalogItem) {
    navigate(`/exercises/${encodeURIComponent(item.id)}`, { state: { fromCatalog: true } });
  }

  return (
    <div className="relative flex h-full flex-col overflow-hidden bg-[var(--bg-canvas)] rise-in">
      {/* 紧凑单行顶栏：纯图标返回 + 搜索框 */}
      <header className="shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          <BackButton
            variant="glass"
            to={pickForPlan ? "/plans/custom/edit" : "/training"}
            onClick={() => {
              if (pickForPlan) clearPlanPickerSelection();
            }}
          />

          <label className="smoked-glass flex flex-1 items-center gap-2 rounded-full px-3.5 py-2">
            <Search size={16} className="shrink-0 text-[var(--text-secondary)]" />
            <input
              value={draftQ}
              onChange={(e) => handleSearchChange(e.target.value)}
              placeholder={
                pickForPlan ? `为「${blockLabel}」选动作` : "搜动作名 / 英文 / 别名"
              }
              className="w-full bg-transparent text-[16px] leading-snug text-[var(--text-primary)] outline-none placeholder:text-[var(--text-secondary)]"
            />
            {draftQ && (
              <button
                type="button"
                onClick={clearSearch}
                aria-label="清空搜索"
                className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[var(--text-secondary)]"
              >
                <X size={12} strokeWidth={2.4} />
              </button>
            )}
          </label>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        {/* 左栏：部位分类 + 拉伸/有氧入口 */}
        <aside
          ref={asideRef}
          onScroll={(e) => {
            savedState.asideScrollTop = e.currentTarget.scrollTop;
          }}
          className={`no-scrollbar w-[86px] shrink-0 overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--bg-canvas)] pt-1.5 ${
            pickForPlan
              ? "pb-[calc(88px+env(safe-area-inset-bottom))]"
              : "pb-[max(24px,env(safe-area-inset-bottom))]"
          }`}
        >
          {treeMuscles.map((item) => {
            const active = !modality && muscle === item;
            const subs = SUB_REGIONS[item] ?? [];
            return (
              <div key={item}>
                <button
                  type="button"
                  onClick={() => {
                    setModality(null);
                    setMuscle(item);
                    setSubRegion(null);
                    resetMainScroll();
                  }}
                  className={`relative flex w-full items-center justify-between px-2.5 py-2.5 text-left text-[12.5px] transition-colors ${
                    active
                      ? "bg-[var(--surface-control)] font-extrabold text-[var(--accent-text)]"
                      : "font-medium text-[var(--text-secondary)]"
                  }`}
                >
                  {active && <AsideBar />}
                  <span className="truncate">{item}</span>
                  {subs.length > 0 &&
                    (active ? (
                      <ChevronDown size={12} className="shrink-0 opacity-70" />
                    ) : (
                      <ChevronRight size={12} className="shrink-0 opacity-45" />
                    ))}
                </button>
                <AnimatePresence initial={false}>
                  {active && subs.length > 0 && (
                    <motion.div
                      initial={{ height: 0, opacity: 0 }}
                      animate={{ height: "auto", opacity: 1 }}
                      exit={{ height: 0, opacity: 0 }}
                      transition={{ type: "spring", stiffness: 380, damping: 32 }}
                      className="overflow-hidden border-b border-[var(--border-subtle)] bg-[var(--surface-subtle)]"
                    >
                      <div className="py-1">
                        <button
                          type="button"
                          onClick={() => {
                            setSubRegion(null);
                            resetMainScroll();
                          }}
                          className={`flex w-full items-center gap-1.5 py-1.5 pl-3 pr-1.5 text-left text-[11px] ${
                            !subRegion
                              ? "font-extrabold text-[var(--accent-text)]"
                              : "text-[var(--text-secondary)]"
                          }`}
                        >
                          <span
                            className={`h-1 w-1 shrink-0 rounded-full ${
                              !subRegion ? "bg-[var(--accent-primary)]" : "bg-transparent"
                            }`}
                          />
                          <span className="truncate">全部{item}</span>
                        </button>
                        {subs.map((sub) => {
                          const subActive = subRegion === sub;
                          return (
                            <button
                              key={sub}
                              type="button"
                              onClick={() => {
                                setSubRegion(subActive ? null : sub);
                                resetMainScroll();
                              }}
                              className={`flex w-full items-center gap-1.5 py-1.5 pl-3 pr-1.5 text-left text-[11px] ${
                                subActive
                                  ? "font-extrabold text-[var(--accent-text)]"
                                  : "text-[var(--text-secondary)]"
                              }`}
                            >
                              <span
                                className={`h-1 w-1 shrink-0 rounded-full ${
                                  subActive ? "bg-[var(--accent-primary)]" : "bg-transparent"
                                }`}
                              />
                              <span className="truncate">{sub}</span>
                            </button>
                          );
                        })}
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            );
          })}

          <div className="mx-2.5 my-1.5 border-t border-[var(--border-subtle)]" />

          {EXTRA_MODALITIES.map((mod) => {
            const active = modality === mod.key;
            return (
              <button
                key={mod.key}
                type="button"
                onClick={() => {
                  setModality(active ? null : mod.key);
                  setMuscle("全部");
                  setSubRegion(null);
                  resetMainScroll();
                }}
                className={`relative flex w-full items-center px-2.5 py-2.5 text-left text-[12px] transition-colors ${
                  active
                    ? "bg-[var(--surface-control)] font-extrabold text-[var(--accent-text)]"
                    : "font-medium text-[var(--text-secondary)]"
                }`}
              >
                {active && <AsideBar />}
                <span className="truncate">{mod.label}</span>
              </button>
            );
          })}
        </aside>

        {/* 右栏：吸顶器械胶囊 + 动作网格 */}
        <main
          ref={mainRef}
          onScroll={(e) => {
            savedState.mainScrollTop = e.currentTarget.scrollTop;
          }}
          className={`min-w-0 flex-1 overflow-y-auto px-3 ${
            pickForPlan
              ? "pb-[calc(92px+env(safe-area-inset-bottom))]"
              : "pb-[max(24px,env(safe-area-inset-bottom))]"
          }`}
        >
          {/* 吸顶器械快速筛选 */}
          <div className="sticky top-0 z-10 -mx-3 mb-2.5 border-b border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2">
            <div className="no-scrollbar flex items-center gap-1.5 overflow-x-auto">
              {GEAR_PILLS.map((pill) => {
                const active = gear === pill.value;
                return (
                  <button
                    key={pill.label}
                    type="button"
                    onClick={() => {
                      setGear(active && pill.value !== null ? null : pill.value);
                      resetMainScroll();
                    }}
                    className={`pressable shrink-0 rounded-full px-2.5 py-1 text-[11.5px] font-bold transition-colors ${
                      active
                        ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                        : "smoked-glass text-[var(--text-secondary)] [@media(hover:hover)]:hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {pill.label}
                  </button>
                );
              })}
            </div>
          </div>

          {query.isLoading && (
            <div className="grid grid-cols-2 gap-2 pt-1">
              {Array.from({ length: 6 }).map((_, idx) => (
                <div key={idx} className="smoked-glass overflow-hidden rounded-[16px]">
                  <div className="aspect-[4/3] animate-pulse bg-[var(--surface-subtle)]" />
                  <div className="space-y-1.5 px-2.5 py-2">
                    <div className="h-3.5 w-3/4 animate-pulse rounded bg-[var(--surface-control)]" />
                    <div className="h-2.5 w-1/2 animate-pulse rounded bg-[var(--surface-control)] opacity-70" />
                  </div>
                </div>
              ))}
            </div>
          )}

          {query.isError && (
            <div className="mt-10 flex flex-col items-center gap-3 text-center">
              <p className="text-sm text-danger">动作库加载失败，请重试</p>
              <button
                type="button"
                onClick={() => void query.refetch()}
                className="pressable smoked-glass rounded-full px-4 py-1.5 text-xs font-bold text-[var(--text-primary)]"
              >
                重新加载
              </button>
            </div>
          )}

          {!query.isLoading && !query.isError && items.length === 0 && (
            <div className="mt-12 flex flex-col items-center px-4 text-center">
              <div className="grid h-14 w-14 place-items-center rounded-full bg-[var(--accent-soft)] text-[var(--accent-text)]">
                <SearchX size={24} strokeWidth={1.8} />
              </div>
              <p className="mt-3 text-[14px] font-bold text-[var(--text-primary)]">
                {q ? `未找到“${q}”相关动作` : "当前分类暂无动作"}
              </p>
              <p className="mt-1 text-[12px] text-[var(--text-secondary)]">
                {pickForPlan && q
                  ? "可以直接把该名称手写加入当前训练日"
                  : q
                    ? "试试搜更短的关键词，或切换器械/部位看看"
                    : "可以换个部位或器械筛选条件"}
              </p>
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                {pickForPlan && q ? (
                  <button
                    type="button"
                    onClick={addSearchTermAsCustom}
                    className="cta-primary pressable inline-flex items-center gap-1 rounded-full px-4 py-1.5 text-[12px] font-extrabold text-[var(--accent-ink)]"
                  >
                    <PenLine size={13} />
                    手写加入「{q}」
                  </button>
                ) : null}
                {hasFilters && (
                  <button
                    type="button"
                    onClick={resetAllFilters}
                    className="pressable smoked-glass rounded-full px-3.5 py-1.5 text-[12px] font-bold text-[var(--text-primary)]"
                  >
                    {q ? "清空搜索" : "重置条件"}
                  </button>
                )}
                {!pickForPlan && (
                  <Link
                    to="/coach"
                    onClick={() => {
                      if (!q) return;
                      try {
                        sessionStorage.setItem("coach_prefill", `__INPUT__:${q}怎么练`);
                      } catch {
                        /* ignore */
                      }
                    }}
                    className="pressable rounded-full bg-[var(--accent-soft)] px-3.5 py-1.5 text-[12px] font-bold text-[var(--accent-text)]"
                  >
                    去问燃教练
                  </Link>
                )}
              </div>
            </div>
          )}

          {/* 搜索态按相关度平铺 2 列网格；浏览态按器械分组 */}
          {items.length > 0 && (
            <motion.div
              key={gridMotionKey}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.16 }}
            >
              {isSearching ? (
                <div className="grid grid-cols-2 gap-2">
                  {items.map((item) => (
                    <ExerciseCard
                      key={item.id}
                      item={item}
                      pickMode={pickForPlan}
                      pickedIndex={pickedIndexMap.get(item.id) ?? -1}
                      alreadyInBlock={existingIds.has(item.id)}
                      onTogglePick={togglePick}
                      onOpenDetail={openDetail}
                    />
                  ))}
                </div>
              ) : (
                <div className="space-y-4">
                  {gearGroups.map((group) => (
                    <section key={group.gear}>
                      {!gear && (
                        <div className="mb-2 flex items-center justify-between">
                          <h2 className="text-[12.5px] font-extrabold text-[var(--text-primary)]">
                            {group.gear}
                          </h2>
                          <span className="font-num text-[11px] text-[var(--text-secondary)]">
                            {group.items.length}
                          </span>
                        </div>
                      )}
                      <div className="grid grid-cols-2 gap-2">
                        {group.items.map((item) => (
                          <ExerciseCard
                            key={item.id}
                            item={item}
                            pickMode={pickForPlan}
                            pickedIndex={pickedIndexMap.get(item.id) ?? -1}
                            alreadyInBlock={existingIds.has(item.id)}
                            onTogglePick={togglePick}
                            onOpenDetail={openDetail}
                          />
                        ))}
                      </div>
                    </section>
                  ))}
                </div>
              )}
            </motion.div>
          )}

          {/* 触底自动加载哨兵 */}
          <div ref={sentinelRef} className="h-2" />

          {query.isFetchingNextPage && (
            <p className="py-3 text-center text-[12px] font-medium text-[var(--text-secondary)]">
              加载更多动作…
            </p>
          )}
          {query.isFetchNextPageError && (
            <div className="py-3 text-center">
              <button
                type="button"
                onClick={() => void query.fetchNextPage()}
                className="pressable smoked-glass rounded-full px-4 py-1.5 text-[12px] font-bold text-[var(--text-primary)]"
              >
                加载失败，点击重试
              </button>
            </div>
          )}
          {!query.isLoading && !query.hasNextPage && items.length > 0 && (
            <p className="py-4 text-center text-[11px] text-[var(--text-secondary)]">已显示全部动作</p>
          )}
        </main>
      </div>

      {/* 选品模式吸底确认条 */}
      {pickForPlan && (
        <div className="pointer-events-none fixed inset-x-0 bottom-[max(12px,env(safe-area-inset-bottom))] z-30 mx-auto max-w-md px-4">
          <div className="smoked-glass-float pointer-events-auto flex items-center justify-between gap-3 rounded-full py-2 pl-4 pr-2">
            <button
              type="button"
              disabled={picked.length === 0}
              onClick={() => {
                void hapticLight();
                setBagOpen(true);
              }}
              className="pressable flex min-w-0 items-center gap-2 text-left disabled:opacity-60"
            >
              <span className="font-num grid h-6 min-w-[24px] shrink-0 place-items-center rounded-full bg-[rgb(var(--accent-rgb)/0.18)] px-1.5 text-[12px] font-extrabold text-accent-text">
                {picked.length}
              </span>
              <span className="truncate text-[13px] font-bold text-[var(--text-primary)]">
                {picked.length > 0 ? "已选动作 · 点此查看" : "点卡片勾选动作"}
              </span>
            </button>

            <button
              type="button"
              disabled={picked.length === 0}
              onClick={confirmPicked}
              className="cta-primary pressable inline-flex shrink-0 items-center gap-1 rounded-full px-4 py-2 text-[12.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-40"
            >
              <Check size={14} strokeWidth={2.6} />
              加入{blockLabel.length <= 5 ? `「${blockLabel}」` : ""}
            </button>
          </div>
        </div>
      )}

      {/* 已选动作快览抽屉 */}
      <Drawer.Root open={bagOpen} onOpenChange={setBagOpen} shouldScaleBackground>
        <Drawer.Portal>
          <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
          <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[70dvh] max-w-md flex-col rounded-t-[28px] outline-none">
            <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
            <div className="flex items-center justify-between px-5 pb-2 pt-3">
              <Drawer.Title className="text-[16px] font-extrabold text-[var(--text-primary)]">
                已选 <span className="font-num">{picked.length}</span> 个动作
              </Drawer.Title>
              <Drawer.Description className="sr-only">当前待加入训练日的动作列表</Drawer.Description>
              {picked.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    void hapticLight();
                    setPicked([]);
                    setBagOpen(false);
                  }}
                  className="pressable text-[12px] font-bold text-muted"
                >
                  清空
                </button>
              )}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-3" data-vaul-no-drag>
              <ul className="divide-y divide-[var(--border-subtle)]">
                {picked.map((p, idx) => (
                  <li key={p.id} className="flex items-center justify-between gap-2 py-2.5">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="font-num grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--surface-control)] text-[11px] font-bold text-[var(--text-secondary)]">
                        {idx + 1}
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-[13.5px] font-bold text-[var(--text-primary)]">
                          {p.name_zh}
                        </p>
                        {p.muscle && (
                          <p className="text-[11px] text-[var(--text-secondary)]">{p.muscle}</p>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      aria-label={`移除 ${p.name_zh}`}
                      onClick={() => {
                        void hapticLight();
                        setPicked((prev) => prev.filter((x) => x.id !== p.id));
                      }}
                      className="pressable grid h-7 w-7 shrink-0 place-items-center rounded-full text-muted"
                    >
                      <Trash2 size={14} />
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <div className="border-t border-[var(--border-subtle)] px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-3">
              <button
                type="button"
                disabled={picked.length === 0}
                onClick={() => {
                  setBagOpen(false);
                  confirmPicked();
                }}
                className="cta-primary pressable w-full rounded-full py-3 text-[13.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-40"
              >
                加入「{blockLabel}」（{picked.length}）
              </button>
            </div>
          </Drawer.Content>
        </Drawer.Portal>
      </Drawer.Root>
    </div>
  );
}
