import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";
import path from "node:path";

export default defineConfig(({ mode }) => {
  const isApp = mode === "app";
  return {
    plugins: [
      react(),
      // App/WebView 模式关掉 PWA，避免 SW 缓存锁死；Web H5 保留
      ...(!isApp
        ? [
            VitePWA({
              registerType: "autoUpdate",
              manifest: {
                name: "Gym Coach",
                short_name: "GymCoach",
                theme_color: "#f5f4fa",
                background_color: "#f5f4fa",
                display: "standalone",
                start_url: "/",
              },
              workbox: {
                navigateFallbackDenylist: [/^\/api/, /^\/static/],
              },
            }),
          ]
        : []),
    ],
    resolve: {
      alias: { "@": path.resolve(__dirname, "src") },
    },
    build: {
      // 兼顾老旧 Android WebView / iOS 14+
      target: ["es2020", "chrome87", "safari14"],
    },
    server: {
      fs: { allow: [".."] },
      host: "127.0.0.1",
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          changeOrigin: true,
        },
        "/static": {
          target: "http://127.0.0.1:8000",
          changeOrigin: true,
        },
      },
    },
  };
});
