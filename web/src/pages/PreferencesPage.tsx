import { useState } from "react";
import { Link } from "react-router-dom";
import { ChevronLeft } from "lucide-react";
import { api } from "../lib/api";
import { SKIN_META, useSkinStore, type Skin } from "../store/skin";
import {
  REST_PRESETS,
  usePreferencesStore,
  type WeightUnit,
} from "../store/preferences";
import { feedbackError, toast } from "../feedback";

const THEMES: { id: Skin; label: string; sub: string }[] = [
  { id: "shadow", label: SKIN_META.shadow.label, sub: SKIN_META.shadow.subtitle },
  { id: "emerald", label: SKIN_META.emerald.label, sub: SKIN_META.emerald.subtitle },
  { id: "crimson", label: SKIN_META.crimson.label, sub: SKIN_META.crimson.subtitle },
];

type Props = {
  onResetOnboarding: () => void;
};

export function PreferencesPage({ onResetOnboarding }: Props) {
  const { skin, setSkin } = useSkinStore();
  const { weightUnit, setWeightUnit, defaultRestSec, setDefaultRestSec } =
    usePreferencesStore();
  const [resetAsk, setResetAsk] = useState(false);
  const [busy, setBusy] = useState(false);

  async function handleResetOnboarding() {
    setBusy(true);
    try {
      await api("/api/profile", { method: "DELETE" });
      onResetOnboarding();
    } catch (e) {
      toast.err(feedbackError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full flex-col px-4 pb-8 pt-3">
      <div className="flex items-center gap-2">
        <Link
          to="/me"
          aria-label="返回"
          className="pressable grid h-9 w-9 place-items-center rounded-md border border-line bg-elevated text-ink"
        >
          <ChevronLeft className="h-4 w-4" />
        </Link>
        <h1 className="font-display text-lg font-bold tracking-tight">偏好设置</h1>
      </div>

      {/* 外观主题 */}
      <section className="mt-4 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">外观主题</p>
        <div className="mt-2.5 grid grid-cols-3 gap-2">
          {THEMES.map((item) => {
            const active = skin === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSkin(item.id)}
                className={`pressable rounded-xl border px-3 py-2.5 text-left ${
                  active ? "border-transparent bg-tint" : "border-line bg-bg"
                }`}
              >
                <p
                  className={`text-[13px] font-bold ${
                    active ? "text-accent-text" : "text-ink"
                  }`}
                >
                  {item.label}
                </p>
                <p className="mt-0.5 text-[10.5px] text-muted">{item.sub}</p>
              </button>
            );
          })}
        </div>
      </section>

      {/* 默认重量单位 */}
      <section className="mt-3.5 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">身体与工具默认单位</p>
        <p className="mt-1 text-[11px] text-muted">用于身体数据与 1RM 计算器展示</p>
        <div className="mt-2.5 grid grid-cols-2 gap-2">
          {(
            [
              { id: "kg", label: "公斤 (kg)" },
              { id: "jin", label: "市斤 (斤)" },
            ] as { id: WeightUnit; label: string }[]
          ).map((u) => {
            const active = weightUnit === u.id;
            return (
              <button
                key={u.id}
                type="button"
                onClick={() => setWeightUnit(u.id)}
                className={`pressable rounded-xl border px-3 py-2.5 text-[13px] font-bold ${
                  active
                    ? "border-transparent bg-tint text-accent-text"
                    : "border-line bg-bg text-ink"
                }`}
              >
                {u.label}
              </button>
            );
          })}
        </div>
      </section>

      {/* 默认组间休息时长 */}
      <section className="mt-3.5 rounded-xl border border-line bg-elevated p-3.5">
        <p className="text-[11px] font-bold text-muted">默认组间休息时长</p>
        <p className="mt-1 text-[11px] text-muted">将在 App 版组间倒计时上线后自动生效</p>
        <div className="mt-2.5 grid grid-cols-4 gap-2">
          {REST_PRESETS.map((item) => {
            const active = defaultRestSec === item.value;
            return (
              <button
                key={item.value}
                type="button"
                onClick={() => setDefaultRestSec(item.value)}
                className={`pressable num rounded-xl border py-2.5 text-[12.5px] font-bold ${
                  active
                    ? "border-transparent bg-tint text-accent-text"
                    : "border-line bg-bg text-ink"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>
      </section>

      {/* 重置新手引导 */}
      <section className="mt-3.5 rounded-xl border border-line bg-elevated p-3.5">
        {!resetAsk ? (
          <button
            type="button"
            onClick={() => setResetAsk(true)}
            className="pressable flex w-full items-center justify-between text-left"
          >
            <div>
              <p className="text-[13px] font-bold text-ink">重新建训练画像</p>
              <p className="mt-0.5 text-[11px] text-muted">清空当前档案并重新走一遍新手引导</p>
            </div>
            <span className="text-sm text-muted">›</span>
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <p className="flex-1 text-[12px] text-muted">确认清除画像并重走引导？</p>
            <button
              type="button"
              disabled={busy}
              onClick={() => setResetAsk(false)}
              className="rounded-md border border-line px-3 py-1.5 text-[12px] font-bold"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleResetOnboarding()}
              className="rounded-md bg-danger px-3 py-1.5 text-[12px] font-bold text-white disabled:opacity-50"
            >
              确定
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
