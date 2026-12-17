import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { createPortal } from "react-dom";
import { DateWheelPickerSheet } from "../components/WheelPickerSheet";
import { api } from "../lib/api";
import {
  ACTIVITY_LEVELS,
  DEFAULT_EQUIPMENT,
  EQUIPMENT_OPTIONS,
  EXPERIENCES,
  GOALS,
  activityLabelOf,
  inferActivityLevel,
  type EquipmentTag,
} from "../lib/profileOptions";
import { AVOID_PARTS, formatBirthDateLabel } from "../lib/profileView";
import type { ActivityLevel, Profile } from "../types";
import { feedbackError, toast } from "../feedback";

type Props = { profile: Profile; onUpdated: () => void; onResetOnboarding: () => void };

function injuryPartOn(injuries: string[], stored: string, label: string): boolean {
  return injuries.includes(stored) || injuries.includes(label);
}

function currentEquipment(profile: Profile): string[] {
  const prefs = profile.preferences || [];
  return prefs.length ? prefs : [...DEFAULT_EQUIPMENT];
}

/** 训练资料：分组卡 + 画像摘要（方案 A） */
export function ProfileSettingsPage({ profile, onUpdated, onResetOnboarding }: Props) {
  const [busy, setBusy] = useState(false);
  const [rhythmOpen, setRhythmOpen] = useState(false);
  const [heightOpen, setHeightOpen] = useState(false);
  const [weightOpen, setWeightOpen] = useState(false);
  const [genderOpen, setGenderOpen] = useState(false);
  const [birthOpen, setBirthOpen] = useState(false);
  const [heightDraft, setHeightDraft] = useState(String(profile.height_cm ?? ""));
  const [weightDraft, setWeightDraft] = useState(profile.weight_kg ?? 70);
  const [daysDraft, setDaysDraft] = useState(profile.days_per_week);
  const [activityDraft, setActivityDraft] = useState<ActivityLevel>(
    (profile.activity_level as ActivityLevel) || inferActivityLevel(profile.days_per_week),
  );
  const [injuryDraft, setInjuryDraft] = useState("");
  const equipment = currentEquipment(profile);

  useEffect(() => {
    setHeightDraft(String(profile.height_cm ?? ""));
    setWeightDraft(profile.weight_kg ?? 70);
    setDaysDraft(profile.days_per_week);
    setActivityDraft(
      (profile.activity_level as ActivityLevel) || inferActivityLevel(profile.days_per_week),
    );
  }, [
    profile.height_cm,
    profile.weight_kg,
    profile.days_per_week,
    profile.activity_level,
  ]);

  async function patch(body: Record<string, unknown>, label?: string) {
    setBusy(true);
    try {
      await api("/api/profile", { method: "PATCH", body: JSON.stringify(body) });
      onUpdated();
      if (label) toast.ok(label);
    } catch (e) {
      toast.err(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function saveInjuries(next: string[]) {
    void patch({ injuries: next }, "伤病记录已更新，后续排课将自动同步");
  }

  function toggleInjuryPart(stored: string, label: string) {
    const injuries = profile.injuries || [];
    const selected = AVOID_PARTS.filter((part) =>
      injuryPartOn(injuries, part.stored, part.label),
    ).map((part) => part.stored);
    const on = injuryPartOn(injuries, stored, label);
    const parts = on ? selected.filter((item) => item !== stored) : [...selected, stored];
    const free = (profile.injuries || []).filter(
      (tag) => !AVOID_PARTS.some((part) => part.stored === tag || part.label === tag),
    );
    saveInjuries([...parts, ...free]);
  }

  function removeInjury(tag: string) {
    saveInjuries((profile.injuries || []).filter((item) => item !== tag));
  }

  function addInjuryNote() {
    const text = injuryDraft.trim();
    if (!text) return;
    const next = [...(profile.injuries || [])];
    if (!next.includes(text)) next.push(text);
    setInjuryDraft("");
    saveInjuries(next);
  }

  function removeAvoid(name: string) {
    void patch(
      { avoid_exercises: (profile.avoid_exercises || []).filter((item) => item !== name) },
      "伤病记录已更新，后续排课将自动同步",
    );
  }

  function toggleEquipment(tag: EquipmentTag) {
    const cur = currentEquipment(profile);
    let next = cur.includes(tag) ? cur.filter((x) => x !== tag) : [...cur, tag];
    if (next.length === 0) next = [...DEFAULT_EQUIPMENT];
    void patch({ preferences: next }, "器械已更新");
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3">
      <Link to="/me" className="pressable -ml-1 mb-1 inline-flex w-fit text-[12px] font-bold text-muted">
        ‹ 我的
      </Link>
      <h1 className="font-display text-[26px] font-bold tracking-tight">训练资料</h1>

      <section className="mt-4 rounded-xl border border-line bg-tint/40 px-3.5 py-3">
        <p className="text-[11px] font-bold text-muted">你的画像</p>
        <p className="mt-1 text-sm font-bold">
          {profile.experience} · {profile.goal} · 每周 {profile.days_per_week} 练
          {(profile.injuries || []).length > 0 ? ` · 避伤：${profile.injuries.join("、")}` : ""}
        </p>
        <p className="mt-1 text-[11px] text-muted">排课会按这套画像挑动作和容量</p>
      </section>

      <section className="mt-3 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">伤病与避练</p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {AVOID_PARTS.map((part) => {
            const on = injuryPartOn(profile.injuries || [], part.stored, part.label);
            return (
              <button
                key={part.stored}
                type="button"
                disabled={busy}
                onClick={() => toggleInjuryPart(part.stored, part.label)}
                className={`rounded-full px-2.5 py-1 text-[12px] font-bold ${
                  on ? "bg-tint text-[color:var(--warn)]" : "border border-line bg-bg text-muted"
                }`}
              >
                {part.label}
              </button>
            );
          })}
        </div>
        {(profile.injuries || []).filter(
          (tag) => !AVOID_PARTS.some((part) => part.stored === tag || part.label === tag),
        ).length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {(profile.injuries || [])
              .filter((tag) => !AVOID_PARTS.some((part) => part.stored === tag || part.label === tag))
              .map((tag) => (
                <button
                  key={tag}
                  type="button"
                  disabled={busy}
                  onClick={() => removeInjury(tag)}
                  className="rounded-full bg-tint px-2 py-0.5 text-[12px] font-bold text-[color:var(--warn)]"
                >
                  {tag} ×
                </button>
              ))}
          </div>
        )}
        <div className="mt-2 flex gap-2">
          <input
            value={injuryDraft}
            onChange={(e) => setInjuryDraft(e.target.value)}
            placeholder="补充伤病说明"
            className="min-w-0 flex-1 rounded-md border border-line bg-bg px-3 py-2 text-[16px] text-ink"
          />
          <button
            type="button"
            disabled={busy || !injuryDraft.trim()}
            onClick={addInjuryNote}
            className="rounded-md bg-accent px-3 py-2 text-[12px] font-bold text-accent-ink disabled:opacity-50"
          >
            添加
          </button>
        </div>
        {(profile.avoid_exercises || []).length > 0 && (
          <div className="mt-3 border-t border-line pt-2.5">
            <p className="text-[11px] text-muted">避练动作</p>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {(profile.avoid_exercises || []).map((name) => (
                <button
                  key={name}
                  type="button"
                  disabled={busy}
                  onClick={() => removeAvoid(name)}
                  className="rounded-full border border-line px-2 py-0.5 text-[12px] text-muted"
                >
                  {name} ×
                </button>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="mt-3 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">身体</p>
        <div className="mt-2 flex items-center justify-between gap-3">
          <button
            type="button"
            disabled={busy}
            onClick={() => setHeightOpen(true)}
            className="pressable text-left"
          >
            <p className="text-[12px] text-muted">身高</p>
            <p className="num mt-0.5 text-base font-bold">
              {profile.height_cm != null ? `${profile.height_cm} cm` : "未填"}{" "}
              <span className="text-[11px] font-bold text-accent-text">修改 ›</span>
            </p>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => setWeightOpen(true)}
            className="pressable text-right"
          >
            <p className="text-[12px] text-muted">体重</p>
            <p className="num mt-0.5 text-base font-bold">
              {profile.weight_kg != null ? `${profile.weight_kg} kg` : "未填"}{" "}
              <span className="text-[11px] font-bold text-accent-text">记体重 ›</span>
            </p>
          </button>
        </div>
        <div className="mt-3 flex items-center justify-between gap-3 border-t border-line pt-3">
          <button
            type="button"
            disabled={busy}
            onClick={() => setGenderOpen(true)}
            className="pressable text-left"
          >
            <p className="text-[12px] text-muted">性别</p>
            <p className="mt-0.5 text-sm font-bold">
              {profile.gender || "未填"}{" "}
              <span className="text-[11px] font-bold text-accent-text">修改 ›</span>
            </p>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => setBirthOpen(true)}
            className="pressable text-right"
          >
            <p className="text-[12px] text-muted">出生日期</p>
            <p className="num mt-0.5 text-sm font-bold">
              {formatBirthDateLabel(profile.birth_date ?? null)}{" "}
              <span className="text-[11px] font-bold text-accent-text">修改 ›</span>
            </p>
          </button>
        </div>
        {profile.nutrition ? (
          <div className="mt-3 rounded-lg bg-tint/50 px-3 py-2.5">
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-bold text-accent-text">每日热量参考（估算）</span>
              <span className="num font-bold text-ink">
                目标 {profile.nutrition.target_kcal} kcal
              </span>
            </div>
            <p className="num mt-1 text-[11px] text-muted">
              BMR {profile.nutrition.bmr} · TDEE {profile.nutrition.tdee} · 碳 {profile.nutrition.carbs_g}g / 蛋 {profile.nutrition.protein_g}g / 脂 {profile.nutrition.fat_g}g
            </p>
          </div>
        ) : (
          <p className="mt-3 text-[11px] text-muted">
            补全性别、出生日期、身高与体重后，即可在今日页解锁每日热量参考。
          </p>
        )}
      </section>

      <section className="mt-3">
        <p className="mb-2 text-[11px] font-bold text-muted">目标</p>
        <div className="grid grid-cols-2 gap-2">
          {GOALS.map((g) => {
            const on = profile.goal === g.value;
            return (
              <button
                key={g.value}
                type="button"
                disabled={busy}
                onClick={() => void patch({ goal: g.value }, "目标已更新")}
                className={`pressable relative rounded-xl border px-3 py-3 text-left disabled:opacity-50 ${
                  on ? "border-transparent bg-tint" : "border-line bg-elevated"
                }`}
              >
                {on && (
                  <span className="absolute right-2 top-2 text-[11px] font-bold text-accent-text">✓</span>
                )}
                <p className={`text-sm font-bold ${on ? "text-accent-text" : "text-ink"}`}>{g.value}</p>
                <p className="mt-1 text-[11px] text-muted">{g.sub}</p>
              </button>
            );
          })}
        </div>
      </section>

      <section className="mt-4">
        <p className="mb-2 text-[11px] font-bold text-muted">身份</p>
        <div className="grid gap-2">
          {EXPERIENCES.map((e) => {
            const on = profile.experience === e.value;
            return (
              <button
                key={e.value}
                type="button"
                disabled={busy}
                onClick={() => void patch({ experience: e.value }, "身份已更新")}
                className={`pressable relative rounded-xl border px-3 py-3 text-left disabled:opacity-50 ${
                  on ? "border-transparent bg-tint" : "border-line bg-elevated"
                }`}
              >
                {on && (
                  <span className="absolute right-2 top-2 text-[11px] font-bold text-accent-text">✓</span>
                )}
                <p className={`text-sm font-bold ${on ? "text-accent-text" : "text-ink"}`}>{e.value}</p>
                <p className="mt-0.5 text-[11px] text-muted">{e.sub}</p>
              </button>
            );
          })}
        </div>
      </section>

      <section className="mt-4 rounded-xl border border-line bg-elevated px-3.5 py-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <p className="text-[11px] font-bold text-muted">节奏与活动量</p>
            <p className="mt-1 text-sm font-bold">
              每周 {profile.days_per_week} 天 ·{" "}
              {activityLabelOf(profile.activity_level, profile.days_per_week)}
            </p>
          </div>
          <button
            type="button"
            className="text-[12px] font-bold text-accent-text"
            onClick={() => setRhythmOpen(true)}
          >
            修改 ›
          </button>
        </div>
      </section>

      <section className="mt-4 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">场地与器械</p>
        <p className="mt-1 text-[11px] text-muted">开关 = 我有 / 我没有</p>
        <div className="mt-3 grid grid-cols-2 gap-2">
          {EQUIPMENT_OPTIONS.map((e) => {
            const on = equipment.includes(e.value);
            return (
              <button
                key={e.value}
                type="button"
                disabled={busy}
                onClick={() => toggleEquipment(e.value)}
                className={`pressable flex items-center justify-between rounded-xl border px-3 py-3 text-left disabled:opacity-50 ${
                  on ? "border-transparent bg-tint" : "border-line bg-bg"
                }`}
              >
                <span className={`text-[13px] font-bold ${on ? "text-accent-text" : "text-ink"}`}>
                  {e.value}
                </span>
                <span
                  className={`h-2.5 w-2.5 rounded-full ${on ? "bg-accent" : "border border-line bg-elevated"}`}
                  aria-hidden
                />
              </button>
            );
          })}
        </div>
      </section>

      <button
        type="button"
        className="mt-8 text-center text-sm font-bold text-danger"
        onClick={async () => {
          if (!confirm("清除画像并重新走引导？")) return;
          try {
            await api("/api/profile", { method: "DELETE" });
            onResetOnboarding();
          } catch (e) {
            toast.err(feedbackError(e));
          }
        }}
      >
        重新建画像
      </button>

      {heightOpen &&
        createPortal(
          <Sheet onClose={() => setHeightOpen(false)} title="修改身高">
            <input
              type="number"
              inputMode="decimal"
              className="mt-3 w-full rounded-lg border border-line bg-bg px-3 py-3 text-[16px] font-bold outline-none"
              value={heightDraft}
              placeholder="例如 172"
              onChange={(e) => setHeightDraft(e.target.value)}
            />
            <button
              type="button"
              disabled={busy}
              className="pressable mt-4 w-full rounded-md bg-accent py-3 text-sm font-extrabold text-accent-ink disabled:opacity-50"
              onClick={() => {
                const n = Number(heightDraft);
                const height_cm = !heightDraft || !Number.isFinite(n) || n <= 0 ? null : n;
                void patch({ height_cm }, "身高已更新").then(() => setHeightOpen(false));
              }}
            >
              保存
            </button>
          </Sheet>,
          document.body,
        )}

      {weightOpen &&
        createPortal(
          <Sheet onClose={() => setWeightOpen(false)} title="记一笔体重">
            <div className="mt-4 flex items-center justify-center gap-4">
              <button
                type="button"
                className="pressable grid h-12 w-12 place-items-center rounded-md border border-line text-xl font-bold"
                onClick={() =>
                  setWeightDraft((x) => Math.max(31, Math.round((x - 0.1) * 10) / 10))
                }
              >
                −
              </button>
              <div className="text-center">
                <p className="font-display text-4xl font-extrabold num">{weightDraft.toFixed(1)}</p>
                <p className="text-xs text-muted">kg</p>
              </div>
              <button
                type="button"
                className="pressable grid h-12 w-12 place-items-center rounded-md border border-line text-xl font-bold"
                onClick={() =>
                  setWeightDraft((x) => Math.min(299, Math.round((x + 0.1) * 10) / 10))
                }
              >
                +
              </button>
            </div>
            <button
              type="button"
              disabled={busy}
              className="pressable mt-4 w-full rounded-md bg-accent py-3 text-sm font-extrabold text-accent-ink disabled:opacity-50"
              onClick={async () => {
                setBusy(true);
                try {
                  await api("/api/profile/weight", {
                    method: "POST",
                    body: JSON.stringify({ weight_kg: weightDraft }),
                  });
                  onUpdated();
                  toast.ok("体重已记录");
                  setWeightOpen(false);
                } catch (e) {
                  toast.err(feedbackError(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              确认入账
            </button>
          </Sheet>,
          document.body,
        )}

      {rhythmOpen &&
        createPortal(
          <Sheet onClose={() => setRhythmOpen(false)} title="修改节奏">
            <p className="mt-3 text-[11px] font-bold text-muted">每周天数</p>
            <div className="mt-2 grid grid-cols-7 gap-1.5">
              {[1, 2, 3, 4, 5, 6, 7].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDaysDraft(d)}
                  className={`rounded-md py-2.5 text-sm font-extrabold ${
                    daysDraft === d ? "bg-accent text-accent-ink" : "border border-line bg-elevated"
                  }`}
                >
                  {d}
                </button>
              ))}
            </div>
            <p className="mt-4 text-[11px] font-bold text-muted">平时日常活动量（算热量用）</p>
            <div className="mt-2 grid grid-cols-2 gap-1.5">
              {ACTIVITY_LEVELS.map((item) => (
                <button
                  key={item.value}
                  type="button"
                  onClick={() => setActivityDraft(item.value)}
                  className={`rounded-md px-3 py-2 text-left text-xs ${
                    activityDraft === item.value
                      ? "bg-accent text-accent-ink"
                      : "border border-line bg-elevated text-ink"
                  }`}
                >
                  <b className="block font-bold">{item.label}</b>
                  <span className="mt-0.5 block text-[10px] opacity-75">{item.sub}</span>
                </button>
              ))}
            </div>
            <button
              type="button"
              disabled={busy}
              className="pressable mt-4 w-full rounded-md bg-accent py-3 text-sm font-extrabold text-accent-ink disabled:opacity-50"
              onClick={() => {
                void patch(
                  {
                    days_per_week: daysDraft,
                    activity_level: activityDraft,
                  },
                  "节奏已更新",
                ).then(() => setRhythmOpen(false));
              }}
            >
              保存
            </button>
          </Sheet>,
          document.body,
        )}

      {genderOpen &&
        createPortal(
          <Sheet onClose={() => setGenderOpen(false)} title="修改性别">
            <div className="mt-4 flex gap-2">
              {(["男", "女"] as const).map((g) => (
                <button
                  key={g}
                  type="button"
                  disabled={busy}
                  onClick={() => void patch({ gender: g }, "性别已更新").then(() => setGenderOpen(false))}
                  className={`flex-1 rounded-md py-3 text-sm font-bold ${
                    profile.gender === g
                      ? "bg-accent text-accent-ink"
                      : "border border-line bg-bg text-ink"
                  }`}
                >
                  {g}
                </button>
              ))}
            </div>
          </Sheet>,
          document.body,
        )}

      <DateWheelPickerSheet
        open={birthOpen}
        title="选择出生日期"
        value={profile.birth_date ?? null}
        onClose={() => setBirthOpen(false)}
        onConfirm={(next) => {
          setBirthOpen(false);
          if (next !== profile.birth_date) {
            void patch({ birth_date: next }, "出生日期已更新");
          }
        }}
      />
    </div>
  );
}

function Sheet({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center">
      <button type="button" className="absolute inset-0 bg-scrim" aria-label="关闭" onClick={onClose} />
      <div className="relative z-10 w-full max-w-md rounded-t-2xl border border-line bg-elevated px-4 pb-[max(16px,env(safe-area-inset-bottom))] pt-4">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-bold">{title}</h2>
          <button type="button" className="text-sm font-bold text-muted" onClick={onClose}>
            关闭
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
