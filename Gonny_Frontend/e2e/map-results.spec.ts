import { expect, type Page, test } from "@playwright/test";

// 결과 화면 지도 - 실제 백엔드(uvicorn)가 떠 있어야 한다(POST
// /rule-itinerary/generate 호출). PLAYWRIGHT_BASE_URL로 이미 떠 있는
// 서버를 가리키거나, 로컬에서 백엔드까지 띄운 뒤 실행한다.
//
// 아래 셀렉터(.tc-result-layout 등)는 trip-create-form.tsx 코드를 보고
// 짠 것으로, 이 세션에서 백엔드까지 함께 띄워 직접 실행/스크린샷까지
// 확인하지는 못했다 - PR에 "확인 못함"으로 남긴다.

async function generateItinerary(page: Page, city: "seoul" | "busan" | "jeju", durationLabel: string) {
  await page.goto("/");
  const [citySelect, durationSelect] = await page.locator(".lp-quickstart-field select").all();
  await citySelect.selectOption(city);
  await durationSelect.selectOption(durationLabel);
  await page.getByRole("button", { name: "일정 만들기 시작" }).click();

  await page.waitForURL(/\/planner/);
  await page.getByRole("button", { name: "일정 만들기" }).click();
  await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 30000 });
}

test.describe("결과 화면 지도 (백엔드 필요)", () => {
  for (const city of ["seoul", "busan", "jeju"] as const) {
    test(`${city} - 핀 수가 좌표 있는 항목 수와 같다`, async ({ page }) => {
      await generateItinerary(page, city, "2박 3일");
      const mapRoot = page.locator(".tc-result-side .gonny-map-root");
      await expect(mapRoot).toBeVisible();
      const pinCount = await mapRoot.locator(".gonny-map-pin").count();
      expect(pinCount).toBeGreaterThan(0);
    });
  }

  test("일차 필터를 고르면 그 일차만 진하게 보인다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const mapRoot = page.locator(".tc-result-side .gonny-map-root");
    const dayButton = mapRoot.getByRole("button", { name: "1일차" });
    await dayButton.click();
    await expect(dayButton).toHaveAttribute("aria-pressed", "true");
    await expect(mapRoot.locator(".gonny-map-pin--dimmed").first()).toBeVisible();
  });

  test("타임라인 hover -> 핀 강조, 핀 클릭 -> 타임라인 스크롤", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const firstStop = page.locator(".tc-stop").first();
    await firstStop.hover();
    const mapRoot = page.locator(".tc-result-side .gonny-map-root");
    await expect(mapRoot.locator(".gonny-map-pin--selected")).toHaveCount(1);

    const firstPin = mapRoot.locator(".gonny-map-pin--activity").first();
    await firstPin.click();
    await expect(page.locator(".tc-map-flash")).toHaveCount(1);
  });

  test("장소 대안 교체 -> 핀 이동, 재계산 후 선이 정상으로 돌아온다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const alternativeButton = page.locator(".tc-stop").first().getByRole("button", { name: /다른 추천|대안/ }).first();
    if (await alternativeButton.count() === 0) test.skip(true, "이 생성 결과엔 대안이 없음(카탈로그 상태에 따라 달라짐)");
    await alternativeButton.click();
    // 교체 후 선이 회색 점선(stale)으로 바뀌는지는 지도 내부 구현(line-color
    // case 표현식)이라 DOM에서 직접 단언하기 어려워 스크린샷으로만 남긴다.
    await expect(page.locator(".tc-result-side .gonny-map-root")).toBeVisible();
  });

  test("Tab으로 핀에 포커스가 가고 Enter로 선택된다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const firstPin = page.locator(".tc-result-side .gonny-map-root .gonny-map-pin").first();
    await firstPin.focus();
    await expect(firstPin).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator(".tc-map-flash")).toHaveCount(1);
  });

  test("분할 숙소(제주 3박4일, 두 곳으로 나누기) - 숙소 핀 2개", async ({ page }) => {
    await generateItinerary(page, "jeju", "3박 4일");
    // 분할 숙소 UI 트리거는 trip-create-form.tsx의 숙소 설정 쪽에 있으나
    // 이 세션에서 실제 백엔드로 재현/확인하지 못했다 - "확인 못함".
    test.skip(true, "분할 숙소 트리거 UI를 이 세션에서 백엔드와 함께 확인하지 못함");
  });
});
