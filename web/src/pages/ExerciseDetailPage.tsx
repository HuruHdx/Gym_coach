import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Play, Sparkles, Video } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { LoopClip } from "../components/LoopClip";
import { MuscleFocusDiagram } from "../components/MuscleFocusDiagram";
import { WeightTrendChart } from "../components/dashboard/WeightTrendChart";
import {
  buildAdvice,
  buildVerdict,
  exerciseHistory,
  type HistPoint,
} from "../components/training/exerciseHistory";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import { api, resolveMediaUrl } from "../lib/api";
import type { ExerciseStat, TrainingSession } from "../types";

type Slot = { role: string; url: string | null };

type CatalogDetail = {
  id: string;
  name_zh: string;
  name_en: string | null;
  muscle: string | null;
  sub_region: string | null;
  movement_pattern: string | null;
  gear: string | null;
  modality: string | null;
  coach_core: boolean;
  joint_stress: Record<string, string>;
  instructions_zh: string[];
  cues_zh: string[];
  common_mistakes_zh: string[];
  secondary_muscles_zh?: string[];
  aliases: string[];
  slots: Slot[];
};

const JOINT_LABELS: Record<string, string> = {
  waist: "腰",
  knee: "膝",
  shoulder: "肩",
  wrist: "腕",
  elbow: "肘",
};

const LEVEL_LABELS: Record<string, string> = {
  low: "低",
  medium: "中",
  high: "高",
};

const TAB_SPRING = { type: "spring" as const, stiffness: 420, damping: 34 };

type PlanRowDetail = {
  id?: number;
  exercise_id?: string | null;
  exercise_name?: string | null;
  target_muscle?: string | null;
  role?: string | null;
  role_label?: string | null;
  demo_url?: string | null;
  demo_cover_url?: string | null;
  highlight_url?: string | null;
  highlight_cover_url?: string | null;
  cues_zh?: string[];
  common_mistakes_zh?: string[];
  note?: string | null;
};

function asStringList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

function isVideo(url: string) {
  return /\.(mp4|webm|mov)(\?|$)/i.test(url);
}

function normSentence(text: string): string {
  return text.replace(/[\s，。、；：！？,.;:!?·\-—()（）]/g, "").toLowerCase();
}

function safeDecodeParam(raw: string): string {
  if (!raw) return "";
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export function ExerciseDetailPage() {
  const { id: rawId = "", rowId: rawRowId = "" } = useParams();
  const catalogId = safeDecodeParam(rawId);
  const rowId = safeDecodeParam(rawRowId);
  const planOnly = Boolean(rowId);
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const { weightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const [frame, setFrame] = useState<"start" | "end">("start");
  const [autoFlip, setAutoFlip] = useState(true);
  const [tab, setTab] = useState<"guide" | "history" | "chart">("guide");
  const [mediaMode, setMediaMode] = useState<"demo" | "highlight">("demo");
  const [adding, setAdding] = useState(false);
  const [addMsg, setAddMsg] = useState("");
  const [addErr, setAddErr] = useState("");
  const [playingHighlight, setPlayingHighlight] = useState(false);
  const [demoAspect, setDemoAspect] = useState<number | null>(null);
  const [highlightAspect, setHighlightAspect] = useState<number | null>(null);

  const statePlan = (
    location.state as { planExercise?: PlanRowDetail } | null
  )?.planExercise;

  const {
    data: fetchedPlan,
    isLoading: planLoading,
    isError: planError,
  } = useQuery({
    queryKey: ["plan-exercise-row", rowId],
    queryFn: () => api<PlanRowDetail>(`/api/plans/exercises/${encodeURIComponent(rowId)}`),
    enabled: planOnly && !statePlan,
    staleTime: 5 * 60 * 1000,
  });

  const planExercise: PlanRowDetail | undefined = planOnly
    ? statePlan ?? fetchedPlan
    : statePlan;

  const showAddCta =
    !planOnly &&
    (Boolean((location.state as { fromCatalog?: boolean } | null)?.fromCatalog) ||
      new URLSearchParams(location.search).get("from") === "catalog");

  const { data, isLoading, isError } = useQuery({
    queryKey: ["catalog-exercise", catalogId],
    queryFn: () => api<CatalogDetail>(`/api/exercises/${encodeURIComponent(catalogId)}`),
    enabled: Boolean(catalogId) && !planOnly,
    staleTime: 5 * 60 * 1000,
  });

  const exerciseName = data?.name_zh || planExercise?.exercise_name || "";
  const needStats = Boolean(exerciseName) && tab !== "guide";
  const { data: sessions = [], isLoading: histLoading } = useQuery({
    queryKey: ["training-sessions", "detail-50"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=50&exclude_rest=true"),
    enabled: needStats,
  });
  const { data: exerciseStats = [] } = useQuery({
    queryKey: ["exercises"],
    queryFn: () => api<ExerciseStat[]>("/api/training/exercises"),
    enabled: needStats,
  });

  const stat = useMemo(
    () => exerciseStats.find((e) => e.name === exerciseName) ?? null,
    [exerciseStats, exerciseName],
  );
  const history = useMemo(
    () => exerciseHistory(sessions, exerciseName),
    [sessions, exerciseName],
  );
  const chartPoints = useMemo(
    () =>
      [...history]
        .reverse()
        .filter((p): p is HistPoint & { weight: number } => p.weight != null)
        .map((p) => ({ date: p.date, weight: p.weight, reps: p.reps })),
    [history],
  );
  const verdict = useMemo(() => buildVerdict(history, stat), [history, stat]);
  const advice = useMemo(() => buildAdvice(history), [history]);

  const slotMap = useMemo(() => {
    const map: Record<string, string | null> = {};
    for (const slot of data?.slots ?? []) map[slot.role] = slot.url;
    return map;
  }, [data]);

  const demoUrl = planExercise?.demo_url || slotMap.demo;
  const startUrl = planExercise?.demo_cover_url || slotMap.start;
  const endUrl = slotMap.end;
  const highlightUrl = planExercise?.highlight_url || slotMap.highlight_video;
  const highlightCover = planExercise?.highlight_cover_url || startUrl || endUrl;

  const hasHighlight = Boolean(highlightUrl && isVideo(highlightUrl));
  const hasDemoVideo = Boolean(demoUrl && isVideo(demoUrl));
  const canFlip = Boolean(startUrl && endUrl && !demoUrl);
  const demoMediaUrl =
    demoUrl || (frame === "end" ? endUrl : startUrl) || startUrl || endUrl || null;
  const hasDemo = Boolean(demoMediaUrl);
  const bothMedia = hasHighlight && hasDemo;
  const showMedia = hasHighlight || hasDemo;
  const activeMedia: "demo" | "highlight" = bothMedia
    ? mediaMode
    : hasHighlight
      ? "highlight"
      : "demo";

  const planCues = asStringList(planExercise?.cues_zh);
  const planMistakes = asStringList(planExercise?.common_mistakes_zh);
  const displayCues = planCues.length ? planCues : asStringList(data?.cues_zh);
  const displayMistakes = planMistakes.length
    ? planMistakes
    : asStringList(data?.common_mistakes_zh);

  // 动作要领 + 发力口诀去重合并
  const { instructionSteps, uniqueCues } = useMemo(() => {
    const rawIns = data?.instructions_zh ?? [];
    const insNorms = rawIns.map(normSentence).filter(Boolean);
    const filteredCues = displayCues.filter((cue) => {
      const cn = normSentence(cue);
      if (!cn) return false;
      return !insNorms.some((inorm) => inorm === cn || inorm.includes(cn));
    });
    if (rawIns.length > 0) {
      return { instructionSteps: rawIns, uniqueCues: filteredCues };
    }
    // 仅有发力提示无步骤时，直接作为要点步骤展示
    return { instructionSteps: displayCues, uniqueCues: [] as string[] };
  }, [data?.instructions_zh, displayCues]);

  useEffect(() => {
    setDemoAspect(null);
    setHighlightAspect(null);
    setFrame("start");
    setAutoFlip(true);
    setTab("guide");
    setMediaMode("demo");
    setAddMsg("");
    setAddErr("");
    setPlayingHighlight(false);
  }, [catalogId, rowId, demoUrl, highlightUrl]);

  useEffect(() => {
    if (!canFlip || !autoFlip) return;
    const timer = window.setInterval(() => {
      setFrame((prev) => (prev === "start" ? "end" : "start"));
    }, 1300);
    return () => window.clearInterval(timer);
  }, [canFlip, autoFlip, catalogId, rowId]);

  const demoIsPortrait = demoAspect !== null && demoAspect < 0.92;
  const demoIsLandscape = demoAspect !== null && demoAspect >= 1.25;
  const demoBoxClass = demoIsPortrait
    ? "relative mx-auto aspect-[3/4] max-h-[52vh] w-full max-w-[280px] overflow-hidden bg-[var(--bg-canvas)]"
    : demoIsLandscape
      ? "relative aspect-video w-full overflow-hidden bg-[var(--bg-canvas)]"
      : "relative aspect-[4/3] w-full overflow-hidden bg-[var(--bg-canvas)]";

  const highlightIsPortrait = highlightAspect !== null && highlightAspect < 0.92;

  const risks = Object.entries(data?.joint_stress || {})
    .filter(([, level]) => level && level !== "low")
    .map(([joint, level]) => `${JOINT_LABELS[joint] || joint}部压力${LEVEL_LABELS[level] || level}`);

  const pageTitle = data?.name_zh || planExercise?.exercise_name || "动作";
  const pageNameEn = data?.name_en || "";
  const pageGear = data?.gear || "";
  const pageMuscle = data?.muscle || planExercise?.target_muscle || "";
  const pageSubRegion = data?.sub_region || "";
  const pageRoleLabel = planOnly ? planExercise?.role_label || "" : "";
  const pageSecondary = data?.secondary_muscles_zh || [];
  const pageLoading = planOnly ? planLoading && !planExercise : isLoading;
  const pageError = planOnly ? planError && !planExercise : isError;
  const pageReady = planOnly ? Boolean(planExercise) : Boolean(data);

  function goBack() {
    if (window.history.length > 1) navigate(-1);
    else navigate("/exercises");
  }

  function switchMedia(next: "demo" | "highlight") {
    setMediaMode(next);
    setPlayingHighlight(false);
  }

  async function addToToday() {
    if (!data) return;
    setAdding(true);
    setAddMsg("");
    setAddErr("");
    try {
      await api<TrainingSession>("/api/training/today/add-exercise", {
        method: "POST",
        body: JSON.stringify({ exercise_id: data.id, sets: 3, reps: "8-12" }),
      });
      setAddMsg("已加入今日加练 · 3 组");
      void qc.invalidateQueries({ queryKey: ["training-today"] });
      void qc.invalidateQueries({ queryKey: ["training-sessions"] });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "加入失败";
      setAddErr(msg.replace(/^\d+:\s*/, "") || "加入失败");
    } finally {
      setAdding(false);
    }
  }

  return (
    <div
      className={`flex min-h-full flex-col ${
        showAddCta ? "pb-[calc(88px+env(safe-area-inset-bottom))]" : "pb-8"
      }`}
    >
      {/* 极简顶栏：纯图标返回 */}
      <header className="sticky top-0 z-20 flex items-center justify-between bg-[var(--bg-canvas)] px-3 py-2">
        <BackButton variant="glass" onClick={goBack} />
        {data?.coach_core ? (
          <span className="rounded-full border border-[var(--glass-border)] bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-bold text-[var(--accent-text)]">
            主力动作
          </span>
        ) : (
          <span />
        )}
      </header>

      {pageLoading && (
        <div className="space-y-3 px-4 pt-1">
          <div className="h-16 animate-pulse rounded-[20px] smoked-glass" />
          <div className="h-11 animate-pulse rounded-full smoked-glass" />
          <div className="h-52 animate-pulse rounded-[20px] smoked-glass" />
          <div className="h-44 animate-pulse rounded-[20px] smoked-glass" />
        </div>
      )}

      {pageError && (
        <p className="px-4 py-8 text-center text-sm text-[var(--danger)]">动作加载失败或不存在。</p>
      )}

      {pageReady && (
        <div className="space-y-3 px-4 pt-0.5">
          <section>
            <h1 className="font-display text-[26px] font-extrabold leading-snug tracking-tight text-[var(--text-primary)]">
              {pageTitle}
            </h1>
            {pageNameEn ? (
              <p className="mt-0.5 truncate text-[12px] text-[var(--text-secondary)]">{pageNameEn}</p>
            ) : null}

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              {pageGear ? (
                <span className="rounded-full border border-[var(--glass-border)] bg-[var(--accent-soft)] px-2.5 py-0.5 text-[11px] font-bold text-[var(--accent-text)]">
                  {pageGear}
                </span>
              ) : null}
              {pageMuscle ? (
                <span className="smoked-glass rounded-full px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                  {pageMuscle}
                </span>
              ) : null}
              {pageRoleLabel ? (
                <span className="smoked-glass rounded-full px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                  {pageRoleLabel}
                </span>
              ) : null}
              {pageSubRegion ? (
                <span className="smoked-glass rounded-full px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                  {pageSubRegion}
                </span>
              ) : null}
              {risks.map((r) => (
                <span
                  key={r}
                  className="rounded-full border border-[var(--border-subtle)] bg-[var(--surface-control)] px-2 py-0.5 text-[11px] font-bold text-[var(--text-secondary)]"
                >
                  {r}
                </span>
              ))}
            </div>
          </section>

          <div className="smoked-glass grid grid-cols-3 rounded-full p-1">
            {(
              [
                ["guide", "要点"],
                ["history", "历史"],
                ["chart", "图表"],
              ] as const
            ).map(([key, label]) => {
              const active = tab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setTab(key)}
                  className={`pressable relative rounded-full py-1.5 text-[12.5px] font-bold ${
                    active ? "text-[var(--accent-text)]" : "text-[var(--text-secondary)]"
                  }`}
                >
                  {active ? (
                    <motion.span
                      layoutId="exercise-detail-tab"
                      className="absolute inset-0 rounded-full border border-[var(--glass-border)] bg-[var(--accent-soft)]"
                      transition={TAB_SPRING}
                    />
                  ) : null}
                  <span className="relative z-10">{label}</span>
                </button>
              );
            })}
          </div>

          <AnimatePresence mode="wait">
            <motion.div
              key={tab}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.18, ease: "easeOut" }}
              className="space-y-3"
            >
              {tab === "guide" && (
                <>
                  {showMedia && (
                    <section className="smoked-glass relative overflow-hidden rounded-[20px]">
                      {bothMedia ? (
                        <div className="smoked-glass-float absolute left-2.5 top-2.5 z-10 flex rounded-full p-0.5">
                          {(
                            [
                              ["demo", "动作示范"],
                              ["highlight", "视频讲解 · 有声"],
                            ] as const
                          ).map(([key, label]) => {
                            const on = mediaMode === key;
                            return (
                              <button
                                key={key}
                                type="button"
                                onClick={() => switchMedia(key)}
                                className={`pressable rounded-full px-2.5 py-1 text-[11px] font-bold ${
                                  on
                                    ? "bg-[var(--accent-soft)] text-[var(--accent-text)]"
                                    : "text-[var(--text-secondary)]"
                                }`}
                              >
                                {label}
                              </button>
                            );
                          })}
                        </div>
                      ) : null}

                      {activeMedia === "demo" && demoMediaUrl ? (
                        <div
                          className={`${demoBoxClass} ${demoIsPortrait ? "my-3" : ""}`}
                          onClick={
                            canFlip
                              ? () => {
                                  setAutoFlip(false);
                                  setFrame((f) => (f === "start" ? "end" : "start"));
                                }
                              : undefined
                          }
                        >
                          {hasDemoVideo ? (
                            <LoopClip
                              src={demoMediaUrl}
                              poster={startUrl || endUrl || undefined}
                              onAspectRatio={setDemoAspect}
                              className="h-full w-full object-contain"
                            />
                          ) : isVideo(demoMediaUrl) ? (
                            <video
                              src={resolveMediaUrl(demoMediaUrl)}
                              poster={resolveMediaUrl(startUrl || endUrl) || undefined}
                              className="h-full w-full object-contain"
                              controls
                              playsInline
                              preload="metadata"
                              onLoadedMetadata={(e) => {
                                const el = e.currentTarget;
                                if (el.videoWidth > 0 && el.videoHeight > 0) {
                                  setDemoAspect(el.videoWidth / el.videoHeight);
                                }
                              }}
                            />
                          ) : (
                            <img
                              key={demoMediaUrl}
                              src={resolveMediaUrl(demoMediaUrl)}
                              alt={pageTitle}
                              className="h-full w-full object-contain"
                            />
                          )}

                          {canFlip && (
                            <div className="absolute bottom-2.5 right-2.5 flex items-center gap-1 rounded-full bg-black/55 p-0.5 backdrop-blur-sm">
                              {(["start", "end"] as const).map((pos) => (
                                <button
                                  key={pos}
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setAutoFlip(false);
                                    setFrame(pos);
                                  }}
                                  className={`rounded-full px-2.5 py-0.5 text-[10.5px] font-bold transition-colors ${
                                    frame === pos
                                      ? "bg-[var(--accent-primary)] text-[var(--accent-ink)]"
                                      : "text-white/80"
                                  }`}
                                >
                                  {pos === "start" ? "起始" : "顶峰"}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      ) : null}

                      {activeMedia === "highlight" && hasHighlight ? (
                        !playingHighlight ? (
                          <button
                            type="button"
                            onClick={() => setPlayingHighlight(true)}
                            className="pressable relative block aspect-video w-full overflow-hidden text-left"
                          >
                            {highlightCover ? (
                              <img
                                src={resolveMediaUrl(highlightCover)}
                                alt=""
                                className="h-full w-full object-cover"
                              />
                            ) : (
                              <div className="grid h-full w-full place-items-center bg-[var(--bg-elevated)]">
                                <Video size={32} strokeWidth={1.5} className="text-[var(--text-secondary)]" />
                              </div>
                            )}
                            <div className="absolute inset-0 bg-gradient-to-t from-black/55 via-black/15 to-transparent" />
                            <span className="absolute left-1/2 top-1/2 grid h-12 w-12 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full border border-white/40 bg-black/45 text-white backdrop-blur-md">
                              <Play size={20} fill="currentColor" className="ml-0.5" />
                            </span>
                            <div className="absolute inset-x-3 bottom-2.5 flex items-center justify-between text-[12px] font-bold text-white">
                              <span>点击播放动作讲解</span>
                              <span className="rounded-full bg-black/40 px-2.5 py-0.5 text-[10.5px] backdrop-blur-sm">
                                有声 ›
                              </span>
                            </div>
                          </button>
                        ) : (
                          <div
                            className={
                              highlightIsPortrait
                                ? "relative mx-auto aspect-[3/4] max-h-[55vh] w-full max-w-[300px] overflow-hidden bg-black"
                                : "relative aspect-video w-full overflow-hidden bg-black"
                            }
                          >
                            <video
                              src={resolveMediaUrl(highlightUrl!)}
                              poster={resolveMediaUrl(highlightCover) || undefined}
                              className="h-full w-full object-contain"
                              controls
                              autoPlay
                              playsInline
                              preload="metadata"
                              onLoadedMetadata={(e) => {
                                const el = e.currentTarget;
                                if (el.videoWidth > 0 && el.videoHeight > 0) {
                                  setHighlightAspect(el.videoWidth / el.videoHeight);
                                }
                              }}
                            />
                          </div>
                        )
                      ) : null}
                    </section>
                  )}

                  <section className="smoked-glass rounded-[20px] p-4">
                    <div className="flex items-center justify-between gap-2">
                      <h2 className="text-[14px] font-extrabold text-[var(--text-primary)]">动作要点</h2>
                      {instructionSteps.length > 0 && (
                        <span className="font-num smoked-glass rounded-full px-2 py-0.5 text-[10.5px] font-bold text-[var(--text-secondary)]">
                          {instructionSteps.length} 条要点
                        </span>
                      )}
                    </div>

                    {uniqueCues.length > 0 && (
                      <div className="mt-3 rounded-xl border border-[var(--glass-border)] bg-[var(--accent-soft)] px-3.5 py-2.5">
                        <p className="inline-flex items-center gap-1 text-[11px] font-extrabold text-[var(--accent-text)]">
                          <Sparkles size={12} />
                          发力口诀
                        </p>
                        <div className="mt-1 space-y-1">
                          {uniqueCues.map((cue, i) => (
                            <p
                              key={i}
                              className="text-[13px] font-semibold leading-relaxed text-[var(--text-primary)]"
                            >
                              {cue}
                            </p>
                          ))}
                        </div>
                      </div>
                    )}

                    {instructionSteps.length === 0 && uniqueCues.length === 0 ? (
                      <p className="mt-3 text-[13px] text-[var(--text-secondary)]">暂无文字教案。</p>
                    ) : instructionSteps.length > 0 ? (
                      <ol className="mt-3 divide-y divide-[var(--border-subtle)]">
                        {instructionSteps.map((step, idx) => (
                          <li key={idx} className="flex items-start gap-2.5 py-2.5 first:pt-0 last:pb-0">
                            <span className="font-num mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-[var(--accent-primary)] text-[11px] font-extrabold text-[var(--accent-ink)]">
                              {idx + 1}
                            </span>
                            <p className="text-[13.5px] leading-relaxed text-[var(--text-primary)]">{step}</p>
                          </li>
                        ))}
                      </ol>
                    ) : null}
                  </section>

                  {displayMistakes.length > 0 && (
                    <section className="smoked-glass rounded-[20px] p-4">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="grid h-6 w-6 place-items-center rounded-md bg-[var(--surface-control)] text-[var(--danger)]">
                            <AlertTriangle size={14} strokeWidth={2.2} />
                          </span>
                          <h2 className="text-[14px] font-extrabold text-[var(--text-primary)]">常见避坑</h2>
                        </div>
                        <span className="font-num smoked-glass rounded-full px-2 py-0.5 text-[10.5px] font-bold text-[var(--text-secondary)]">
                          {displayMistakes.length} 项
                        </span>
                      </div>
                      <ul className="mt-3 divide-y divide-[var(--border-subtle)]">
                        {displayMistakes.map((item, idx) => (
                          <li key={idx} className="flex items-start gap-2.5 py-2.5 first:pt-0 last:pb-0">
                            <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--danger)]" />
                            <p className="text-[13.5px] leading-relaxed text-[var(--text-primary)]">{item}</p>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {(data || pageMuscle) && (
                    <MuscleFocusDiagram
                      primary={pageMuscle}
                      secondary={pageSecondary}
                      subRegion={pageSubRegion}
                    />
                  )}
                </>
              )}

              {tab === "history" && (
                <section className="space-y-3">
                  {(stat || history.length > 0) && (
                    <div className="grid grid-cols-3 gap-2">
                      <div className="smoked-glass rounded-[20px] px-3 py-3">
                        <p className="text-[11px] font-bold text-[var(--text-secondary)]">累计练过</p>
                        <p className="font-num mt-0.5 text-[16px] font-extrabold text-[var(--text-primary)]">
                          {history.length} 场
                        </p>
                      </div>
                      <div className="smoked-glass rounded-[20px] px-3 py-3">
                        <p className="text-[11px] font-bold text-[var(--text-secondary)]">历史最佳</p>
                        <p className="font-num mt-0.5 text-[16px] font-extrabold text-[var(--text-primary)]">
                          {stat?.best_weight != null
                            ? `${formatDisplayWeight(stat.best_weight, weightUnit)} ${unitLabel}`
                            : "—"}
                        </p>
                      </div>
                      <div className="smoked-glass rounded-[20px] px-3 py-3">
                        <p className="text-[11px] font-bold text-[var(--text-secondary)]">估算 1RM</p>
                        <p className="font-num mt-0.5 text-[16px] font-extrabold text-[var(--accent-text)]">
                          {stat?.estimate_1rm != null
                            ? `${formatDisplayWeight(stat.estimate_1rm, weightUnit)} ${unitLabel}`
                            : "—"}
                        </p>
                      </div>
                    </div>
                  )}

                  {histLoading ? (
                    <p className="py-8 text-center text-sm text-[var(--text-secondary)]">加载训练记录中…</p>
                  ) : history.length === 0 ? (
                    <div className="smoked-glass rounded-[20px] px-4 py-8 text-center">
                      <p className="text-sm font-bold text-[var(--text-primary)]">暂无打卡记录</p>
                      <p className="mt-1 text-[12px] text-[var(--text-secondary)]">
                        在今日训练完成并勾选组次后，历史明细会同步到这里。
                      </p>
                    </div>
                  ) : (
                    <ul className="smoked-glass divide-y divide-[var(--border-subtle)] rounded-[20px] px-4">
                      {history.map((p) => (
                        <li key={`${p.date}-${p.sessionId}`} className="py-3.5">
                          <div className="flex items-center justify-between gap-2">
                            <div>
                              <span className="font-num text-[13px] font-extrabold text-[var(--text-primary)]">
                                {p.date}
                              </span>
                              <span className="ml-2 text-[11px] text-[var(--text-secondary)]">
                                {p.split || "训练"} · {p.setsDone} 组
                              </span>
                            </div>
                            <span className="font-num text-[13px] font-extrabold text-[var(--accent-text)]">
                              {p.weight != null
                                ? `${formatDisplayWeight(p.weight, weightUnit)} ${unitLabel}`
                                : "自重"}
                              {p.reps != null ? ` × ${p.reps}` : ""}
                            </span>
                          </div>
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {p.sets.map((s, idx) => (
                              <span
                                key={idx}
                                className="font-num rounded-md border border-[var(--glass-border)] bg-[var(--surface-control)] px-2 py-0.5 text-[11px] font-semibold text-[var(--text-primary)]"
                              >
                                {s.weight != null
                                  ? `${formatDisplayWeight(s.weight, weightUnit)} ${unitLabel}`
                                  : "自重"}
                                {s.reps != null ? ` × ${s.reps}` : ""}
                                {s.feeling ? ` · ${s.feeling}` : ""}
                              </span>
                            ))}
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}

              {tab === "chart" && (
                <section className="space-y-3">
                  {verdict && (
                    <div className="smoked-glass rounded-[20px] px-4 py-3">
                      <p className="text-[13.5px] font-extrabold leading-snug text-[var(--text-primary)]">
                        {verdict.title}
                      </p>
                      {verdict.sub && (
                        <p className="font-num mt-1 text-[11.5px] font-bold text-[var(--accent-text)]">
                          {verdict.sub}
                        </p>
                      )}
                    </div>
                  )}

                  <div className="smoked-glass rounded-[20px] px-3 pb-2 pt-3.5">
                    <p className="px-1 text-[13px] font-extrabold text-[var(--text-primary)]">重量走势</p>
                    {histLoading ? (
                      <p className="px-2 py-8 text-center text-sm text-[var(--text-secondary)]">加载中…</p>
                    ) : chartPoints.length > 0 ? (
                      <WeightTrendChart points={chartPoints} unit={weightUnit} />
                    ) : (
                      <p className="px-2 py-8 text-center text-[12.5px] text-[var(--text-secondary)]">
                        暂无有效重量记录，完成带重量的打卡后即可生成曲线。
                      </p>
                    )}
                  </div>

                  {advice && (
                    <div className="smoked-glass rounded-[20px] px-4 py-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-[13px] font-extrabold text-[var(--text-primary)]">下次训练建议</p>
                        <span className="rounded border border-dashed border-[var(--glass-border)] px-1.5 py-0.5 text-[10px] font-bold text-[var(--text-secondary)]">
                          规则建议
                        </span>
                      </div>
                      <p className="font-num mt-1.5 text-[14.5px] font-extrabold text-[var(--accent-text)]">
                        {advice.target}
                      </p>
                      <p className="mt-1 text-[12px] leading-relaxed text-[var(--text-secondary)]">
                        {advice.reason}
                      </p>
                    </div>
                  )}
                </section>
              )}
            </motion.div>
          </AnimatePresence>

          {showAddCta ? (
            <div className="smoked-glass-float fixed bottom-0 left-0 right-0 z-30 mx-auto max-w-md px-4 pb-[max(12px,env(safe-area-inset-bottom))] pt-3">
              {addMsg ? (
                <p className="mb-2 text-center text-[12px] font-bold text-[var(--done-text)]">
                  {addMsg}{" "}
                  <Link to="/" className="underline">
                    去今日
                  </Link>
                </p>
              ) : null}
              {addErr ? (
                <p className="mb-2 text-center text-[12px] font-bold text-[var(--danger)]">{addErr}</p>
              ) : null}
              <button
                type="button"
                disabled={adding}
                onClick={() => void addToToday()}
                className="cta-primary pressable w-full rounded-full py-3 text-sm font-extrabold disabled:opacity-60"
              >
                {adding ? "加入中…" : "加入今日训练"}
              </button>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
