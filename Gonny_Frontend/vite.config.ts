import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // maplibre-gl은 자체 웹 워커를 번들에 포함한다 - Vite dev 서버의 의존성
  // 사전 번들링(esbuild)이 그 워커 파일을 못 찾는 경고를 내서 제외한다.
  // (프로덕션 vite build에는 영향 없음 - 이미 확인함.)
  optimizeDeps: {
    exclude: ["maplibre-gl"],
  },
  server: {
    proxy: {
      "/api": {
        target: "http://backend:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api\/v1/, ""),
      },
    },
  },
});
