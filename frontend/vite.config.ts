import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

const djangoProxy = {
  target: "http://127.0.0.1:8000",
  changeOrigin: true,
};

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      "/api": djangoProxy,
      "/runtime/three": djangoProxy,
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
