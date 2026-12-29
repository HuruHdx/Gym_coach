import { useEffect, useState } from "react";

/**
 * 监听 iOS Safari / 主屏 PWA 软键盘弹起时的可视视口底边偏移，
 * 供 `repositionInputs={false}` 的 Vaul Drawer 抬升内容区，防止键盘遮挡输入框与确认键。
 */
export function useVisualViewportBottom(active: boolean): number {
  const [bottomOffset, setBottomOffset] = useState(0);

  useEffect(() => {
    if (!active || typeof window === "undefined") {
      setBottomOffset(0);
      return;
    }
    const vv = window.visualViewport;
    if (!vv) return;

    const update = () => {
      const obscured = Math.round(window.innerHeight - (vv.height + vv.offsetTop));
      // 过滤 0~40px 的地址栏/安全区微小抖动，仅在真实软键盘抬起时补偿
      setBottomOffset(obscured > 40 ? obscured : 0);
    };
    update();
    vv.addEventListener("resize", update);
    vv.addEventListener("scroll", update);
    return () => {
      vv.removeEventListener("resize", update);
      vv.removeEventListener("scroll", update);
      setBottomOffset(0);
    };
  }, [active]);

  return bottomOffset;
}
