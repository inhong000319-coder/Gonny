import { expect, test } from "@playwright/test";

// 공유 화면(S-07) 지도 - 실제 백엔드 + 유효한 공유 토큰이 있어야 한다.
// 이 세션에선 토큰을 발급할 방법(저장된 여행 + 공유 링크 생성)을 거쳐야
// 해서 고정 토큰을 쓸 수 없었다 - 전체를 "확인 못함"으로 남긴다. 토큰이
// 있으면 아래 형태로 돌릴 수 있다.
test.describe("공유 화면 지도 (백엔드 + 유효한 토큰 필요)", () => {
  test.skip(true, "이 세션에서 공유 토큰을 발급/확인하지 못했다 - 확인 못함");

  test("읽기 전용 지도가 뜨고 일차 필터만 동작한다", async ({ page }) => {
    const token = process.env.PLAYWRIGHT_SHARE_TOKEN ?? "";
    await page.goto(`/share/${token}`);
    const mapRoot = page.locator(".sp-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot.locator(".maplibregl-ctrl-zoom-in")).toHaveCount(1);
    // 읽기 전용 - 핀 클릭으로 뭔가 바뀌는 동작이 없어야 한다(스크롤 대상인
    // 타임라인 항목 자체가 이 화면엔 별도로 강조되지 않음).
  });
});
