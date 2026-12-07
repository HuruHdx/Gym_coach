import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { LoopClip } from "../components/LoopClip";
import { MuscleFocusDiagram } from "../components/MuscleFocusDiagram";
import { WeightTrendChart } from "../components/dashboard/WeightTrendChart";
import {
  buildAdvice,
  buildVerdict,
  exerciseHistory,
  fmtWeight,
  type HistPoint,
} from "../components/training/exerciseHistory";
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

function isVideo(url: string) {
  return /\.(mp4|webm|mov)(\?|$)/i.test(url);
}

export function ExerciseDetailPage() {
  const { id: raw = "" } = useParams();
  const id = decodeURIComponent(raw);
  const navigate = useNavigate();
  const location = useLocation();
  const qc = useQueryClient();
  const [frame, setFrame] = useState<"start" | "end">("start");
  const [tab, setTab] = useState<"guide" | "history" | "chart">("guide");
  const [adding, setAdding] = useState(false);
  const [addMsg, setAddMsg] = useState("");
  const [addErr, setAddErr] = useState("");
  const [highlightOpen, setHighlightOpen] = useState(false);
  const [topAspect, setTopAspect] = useState<number | null>(null);
  const [highlightAspect, setHighlightAspect] = useState<number | null>(null);
  const planExercise = (
    location.state as {
      planExercise?: {
        exercise_name?: string | null;
        demo_url?: string | null;
        demo_cover_url?: string | null;
        highlight_url?: string | null;
        highlight_cover_url?: string | null;
        cues_zh?: string[];
        common_mistakes_zh?: string[];
      };
    } | null
  )?.planExercise;
  const showAddCta =
    Boolean((location.state as { fromCatalog?: boolean } | null)?.fromCatalog) ||
    new URLSearchParams(location.search).get("from") === "catalog";

  const { data, isLoading, isError } = useQuery({
    queryKey: ["catalog-exercise", id],
    queryFn: () => api<CatalogDetail>(`/api/exercises/${encodeURIComponent(id)}`),
    enabled: Boolean(id),
  });

  const exerciseName = data?.name_zh || "";
  const needStats = Boolean(exerciseName) && tab !== "guide";
  const { data: sessions = [], isLoading: histLoading } = useQuery({
    queryKey: ["training-sessions"],
    queryFn: () => api<TrainingSession[]>("/api/training/sessions?limit=50"),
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
  const displayCues = planExercise?.cues_zh?.length ? planExercise.cues_zh : data?.cues_zh ?? [];
  const displayMistakes = planExercise?.common_mistakes_zh?.length
    ? planExercise.common_mistakes_zh
    : data?.common_mistakes_zh ?? [];
  // 顶框：demo 优先 > 起止帧 > 无图时再用教学视频兜底（不与 demo 叠放）
  const topIsDemo = Boolean(demoUrl && isVideo(demoUrl));
  const topIsHighlightFallback = Boolean(
    !demoUrl && !startUrl && !endUrl && highlightUrl && isVideo(highlightUrl),
  );
  const canFlip = Boolean(startUrl && endUrl && !demoUrl && !topIsHighlightFallback);

  useEffect(() => {
    setTopAspect(null);
    setHighlightAspect(null);
  }, [id, demoUrl, highlightUrl]);

  const topIsPortrait = topAspect !== null && topAspect < 0.92;
  const topIsLandscape = topAspect !== null && topAspect >= 1.25;
  const topBoxClass = topIsPortrait
    ? "relative mx-auto aspect-[3/4] max-h-[60vh] w-full max-w-[320px] overflow-hidden bg-bg"
    : topIsLandscape
      ? "relative aspect-video w-full overflow-hidden bg-bg"
      : "relative aspect-square w-full overflow-hidden bg-bg";

  const highlightIsPortrait = highlightAspect !== null && highlightAspect < 0.92;

  useEffect(() => {
    if (!canFlip) return;
    const timer = window.setInterval(() => {
      setFrame((prev) => (prev === "start" ? "end" : "start"));
    }, 1200);
    return () => window.clearInterval(timer);
  }, [canFlip, id]);

  useEffect(() => {
    setFrame("start");
    setTab("guide");
    setAddMsg("");
    setAddErr("");
    setHighlightOpen(false);
  }, [id]);

  const mediaUrl =
    demoUrl ||
    (frame === "end" ? endUrl : startUrl) ||
    startUrl ||
    endUrl ||
    (topIsHighlightFallback ? highlightUrl : null);
  const tags = [
    data?.muscle,
    data?.sub_region,
    data?.movement_pattern,
    data?.gear,
    data?.modality,
  ].filter(Boolean) as string[];

  const risks = Object.entries(data?.joint_stress || {})
    .filter(([, level]) => level && level !== "low")
    .map(([joint, level]) => `${JOINT_LABELS[joint] || joint} ${LEVEL_LABELS[level] || level}`);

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
      className={`flex min-h-full flex-col pt-3 ${
        showAddCta ? "pb-[calc(88px+env(safe-area-inset-bottom))]" : "pb-6"
      }`}
    >
      <div className="px-4">
        <button
          type="button"
          onClick={goBack}
          className="pressable -ml-1 mb-2 inline-flex h-9 w-fit items-center gap-1 rounded-lg px-1 text-[13px] font-bold text-ink"
          aria-label="返回"
        >
          <ArrowLeft size={18} strokeWidth={2.25} />
          返回
        </button>
      </div>

      {isLoading && <p className="px-4 text-sm text-muted">加载中…</p>}
      {isError && <p className="px-4 text-sm text-danger">动作加载失败或不存在。</p>}

      {data && (
        <>
          <div className="mx-4 overflow-hidden rounded-2xl border border-line bg-elevated">
            <div className={topBoxClass}>
              {(startUrl || endUrl || (mediaUrl && !isVideo(mediaUrl))) ? (
                <img
                  src={(startUrl || endUrl || mediaUrl)!}
                  alt=""
                  aria-hidden
                  className="pointer-events-none absolute inset-0 h-full w-full scale-110 object-cover opacity-40 blur-2xl"
                />
              ) : null}
              {mediaUrl ? (
                topIsDemo ? (
                  <LoopClip
                    src={mediaUrl}
                    poster={startUrl || endUrl || undefined}
                    onAspectRatio={setTopAspect}
                    className="relative z-10 h-full w-full object-contain"
                  />
                ) : isVideo(mediaUrl) ? (
                  <video
                    src={mediaUrl}
                    poster={startUrl || endUrl || undefined}
                    className="relative z-10 h-full w-full object-contain"
                    controls
                    playsInline
                    preload="metadata"
                    onLoadedMetadata={(e) => {
                      const el = e.currentTarget;
                      if (el.videoWidth > 0 && el.videoHeight > 0) {
                        setTopAspect(el.videoWidth / el.videoHeight);
                      }
                    }}
                  />
                ) : (
                  <img
                    key={mediaUrl}
                    src={mediaUrl}
                    alt=""
                    className="relative z-10 h-full w-full object-contain transition-opacity duration-300"
                  />
                )
              ) : (
                <div className="grid h-full place-items-center px-6 text-center text-sm text-muted">
                  暂无动作图
                  <span className="mt-1 text-[11px]">后台补起始/结束图后这里会显示</span>
                </div>
              )}
              {canFlip ? (
                <span className="absolute bottom-2 right-2 z-20 rounded bg-ink/80 px-1.5 py-0.5 text-[10px] font-bold text-accent">
                  {frame === "start" ? "起始" : "结束"}
                </span>
              ) : null}
              {topIsDemo ? (
                <span className="absolute bottom-2 right-2 z-20 rounded bg-ink/80 px-1.5 py-0.5 text-[10px] font-bold text-accent">
                  动图
                </span>
              ) : null}
              {topIsHighlightFallback ? (
                <span className="absolute bottom-2 right-2 z-20 rounded bg-ink/80 px-1.5 py-0.5 text-[10px] font-bold text-accent">
                  教学
                </span>
              ) : null}
            </div>
          </div>

          <div className="mt-4 px-4">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <h1 className="font-display text-[26px] font-bold tracking-tight">{data.name_zh}</h1>
                {data.name_en ? <p className="mt-1 text-sm text-muted">{data.name_en}</p> : null}
              </div>
              {data.coach_core ? (
                <span className="shrink-0 rounded bg-ink px-1.5 py-0.5 text-[10px] font-extrabold text-accent">
                  主力
                </span>
              ) : null}
            </div>

            {tags.length > 0 ? (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-md border border-line bg-elevated px-2 py-1 text-[11px] font-bold text-muted"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            ) : null}

            {risks.length > 0 ? (
              <p className="mt-2 text-[12px] text-muted">关节注意：{risks.join(" · ")}</p>
            ) : null}
          </div>

          <div className="mt-4 px-4">
            <div className="grid grid-cols-3 rounded-xl border border-line bg-elevated p-1">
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
                    className={`rounded-lg py-1.5 text-[12.5px] font-extrabold transition-colors ${
                      active ? "bg-accent text-accent-ink" : "text-muted"
                    }`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>

          {tab === "guide" && (
            <>
              <div className="mt-4 px-4">
                <MuscleFocusDiagram
                  primary={data.muscle}
                  secondary={data.secondary_muscles_zh || []}
                  subRegion={data.sub_region}
                />
              </div>

              {highlightUrl && isVideo(highlightUrl) && !topIsHighlightFallback ? (
                <section className="mt-5 px-4">
                  <button
                    type="button"
                    className="pressable flex w-full items-center justify-between gap-3 rounded-xl border border-line bg-elevated px-3.5 py-3 text-left"
                    onClick={() => setHighlightOpen((v) => !v)}
                    aria-expanded={highlightOpen}
                  >
                    <span className="text-[13px] font-extrabold text-ink">
                      ▶ 完整教学讲解视频（有声）
                    </span>
                    <span className="shrink-0 text-[11px] font-bold text-muted">
                      {highlightOpen ? "收起" : "展开"}
                    </span>
                  </button>
                  {highlightOpen ? (
                    <div className="mt-2 overflow-hidden rounded-xl border border-line bg-bg">
                      <div
                        className={
                          highlightIsPortrait
                            ? "relative mx-auto aspect-[3/4] max-h-[60vh] w-full max-w-[320px] overflow-hidden bg-bg"
                            : "relative aspect-video w-full overflow-hidden bg-bg"
                        }
                      >
                        <video
                          src={highlightUrl}
                          poster={planExercise?.highlight_cover_url || startUrl || endUrl || undefined}
                          className="h-full w-full object-contain"
                          controls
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
                    </div>
                  ) : null}
                </section>
              ) : null}

              <section className="mt-5 px-4">
                <h2 className="text-[13px] font-extrabold">动作要领</h2>
                {data.instructions_zh.length === 0 ? (
                  <p className="mt-2 text-sm text-muted">暂无教案。</p>
                ) : (
                  <ol className="mt-2 space-y-2">
                    {data.instructions_zh.map((step, idx) => (
                      <li
                        key={idx}
                        className="flex gap-2.5 rounded-xl border border-line bg-elevated px-3 py-2.5"
                      >
                        <span className="font-num shrink-0 text-[12px] font-extrabold text-accent-text">
                          {idx + 1}
                        </span>
                        <p className="text-sm leading-relaxed">{step}</p>
                      </li>
                    ))}
                  </ol>
                )}
              </section>

              {displayCues.length > 0 ? (
                <section className="mt-5 px-4">
                  <h2 className="text-[13px] font-extrabold">发力提示</h2>
                  <ul className="mt-2 space-y-1.5">
                    {displayCues.map((cue) => (
                      <li key={cue} className="text-sm text-ink">
                        · {cue}
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}

              {displayMistakes.length > 0 ? (
                <section className="mt-5 px-4">
                  <h2 className="text-[13px] font-extrabold">常见错误</h2>
                  <ul className="mt-2 space-y-1.5">
                    {displayMistakes.map((item) => (
                      <li key={item} className="text-sm text-ink">
                        · {item}
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}

              {data.aliases.length > 0 ? (
                <section className="mt-5 px-4">
                  <h2 className="text-[13px] font-extrabold">别名</h2>
                  <p className="mt-2 text-sm text-muted">{data.aliases.join("、")}</p>
                </section>
              ) : null}
            </>
          )}

          {tab === "history" && (
            <section className="mt-4 px-4">
              {(stat || history.length > 0) && (
                <div className="mb-3 grid grid-cols-3 gap-2">
                  <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
                    <p className="text-[10.5px] font-bold text-muted">累计练过</p>
                    <p className="font-num mt-0.5 text-[15px] font-extrabold text-ink">
                      {history.length} 场
                    </p>
                  </div>
                  <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
                    <p className="text-[10.5px] font-bold text-muted">历史最佳</p>
                    <p className="font-num mt-0.5 text-[15px] font-extrabold text-ink">
                      {stat?.best_weight != null ? `${stat.best_weight} kg` : "—"}
                    </p>
                  </div>
                  <div className="rounded-xl border border-line bg-elevated px-3 py-2.5">
                    <p className="text-[10.5px] font-bold text-muted">估算 1RM</p>
                    <p className="font-num mt-0.5 text-[15px] font-extrabold text-accent-text">
                      {stat?.estimate_1rm != null ? `${stat.estimate_1rm} kg` : "—"}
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
                <ul className="divide-y divide-line rounded-2xl border border-line bg-elevated px-3.5">
                  {history.map((p) => (
                    <li key={`${p.date}-${p.sessionId}`} className="py-3">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <span className="font-num text-[13px] font-extrabold text-ink">{p.date}</span>
                          <span className="ml-2 text-[11px] text-muted">
                            {p.split || "训练"} · {p.setsDone} 组
                          </span>
                        </div>
                        <span className="font-num text-[13px] font-extrabold text-accent-text">
                          {fmtWeight(p.weight)}
                          {p.reps != null ? ` × ${p.reps}` : ""}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {p.sets.map((s, idx) => (
                          <span
                            key={idx}
                            className="font-num rounded-md border border-line bg-bg px-2 py-0.5 text-[11px] font-semibold text-ink"
                          >
                            {fmtWeight(s.weight)}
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
            <section className="mt-4 space-y-3 px-4">
              {verdict && (
                <div className="rounded-2xl bg-tint px-4 py-3">
                  <p className="text-[13.5px] font-extrabold leading-snug text-ink">{verdict.title}</p>
                  {verdict.sub && (
                    <p className="font-num mt-1 text-[11.5px] font-bold text-accent-text">{verdict.sub}</p>
                  )}
                </div>
              )}

              <div className="rounded-2xl border border-line bg-elevated px-2 pb-2 pt-3">
                <p className="px-2 text-[12.5px] font-extrabold text-ink">重量走势</p>
                {histLoading ? (
                  <p className="px-2 py-8 text-center text-sm text-muted">加载中…</p>
                ) : chartPoints.length > 0 ? (
                  <WeightTrendChart points={chartPoints} />
                ) : (
                  <p className="px-2 py-8 text-center text-[12.5px] text-muted">
                    暂无有效重量记录，完成带重量的打卡后即可生成曲线。
                  </p>
                )}
              </div>

              {advice && (
                <div className="rounded-2xl border border-line bg-elevated px-4 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[12.5px] font-extrabold text-ink">下次训练建议</p>
                    <span className="rounded border border-dashed border-line px-1.5 py-0.5 text-[9.5px] font-bold text-muted">
                      规则建议
                    </span>
                  </div>
                  <p className="font-num mt-1.5 text-[14px] font-extrabold text-accent-text">{advice.target}</p>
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
          ) : (
            <p className="mt-6 px-4 pb-2 text-center text-[11px] text-muted">
              从计划 / 今日进入时仅浏览要领，不提供「加入今日」
            </p>
          )}
        </>
      )}
    </div>
  );
}
