import { defineConfig, devices } from "@playwright/test";

// 이 저장소 최초의 Playwright 설정 - 지도 기능(결과/상세/공유/랜딩) 검증용.
// 결과/상세/공유 화면 테스트는 실제 백엔드(uvicorn)가 떠 있어야 한다 -
// VITE_API_BASE_URL이 가리키는 서버를 직접 띄운 뒤 실행한다. 랜딩/실패
// 폴백 테스트는 프론트 단독(mock 백엔드 응답 불필요)으로도 돈다.
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL ?? "http://localhost:5173",
    trace: "on-first-retry",
  },
  projects: [
    {
      name: "desktop-1440",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
  ],
  // dev 서버(vite dev)가 아니라 프로덕션 빌드(vite build && vite preview)로
  // 띄운다 - maplibre-gl의 워커가 Vite dev 서버의 esbuild 의존성
  // 사전 번들링과 충돌해 "Worker failed to load"가 간헐적으로 나는 문제를
  // 피한다(실제 프로덕션 빌드에선 재현 안 됨 - npm run build로 확인함).
  webServer: process.env.PLAYWRIGHT_BASE_URL
    ? undefined
    : {
        // --mode test로 .env.test(VITE_EXPOSE_MAP_DEBUG=true)를 추가로 읽는다 -
        // 한글 라벨 확인(e2e/map-korean-labels.spec.ts)에 필요한 window.__gonnyMap
        // 노출은 이 테스트 빌드에만 있고 실제 배포 빌드(npm run build)에는 없다.
        command: "npm run build -- --mode test && npm run preview -- --port 5173",
        url: "http://localhost:5173",
        reuseExistingServer: !process.env.CI,
        timeout: 60000,
      },
});
