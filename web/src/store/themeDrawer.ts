import { create } from "zustand";

type ThemeDrawerState = {
  open: boolean;
  setOpen: (open: boolean) => void;
  openDrawer: () => void;
  closeDrawer: () => void;
};

/** 主题抽屉开关：不入库，Phase 3 Today 顶栏复用同一入口 */
export const useThemeDrawerStore = create<ThemeDrawerState>((set) => ({
  open: false,
  setOpen: (open) => set({ open }),
  openDrawer: () => set({ open: true }),
  closeDrawer: () => set({ open: false }),
}));
