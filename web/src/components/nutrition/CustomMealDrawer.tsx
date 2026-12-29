import { useEffect, useId, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { Drawer } from "vaul";
import { feedbackError, toast } from "../../feedback";
import { hapticLight } from "../../lib/native";
import {
  batchCreateMeals,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  newClientBatchId,
  todayCnDateKey,
} from "../../lib/nutritionApi";
import { MEAL_TYPE_LABELS, type MealType } from "../../types";

const MEAL_ORDER: MealType[] = ["breakfast", "lunch", "dinner", "snack"];
const SPRING = { type: "spring" as const, stiffness: 420, damping: 32 };

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  logDate: string;
  defaultMealType: MealType;
  initialName?: string;
  onLogged?: (mealType: MealType) => void;
};

/**
 * 独立的「自定义记一笔」抽屉：手填当日临时饮食（外卖/食堂/自制菜），不混入食物库分类。
 */
export function CustomMealDrawer({
  open,
  onOpenChange,
  logDate,
  defaultMealType,
  initialName = "",
  onLogged,
}: Props) {
  const qc = useQueryClient();
  const layoutKey = useId();
  const todayKey = todayCnDateKey();

  const [mealType, setMealType] = useState<MealType>(defaultMealType);
  const [name, setName] = useState(initialName);
  const [gramsStr, setGramsStr] = useState("100");
  const [kcalStr, setKcalStr] = useState("");
  const [proteinStr, setProteinStr] = useState("");
  const [carbStr, setCarbStr] = useState("");
  const [fatStr, setFatStr] = useState("");

  useEffect(() => {
    if (!open) return;
    setMealType(defaultMealType);
    if (initialName) setName(initialName);
  }, [open, defaultMealType, initialName]);

  const submitMut = useMutation({
    mutationFn: async () => {
      const foodName = name.trim();
      const grams = Number(gramsStr);
      const kcal = Number(kcalStr);
      const pVal = proteinStr.trim() === "" ? 0 : Number(proteinStr);
      const cVal = carbStr.trim() === "" ? 0 : Number(carbStr);
      const fVal = fatStr.trim() === "" ? 0 : Number(fatStr);

      if (!foodName) throw new Error("请填写食物名称");
      if (!Number.isFinite(grams) || !(grams > 0 && grams <= 5000)) {
        throw new Error("克数需在 1～5000");
      }
      if (kcalStr.trim() === "" || !Number.isFinite(kcal) || !(kcal >= 0 && kcal <= 10000)) {
        throw new Error("请填写 0～10000 的热量");
      }
      if (
        !Number.isFinite(pVal) ||
        !Number.isFinite(cVal) ||
        !Number.isFinite(fVal) ||
        pVal < 0 ||
        cVal < 0 ||
        fVal < 0
      ) {
        throw new Error("碳蛋脂需为非负数字");
      }

      return batchCreateMeals({
        log_date: logDate,
        client_batch_id: newClientBatchId("custom"),
        items: [
          {
            meal_type: mealType,
            food_name: foodName,
            grams,
            kcal,
            protein_g: pVal,
            carb_g: cVal,
            fat_g: fVal,
            source: "custom",
          },
        ],
      });
    },
    onSuccess: () => {
      void hapticLight();
      toast.ok(`已记入${formatDateKeyLabel(logDate, todayKey)} · ${MEAL_TYPE_LABELS[mealType]}`);
      invalidateNutritionKeys(qc, logDate);
      setName("");
      setGramsStr("100");
      setKcalStr("");
      setProteinStr("");
      setCarbStr("");
      setFatStr("");
      onOpenChange(false);
      onLogged?.(mealType);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const dateLabel = formatDateKeyLabel(logDate, todayKey);
  const previewKcal =
    kcalStr.trim() !== "" && Number.isFinite(Number(kcalStr))
      ? Math.max(0, Math.round(Number(kcalStr)))
      : null;

  return (
    <Drawer.Root
      open={open}
      onOpenChange={onOpenChange}
      shouldScaleBackground
      repositionInputs={false}
    >
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[88dvh] max-w-md flex-col rounded-t-[28px] outline-none">
          <Drawer.Handle className="mx-auto mt-3 h-1 w-10 shrink-0 rounded-full bg-[var(--handle-bg)]" />
          <div className="px-5 pb-2 pt-3">
            <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
              自定义记一笔
            </Drawer.Title>
            <Drawer.Description className="mt-0.5 text-[12px] text-[var(--text-secondary)]">
              手填外卖、食堂或自制餐食，直接记入{dateLabel}
            </Drawer.Description>
          </div>

          <div
            className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 pb-3"
            data-vaul-no-drag
          >
            <div>
              <p className="text-[11px] font-bold text-muted">记入餐次（{dateLabel}）</p>
              <div className="mt-1.5 grid grid-cols-4 gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-0.5">
                {MEAL_ORDER.map((mt) => {
                  const active = mealType === mt;
                  return (
                    <button
                      key={mt}
                      type="button"
                      onClick={() => {
                        void hapticLight();
                        setMealType(mt);
                      }}
                      className="relative rounded-full py-1.5 text-[12px] font-bold"
                    >
                      {active ? (
                        <motion.span
                          layoutId={`custom-meal-slot-${layoutKey}`}
                          className="smoked-glass absolute inset-0 rounded-full"
                          transition={SPRING}
                        />
                      ) : null}
                      <span
                        className={`relative z-10 ${
                          active ? "text-accent-text" : "text-[var(--text-secondary)]"
                        }`}
                      >
                        {MEAL_TYPE_LABELS[mt]}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            <Field
              label="食物名称"
              value={name}
              onChange={setName}
              placeholder="如：公司食堂套餐、自制能量碗"
            />

            <div className="grid grid-cols-2 gap-2.5">
              <Field
                label="份量 g"
                value={gramsStr}
                onChange={setGramsStr}
                inputMode="decimal"
                placeholder="100"
              />
              <Field
                label="总热量 kcal"
                value={kcalStr}
                onChange={setKcalStr}
                inputMode="decimal"
                placeholder="如 450"
              />
            </div>

            <div className="grid grid-cols-3 gap-2">
              <Field
                label="蛋白 g (选填)"
                value={proteinStr}
                onChange={setProteinStr}
                inputMode="decimal"
                placeholder="0"
              />
              <Field
                label="碳水 g (选填)"
                value={carbStr}
                onChange={setCarbStr}
                inputMode="decimal"
                placeholder="0"
              />
              <Field
                label="脂肪 g (选填)"
                value={fatStr}
                onChange={setFatStr}
                inputMode="decimal"
                placeholder="0"
              />
            </div>
          </div>

          <div className="px-5 pb-[max(1rem,env(safe-area-inset-bottom))] pt-2">
            <button
              type="button"
              disabled={submitMut.isPending}
              onClick={() => submitMut.mutate()}
              className="cta-primary pressable w-full rounded-full py-3.5 text-[13.5px] font-extrabold text-[var(--accent-ink)] disabled:opacity-55"
            >
              {submitMut.isPending
                ? "记入中…"
                : previewKcal != null
                  ? `记入${dateLabel} · ${MEAL_TYPE_LABELS[mealType]}（${previewKcal} kcal）`
                  : `记入${dateLabel} · ${MEAL_TYPE_LABELS[mealType]}`}
            </button>
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}

function Field({
  label,
  value,
  onChange,
  placeholder,
  inputMode,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  inputMode?: React.HTMLAttributes<HTMLInputElement>["inputMode"];
}) {
  return (
    <label className="block">
      <span className="text-[11px] font-bold text-muted">{label}</span>
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        inputMode={inputMode}
        className="smoked-glass num mt-1 w-full rounded-xl px-3 py-2.5 text-[16px] text-[var(--text-primary)] outline-none placeholder:text-muted"
      />
    </label>
  );
}
