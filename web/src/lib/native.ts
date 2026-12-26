import { Capacitor } from "@capacitor/core";
import { resolveMediaUrl } from "./api";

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

/** 组间倒计时到点轻震：App 走原生 Haptics，安卓 Web 兼容 navigator.vibrate */
export async function hapticRestDone(): Promise<void> {
  if (isNative()) {
    await hapticSuccess();
    return;
  }
  try {
    if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
      navigator.vibrate([45, 55, 90]);
    }
  } catch {
    /* iOS Safari 等不支持 vibrate 时静默降级 */
  }
}

const REST_NOTIFICATION_ID = 9001;
let restNotifPermissionAsked = false;
let restNotifSeq = 0;
let restNotifDebounceTimer: number | null = null;
let pendingRestNotifRun: (() => Promise<void>) | null = null;

/** App 原生壳注册组间休息到期本地通知（start 走 immediate 防立刻锁屏丢失；adjust 走 250ms 防抖并支持切后台 flush） */
export async function scheduleRestNotification(
  fireAtMs: number,
  opts?: { immediate?: boolean },
): Promise<void> {
  if (!isNative()) return;
  if (!Number.isFinite(fireAtMs) || fireAtMs <= Date.now() + 500) {
    // 剩余不足 0.5s 时必须主动清理旧通知与挂起防抖，防过期旧通知晚点弹出
    await cancelRestNotification();
    return;
  }
  const seq = ++restNotifSeq;
  if (restNotifDebounceTimer != null && typeof window !== "undefined") {
    window.clearTimeout(restNotifDebounceTimer);
    restNotifDebounceTimer = null;
  }
  pendingRestNotifRun = null;

  const run = async () => {
    if (seq !== restNotifSeq) return;
    try {
      const { LocalNotifications } = await import("@capacitor/local-notifications");
      if (seq !== restNotifSeq) return;
      let perm = await LocalNotifications.checkPermissions();
      if (perm.display === "prompt" && !restNotifPermissionAsked) {
        restNotifPermissionAsked = true;
        perm = await LocalNotifications.requestPermissions();
      }
      if (seq !== restNotifSeq || perm.display !== "granted") return;
      await LocalNotifications.cancel({ notifications: [{ id: REST_NOTIFICATION_ID }] });
      if (seq !== restNotifSeq) return;
      await LocalNotifications.schedule({
        notifications: [
          {
            id: REST_NOTIFICATION_ID,
            title: "组间休息结束",
            body: "准备开始下一组训练",
            schedule: { at: new Date(fireAtMs), allowWhileIdle: true },
          },
        ],
      });
    } catch {
      /* 插件不可用或权限拒绝时静默降级 */
    }
  };

  if (opts?.immediate || typeof window === "undefined") {
    await run();
    return;
  }
  pendingRestNotifRun = run;
  restNotifDebounceTimer = window.setTimeout(() => {
    restNotifDebounceTimer = null;
    const task = pendingRestNotifRun;
    pendingRestNotifRun = null;
    if (task) void task();
  }, 250);
}

/** 切后台/锁屏瞬间立刻冲刷待执行的防抖通知注册，避免 iOS 挂起 WebView 丢通知 */
export function flushRestNotification(): void {
  if (restNotifDebounceTimer != null && typeof window !== "undefined") {
    window.clearTimeout(restNotifDebounceTimer);
    restNotifDebounceTimer = null;
  }
  const task = pendingRestNotifRun;
  pendingRestNotifRun = null;
  if (task) void task();
}

/** 取消已注册的组间休息本地通知 */
export async function cancelRestNotification(): Promise<void> {
  restNotifSeq += 1;
  pendingRestNotifRun = null;
  if (restNotifDebounceTimer != null && typeof window !== "undefined") {
    window.clearTimeout(restNotifDebounceTimer);
    restNotifDebounceTimer = null;
  }
  if (!isNative()) return;
  try {
    const { LocalNotifications } = await import("@capacitor/local-notifications");
    await LocalNotifications.cancel({ notifications: [{ id: REST_NOTIFICATION_ID }] });
  } catch {
    /* 静默降级 */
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

function triggerWebDownload(
  href: string,
  filename: string,
  opts?: { openNewTab?: boolean },
): void {
  const link = document.createElement("a");
  link.download = filename;
  link.href = href;
  if (opts?.openNewTab) {
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  }
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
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

const WEB_BLOB_MAX_BYTES = 50 * 1024 * 1024;

function toAbsoluteMediaUrl(rawUrl: string): string {
  const resolved = resolveMediaUrl(rawUrl);
  if (!resolved) return "";
  if (resolved.startsWith("http://") || resolved.startsWith("https://")) {
    return resolved;
  }
  if (typeof window !== "undefined" && resolved.startsWith("/")) {
    return `${window.location.origin}${resolved}`;
  }
  return resolved;
}

/**
 * 大体积媒体（如 FormCheck 回放 MP4）保存或分享：
 * - 统一先经 resolveMediaUrl() 绝对化，避免 App 原生 downloadFile 拿到相对路径报错；
 * - App 端走 Filesystem.downloadFile 原生流式落盘到 Cache 再调 Share（加异常兜底）；
 * - Web 端超 50MB 或跨域 fetch 失败时自动回退原生 `<a download target="_blank">`，防 Safari 内存爆掉。
 */
export async function saveOrShareMediaUrl(
  url: string,
  filename: string,
  mimeType = "video/mp4",
): Promise<"saved" | "shared" | "cancelled"> {
  const resolvedUrl = toAbsoluteMediaUrl(url);
  if (!resolvedUrl) throw new Error("invalid_media_url");

  if (isNative()) {
    try {
      if (!/^https?:\/\//i.test(resolvedUrl)) {
        throw new Error("non_http_media_url");
      }
      const { Filesystem, Directory } = await import("@capacitor/filesystem");
      const { Share } = await import("@capacitor/share");
      await Filesystem.downloadFile({
        url: resolvedUrl,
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
    } catch {
      // 原生下载不可用时兜底系统浏览器打开，不让未捕获异常直接冒泡
      triggerWebDownload(resolvedUrl, filename, { openNewTab: true });
      return "saved";
    }
  }

  let blob: Blob | null = null;
  try {
    const res = await fetch(resolvedUrl);
    if (!res.ok) throw new Error("download_failed");
    const contentLen = Number(res.headers.get("content-length") || 0);
    if (Number.isFinite(contentLen) && contentLen > WEB_BLOB_MAX_BYTES) {
      triggerWebDownload(resolvedUrl, filename, { openNewTab: true });
      return "saved";
    }
    blob = await res.blob();
  } catch {
    // 跨域无 CORS 或网络策略拦截 fetch 时，回退新标签/直链下载
    triggerWebDownload(resolvedUrl, filename, { openNewTab: true });
    return "saved";
  }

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
      // 分享面板不支持或用户手势过期被拒绝时回落到常规下载
    }
  }

  const objUrl = URL.createObjectURL(blob);
  triggerWebDownload(objUrl, filename);
  window.setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
  return "saved";
}
