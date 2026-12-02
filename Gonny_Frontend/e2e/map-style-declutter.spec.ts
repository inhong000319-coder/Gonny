import { expect, test } from "@playwright/test";

// 지도를 조용하게(A-1) - 건물 외곽선 축소, 도로명 라벨 정리, 한글
// 라벨의 세로 쌓임 방지 결과를 실제 타일로 확인한다. 랜딩 히어로 지도
// (백엔드 불필요, 항상 뜨는 지도)의 window.__gonnyMap(테스트 빌드
// 전용 - map-korean-labels.spec.ts와 같은 메커니즘)으로 카메라를
// 경복궁 일대(줌 14.5)·해운대(줌 14)로 직접 옮겨 스크린샷을 남긴다 -
// 실제 생성된 일정이 이 동네에 떨어진다는 보장이 없어(백엔드 알고리즘이
// 결정) 핀/선 내용과 무관하게 스타일 자체만 본다.
//
// jumpTo를 테스트가 직접 호출하는 건 React 바깥의 명령형 호출이라
// data-map-state(gonny-map-core.tsx의 자체 effect에서만 갱신)가 이
// 이동을 모른다 - 이 지점만은 MapLibre의 idle+areTilesLoaded()를 직접
// 기다려 새 위치의 타일이 다 뜬 뒤에 스크린샷을 찍는다.
async function jumpAndWaitForTiles(
  page: import("@playwright/test").Page,
  center: [number, number],
  zoom: number,
): Promise<void> {
  await page.evaluate(
    ({ center, zoom }) =>
      new Promise<void>((resolve) => {
        const map = (window as unknown as { __gonnyMap?: import("maplibre-gl").Map }).__gonnyMap;
        if (!map) {
          resolve();
          return;
        }
        const waitForIdleTiles = () => {
          if (map.areTilesLoaded()) {
            resolve();
          } else {
            map.once("idle", waitForIdleTiles);
          }
        };
        map.once("idle", waitForIdleTiles);
        map.jumpTo({ center, zoom });
      }),
    { center, zoom },
  );
}

test.describe("지도 스타일 정리(A-1)", () => {
  test("경복궁 일대(줌 14.5) - 건물·도로명이 정리되고 라벨이 세로로 쌓이지 않는다", async ({ page }) => {
    await page.goto("/");
    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    await jumpAndWaitForTiles(page, [126.977041, 37.579617], 14.5);

    await expect(mapRoot).toHaveScreenshot("gyeongbokgung-style-declutter.png", { maxDiffPixelRatio: 0.1 });
  });

  test("해운대(줌 14) - 건물·도로명이 정리되고 라벨이 세로로 쌓이지 않는다", async ({ page }) => {
    await page.goto("/");
    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    await jumpAndWaitForTiles(page, [129.1604, 35.1587], 14);

    await expect(mapRoot).toHaveScreenshot("haeundae-style-declutter.png", { maxDiffPixelRatio: 0.1 });
  });
});
