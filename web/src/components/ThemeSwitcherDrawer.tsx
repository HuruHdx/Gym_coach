import { Drawer } from "vaul";
import { hapticLight } from "../lib/native";
import { SKIN_LIST, SKIN_META, useSkinStore, type Skin } from "../store/skin";
import { useThemeDrawerStore } from "../store/themeDrawer";

export function ThemeSwitcherDrawer() {
  const open = useThemeDrawerStore((s) => s.open);
  const setOpen = useThemeDrawerStore((s) => s.setOpen);
  const skin = useSkinStore((s) => s.skin);
  const setSkin = useSkinStore((s) => s.setSkin);

  function pick(id: Skin) {
    setSkin(id);
    void hapticLight();
  }

  return (
    <Drawer.Root open={open} onOpenChange={setOpen} shouldScaleBackground>
      <Drawer.Portal>
        <Drawer.Overlay className="fixed inset-0 z-40 bg-black/65 backdrop-blur-md" />
        <Drawer.Content className="fixed inset-x-0 bottom-0 z-50 mx-auto flex max-w-md flex-col rounded-t-[24px] border-t border-[var(--border-subtle)] bg-[var(--bg-card)] px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-3 outline-none">
          <Drawer.Handle className="mx-auto mb-3 h-1.5 w-10 rounded-full bg-[#3F3F46]" />
          <Drawer.Title className="text-[17px] font-semibold text-[var(--text-primary)]">
            外观主题
          </Drawer.Title>
          <Drawer.Description className="mt-1 text-[13px] text-[var(--text-secondary)]">
            三套暗黑运动皮肤，切换后立即生效。
          </Drawer.Description>
          <div className="mt-4 grid gap-2.5">
            {SKIN_LIST.map((id) => {
              const meta = SKIN_META[id];
              const active = skin === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => pick(id)}
                  className={`pressable flex items-center gap-3 rounded-2xl border px-3 py-2.5 text-left ${
                    active
                      ? "border-[var(--accent-primary)] bg-[var(--bg-elevated)]"
                      : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                  }`}
                >
                  <span className="relative h-16 w-12 shrink-0 overflow-hidden rounded-xl bg-[var(--bg-canvas)]">
                    <img
                      src={meta.imageSrc}
                      alt=""
                      className="pointer-events-none absolute inset-x-0 bottom-0 h-[120%] w-full select-none object-cover object-top"
                    />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-[15px] font-semibold text-[var(--text-primary)]">
                      {meta.label}
                    </span>
                    <span className="mt-0.5 block text-[12px] text-[var(--text-secondary)]">
                      {meta.subtitle}
                    </span>
                  </span>
                  <span
                    className="h-3.5 w-3.5 shrink-0 rounded-full"
                    style={{ backgroundColor: meta.accentHex }}
                    aria-hidden
                  />
                </button>
              );
            })}
          </div>
        </Drawer.Content>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
