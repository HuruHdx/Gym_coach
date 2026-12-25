import { useEffect, useState } from "react";
import { Drawer } from "vaul";
import { Camera, CheckCircle2, ImageOff, Info } from "lucide-react";
import { hapticLight } from "../../lib/native";

export type FormCheckModeId = "squat" | "deadlift" | "bench" | "lat_pulldown";
export type FormCheckViewId = "side" | "oblique" | "front" | "back";

type AngleOption = {
  view: FormCheckViewId;
  shortLabel: string;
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
    summary: "侧方视角评估深度、躯干倾角与重心轨迹；正背视角评估双膝对齐与对称度",
    options: [
      {
        view: "side",
        shortLabel: "侧方视角",
        badge: "推荐视角",
        recommended: true,
        title: "正侧 90°",
        angle: "侧面 45°～90°",
        measures: "下蹲深度 · 躯干前倾角 · 膝角 · 杠铃垂直轨迹 · VL%",
        note: "全身与杠铃完整入镜（头顶至脚踝），可获取完整下肢与轨迹指标。",
        photo: "/form-check/squat-side.jpg",
      },
      {
        view: "front",
        shortLabel: "正背视角",
        badge: "可选视角",
        recommended: false,
        title: "正面 / 背面视角",
        angle: "正前方或正后方",
        measures: "膝踝对齐 · 骨盆与双肩水平 · 节奏与 VL%",
        note: "专注评估膝内扣与左右重心偏移，自动跳过侧向偏移与前倾角指标。",
        photo: "/form-check/squat-front.jpg",
      },
    ],
  },
  deadlift: {
    id: "deadlift",
    label: "硬拉",
    summary: "优先侧方视角，评估杠铃贴腿轨迹、起拉髋肩同步与下放控制",
    options: [
      {
        view: "side",
        shortLabel: "侧方视角",
        badge: "推荐视角",
        recommended: true,
        title: "正侧 90°",
        angle: "对齐杠铃杆端",
        measures: "贴腿偏移 · 起拉髋肩同步 · 躯干角 · 节奏与 VL%",
        note: "确保杠铃从离地至锁定全程完整入镜，机位保持静止。",
        photo: "/form-check/deadlift-side.jpg",
      },
      {
        view: "side",
        shortLabel: "斜前视角",
        badge: "可选视角",
        recommended: false,
        title: "斜前 45°",
        angle: "斜前方 45°",
        measures: "杠铃轨迹 · 锁定节奏 · VL%",
        note: "器械架空间受限时可采用斜前 45° 避开立柱遮挡。",
        photo: "/form-check/deadlift-oblique.jpg",
      },
    ],
  },
  bench: {
    id: "bench",
    label: "卧推",
    summary: "优先侧方或斜前视角，完整呈现杠铃片与胸口以追踪斜 J 轨迹",
    options: [
      {
        view: "side",
        shortLabel: "侧方视角",
        badge: "推荐视角",
        recommended: true,
        title: "正侧 90°",
        angle: "正对卧推凳侧面",
        measures: "斜 J 轨迹 · 触胸停顿 · 向心速度 · VL%",
        note: "杠铃片与胸口位于画面主体区域；画面中存在保护者时可自动锁定主训练者。",
        photo: "/form-check/bench-side.jpg",
      },
      {
        view: "side",
        shortLabel: "斜前视角",
        badge: "可选视角",
        recommended: false,
        title: "斜前 45°",
        angle: "脚侧斜前 45°",
        measures: "杠铃轨迹 · 触胸控制 · 节奏与 VL%",
        note: "侧面紧靠墙体或力量架时，可改用斜前 45° 确保杠铃片完整入镜。",
        photo: "/form-check/bench-oblique.jpg",
      },
    ],
  },
  lat_pulldown: {
    id: "lat_pulldown",
    label: "高位下拉",
    summary: "斜前视角侧重后仰控制与下拉路线；背面视角侧重双臂对称与肘部角度",
    options: [
      {
        view: "oblique",
        shortLabel: "斜前视角",
        badge: "推荐视角",
        recommended: true,
        title: "斜前 45°",
        angle: "坐姿斜前方 45°",
        measures: "躯干后仰幅度 · 肘部角度 · 下拉轨迹与行程 · VL%",
        note: "顶部拉杆至髋部完整入镜，便于评估后仰代偿与拉杆落点。",
        photo: "/form-check/pulldown-front45.jpg",
      },
      {
        view: "back",
        shortLabel: "背面视角",
        badge: "可选视角",
        recommended: false,
        title: "正背面视角",
        angle: "身体正后方",
        measures: "双臂对称度 · 左右肘角 · 双肘高度差 · 节奏与 VL%",
        note: "专注评估双侧发力对称与耸肩/高低肘代偿，自动隐藏杆中轨迹。",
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
  onPickMode?: (mode: FormCheckModeId, view?: FormCheckViewId) => void;
};

export function CameraAngleGuideDrawer({ open, onOpenChange, initialMode, onPickMode }: Props) {
  const [tab, setTab] = useState<FormCheckModeId>(initialMode ?? "bench");

  useEffect(() => {
    if (open && initialMode) setTab(initialMode);
  }, [open, initialMode]);

  const guide = GUIDES[tab];
  const needsExplicitView = tab === "squat" || tab === "lat_pulldown";

  return (
    <Drawer.Root open={open} onOpenChange={onOpenChange}>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-[var(--mask)] backdrop-blur-md" />
        <Drawer.Content className="smoked-glass-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[88dvh] max-w-md flex-col rounded-t-[28px] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1 w-10 rounded-full bg-[var(--handle-bg)]" />
          <div className="flex items-center justify-between gap-2">
            <Drawer.Title className="flex items-center gap-2 text-[17px] font-bold text-[var(--text-primary)]">
              <Camera className="h-4 w-4 text-accent-text" />
              视频视角参考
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
            不同视角对应不同的生物力学评估维度，上传前请按视频实际机位选择对应视角。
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

          <div data-vaul-no-drag className="mt-3 flex-1 space-y-3 overflow-y-auto pr-0.5">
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
                <AnglePhoto src={opt.photo} alt={`${guide.label} ${opt.title} 视角参考`} />

                <div className="mt-2.5 space-y-1 text-[12px]">
                  <p className="flex items-start gap-1.5 text-ink">
                    <CheckCircle2
                      className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                        opt.recommended ? "text-accent-text" : "text-warn"
                      }`}
                    />
                    <span>
                      <strong className="font-semibold">评估维度：</strong>
                      {opt.measures}
                    </span>
                  </p>
                  <p className="pl-5 text-[11px] leading-relaxed text-muted">{opt.note}</p>
                </div>

                {needsExplicitView && onPickMode && (
                  <button
                    type="button"
                    onClick={() => {
                      void hapticLight();
                      onPickMode(tab, opt.view);
                      onOpenChange(false);
                    }}
                    className="smoked-glass pressable mt-2.5 w-full rounded-full py-2 text-[12px] font-semibold text-accent-text"
                  >
                    选用此视角（{opt.shortLabel}）
                  </button>
                )}
              </div>
            ))}

            <div className="smoked-glass flex items-start gap-2 rounded-2xl px-3.5 py-2.5 text-[11px] leading-relaxed text-muted">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent-text" />
              <span>
                通用规格：单段视频时长 <strong className="text-ink">5～60 秒</strong>，体积不超过{" "}
                <strong className="text-ink">300MB</strong>；横竖屏均可，保持画面稳定与光线充足。
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              void hapticLight();
              onPickMode?.(tab, needsExplicitView ? undefined : "side");
              onOpenChange(false);
            }}
            className="cta-primary pressable mt-3 w-full rounded-full py-3 text-[14px] font-bold"
          >
            选用「{guide.label}」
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
        <span>暂无参考图</span>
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
