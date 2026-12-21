import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Drawer } from "vaul";
import { api } from "../../lib/api";
import { useNutritionSheetStore } from "../../store/nutritionSheet";
import type { NutritionTargets, Profile } from "../../types";

const MACRO_CARBS = "#F4F4F5";
const MACRO_FAT = "#71717A";

export function NutritionSheetHost() {
  const open = useNutritionSheetStore((s) => s.open);
  const setOpen = useNutritionSheetStore((s) => s.setOpen);
  const { data: profile } = useQuery({
    queryKey: ["profile"],
    queryFn: () => api<Profile>("/api/profile"),
    enabled: open,
  });
  const nutrition = profile?.nutrition ?? null;

  return (
    <Drawer.Root open={open} onOpenChange={setOpen} shouldScaleBackground>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-black/65 backdrop-blur-md" />
        <Drawer.Content className="fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[86dvh] max-w-md flex-col overflow-y-auto rounded-t-[24px] border-t border-[var(--border-subtle)] bg-[var(--bg-card)] px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1.5 w-10 rounded-full bg-[#3F3F46]" />
          {nutrition ? (
            <NutritionDetailBody nutrition={nutrition} onClose={() => setOpen(false)} />
          ) : (
            <>
              <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
                每日热量与营养参考
              </Drawer.Title>
              <Drawer.Description className="mt-1 text-[13px] text-[var(--text-secondary)]">
                补全性别与生日后可查看热量口径。
              </Drawer.Description>
              <Link
                to="/me/settings"
                onClick={() => setOpen(false)}
                className="pressable mt-4 block w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] py-2.5 text-center text-xs font-bold text-[var(--accent-primary)]"
              >
                去完善资料 ›
              </Link>
            </>
          )}
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}

function NutritionDetailBody({
  nutrition,
  onClose,
}: {
  nutrition: NutritionTargets;
  onClose: () => void;
}) {
  return (
    <>
      <div className="flex items-center justify-between">
        <div>
          <Drawer.Title className="font-display text-[17px] font-bold text-[var(--text-primary)]">
            每日热量与营养参考
          </Drawer.Title>
          <Drawer.Description className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
            {nutrition.age} 岁 · {nutrition.activity_label}（×{nutrition.pal_factor}）
          </Drawer.Description>
        </div>
        <button type="button" onClick={onClose} className="text-xs font-bold text-[var(--accent-primary)]">
          关闭
        </button>
      </div>

      <div className="mt-4 grid grid-cols-3 gap-2">
        <StatTile label="基础代谢 BMR" value={`${nutrition.bmr}`} unit="kcal" />
        <StatTile label="总消耗 TDEE" value={`${nutrition.tdee}`} unit="kcal" />
        <StatTile label="建议摄入" value={`${nutrition.target_kcal}`} unit="kcal" highlight />
      </div>

      <div className="mt-3 grid grid-cols-3 gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-center">
        <div>
          <p className="text-[10.5px] text-[var(--text-secondary)]">碳水化合物</p>
          <p className="num mt-0.5 text-[15px] font-extrabold" style={{ color: MACRO_CARBS }}>
            {nutrition.carbs_g}g
          </p>
        </div>
        <div>
          <p className="text-[10.5px] text-[var(--text-secondary)]">蛋白质</p>
          <p className="num mt-0.5 text-[15px] font-extrabold text-[var(--accent-primary)]">
            {nutrition.protein_g}g
          </p>
        </div>
        <div>
          <p className="text-[10.5px] text-[var(--text-secondary)]">脂肪</p>
          <p className="num mt-0.5 text-[15px] font-extrabold" style={{ color: MACRO_FAT }}>
            {nutrition.fat_g}g
          </p>
        </div>
      </div>

      <p className="mt-3 text-[11px] leading-relaxed text-[var(--text-secondary)]">
        {nutrition.formula_note}。
      </p>
      <Link
        to="/me/settings"
        onClick={onClose}
        className="pressable mt-3 block w-full rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] py-2.5 text-center text-xs font-bold text-[var(--accent-primary)]"
      >
        修改体重 / 活动档位 ›
      </Link>
    </>
  );
}

function StatTile({
  label,
  value,
  unit,
  highlight,
}: {
  label: string;
  value: string;
  unit: string;
  highlight?: boolean;
}) {
  return (
    <div
      className={`rounded-xl border px-2.5 py-2.5 text-center ${
        highlight
          ? "border-[var(--accent-primary)] bg-[var(--accent-soft)]"
          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
      }`}
    >
      <p className="text-[10px] text-[var(--text-secondary)]">{label}</p>
      <p
        className={`num mt-1 text-[16px] font-extrabold ${
          highlight ? "text-[var(--accent-primary)]" : "text-[var(--text-primary)]"
        }`}
      >
        {value}
        <small className="ml-0.5 text-[10px] font-normal text-[var(--text-secondary)]">{unit}</small>
      </p>
    </div>
  );
}
