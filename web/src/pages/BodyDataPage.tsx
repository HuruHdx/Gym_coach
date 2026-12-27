import { useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { Sparkles, Trash2 } from "lucide-react";
import { BackButton } from "../components/BackButton";
import { api } from "../lib/api";
import { BodySilhouette } from "../components/BodySilhouette";
import {
  CIRCUMFERENCE_GROUPS,
  KEY_LABELS,
  apiToUserBodyMetrics,
  estimateNavyBodyFat,
  isBodyMetricsMigrated,
  loadBodyMetrics,
  markBodyMetricsMigrated,
  updateTargetWeight,
  type BodyMetricsApiResponse,
  type CircumferenceGroup,
  type CircumferenceKey,
  type UserBodyMetrics,
} from "../lib/bodyMetricsStore";
import { daysSince, type AuthUser } from "../lib/profileView";
import {
  formatDisplayWeight,
  usePreferencesStore,
  weightUnitLabel,
} from "../store/preferences";
import { feedbackError, toast } from "../feedback";
import type { Profile } from "../types";

type WeightPoint = { weight_kg: number; recorded_at: string };
type BodyTab = "data" | "charts" | "records";

const PILL_SPRING = { type: "spring" as const, stiffness: 420, damping: 34 };

type Props = {
  profile: Profile;
  onUpdated: () => void;
};

export function BodyDataPage({ profile, onUpdated }: Props) {
  const qc = useQueryClient();
  const { weightUnit, setWeightUnit } = usePreferencesStore();
  const unitLabel = weightUnitLabel(weightUnit);

  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<AuthUser>("/api/auth/me"),
  });
  const { data: weightHistory = [] } = useQuery({
    queryKey: ["weight-history", me?.id, "body-page"],
    queryFn: () => api<WeightPoint[]>("/api/profile/weight-history?limit=30"),
    enabled: Boolean(me?.id),
  });

  const [tab, setTab] = useState<BodyTab>("data");

  const { data: bodyMetricsRes } = useQuery({
    queryKey: ["body-metrics", me?.id],
    enabled: Boolean(me?.id),
    queryFn: async () => {
      const res = await api<BodyMetricsApiResponse>("/api/profile/body-metrics?limit=60");
      // 老 localStorage 数据零丢失静默迁移（仅当后端尚空且本地未迁移）
      if (
        me?.id != null &&
        res.items.length === 0 &&
        res.target_weight_kg == null &&
        !isBodyMetricsMigrated(me.id)
      ) {
        const legacy = loadBodyMetrics(me.id);
        const hasLegacy =
          legacy.targetWeightKg != null ||
          legacy.bodyFatPct != null ||
          legacy.entries.length > 0;
        if (hasLegacy) {
          try {
            const imported = await api<BodyMetricsApiResponse>("/api/profile/body-metrics/import", {
              method: "POST",
              body: JSON.stringify({
                target_weight_kg: legacy.targetWeightKg,
                body_fat_pct: legacy.bodyFatPct,
                body_fat_estimated: legacy.bodyFatEstimated,
                entries: legacy.entries.slice(0, 200).map((e) => ({
                  key: e.key,
                  value: e.value,
                  recorded_at: e.recorded_at,
                })),
              }),
            });
            markBodyMetricsMigrated(me.id);
            void qc.invalidateQueries({ queryKey: ["profile"] });
            return imported;
          } catch {
            return res;
          }
        }
        markBodyMetricsMigrated(me.id);
      }
      return res;
    },
  });

  const metrics: UserBodyMetrics = useMemo(() => {
    if (bodyMetricsRes) {
      return apiToUserBodyMetrics(bodyMetricsRes);
    }
    const local = loadBodyMetrics(me?.id);
    return {
      ...local,
      targetWeightKg: profile.target_weight_kg ?? local.targetWeightKg,
    };
  }, [bodyMetricsRes, me?.id, profile.target_weight_kg]);

  // 弹窗状态
  const [weightModalOpen, setWeightModalOpen] = useState(false);
  const [weightInput, setWeightInput] = useState("");
  const [savingWeight, setSavingWeight] = useState(false);
  const [savingMetrics, setSavingMetrics] = useState(false);

  const [targetModalOpen, setTargetModalOpen] = useState(false);
  const [targetInput, setTargetInput] = useState("");

  const [fatModalOpen, setFatModalOpen] = useState(false);
  const [fatInput, setFatInput] = useState("");

  const [activeGroup, setActiveGroup] = useState<CircumferenceGroup | null>(null);
  const [groupDraft, setGroupDraft] = useState<Record<string, string>>({});

  // 图表 Tab 选中的围度
  const [chartMeasure, setChartMeasure] = useState<CircumferenceKey>("waist");

  const nutrition = profile.nutrition ?? null;

  const weightDelta = useMemo(() => {
    if (weightHistory.length < 2) return null;
    const last = weightHistory[weightHistory.length - 1].weight_kg;
    const prev = weightHistory[weightHistory.length - 2].weight_kg;
    return Math.round((last - prev) * 10) / 10;
  }, [weightHistory]);

  const lastWeightDays = useMemo(() => {
    if (!weightHistory.length) return null;
    return daysSince(weightHistory[weightHistory.length - 1].recorded_at);
  }, [weightHistory]);

  function openWeightModal() {
    const cur = profile.weight_kg;
    setWeightInput(cur != null ? formatDisplayWeight(cur, weightUnit) : "");
    setWeightModalOpen(true);
  }

  async function saveWeight() {
    const num = Number(weightInput);
    if (!Number.isFinite(num) || num <= 0) {
      toast.err("请输入有效体重");
      return;
    }
    const kg = weightUnit === "jin" ? Math.round((num / 2) * 10) / 10 : Math.round(num * 10) / 10;
    if (kg <= 30 || kg >= 300) {
      toast.err(weightUnit === "jin" ? "体重范围需在 61～599 斤之间" : "体重范围需在 30.1～299.9 kg 之间");
      return;
    }
    setSavingWeight(true);
    try {
      await api("/api/profile", {
        method: "PATCH",
        body: JSON.stringify({ weight_kg: kg }),
      });
      await qc.invalidateQueries({ queryKey: ["weight-history"] });
      onUpdated();
      setWeightModalOpen(false);
      toast.ok("体重已记录");
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingWeight(false);
    }
  }

  function openTargetModal() {
    const cur = metrics.targetWeightKg;
    setTargetInput(cur != null ? formatDisplayWeight(cur, weightUnit) : "");
    setTargetModalOpen(true);
  }

  async function saveTarget() {
    if (savingMetrics) return;
    if (!me?.id) {
      toast.info("用户信息加载中，请稍候再试");
      return;
    }
    let kg: number | null = null;
    if (targetInput.trim()) {
      const num = Number(targetInput);
      if (!Number.isFinite(num) || num <= 0) {
        toast.err("请输入有效目标体重");
        return;
      }
      kg = weightUnit === "jin" ? Math.round((num / 2) * 10) / 10 : Math.round(num * 10) / 10;
      if (kg <= 30 || kg >= 300) {
        toast.err(weightUnit === "jin" ? "目标体重需在 61～599 斤之间" : "目标体重需在 30.1～299.9 kg 之间");
        return;
      }
    }
    setSavingMetrics(true);
    try {
      await api("/api/profile", {
        method: "PATCH",
        body: JSON.stringify({ target_weight_kg: kg }),
      });
      updateTargetWeight(me.id, kg);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["profile"] }),
        qc.invalidateQueries({ queryKey: ["body-metrics"] }),
      ]);
      onUpdated();
      setTargetModalOpen(false);
      toast.ok(kg == null ? "已清除目标体重" : "目标体重已更新");
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingMetrics(false);
    }
  }

  function openFatModal() {
    setFatInput(metrics.bodyFatPct != null ? String(metrics.bodyFatPct) : "");
    setFatModalOpen(true);
  }

  async function saveFat() {
    if (savingMetrics) return;
    if (!me?.id) {
      toast.info("用户信息加载中，请稍候再试");
      return;
    }
    if (!fatInput.trim()) {
      toast.info("如需删除旧体脂记录，可在「记录」页删除");
      setFatModalOpen(false);
      return;
    }
    const num = Number(fatInput);
    if (!Number.isFinite(num) || num < 3 || num > 69) {
      toast.err("体脂率范围需在 3%～69% 之间");
      return;
    }
    setSavingMetrics(true);
    try {
      await api("/api/profile/body-metrics", {
        method: "POST",
        body: JSON.stringify({
          body_fat_pct: Math.round(num * 10) / 10,
          body_fat_source: "manual",
          measurements: {},
        }),
      });
      await qc.invalidateQueries({ queryKey: ["body-metrics"] });
      setFatModalOpen(false);
      toast.ok("体脂率已记录");
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingMetrics(false);
    }
  }

  async function handleEstimateBodyFat() {
    if (savingMetrics) return;
    const res = estimateNavyBodyFat({
      gender: profile.gender,
      heightCm: profile.height_cm,
      neckCm: metrics.latest.neck,
      waistCm: metrics.latest.waist,
      hipCm: metrics.latest.hip,
    });
    if (!res.ok) {
      toast.err(`估算体脂需先填写：${res.missing}`);
      return;
    }
    setSavingMetrics(true);
    try {
      await api("/api/profile/body-metrics", {
        method: "POST",
        body: JSON.stringify({
          body_fat_pct: res.value,
          body_fat_source: "navy",
          measurements: {},
        }),
      });
      await qc.invalidateQueries({ queryKey: ["body-metrics"] });
      setFatInput(String(res.value));
      setFatModalOpen(false);
      toast.ok(`已按围度估算体脂约 ${res.value}%`);
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingMetrics(false);
    }
  }

  function openGroupModal(group: CircumferenceGroup) {
    const init: Record<string, string> = {};
    for (const k of group.keys) {
      init[k] = metrics.latest[k] != null ? String(metrics.latest[k]) : "";
    }
    setGroupDraft(init);
    setActiveGroup(group);
  }

  async function saveGroup() {
    if (!activeGroup || savingMetrics) return;
    const payload: Partial<Record<CircumferenceKey, number>> = {};
    let hasValid = false;
    for (const k of activeGroup.keys) {
      const raw = (groupDraft[k] || "").trim();
      if (!raw) continue;
      const num = Number(raw);
      if (!Number.isFinite(num) || num <= 0 || num > 300) {
        toast.err(`${KEY_LABELS[k]}请输入有效厘米数`);
        return;
      }
      payload[k] = num;
      hasValid = true;
    }
    if (!hasValid) {
      toast.err("请至少填写一项围度");
      return;
    }
    setSavingMetrics(true);
    try {
      await api("/api/profile/body-metrics", {
        method: "POST",
        body: JSON.stringify({ measurements: payload }),
      });
      await qc.invalidateQueries({ queryKey: ["body-metrics"] });
      setActiveGroup(null);
      toast.ok(`${activeGroup.label}已记录`);
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingMetrics(false);
    }
  }

  async function handleDeleteEntry(measurementId?: number) {
    if (!measurementId || savingMetrics) return;
    setSavingMetrics(true);
    try {
      await api(`/api/profile/body-metrics/${measurementId}`, { method: "DELETE" });
      await qc.invalidateQueries({ queryKey: ["body-metrics"] });
      toast.ok("记录已删除");
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setSavingMetrics(false);
    }
  }

  const measureSeries = useMemo(() => {
    return metrics.entries
      .filter((e) => e.key === chartMeasure)
      .slice(0, 20)
      .reverse()
      .map((e) => ({ value: e.value, recorded_at: e.recorded_at }));
  }, [metrics.entries, chartMeasure]);

  return (
    <div className="flex min-h-full flex-col px-4 pb-[max(28px,env(safe-area-inset-bottom))]">
      {/* 吸顶顶栏 */}
      <header className="sticky top-0 z-20 -mx-4 flex items-center justify-between gap-2 bg-[var(--bg-canvas)] px-4 pb-2.5 pt-3">
        <div className="flex items-center gap-2">
          <BackButton variant="glass" to="/me" />
          <h1 className="font-display text-lg font-bold tracking-tight">身体数据</h1>
        </div>

        {/* 公斤 / 斤 切换 */}
        <div className="smoked-glass flex rounded-full p-[3px]">
          {(["kg", "jin"] as const).map((u) => {
            const on = weightUnit === u;
            return (
              <button
                key={u}
                type="button"
                onClick={() => setWeightUnit(u)}
                className={`pressable relative rounded-full px-2.5 py-1 text-[11.5px] font-bold ${
                  on ? "text-ink" : "text-muted"
                }`}
              >
                {on ? (
                  <motion.span
                    layoutId="body-unit-pill"
                    className="smoked-glass absolute inset-0 rounded-full"
                    transition={PILL_SPRING}
                  />
                ) : null}
                <span className="relative z-10">{u === "kg" ? "公斤" : "斤"}</span>
              </button>
            );
          })}
        </div>
      </header>

      {/* 三段 Tab */}
      <div className="smoked-glass mt-3.5 grid grid-cols-3 rounded-full p-[3px]">
        {(
          [
            { id: "data", label: "数据" },
            { id: "charts", label: "图表" },
            { id: "records", label: "记录" },
          ] as const
        ).map((item) => {
          const on = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              className={`pressable relative rounded-full py-1.5 text-[12px] font-bold ${
                on ? "text-ink" : "text-muted"
              }`}
            >
              {on ? (
                <motion.span
                  layoutId="body-tab-pill"
                  className="smoked-glass absolute inset-0 rounded-full"
                  transition={PILL_SPRING}
                />
              ) : null}
              <span className="relative z-10">{item.label}</span>
            </button>
          );
        })}
      </div>

      {/* 顶部三指标卡片 */}
      <div className="mt-3.5 grid grid-cols-3 gap-2">
        <button
          type="button"
          onClick={openWeightModal}
          className="hero-glass pressable rounded-xl px-3 py-2.5 text-left"
        >
          <p className="text-[11px] font-semibold text-muted">当前体重</p>
          <p className="num font-num mt-1.5 text-lg font-bold leading-none text-accent-text">
            {formatDisplayWeight(profile.weight_kg, weightUnit)}
            <small className="ml-1 text-[10.5px] font-medium text-muted">{unitLabel}</small>
          </p>
          <p className="mt-1.5 truncate text-[10px] text-muted">
            {weightDelta != null && weightDelta !== 0
              ? `较上次 ${weightDelta > 0 ? "+" : ""}${formatDisplayWeight(weightDelta, weightUnit)}`
              : lastWeightDays != null
                ? `${lastWeightDays === 0 ? "今天" : `${lastWeightDays}天前`}更新`
                : "点此记录"}
          </p>
        </button>

        <button
          type="button"
          onClick={openTargetModal}
          className="hero-glass pressable rounded-xl px-3 py-2.5 text-left"
        >
          <p className="text-[11px] font-semibold text-muted">目标体重</p>
          <p className="num font-num mt-1.5 text-lg font-bold leading-none text-ink">
            {formatDisplayWeight(metrics.targetWeightKg, weightUnit)}
            <small className="ml-1 text-[10.5px] font-medium text-muted">{unitLabel}</small>
          </p>
          <p className="mt-1.5 truncate text-[10px] text-muted">
            {metrics.targetWeightKg != null && profile.weight_kg != null
              ? `还差 ${formatDisplayWeight(
                  Math.abs(profile.weight_kg - metrics.targetWeightKg),
                  weightUnit,
                )} ${unitLabel}`
              : "点击设定"}
          </p>
        </button>

        <button
          type="button"
          onClick={openFatModal}
          className="hero-glass pressable rounded-xl px-3 py-2.5 text-left"
        >
          <p className="text-[11px] font-semibold text-muted">体脂率</p>
          <p className="num font-num mt-1.5 text-lg font-bold leading-none text-ink">
            {metrics.bodyFatPct != null ? metrics.bodyFatPct.toFixed(1) : "—"}
            <small className="ml-0.5 text-[10.5px] font-medium text-muted">%</small>
          </p>
          <p className="mt-1.5 truncate text-[10px] text-muted">
            {metrics.bodyFatPct != null
              ? metrics.bodyFatEstimated
                ? "围度估算"
                : "手动记录"
              : "记录 / 估算"}
          </p>
        </button>
      </div>

      {/* Tab 1: 人体围度 + 热量参考 */}
      {tab === "data" && (
        <>
          <section className="hero-glass mt-3.5 rounded-xl px-3 py-3">
            <div className="flex items-center justify-between px-1">
              <p className="text-[11px] font-bold text-muted">身体围度（cm）</p>
              <p className="text-[10.5px] text-muted">点击部位记录</p>
            </div>
            <BodySilhouette
              gender={profile.gender}
              latest={metrics.latest}
              onSelectGroup={openGroupModal}
            />
          </section>

          {/* 每日热量与蛋白参考 */}
          <section className="smoked-glass mt-3.5 rounded-xl p-3.5">
            <div className="flex items-center justify-between gap-2">
              <p className="text-[11px] font-bold text-muted">每日热量与营养参考</p>
              <span className="rounded-md bg-tint px-2 py-0.5 text-[10.5px] font-bold text-accent-text">
                {profile.goal}
              </span>
            </div>

            {nutrition ? (
              <>
                <div className="mt-2 flex items-baseline justify-between gap-2">
                  <p className="num text-2xl font-bold leading-none text-ink">
                    {nutrition.target_kcal}
                    <small className="ml-1 text-[12px] font-medium text-muted">kcal / 天</small>
                  </p>
                  <p className="num text-[11px] text-muted">
                    总消耗约 {nutrition.tdee} kcal
                  </p>
                </div>
                <div className="mt-3 grid grid-cols-3 gap-2">
                  <div className="rounded-lg bg-bg/75 px-2.5 py-2">
                    <p className="text-[10.5px] text-muted">蛋白质</p>
                    <p className="num font-num mt-0.5 text-sm font-bold text-ink">{nutrition.protein_g} g</p>
                  </div>
                  <div className="rounded-lg bg-bg/75 px-2.5 py-2">
                    <p className="text-[10.5px] text-muted">碳水</p>
                    <p className="num font-num mt-0.5 text-sm font-bold text-ink">{nutrition.carbs_g} g</p>
                  </div>
                  <div className="rounded-lg bg-bg/75 px-2.5 py-2">
                    <p className="text-[10.5px] text-muted">脂肪</p>
                    <p className="num font-num mt-0.5 text-sm font-bold text-ink">{nutrition.fat_g} g</p>
                  </div>
                </div>
                <p className="mt-2 text-[10.5px] text-muted">
                  按基础信息与「{nutrition.activity_label}」估算，供日常饮食参考。
                </p>
              </>
            ) : (
              <div className="mt-2 flex items-center justify-between gap-3">
                <p className="text-[12px] text-muted">
                  补全身高、性别与出生日期后，自动估算每日建议热量与蛋白。
                </p>
                <Link
                  to="/me/settings"
                  className="shrink-0 text-[12px] font-bold text-accent-text"
                >
                  去补全 ›
                </Link>
              </div>
            )}
          </section>
        </>
      )}

      {/* Tab 2: 图表 */}
      {tab === "charts" && (
        <div className="mt-3.5 space-y-3.5">
          <section className="smoked-glass rounded-xl p-3.5">
            <div className="flex items-center justify-between">
              <p className="text-[12px] font-bold text-ink">体重趋势（{unitLabel}）</p>
              <span className="text-[11px] text-muted">近 {weightHistory.length} 次</span>
            </div>
            {weightHistory.length ? (
              <TrendChart
                points={weightHistory.map((p) => ({
                  value:
                    weightUnit === "jin"
                      ? Math.round(p.weight_kg * 20) / 10
                      : Math.round(p.weight_kg * 10) / 10,
                  recorded_at: p.recorded_at,
                }))}
                unit={unitLabel}
              />
            ) : (
              <p className="py-6 text-center text-[12px] text-muted">暂无体重记录</p>
            )}
          </section>

          <section className="smoked-glass rounded-xl p-3.5">
            <p className="text-[12px] font-bold text-ink">围度趋势（cm）</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {CIRCUMFERENCE_GROUPS.flatMap((g) => g.keys).map((k) => {
                const on = chartMeasure === k;
                return (
                  <button
                    key={k}
                    type="button"
                    onClick={() => setChartMeasure(k)}
                    className={`pressable rounded-md px-2.5 py-1 text-[11px] font-bold ${
                      on ? "bg-tint text-accent-text" : "smoked-glass text-muted"
                    }`}
                    style={on ? { boxShadow: "0 0 10px var(--accent-glow)" } : undefined}
                  >
                    {KEY_LABELS[k]}
                  </button>
                );
              })}
            </div>
            {measureSeries.length ? (
              <TrendChart points={measureSeries} unit="cm" />
            ) : (
              <p className="py-6 text-center text-[12px] text-muted">
                暂无「{KEY_LABELS[chartMeasure]}」记录，去「数据」页点击人体即可记录
              </p>
            )}
          </section>
        </div>
      )}

      {/* Tab 3: 记录 */}
      {tab === "records" && (
        <div className="mt-3.5 space-y-3.5">
          <section className="smoked-glass rounded-xl p-3.5">
            <p className="text-[12px] font-bold text-ink">围度与体脂记录</p>
            {metrics.entries.length ? (
              <div className="mt-2 divide-y divide-line/70">
                {metrics.entries.slice(0, 40).map((entry) => (
                  <div
                    key={entry.id}
                    className="flex items-center justify-between gap-2 py-2.5"
                  >
                    <div>
                      <p className="text-[13px] font-semibold text-ink">
                        {entry.key === "body_fat" ? "体脂率" : KEY_LABELS[entry.key]}
                      </p>
                      <p className="text-[11px] text-muted">{formatDateTime(entry.recorded_at)}</p>
                    </div>
                    <div className="flex items-center gap-2.5">
                      <span className="num text-[14px] font-bold text-ink">
                        {entry.value} {entry.key === "body_fat" ? "%" : "cm"}
                      </span>
                      <button
                        type="button"
                        aria-label="删除记录"
                        onClick={() => void handleDeleteEntry(entry.measurementId)}
                        className="pressable rounded-md p-1 text-muted"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="py-5 text-center text-[12px] text-muted">还没有围度或体脂记录</p>
            )}
          </section>

          <section className="smoked-glass rounded-xl p-3.5">
            <p className="text-[12px] font-bold text-ink">体重记录</p>
            {weightHistory.length ? (
              <div className="mt-2 divide-y divide-line/70">
                {[...weightHistory].reverse().map((w, idx) => (
                  <div
                    key={`${w.recorded_at}-${idx}`}
                    className="flex items-center justify-between py-2.5"
                  >
                    <span className="text-[12px] text-muted">{formatDateTime(w.recorded_at)}</span>
                    <span className="num text-[14px] font-bold text-ink">
                      {formatDisplayWeight(w.weight_kg, weightUnit)} {unitLabel}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="py-5 text-center text-[12px] text-muted">暂无体重历史</p>
            )}
          </section>
        </div>
      )}

      {/* 弹窗：记体重 */}
      {weightModalOpen &&
        createPortal(
          <BottomSheet title={`记录体重（${unitLabel}）`} onClose={() => setWeightModalOpen(false)}>
            <input
              type="number"
              inputMode="decimal"
              value={weightInput}
              onChange={(e) => setWeightInput(e.target.value)}
              placeholder={weightUnit === "jin" ? "例如 140" : "例如 70.5"}
              className="num mt-3 w-full rounded-lg border border-line bg-bg/75 px-3 py-3 text-[16px] font-bold text-ink outline-none"
              style={{ fontSize: 16 }}
              autoFocus
            />
            <button
              type="button"
              disabled={savingWeight}
              onClick={() => void saveWeight()}
              className="cta-primary pressable mt-4 w-full rounded-full py-3 text-sm font-bold disabled:opacity-50"
            >
              {savingWeight ? "保存中…" : "保存"}
            </button>
          </BottomSheet>,
          document.body,
        )}

      {/* 弹窗：目标体重 */}
      {targetModalOpen &&
        createPortal(
          <BottomSheet title={`设定目标体重（${unitLabel}）`} onClose={() => setTargetModalOpen(false)}>
            <input
              type="number"
              inputMode="decimal"
              value={targetInput}
              onChange={(e) => setTargetInput(e.target.value)}
              placeholder={weightUnit === "jin" ? "例如 130" : "例如 65"}
              className="num mt-3 w-full rounded-lg border border-line bg-bg/75 px-3 py-3 text-[16px] font-bold text-ink outline-none"
              style={{ fontSize: 16 }}
              autoFocus
            />
            <button
              type="button"
              disabled={savingMetrics}
              onClick={saveTarget}
              className="cta-primary pressable mt-4 w-full rounded-full py-3 text-sm font-bold disabled:opacity-50"
            >
              {savingMetrics ? "保存中…" : "保存"}
            </button>
          </BottomSheet>,
          document.body,
        )}

      {/* 弹窗：体脂率 */}
      {fatModalOpen &&
        createPortal(
          <BottomSheet title="体脂率（%）" onClose={() => setFatModalOpen(false)}>
            <input
              type="number"
              inputMode="decimal"
              value={fatInput}
              onChange={(e) => setFatInput(e.target.value)}
              placeholder="例如 18.5"
              className="num mt-3 w-full rounded-lg border border-line bg-bg/75 px-3 py-3 text-[16px] font-bold text-ink outline-none"
              style={{ fontSize: 16 }}
              autoFocus
            />
            <button
              type="button"
              disabled={savingMetrics}
              onClick={handleEstimateBodyFat}
              className="smoked-glass pressable mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-full py-2.5 text-[12.5px] font-bold text-accent-text disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              按围度估算体脂（需身高 + 脖围 + 腰围{profile.gender === "女" || profile.gender === "female" ? " + 臀围" : ""}）
            </button>
            <button
              type="button"
              disabled={savingMetrics}
              onClick={saveFat}
              className="cta-primary pressable mt-3 w-full rounded-full py-3 text-sm font-bold disabled:opacity-50"
            >
              {savingMetrics ? "保存中…" : "保存"}
            </button>
          </BottomSheet>,
          document.body,
        )}

      {/* 弹窗：记录身体围度 */}
      {activeGroup &&
        createPortal(
          <BottomSheet title={`记录${activeGroup.label}（cm）`} onClose={() => setActiveGroup(null)}>
            <div className="mt-3 space-y-2.5">
              {activeGroup.keys.map((k) => (
                <div key={k}>
                  <label className="text-[11px] font-bold text-muted">{KEY_LABELS[k]}</label>
                  <input
                    type="number"
                    inputMode="decimal"
                    value={groupDraft[k] || ""}
                    onChange={(e) => setGroupDraft((prev) => ({ ...prev, [k]: e.target.value }))}
                    placeholder="输入厘米数，如 36.5"
                    className="num mt-1 w-full rounded-lg border border-line bg-bg/75 px-3 py-2.5 text-[16px] font-bold text-ink outline-none"
                    style={{ fontSize: 16 }}
                  />
                </div>
              ))}
            </div>
            <button
              type="button"
              disabled={savingMetrics}
              onClick={saveGroup}
              className="cta-primary pressable mt-4 w-full rounded-full py-3 text-sm font-bold disabled:opacity-50"
            >
              {savingMetrics ? "保存中…" : "保存记录"}
            </button>
          </BottomSheet>,
          document.body,
        )}
    </div>
  );
}

function BottomSheet({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-scrim p-3" onClick={onClose}>
      <div
        className="smoked-glass w-full max-w-md rounded-2xl p-4 pb-[max(16px,env(safe-area-inset-bottom))]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h3 className="text-base font-bold text-ink">{title}</h3>
          <button type="button" onClick={onClose} className="text-sm font-semibold text-muted">
            关闭
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function TrendChart({
  points,
  unit,
}: {
  points: { value: number; recorded_at: string }[];
  unit: string;
}) {
  const width = 320;
  const height = 110;
  const series = points.length === 1 ? [points[0], points[0]] : points;
  const vals = series.map((p) => p.value);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = max - min || 1;

  const coords = series.map((p, idx) => {
    const x = (idx / (series.length - 1)) * (width - 28) + 14;
    const y = 16 + (1 - (p.value - min) / span) * (height - 34);
    return { x, y, value: p.value };
  });

  const latest = points[points.length - 1];
  const first = points[0];
  const diff = Math.round((latest.value - first.value) * 10) / 10;

  return (
    <div className="mt-2">
      <div className="flex items-baseline justify-between text-[11px] text-muted">
        <span className="num">
          区间 {min} ~ {max} {unit}
        </span>
        <span className="num font-semibold text-ink">
          最新 {latest.value} {unit}
          {points.length >= 2 && diff !== 0 ? ` (${diff > 0 ? "+" : ""}${diff})` : ""}
        </span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="mt-2 h-28 w-full">
        <polyline
          points={coords.map((c) => `${c.x},${c.y}`).join(" ")}
          fill="none"
          stroke="var(--accent-text)"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        {coords.map((c, idx) => (
          <circle
            key={idx}
            cx={c.x}
            cy={c.y}
            r={idx === coords.length - 1 ? 4.2 : 2.6}
            fill={idx === coords.length - 1 ? "var(--accent)" : "var(--surface)"}
            stroke="var(--accent-text)"
            strokeWidth="1.5"
          />
        ))}
      </svg>
    </div>
  );
}

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${m}-${day} ${hh}:${mm}`;
}
