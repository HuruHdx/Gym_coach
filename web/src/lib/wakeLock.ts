import { useEffect } from "react";

type WakeLockSentinelLike = {
  released: boolean;
  release: () => Promise<void>;
  addEventListener?: (type: "release", listener: () => void) => void;
  removeEventListener?: (type: "release", listener: () => void) => void;
};

type NavigatorWithWakeLock = Navigator & {
  wakeLock?: {
    request: (type: "screen") => Promise<WakeLockSentinelLike>;
  };
};

/**
 * 训练中自动保持屏幕常亮（Screen Wake Lock API）：
 * - 进入 workoutLive 时申请锁（带并发互斥防重复请求漏放）；
 * - 切后台或系统在前台主动释放后，仍处于前台训练态时自动续锁；
 * - 结束训练、离开页面或浏览器不支持时安全释放/静默降级。
 */
export function useScreenWakeLock(active: boolean) {
  useEffect(() => {
    if (!active || typeof navigator === "undefined" || typeof document === "undefined") {
      return;
    }
    const nav = navigator as NavigatorWithWakeLock;
    if (!nav.wakeLock?.request) return;

    let disposed = false;
    let sentinel: WakeLockSentinelLike | null = null;
    let pending: Promise<void> | null = null;
    let retryTimer: number | null = null;
    let intentionalRelease = false;

    const clearRetry = () => {
      if (retryTimer != null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const onSentinelRelease = () => {
      sentinel = null;
      if (intentionalRelease || disposed || document.visibilityState !== "visible") {
        return;
      }
      // 系统在前台主动释放（如短暂省电策略）：延迟 1s 尝试续锁，避免被拒绝时死循环刷接口
      clearRetry();
      retryTimer = window.setTimeout(() => {
        retryTimer = null;
        if (!disposed && document.visibilityState === "visible") {
          void acquire();
        }
      }, 1000);
    };

    const acquire = () => {
      if (disposed || document.visibilityState !== "visible") return Promise.resolve();
      if (sentinel && !sentinel.released) return Promise.resolve();
      if (pending) return pending;

      pending = (async () => {
        try {
          const next = await nav.wakeLock!.request("screen");
          if (disposed || document.visibilityState !== "visible") {
            intentionalRelease = true;
            void next.release().catch(() => undefined);
            return;
          }
          intentionalRelease = false;
          next.addEventListener?.("release", onSentinelRelease);
          sentinel = next;
        } catch {
          /* 省电模式或权限策略拒绝时静默降级 */
        } finally {
          pending = null;
        }
      })();
      return pending;
    };

    const release = () => {
      clearRetry();
      intentionalRelease = true;
      const cur = sentinel;
      sentinel = null;
      if (cur) {
        cur.removeEventListener?.("release", onSentinelRelease);
        if (!cur.released) {
          void cur.release().catch(() => undefined);
        }
      }
    };

    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void acquire();
      } else {
        release();
      }
    };

    void acquire();
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", onVisibility);
      release();
    };
  }, [active]);
}
