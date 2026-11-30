import { expect, test } from "@playwright/test";

// 한글 라벨 확인 - 랜딩 히어로 지도(서울, 백엔드 불필요)를 확대해
// 지명 라벨이 한글로 보이는지 스크린샷으로 남긴다. 부산 해운대·제주
// 애월은 실제 생성된 일정이 그 동네에 떨어진다는 보장이 없어(백엔드
// 알고리즘이 결정) 이 스펙만으로는 재현할 수 없다 - PR에 "확인 못함"으로
// 남긴다.
test.describe("지도 한글 라벨", () => {
  test("서울(경복궁 인근) 확대 시 라벨이 한글로 보인다", async ({ page }) => {
    await page.goto("/");
    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await page.waitForTimeout(4000); // 타일/글꼴 로드 여유
    await expect(mapRoot).toHaveScreenshot("seoul-gyeongbokgung-korean-labels.png", { maxDiffPixelRatio: 0.1 });
  });
});
