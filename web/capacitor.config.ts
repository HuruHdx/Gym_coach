import type { CapacitorConfig } from "@capacitor/cli";
import { KeyboardResize } from "@capacitor/keyboard";

const config: CapacitorConfig = {
  appId: "com.gymcoach.app",
  appName: "GymCoach",
  webDir: "dist",
  server: {
    // 与后端 CORS 白名单 https://localhost 严格对齐；iOS 默认 capacitor://localhost
    androidScheme: "https",
  },
  ios: {
    // 安全区全权交由 CSS env(safe-area-inset-*) 控制，避免顶部双重留白
    contentInset: "never",
  },
  plugins: {
    Keyboard: {
      resize: KeyboardResize.Body,
      resizeOnFullScreen: true,
    },
  },
};

export default config;
