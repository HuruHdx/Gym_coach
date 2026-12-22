import { create } from "zustand";
import { persist } from "zustand/middleware";

/** 对齐 DESIGN_SYSTEM.md 的 data-theme（3 暗 + 1 浅） */
export type Skin = "shadow" | "emerald" | "crimson" | "light-violet";

export type SkinMeta = {
  id: Skin;
  label: string;
  subtitle: string;
  accentHex: string;
  accentInk: string;
  imageSrc: string;
  /** 破框立绘尺寸/偏移；武藏 1:1，其余 3:4 */
  heroImgClass?: string;
  isLight?: boolean;
};

export const SKIN_LIST: Skin[] = ["shadow", "emerald", "crimson", "light-violet"];

export const SKIN_META: Record<Skin, SkinMeta> = {
  shadow: {
    id: "shadow",
    label: "孤行暗影",
    subtitle: "暗黑 · 冰川蓝",
    accentHex: "#38BDF8",
    accentInk: "#09090B",
    imageSrc: "/skins/shadow-blue.webp",
    heroImgClass: "h-[108%] right-[-16px]",
  },
  emerald: {
    id: "emerald",
    label: "极道重铁",
    subtitle: "暗黑 · 翡翠绿",
    accentHex: "#10B981",
    accentInk: "#09090B",
    imageSrc: "/skins/emerald-musashi.webp",
    heroImgClass: "h-[112%] right-[-54px]",
  },
  crimson: {
    id: "crimson",
    label: "狂战余烬",
    subtitle: "暗黑 · 冷冽赤红",
    accentHex: "#DC2626",
    accentInk: "#FAFAFA",
    imageSrc: "/skins/crimson-a.webp",
    heroImgClass: "h-[110%] right-[-14px]",
  },
  "light-violet": {
    id: "light-violet",
    label: "冰曜紫",
    subtitle: "浅色 · 皇家电紫",
    accentHex: "#5B3DF5",
    accentInk: "#FFFFFF",
    imageSrc: "/skins/light-violet.webp",
    heroImgClass: "h-[112%] right-[-16px]",
    isLight: true,
  },
};

const LEGACY: Record<string, Skin> = {
  lavender: "light-violet",
  light: "light-violet",
  mint: "emerald",
  dark: "shadow",
  court: "shadow",
  cobalt: "emerald",
  ember: "crimson",
};

type SkinState = {
  skin: Skin;
  setSkin: (s: Skin) => void;
};

function normalize(raw: unknown): Skin {
  if (raw === "shadow" || raw === "emerald" || raw === "crimson" || raw === "light-violet") {
    return raw;
  }
  if (typeof raw === "string" && raw in LEGACY) return LEGACY[raw];
  return "shadow";
}

const imageCache = new Map<string, HTMLImageElement>();
let idleScheduled = false;

function loadSkinImage(src: string): HTMLImageElement {
  const cached = imageCache.get(src);
  if (cached) return cached;
  const img = new Image();
  img.src = src;
  imageCache.set(src, img);
  void img.decode?.().catch(() => {
    /* 解码失败时仍保留已发起的请求，避免二次闪烁 */
  });
  return img;
}

function scheduleIdle(task: () => void): void {
  const ric = (
    window as Window & {
      requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number;
    }
  ).requestIdleCallback;
  if (typeof ric === "function") {
    ric(task, { timeout: 1200 });
    return;
  }
  window.setTimeout(task, 300);
}

/** 幂等预加载：当前皮肤立即解码，其余空闲时静默缓存 Image 实例 */
export function preloadSkinImages(activeSkin: Skin): void {
  if (typeof window === "undefined") return;
  const active = normalize(activeSkin);
  loadSkinImage(SKIN_META[active].imageSrc);

  const rest = SKIN_LIST.filter((id) => id !== active).map((id) => SKIN_META[id].imageSrc);
  if (rest.every((src) => imageCache.has(src))) return;
  if (idleScheduled) {
    rest.forEach((src) => loadSkinImage(src));
    return;
  }
  idleScheduled = true;
  scheduleIdle(() => {
    rest.forEach((src) => loadSkinImage(src));
  });
}

export const useSkinStore = create<SkinState>()(
  persist(
    (set) => ({
      skin: "shadow",
      setSkin: (skin) => set({ skin: normalize(skin) }),
    }),
    {
      name: "gym-skin",
      merge: (persisted, current) => {
        const p = (persisted || {}) as Partial<SkinState>;
        return { ...current, ...p, skin: normalize(p.skin ?? current.skin) };
      },
    },
  ),
);
