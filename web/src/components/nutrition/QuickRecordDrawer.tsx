import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Camera,
  ClipboardList,
  Droplets,
  Dumbbell,
  PenLine,
  Scale,
  Video,
  X,
} from "lucide-react";
import { feedbackError, toast } from "../../feedback";
import { hapticLight } from "../../lib/native";
import {
  defaultMealTypeByHour,
  fetchNutritionDay,
  formatDateKeyLabel,
  invalidateNutritionKeys,
  patchNutritionTargets,
  todayCnDateKey,
  updateWater,
} from "../../lib/nutritionApi";
import { CustomMealDrawer } from "./CustomMealDrawer";
import { WaterLogDrawer } from "./WaterLogDrawer";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 记饮食回调：默认跳转食物库 */
  onLogMeal: () => void;
  logDate?: string;
};

type LauncherAction = {
  key: string;
  label: string;
  sublabel?: string;
  icon: ReactNode;
  bgGradient: string;
  disabled?: boolean;
  onClick: () => void;
};

/**
 * 1:1 对标训记的居中快捷发射台（iOS Safari / 微信 WKWebView 零闪烁架构）：
 * - 背景毛玻璃层与前景图标层严格拆分为两个同级兄弟节点；
 * - 背景层始终保持 opacity: 1，只平滑过渡 blur(0px -> 18px) 与 rgba 透明度，
 *   彻底规避 iOS WebKit 对 backdrop-filter 元素做 opacity 动画时的首帧闪烁 bug。
 */
export function QuickRecordDrawer({
  open,
  onOpenChange,
  onLogMeal,
  logDate,
}: Props) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const dateKey = logDate || todayCnDateKey();
  const [customOpen, setCustomOpen] = useState(false);
  const [waterOpen, setWaterOpen] = useState(false);

  const { data: waterDay } = useQuery({
    queryKey: ["nutrition-day", dateKey],
    queryFn: () => fetchNutritionDay(dateKey),
    enabled: waterOpen,
  });

  // mounted 控制 DOM 存在，visible 在双 rAF 后置 true 驱动原生 CSS 渐变虚化
  const [mounted, setMounted] = useState(open);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (open) {
      setMounted(true);
      let raf2 = 0;
      const raf1 = window.requestAnimationFrame(() => {
        raf2 = window.requestAnimationFrame(() => {
          setVisible(true);
        });
      });
      return () => {
        window.cancelAnimationFrame(raf1);
        if (raf2) window.cancelAnimationFrame(raf2);
      };
    }
    setVisible(false);
    const timer = window.setTimeout(() => {
      setMounted(false);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [open]);

  const waterMut = useMutation({
    mutationFn: (payload: { delta_ml?: number; set_ml?: number }) =>
      updateWater({ log_date: dateKey, ...payload }),
    onSuccess: () => {
      void hapticLight();
      invalidateNutritionKeys(qc, dateKey);
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  const waterTargetMut = useMutation({
    mutationFn: (waterTargetMl: number) => patchNutritionTargets({ water_target_ml: waterTargetMl }),
    onSuccess: () => {
      void hapticLight();
      toast.ok("饮水目标已更新");
      invalidateNutritionKeys(qc, dateKey);
      void qc.invalidateQueries({ queryKey: ["profile"] });
    },
    onError: (e) => toast.err(feedbackError(e)),
  });

  function closeAnd(fn: () => void) {
    void hapticLight();
    onOpenChange(false);
    fn();
  }

  const actions: LauncherAction[] = [
    {
      key: "foods",
      label: "食物库",
      icon: <BookOpen size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #638BFF 0%, #486BF0 100%)",
      onClick: () => closeAnd(onLogMeal),
    },
    {
      key: "plans",
      label: "我的食谱",
      icon: <ClipboardList size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #F5B841 0%, #E39A1E 100%)",
      onClick: () => closeAnd(() => navigate("/nutrition/plans")),
    },
    {
      key: "photo",
      label: "拍照估餐",
      icon: <Camera size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #4CC9B0 0%, #2AA890 100%)",
      onClick: () => closeAnd(() => navigate("/coach")),
    },
    {
      key: "custom",
      label: "手填快记",
      icon: <PenLine size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #F06C9B 0%, #D94D80 100%)",
      onClick: () => closeAnd(() => setCustomOpen(true)),
    },
    {
      key: "water",
      label: "记录饮水",
      icon: <Droplets size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #45B8F5 0%, #2492D8 100%)",
      onClick: () => closeAnd(() => setWaterOpen(true)),
    },
    {
      key: "weight",
      label: "身体围度",
      icon: <Scale size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #8B6BF5 0%, #6B4BE0 100%)",
      onClick: () => closeAnd(() => navigate("/me/body")),
    },
    {
      key: "form-check",
      label: "动作分析",
      icon: <Video size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #EF786E 0%, #D9574D 100%)",
      onClick: () => closeAnd(() => navigate("/training/form-check")),
    },
    {
      key: "custom-plan",
      label: "自建训练",
      icon: <Dumbbell size={24} strokeWidth={2} />,
      bgGradient: "linear-gradient(145deg, #FF9447 0%, #E86F1F 100%)",
      onClick: () => closeAnd(() => navigate("/plans?tab=mine")),
    },
  ];

  const overlay =
    mounted && typeof document !== "undefined"
      ? createPortal(
          <>
            {/* 同级层 1：全屏背景毛玻璃（永不做 opacity 动画，直接过渡 blur 半径，杜绝 iOS WebKit 闪烁；四皮肤走 --launcher-mask） */}
            <div
              onClick={() => {
                void hapticLight();
                onOpenChange(false);
              }}
              style={{
                backgroundColor: visible ? "var(--launcher-mask)" : "transparent",
                backdropFilter: visible ? "blur(18px) saturate(130%)" : "blur(0px) saturate(100%)",
                WebkitBackdropFilter: visible
                  ? "blur(18px) saturate(130%)"
                  : "blur(0px) saturate(100%)",
                transition:
                  "background-color 220ms cubic-bezier(0.22, 1, 0.36, 1), backdrop-filter 220ms cubic-bezier(0.22, 1, 0.36, 1), -webkit-backdrop-filter 220ms cubic-bezier(0.22, 1, 0.36, 1)",
              }}
              className="fixed inset-0 z-50"
            />

            {/* 同级层 2：纯前景图标与关闭键（与毛玻璃层解耦，纯 GPU transform + opacity 弹起） */}
            <div className="pointer-events-none fixed inset-0 z-[51] mx-auto flex max-w-md flex-col items-center justify-end px-6 pb-[max(28px,env(safe-area-inset-bottom))] pt-[max(24px,env(safe-area-inset-top))]">
              <div className="flex w-full flex-1 flex-col items-center justify-center">
                <div className="pointer-events-auto grid w-full grid-cols-4 gap-x-2 gap-y-6">
                  {actions.map((item, idx) => (
                    <button
                      key={item.key}
                      type="button"
                      disabled={item.disabled}
                      onClick={item.onClick}
                      style={{
                        opacity: visible ? 1 : 0,
                        transform: visible
                          ? "translate3d(0, 0, 0) scale(1)"
                          : "translate3d(0, 36px, 0) scale(0.84)",
                        transition: `transform 320ms cubic-bezier(0.22, 1.15, 0.36, 1) ${visible ? idx * 20 : 0}ms, opacity 180ms ease-out ${visible ? idx * 16 : 0}ms`,
                      }}
                      className="pressable flex flex-col items-center gap-2 disabled:opacity-50"
                    >
                      <span
                        className="grid h-[56px] w-[56px] place-items-center rounded-[18px] shadow-[0_8px_20px_rgba(0,0,0,0.22)]"
                        style={{ background: item.bgGradient, color: "#FFFFFF" }}
                      >
                        {item.icon}
                      </span>
                      <span
                        className="text-center text-[11.5px] font-semibold leading-tight"
                        style={{ color: "var(--launcher-text)" }}
                      >
                        {item.label}
                      </span>
                      {item.sublabel ? (
                        <span
                          className="num -mt-1.5 text-[9.5px] font-semibold"
                          style={{ color: "var(--launcher-subtext)" }}
                        >
                          {item.sublabel}
                        </span>
                      ) : null}
                    </button>
                  ))}
                </div>
              </div>

              <button
                type="button"
                aria-label="关闭快捷记录"
                onClick={() => {
                  void hapticLight();
                  onOpenChange(false);
                }}
                style={{
                  backgroundColor: "var(--launcher-close-bg)",
                  color: "var(--launcher-close-ink)",
                  boxShadow: "0 8px 24px rgba(0, 0, 0, 0.24)",
                  opacity: visible ? 1 : 0,
                  transform: visible
                    ? "translate3d(0, 0, 0) scale(1) rotate(0deg)"
                    : "translate3d(0, 12px, 0) scale(0.82) rotate(-45deg)",
                  transition:
                    "transform 260ms cubic-bezier(0.22, 1.12, 0.36, 1), opacity 180ms ease-out",
                }}
                className="pointer-events-auto pressable mt-4 grid h-12 w-12 place-items-center rounded-full"
              >
                <X size={20} strokeWidth={2.4} />
              </button>
            </div>
          </>,
          document.body,
        )
      : null;

  return (
    <>
      {overlay}
      <CustomMealDrawer
        open={customOpen}
        onOpenChange={setCustomOpen}
        logDate={dateKey}
        defaultMealType={defaultMealTypeByHour()}
      />
      <WaterLogDrawer
        open={waterOpen}
        onOpenChange={setWaterOpen}
        dateLabel={dateKey === todayCnDateKey() ? "今日" : formatDateKeyLabel(dateKey)}
        currentMl={waterDay?.water.ml ?? 0}
        targetMl={waterDay?.water.target_ml ?? 2000}
        busy={waterMut.isPending}
        targetBusy={waterTargetMut.isPending}
        onDelta={(deltaMl) => waterMut.mutate({ delta_ml: deltaMl })}
        onSetTotal={(setMl) => waterMut.mutate({ set_ml: setMl })}
        onChangeTarget={(ml) => waterTargetMut.mutate(ml)}
      />
    </>
  );
}
