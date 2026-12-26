import { create } from "zustand";
import { persist } from "zustand/middleware";

export type WeightUnit = "kg" | "jin";
export type RestPresetSec = 60 | 90 | 120 | 180;

type PreferencesState = {
  weightUnit: WeightUnit;
  defaultRestSec: RestPresetSec;
  autoRestTimer: boolean;
  setWeightUnit: (unit: WeightUnit) => void;
  setDefaultRestSec: (sec: RestPresetSec) => void;
  setAutoRestTimer: (enabled: boolean) => void;
};

export const REST_PRESETS: { value: RestPresetSec; label: string }[] = [
  { value: 60, label: "60 秒" },
  { value: 90, label: "90 秒" },
  { value: 120, label: "120 秒" },
  { value: 180, label: "180 秒" },
];

export const usePreferencesStore = create<PreferencesState>()(
  persist(
    (set) => ({
      weightUnit: "kg",
      defaultRestSec: 90,
      autoRestTimer: true,
      setWeightUnit: (weightUnit) => set({ weightUnit }),
      setDefaultRestSec: (defaultRestSec) => set({ defaultRestSec }),
      setAutoRestTimer: (autoRestTimer) => set({ autoRestTimer }),
    }),
    {
      name: "gym-preferences",
    },
  ),
);

/** 将存储的 kg 值按用户偏好格式化为 kg 或 斤 */
export function formatDisplayWeight(
  kg: number | null | undefined,
  unit: WeightUnit,
): string {
  if (kg == null || !Number.isFinite(kg)) return "—";
  const val = unit === "jin" ? kg * 2 : kg;
  const rounded = Math.round(val * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

export function weightUnitLabel(unit: WeightUnit): string {
  return unit === "jin" ? "斤" : "kg";
}
