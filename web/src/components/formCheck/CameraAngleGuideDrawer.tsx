import { useEffect, useState } from "react";
import { Drawer } from "vaul";
import { Camera, CheckCircle2, ImageOff, Info } from "lucide-react";
import { hapticLight } from "../../lib/native";

export type FormCheckModeId = "squat" | "deadlift" | "bench" | "lat_pulldown";

type AngleOption = {
  badge: string;
  recommended: boolean;
  title: string;
  angle: string;
  measures: string;
  note: string;
  /** 放在 web/public/form-check/ 下的真人实拍参考图 */
  photo: string;
};

type ModeGuide = {
  id: FormCheckModeId;
  label: string;
  summary: string;
  options: [AngleOption, AngleOption];
};

const GUIDES: Record<FormCheckModeId, ModeGuide> = {
  squat: {
    id: "squat",
    label: "深蹲",
    summary: "优先看下蹲深度、杠铃垂直轨迹与起身躯干前倾",
    options: [
      {
        badge: "黄金推荐",
        recommended: true,
        title: "正侧 90°（全身入镜）",
        angle: "与身体侧面呈 45°～90°",
        measures: "深度 · 杠铃轨迹 · 重心前飘 · 躯干前倾 · 节奏与 VL%",
        note: "退后 2～3 米让头部到脚踝 + 杠铃片完整入镜，效果最全",
        photo: "/form-check/squat-side.jpg",
      },
      {
        badge: "备选可用",
        recommended: false,
        title: "正面视角",
        angle: "身体正前方",
        measures: "次数 · 离心/向心节奏 · 双侧对称 · 速度衰减",
        note: "系统会自动跳过前后偏移与前倾角，只评当前视角可见维度",
        photo: "/form-check/squat-front.jpg",
      },
    ],
  },
  deadlift: {
    id: "deadlift",
    label: "硬拉",
    summary: "优先看杠铃贴腿距离、起拉髋肩同步与下放控制",
    options: [
      {
        badge: "黄金推荐",
        recommended: true,
        title: "正侧 90°（对齐杆端）",
        angle: "与杠铃杆端对齐",
        measures: "贴腿偏移 · 起拉髋先抬 · 下放控制 · 节奏与 VL%",
        note: "确保杠铃片从地面拉到锁定全程不出画，手机放稳不晃动",
        photo: "/form-check/deadlift-side.jpg",
      },
      {
        badge: "备选可用",
        recommended: false,
        title: "前侧 45° 避架机位",
        angle: "身体斜前方 45°",
        measures: "杠铃轨迹 · 锁定节奏 · 速度衰减",
        note: "力量架旁空间窄时可用斜前方 45° 避开立柱遮挡",
        photo: "/form-check/deadlift-oblique.jpg",
      },
    ],
  },
  bench: {
    id: "bench",
    label: "卧推",
    summary: "优先拍全圆形杠铃片，精准追踪斜 J 轨迹与底部停顿",
    options: [
      {
        badge: "黄金推荐",
        recommended: true,
        title: "正侧 90°（拍全杠铃片）",
        angle: "正对卧推凳侧面",
        measures: "杠铃斜 J 轨迹 · 触胸停顿 vs 弹胸 · 粘滞点 · VL%",
        note: "横屏竖屏均可，让大杠铃片与胸口完整在画面中间；后方有保护者也能自动锁本人",
        photo: "/form-check/bench-side.jpg",
      },
      {
        badge: "备选可用",
        recommended: false,
        title: "斜前侧 45°",
        angle: "从脚侧斜前 45° 拍向胸口",
        measures: "杠铃轨迹 · 触胸控制 · 节奏与 VL%",
        note: "侧面紧贴墙或架子时，可从斜前方拍全胸口与杠铃片",
        photo: "/form-check/bench-oblique.jpg",
      },
    ],
  },
  lat_pulldown: {
    id: "lat_pulldown",
    label: "高位下拉",
    summary: "推荐斜前方 45°，同时看清杆落点、手肘下沉与后仰幅度",
    options: [
      {
        badge: "黄金推荐",
        recommended: true,
        title: "前侧 45°（斜前方）",
        angle: "坐姿斜前方 45°",
        measures: "下拉杆落点 · 手肘下沉 · 躯干后仰摆幅 · 行程衰减 · VL%",
        note: "把顶部的拉杆到腰部都拍进去，最能看清借力后仰与拉不到位",
        photo: "/form-check/pulldown-front45.jpg",
      },
      {
        badge: "备选可用",
        recommended: false,
        title: "正背面视角",
        angle: "身体正后方",
        measures: "左右手臂对称度 · 双肘下沉高度 · 节奏与 VL%",
        note: "背面看不出前后仰角度，系统会自动切换为双侧对称评估",
        photo: "/form-check/pulldown-back.jpg",
      },
    ],
  },
};

const TAB_ORDER: FormCheckModeId[] = ["squat", "deadlift", "bench", "lat_pulldown"];

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialMode: FormCheckModeId | null;
  onPickMode?: (mode: FormCheckModeId) => void;
};

export function CameraAngleGuideDrawer({ open, onOpenChange, initialMode, onPickMode }: Props) {
  const [tab, setTab] = useState<FormCheckModeId>(initialMode ?? "bench");

  useEffect(() => {
    if (open && initialMode) setTab(initialMode);
  }, [open, initialMode]);

  const guide = GUIDES[tab];

  return (
    <Drawer.Root open={open} onOpenChange={onOpenChange}>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[88dvh] max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
          <div className="flex items-center justify-between gap-2">
            <Drawer.Title className="flex items-center gap-2 text-[17px] font-bold text-[var(--text-primary)]">
              <Camera className="h-4 w-4 text-accent-text" />
              拍摄机位示例参考
            </Drawer.Title>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="pressable rounded-full px-2.5 py-1 text-[12px] font-semibold text-muted"
            >
              关闭
            </button>
          </div>
          <Drawer.Description className="mt-1 text-[12px] text-[var(--text-secondary)]">
            按真人参考构图摆放手机即可：选黄金机位数据最全，其他角度系统也会自动适配。
          </Drawer.Description>

          {/* 4 动作快速切换 */}
          <div className="mt-3 grid grid-cols-4 gap-1.5 rounded-2xl bg-[var(--bg-elevated)] p-1">
            {TAB_ORDER.map((id) => {
              const active = id === tab;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => {
                    setTab(id);
                    void hapticLight();
                  }}
                  className={`pressable rounded-xl py-1.5 text-[12px] font-bold transition-colors ${
                    active ? "bg-[var(--accent-primary)] text-accent-ink" : "text-muted"
                  }`}
                >
                  {GUIDES[id].label}
                </button>
              );
            })}
          </div>

          <div className="mt-3 flex-1 space-y-3 overflow-y-auto pr-0.5">
            <p className="text-[12px] font-medium text-muted">{guide.summary}</p>

            {guide.options.map((opt) => (
              <div
                key={opt.title}
                className={`rounded-2xl p-3 ${
                  opt.recommended
                    ? "border border-[var(--accent-primary)] bg-[var(--accent-soft)]"
                    : "smoked-glass"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <span className="text-[14px] font-bold text-ink">{opt.title}</span>
                    <span className="ml-2 text-[11px] text-muted">{opt.angle}</span>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      opt.recommended
                        ? "bg-[var(--accent-primary)] text-accent-ink"
                        : "bg-warn/15 text-warn"
                    }`}
                  >
                    {opt.badge}
                  </span>
                </div>

                {/* 真人实拍机位参考图 */}
                <AnglePhoto src={opt.photo} alt={`${guide.label} ${opt.title} 拍摄示例`} />

                <div className="mt-2.5 space-y-1 text-[12px]">
                  <p className="flex items-start gap-1.5 text-ink">
                    <CheckCircle2
                      className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                        opt.recommended ? "text-accent-text" : "text-warn"
                      }`}
                    />
                    <span>
                      <strong className="font-semibold">可测维度：</strong>
                      {opt.measures}
                    </span>
                  </p>
                  <p className="pl-5 text-[11px] leading-relaxed text-muted">{opt.note}</p>
                </div>
              </div>
            ))}

            <div className="smoked-glass flex items-start gap-2 rounded-2xl px-3.5 py-2.5 text-[11px] leading-relaxed text-muted">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent-text" />
              <span>
                通用建议：单视频时长 <strong className="text-ink">5～60 秒</strong>、体积{" "}
                <strong className="text-ink">≤ 150MB</strong>；横竖屏都可以，尽量把手机架稳、光线均匀。
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              void hapticLight();
              onPickMode?.(tab);
              onOpenChange(false);
            }}
            className="cta-primary pressable mt-3 w-full rounded-full py-3 text-[14px] font-bold"
          >
            知道了，用「{guide.label}」拍
          </button>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}

function AnglePhoto({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (failed) {
    return (
      <div className="mt-2.5 flex aspect-[4/3] w-full flex-col items-center justify-center gap-1.5 rounded-xl bg-[var(--bg-elevated)] px-4 text-center text-[11px] text-muted">
        <ImageOff className="h-5 w-5 opacity-60" />
        <span>待放入真人参考图</span>
        <code className="rounded bg-[var(--bg-canvas)] px-2 py-0.5 text-[10px]">{src}</code>
      </div>
    );
  }

  return (
    <div className="mt-2.5 overflow-hidden rounded-xl bg-black/80">
      <img
        src={src}
        alt={alt}
        loading="lazy"
        onError={() => setFailed(true)}
        className="aspect-[4/3] w-full object-cover"
      />
    </div>
  );
}
