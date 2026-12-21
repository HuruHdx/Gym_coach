import { create } from "zustand";

type NutritionSheetState = {
  open: boolean;
  setOpen: (open: boolean) => void;
  openSheet: () => void;
};

export const useNutritionSheetStore = create<NutritionSheetState>((set) => ({
  open: false,
  setOpen: (open) => set({ open }),
  openSheet: () => set({ open: true }),
}));
