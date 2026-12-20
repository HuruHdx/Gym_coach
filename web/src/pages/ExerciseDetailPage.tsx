import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  Dumbbell,
  Film,
  ListChecks,
  Play,
  Sparkles,
  Video,
} from "lucide-react";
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
import { api } from "../lib/api";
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
    ? "relative mx-auto aspect-[3/4] max-h-[52vh] w-full max-w-[280px] overflow-hidden rounded-xl bg-bg"
    : demoIsLandscape
      ? "relative aspect-video w-full overflow-hidden rounded-xl bg-bg"
      : "relative aspect-[4/3] w-full overflow-hidden rounded-xl bg-bg";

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
      className={`flex min-h-full flex-col bg-bg ${
        showAddCta ? "pb-[calc(88px+env(safe-area-inset-bottom))]" : "pb-8"
      }`}
    >
      {/* 极简顶栏：纯图标返回 */}
      <header className="sticky top-0 z-20 flex items-center justify-between bg-bg/95 px-3 py-2 backdrop-blur-sm">
        <button
          type="button"
          onClick={goBack}
          className="pressable -ml-1 grid h-10 w-10 place-items-center rounded-xl text-ink"
          aria-label="返回"
        >
          <ArrowLeft size={20} strokeWidth={2.2} />
        </button>
        {data?.coach_core ? (
          <span className="rounded-md bg-tint px-2 py-0.5 text-[11px] font-bold text-accent-text">
            主力动作
          </span>
        ) : (
          <span />
        )}
      </header>

      {pageLoading && (
        <div className="space-y-3 px-4 pt-1">
          <div className="h-32 animate-pulse rounded-2xl border border-line bg-elevated" />
          <div className="h-52 animate-pulse rounded-2xl border border-line bg-elevated" />
          <div className="h-44 animate-pulse rounded-2xl border border-line bg-elevated" />
        </div>
      )}

      {pageError && (
        <p className="px-4 py-8 text-center text-sm text-danger">动作加载失败或不存在。</p>
      )}

      {pageReady && (
        <div className="space-y-3 px-4 pt-0.5">
          {/* 顶部总览白卡：标题 + 精简标签 + 胶囊 Tab */}
          <section className="rounded-2xl border border-line bg-elevated p-4">
            <h1 className="font-display text-[22px] font-extrabold leading-snug tracking-tight text-ink">
              {pageTitle}
            </h1>
            {pageNameEn ? (
              <p className="mt-0.5 truncate text-[12px] text-soft">{pageNameEn}</p>
            ) : null}

            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              {pageGear ? (
                <span className="rounded-md bg-tint px-2.5 py-0.5 text-[11px] font-bold text-accent-text">
                  {pageGear}
                </span>
              ) : null}
              {pageMuscle ? (
                <span className="rounded-md border border-line bg-bg px-2.5 py-0.5 text-[11px] font-semibold text-muted">
                  {pageMuscle}
                </span>
              ) : null}
              {pageRoleLabel ? (
                <span className="rounded-md border border-line bg-bg px-2.5 py-0.5 text-[11px] font-semibold text-muted">
                  {pageRoleLabel}
                </span>
              ) : null}
              {pageSubRegion ? (
                <span className="rounded-md border border-line bg-bg px-2.5 py-0.5 text-[11px] font-semibold text-muted">
                  {pageSubRegion}
                </span>
              ) : null}
              {risks.map((r) => (
                <span
                  key={r}
                  className="rounded-md border border-[color-mix(in_srgb,var(--warn,#b45309)_30%,transparent)] bg-[color-mix(in_srgb,var(--warn,#b45309)_10%,transparent)] px-2 py-0.5 text-[11px] font-bold text-[var(--warn,#b45309)]"
                >
                  {r}
                </span>
              ))}
            </div>

            <div className="mt-3.5 grid grid-cols-3 rounded-xl bg-bg p-1">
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
                    className={`pressable rounded-lg py-1.5 text-[12.5px] font-bold transition-colors ${
                      active
                        ? "bg-elevated text-accent-text shadow-card"
                        : "text-muted"
                    }`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </section>

          {tab === "guide" && (
            <>
              {/* 1. 视频讲解（有声 teaching video，仅当存在时展示） */}
              {hasHighlight && (
                <section className="rounded-2xl border border-line bg-elevated p-4">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="grid h-6 w-6 place-items-center rounded-md bg-tint text-accent-text">
                        <Video size={14} strokeWidth={2.2} />
                      </span>
                      <h2 className="text-[14px] font-extrabold text-ink">视频讲解</h2>
                    </div>
                    <span className="rounded-md bg-tint px-2 py-0.5 text-[10.5px] font-bold text-accent-text">
                      有声讲解
                    </span>
                  </div>

                  <div className="mt-3 overflow-hidden rounded-xl bg-bg">
                    {!playingHighlight ? (
                      <button
                        type="button"
                        onClick={() => setPlayingHighlight(true)}
                        className="pressable relative block aspect-video w-full overflow-hidden text-left"
                      >
                        {highlightCover ? (
                          <img
                            src={highlightCover}
                            alt=""
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <div className="grid h-full w-full place-items-center bg-gradient-to-br from-tint via-bg to-bg">
                            <Video size={32} strokeWidth={1.5} className="text-soft" />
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
                          src={highlightUrl!}
                          poster={highlightCover || undefined}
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
                    )}
                  </div>
                </section>
              )}

              {/* 2. 动作示范（静音 LoopClip 或 起止帧切换；仅当有示范图/视频，或完全无媒体时兜底） */}
              {(demoMediaUrl || !hasHighlight) && (
                <section className="rounded-2xl border border-line bg-elevated p-4">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="grid h-6 w-6 place-items-center rounded-md bg-tint text-accent-text">
                        <Film size={14} strokeWidth={2.2} />
                      </span>
                      <h2 className="text-[14px] font-extrabold text-ink">动作示范</h2>
                    </div>
                    {demoMediaUrl && (
                      <span className="rounded-md border border-line bg-bg px-2 py-0.5 text-[10.5px] font-bold text-muted">
                        {hasDemoVideo ? "循环示范" : canFlip ? "起止对比" : "标准动作图"}
                      </span>
                    )}
                  </div>

                  <div className="mt-3">
                    {demoMediaUrl ? (
                      <div
                        className={demoBoxClass}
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
                            src={demoMediaUrl}
                            poster={startUrl || endUrl || undefined}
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
                            src={demoMediaUrl}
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
                                    ? "bg-accent text-accent-ink"
                                    : "text-white/80"
                                }`}
                              >
                                {pos === "start" ? "起始" : "顶峰"}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="flex aspect-[16/9] flex-col items-center justify-center gap-1.5 rounded-xl bg-gradient-to-br from-tint/60 via-bg to-bg text-center">
                        <Dumbbell size={26} strokeWidth={1.5} className="text-soft" />
                        <p className="text-[12px] font-medium text-muted">暂无动作示范</p>
                      </div>
                    )}
                  </div>
                </section>
              )}

              {/* 3. 动作要点（合并发力口诀 + 动作步骤并去重） */}
              <section className="rounded-2xl border border-line bg-elevated p-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="grid h-6 w-6 place-items-center rounded-md bg-tint text-accent-text">
                      <ListChecks size={14} strokeWidth={2.2} />
                    </span>
                    <h2 className="text-[14px] font-extrabold text-ink">动作要点</h2>
                  </div>
                  {instructionSteps.length > 0 && (
                    <span className="num rounded-md border border-line bg-bg px-2 py-0.5 text-[10.5px] font-bold text-muted">
                      {instructionSteps.length} 条要点
                    </span>
                  )}
                </div>

                {uniqueCues.length > 0 && (
                  <div className="mt-3 rounded-xl bg-tint px-3.5 py-2.5">
                    <p className="inline-flex items-center gap-1 text-[11px] font-extrabold text-accent-text">
                      <Sparkles size={12} />
                      发力口诀
                    </p>
                    <div className="mt-1 space-y-1">
                      {uniqueCues.map((cue, i) => (
                        <p key={i} className="text-[13px] font-semibold leading-relaxed text-ink">
                          {cue}
                        </p>
                      ))}
                    </div>
                  </div>
                )}

                {instructionSteps.length === 0 && uniqueCues.length === 0 ? (
                  <p className="mt-3 text-[13px] text-muted">暂无文字教案。</p>
                ) : instructionSteps.length > 0 ? (
                  <ol className="mt-3 space-y-2">
                    {instructionSteps.map((step, idx) => (
                      <li
                        key={idx}
                        className="flex items-start gap-2.5 rounded-xl bg-bg px-3.5 py-2.5"
                      >
                        <span className="num mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-accent text-[11px] font-extrabold text-accent-ink">
                          {idx + 1}
                        </span>
                        <p className="text-[13.5px] leading-relaxed text-ink">{step}</p>
                      </li>
                    ))}
                  </ol>
                ) : null}
              </section>

              {/* 4. 常见避坑 */}
              {displayMistakes.length > 0 && (
                <section className="rounded-2xl border border-line bg-elevated p-4">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="grid h-6 w-6 place-items-center rounded-md bg-[color-mix(in_srgb,var(--warn,#b45309)_14%,transparent)] text-[var(--warn,#b45309)]">
                        <AlertTriangle size={14} strokeWidth={2.2} />
                      </span>
                      <h2 className="text-[14px] font-extrabold text-ink">常见避坑</h2>
                    </div>
                    <span className="num rounded-md border border-line bg-bg px-2 py-0.5 text-[10.5px] font-bold text-muted">
                      {displayMistakes.length} 项
                    </span>
                  </div>
                  <ul className="mt-3 space-y-2">
                    {displayMistakes.map((item, idx) => (
                      <li
                        key={idx}
                        className="flex items-start gap-2.5 rounded-xl bg-bg px-3.5 py-2.5"
                      >
                        <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--warn,#b45309)]" />
                        <p className="text-[13.5px] leading-relaxed text-ink">{item}</p>
                      </li>
                    ))}
                  </ul>
                </section>
              )}

              {/* 5. 训练肌群图（高精度正反解剖图） */}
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
                  <div className="rounded-2xl border border-line bg-elevated px-3 py-3">
                    <p className="text-[11px] font-bold text-muted">累计练过</p>
                    <p className="num mt-0.5 text-[16px] font-extrabold text-ink">
                      {history.length} 场
                    </p>
                  </div>
                  <div className="rounded-2xl border border-line bg-elevated px-3 py-3">
                    <p className="text-[11px] font-bold text-muted">历史最佳</p>
                    <p className="num mt-0.5 text-[16px] font-extrabold text-ink">
                      {stat?.best_weight != null
                        ? `${formatDisplayWeight(stat.best_weight, weightUnit)} ${unitLabel}`
                        : "—"}
                    </p>
                  </div>
                  <div className="rounded-2xl border border-line bg-elevated px-3 py-3">
                    <p className="text-[11px] font-bold text-muted">估算 1RM</p>
                    <p className="num mt-0.5 text-[16px] font-extrabold text-accent-text">
                      {stat?.estimate_1rm != null
                        ? `${formatDisplayWeight(stat.estimate_1rm, weightUnit)} ${unitLabel}`
                        : "—"}
                    </p>
                  </div>
                </div>
              )}

              {histLoading ? (
                <p className="py-8 text-center text-sm text-muted">加载训练记录中…</p>
              ) : history.length === 0 ? (
                <div className="rounded-2xl border border-line bg-elevated px-4 py-8 text-center">
                  <p className="text-sm font-bold text-ink">暂无打卡记录</p>
                  <p className="mt-1 text-[12px] text-muted">
                    在今日训练完成并勾选组次后，历史明细会同步到这里。
                  </p>
                </div>
              ) : (
                <ul className="divide-y divide-line rounded-2xl border border-line bg-elevated px-4">
                  {history.map((p) => (
                    <li key={`${p.date}-${p.sessionId}`} className="py-3.5">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <span className="num text-[13px] font-extrabold text-ink">{p.date}</span>
                          <span className="ml-2 text-[11px] text-muted">
                            {p.split || "训练"} · {p.setsDone} 组
                          </span>
                        </div>
                        <span className="num text-[13px] font-extrabold text-accent-text">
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
                            className="num rounded-md border border-line bg-bg px-2 py-0.5 text-[11px] font-semibold text-ink"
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
                <div className="rounded-2xl bg-tint px-4 py-3">
                  <p className="text-[13.5px] font-extrabold leading-snug text-ink">{verdict.title}</p>
                  {verdict.sub && (
                    <p className="num mt-1 text-[11.5px] font-bold text-accent-text">{verdict.sub}</p>
                  )}
                </div>
              )}

              <div className="rounded-2xl border border-line bg-elevated px-3 pb-2 pt-3.5">
                <p className="px-1 text-[13px] font-extrabold text-ink">重量走势</p>
                {histLoading ? (
                  <p className="px-2 py-8 text-center text-sm text-muted">加载中…</p>
                ) : chartPoints.length > 0 ? (
                  <WeightTrendChart points={chartPoints} unit={weightUnit} />
                ) : (
                  <p className="px-2 py-8 text-center text-[12.5px] text-muted">
                    暂无有效重量记录，完成带重量的打卡后即可生成曲线。
                  </p>
                )}
              </div>

              {advice && (
                <div className="rounded-2xl border border-line bg-elevated px-4 py-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[13px] font-extrabold text-ink">下次训练建议</p>
                    <span className="rounded border border-dashed border-line px-1.5 py-0.5 text-[10px] font-bold text-muted">
                      规则建议
                    </span>
                  </div>
                  <p className="num mt-1.5 text-[14.5px] font-extrabold text-accent-text">{advice.target}</p>
                  <p className="mt-1 text-[12px] leading-relaxed text-muted">{advice.reason}</p>
                </div>
              )}
            </section>
          )}

          {showAddCta ? (
            <div className="fixed bottom-0 left-0 right-0 z-30 mx-auto max-w-md border-t border-line bg-bg/95 px-4 pb-[max(12px,env(safe-area-inset-bottom))] pt-3 backdrop-blur-sm">
              {addMsg ? (
                <p className="mb-2 text-center text-[12px] font-bold text-ok">
                  {addMsg}{" "}
                  <Link to="/" className="underline">
                    去今日
                  </Link>
                </p>
              ) : null}
              {addErr ? (
                <p className="mb-2 text-center text-[12px] font-bold text-danger">{addErr}</p>
              ) : null}
              <button
                type="button"
                disabled={adding}
                onClick={() => void addToToday()}
                className="pressable w-full rounded-xl bg-accent py-3 text-sm font-extrabold text-accent-ink disabled:opacity-60"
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
