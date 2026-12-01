import { expect, test } from "@playwright/test";

// 랜딩 히어로 지도 - 백엔드 없이도 돈다(정적 샘플 좌표). 상호작용은
// 꺼져 있어야 하고(확대/축소 버튼·일차 필터 없음), 핀 4개(장소 3 + 숙소 1)가
// 보여야 한다.
test.describe("랜딩 히어로 지도", () => {
  test("핀 4개가 뜨고 비상호작용이다", async ({ page }) => {
    await page.goto("/");

    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    const pins = mapRoot.locator(".gonny-map-pin");
    await expect(pins).toHaveCount(4, { timeout: 15000 });

    // interactive=false면 확대/축소 버튼과 일차 필터를 그리지 않는다.
    await expect(mapRoot.locator(".maplibregl-ctrl-zoom-in")).toHaveCount(0);
    await expect(mapRoot.locator(".gonny-map-day-filter")).toHaveCount(0);
  });

  test("스크린샷 - 랜딩 히어로", async ({ page }) => {
    await page.goto("/");
    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });
    await expect(page.locator(".lp-hero-mock")).toHaveScreenshot("landing-hero-map.png", { maxDiffPixelRatio: 0.05 });
  });
});
