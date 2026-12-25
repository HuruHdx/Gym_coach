import { Capacitor } from "@capacitor/core";

export function isNative(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

export function getPlatform(): "ios" | "android" | "web" {
  try {
    const p = Capacitor.getPlatform();
    if (p === "ios" || p === "android") return p;
  } catch {
    /* ignore */
  }
  return "web";
}

export async function hapticLight(): Promise<void> {
  if (!isNative()) return;
  try {
    const { Haptics, ImpactStyle } = await import("@capacitor/haptics");
    await Haptics.impact({ style: ImpactStyle.Light });
  } catch {
    /* 低端机或插件不可用时静默降级 */
  }
}

export async function hapticSuccess(): Promise<void> {
  if (!isNative()) return;
  try {
    const { Haptics, NotificationType } = await import("@capacitor/haptics");
    await Haptics.notification({ type: NotificationType.Success });
  } catch {
    /* 低端机或插件不可用时静默降级 */
  }
}

const THEME_COLORS: Record<string, string> = {
  shadow: "#09090B",
  emerald: "#09090B",
  crimson: "#09090B",
  "light-violet": "#F2F3F9",
  lavender: "#F2F3F9",
  mint: "#09090B",
  dark: "#09090B",
};

function setMetaThemeColor(hex: string): void {
  if (typeof document === "undefined") return;
  let meta = document.querySelector('meta[name="theme-color"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.setAttribute("name", "theme-color");
    document.head.appendChild(meta);
  }
  meta.setAttribute("content", hex);
}

export async function syncNativeStatusBar(skin: string): Promise<void> {
  const hex = THEME_COLORS[skin] ?? "#09090B";
  const isLight = skin === "light-violet" || skin === "lavender";
  setMetaThemeColor(hex);
  if (!isNative()) return;
  try {
    const { StatusBar, Style } = await import("@capacitor/status-bar");
    // 暗黑主题用浅色状态栏字（Style.Dark），浅色主题用深色字（Style.Light）
    await StatusBar.setStyle({
      style: isLight ? Style.Light : Style.Dark,
    });
    if (getPlatform() === "android") {
      await StatusBar.setBackgroundColor({ color: hex });
      // 沉浸式 overlay；若低版本 WebView 未返回 safe-area-inset-top，
      // AppShell 在 Android 原生下用 max(24px, env(safe-area-inset-top)) 保底。
      await StatusBar.setOverlaysWebView({ overlay: true });
    }
  } catch {
    /* 静默降级 */
  }
}

export type NativeShellOpts = {
  canGoBack: () => boolean;
  goBack: () => void;
  onExitHint: () => void;
};

/**
 * App 内接管 Android 物理返回键：二级页 goBack；一级主 Tab 2 秒内双击退出。
 * Web 端返回空清理函数。
 */
export function initNativeShell(opts: NativeShellOpts): () => void {
  if (!isNative()) return () => undefined;

  let lastExitAt = 0;
  let disposed = false;
  let remove: (() => void) | undefined;

  void (async () => {
    try {
      const { App: CapApp } = await import("@capacitor/app");
      if (disposed) return;
      const handle = await CapApp.addListener("backButton", () => {
        if (opts.canGoBack()) {
          opts.goBack();
          return;
        }
        const now = Date.now();
        if (now - lastExitAt < 2000) {
          void CapApp.exitApp();
          return;
        }
        lastExitAt = now;
        opts.onExitHint();
      });
      if (disposed) {
        void handle.remove();
        return;
      }
      remove = () => {
        void handle.remove();
      };
    } catch {
      /* 静默降级 */
    }
  })();

  return () => {
    disposed = true;
    remove?.();
  };
}

function triggerWebDownload(dataUrl: string, filename: string): void {
  const link = document.createElement("a");
  link.download = filename;
  link.href = dataUrl;
  link.click();
}

/**
 * Web：`<a download>` 保存并返回 `"saved"`。
 * App：写缓存后呼起系统分享面板，返回 `"shared"`（用户取消分享不抛错）。
 */
export async function saveOrShareDataUrl(
  dataUrl: string,
  filename: string,
): Promise<"saved" | "shared"> {
  if (!isNative()) {
    triggerWebDownload(dataUrl, filename);
    return "saved";
  }

  try {
    const { Filesystem, Directory } = await import("@capacitor/filesystem");
    const { Share } = await import("@capacitor/share");
    const comma = dataUrl.indexOf(",");
    const base64 = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl.replace(/^data:[^;]+;base64,/, "");
    const written = await Filesystem.writeFile({
      path: filename,
      data: base64,
      directory: Directory.Cache,
    });
    try {
      await Share.share({
        title: filename,
        files: [written.uri],
      });
    } catch {
      /* 用户取消分享不作为错误 */
    }
    return "shared";
  } catch {
    // 原生路径失败时回退 Web 下载，避免海报完全不可存
    triggerWebDownload(dataUrl, filename);
    return "saved";
  }
}

/**
 * 大体积媒体（如 FormCheck 回放 MP4）保存或分享：
 * - App 端走 Filesystem.downloadFile 原生流式落盘到 Cache，再调系统 Share，彻底避开 JS Base64 内存峰值；
 * - 手机浏览器优先尝试 Web Share API（iOS Safari 可直接「存储视频」进相册），其余回退 ObjectURL 下载。
 */
export async function saveOrShareMediaUrl(
  url: string,
  filename: string,
  mimeType = "video/mp4",
): Promise<"saved" | "shared" | "cancelled"> {
  if (isNative()) {
    const { Filesystem, Directory } = await import("@capacitor/filesystem");
    const { Share } = await import("@capacitor/share");
    await Filesystem.downloadFile({
      url,
      path: filename,
      directory: Directory.Cache,
    });
    const { uri } = await Filesystem.getUri({
      path: filename,
      directory: Directory.Cache,
    });
    try {
      await Share.share({
        title: filename,
        files: [uri],
      });
      return "shared";
    } catch {
      return "cancelled";
    }
  }

  const res = await fetch(url);
  if (!res.ok) throw new Error("download_failed");
  const blob = await res.blob();

  const isMobileUa =
    typeof navigator !== "undefined" && /iPhone|iPad|iPod|Android/i.test(navigator.userAgent);
  if (
    isMobileUa &&
    typeof navigator !== "undefined" &&
    typeof navigator.canShare === "function" &&
    typeof navigator.share === "function"
  ) {
    try {
      const file = new File([blob], filename, { type: blob.type || mimeType });
      if (navigator.canShare({ files: [file] })) {
        await navigator.share({ files: [file], title: filename });
        return "shared";
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return "cancelled";
      }
      // 分享面板不支持或被拒绝时回落到常规下载
    }
  }

  const objUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objUrl;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
  return "saved";
}
