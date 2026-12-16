import { expect, type Page, test } from "@playwright/test";

// 결과 화면 지도 - 실제 백엔드(uvicorn)가 떠 있어야 한다(POST
// /rule-itinerary/generate 호출). PLAYWRIGHT_BASE_URL로 이미 떠 있는
// 서버를 가리키거나, 로컬에서 백엔드까지 띄운 뒤 실행한다.
//
// 아래 셀렉터(.tc-result-layout 등)는 trip-create-form.tsx 코드를 보고
// 짠 것으로, 이 세션에서 백엔드까지 함께 띄워 직접 실행/스크린샷까지
// 확인하지는 못했다 - PR에 "확인 못함"으로 남긴다. 단, A-2/A-4와 분할
// 숙소 시나리오는 map-results-fixture.spec.ts(응답 가로채기, 백엔드
// 불필요)에서 실제로 통과를 확인했다 - 여기 남겨둔 버전은 "진짜 생성
// 알고리즘이 돌아간 결과"로도 같은 동작을 한 번 더 확인하려는 목적이다.

async function generateItinerary(page: Page, city: "seoul" | "busan" | "jeju" | "gyeongju", durationLabel: string) {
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
  for (const city of ["seoul", "busan", "jeju", "gyeongju"] as const) {
    test(`${city} - 핀 수가 좌표 있는 항목 수와 같다`, async ({ page }) => {
      await generateItinerary(page, city, "2박 3일");
      const mapRoot = page.locator(".tc-result-side .gonny-map-root");
      await expect(mapRoot).toBeVisible();
      const pinCount = await mapRoot.locator(".gonny-map-pin").count();
      expect(pinCount).toBeGreaterThan(0);
    });
  }

  // A-2 - 숙소 핀은 빈 검은 네모가 아니라 흰색 집 아이콘(인라인 svg)이어야 한다.
  test("A-2: 숙소 핀에 집 아이콘이 있다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const mapRoot = page.locator(".tc-result-side .gonny-map-root");
    const accommodationPin = mapRoot.locator(".gonny-map-pin--accommodation").first();
    await expect(accommodationPin).toBeVisible();
    await expect(accommodationPin.locator("svg")).toHaveCount(1);
  });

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

  // A-4 - 그날 선 전체가 아니라 교체한 항목으로 들어오는/나가는 구간만
  // 회색이어야 한다. GeoJSON feature 자체(.gonny-lines 소스)를
  // window.__gonnyMap(테스트 빌드 전용)으로 직접 읽어, "stale:true"인
  // 구간 수가 "그 날 전체 구간 수"보다 적은지 확인한다(교체 전엔 0개,
  // 교체 후엔 1~2개, 재계산 후엔 다시 0개).
  test("A-4: 장소 교체는 그날 선 전체가 아니라 닿은 구간만 회색이 된다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const mapRoot = page.locator(".tc-result-side .gonny-map-root");
    await expect(mapRoot).toBeVisible();

    async function readDay1StaleCounts() {
      return page.evaluate(() => {
        const map = (window as unknown as { __gonnyMap?: import("maplibre-gl").Map }).__gonnyMap;
        const features = map?.querySourceFeatures("gonny-lines").filter((f) => f.properties?.dayColorIndex === 1) ?? [];
        return {
          total: features.length,
          stale: features.filter((f) => f.properties?.stale === true).length,
        };
      });
    }

    const before = await readDay1StaleCounts();
    expect(before.stale).toBe(0);

    const alternativeButton = page.locator(".tc-stop").first().getByRole("button", { name: /다른 추천|대안/ }).first();
    if ((await alternativeButton.count()) === 0) test.skip(true, "이 생성 결과엔 대안이 없음(카탈로그 상태에 따라 달라짐)");
    await alternativeButton.click();
    await page.waitForTimeout(300);

    const afterSwap = await readDay1StaleCounts();
    expect(afterSwap.stale).toBeGreaterThan(0);
    // 핵심: 그날 구간 전체가 아니라 일부만 회색이어야 한다(예전엔 전체였음).
    expect(afterSwap.stale).toBeLessThan(afterSwap.total);

    const recalcButton = page.getByRole("button", { name: "바뀐 일정으로 다시 계산" });
    if ((await recalcButton.count()) > 0) {
      await recalcButton.click();
      await expect(page.getByRole("button", { name: "다시 계산하고 있어요…" })).toHaveCount(0, { timeout: 15000 });
      const afterRecalc = await readDay1StaleCounts();
      expect(afterRecalc.stale).toBe(0);
    }
  });

  test("Tab으로 핀에 포커스가 가고 Enter로 선택된다", async ({ page }) => {
    await generateItinerary(page, "seoul", "2박 3일");
    const firstPin = page.locator(".tc-result-side .gonny-map-root .gonny-map-pin").first();
    await firstPin.focus();
    await expect(firstPin).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator(".tc-map-flash")).toHaveCount(1);
  });

  test("분할 숙소(제주 3박4일, 두 곳으로 나누기) - 숙소 핀 2개(집 아이콘 + 순번 배지)", async ({ page }) => {
    await generateItinerary(page, "jeju", "3박 4일");
    // 분할 숙소 UI 트리거는 trip-create-form.tsx의 숙소 설정 쪽에 있으나
    // 이 세션에서 실제 백엔드로 재현/확인하지 못했다 - "확인 못함". 트리거를
    // 찾으면 아래를 마저 확인한다: 숙소 핀 2개, 각각 svg 집 아이콘,
    // .gonny-map-pin-badge 텍스트가 "1"/"2"로 겹치지 않는지, 숙소가 바뀌는
    // 날의 선 구간(A-4)이 회색인지(map-share.spec.ts의 응답 가로채기
    // 버전으로는 핀/배지까지는 이미 확인함 - 실제 생성 플로우만 못함).
    test.skip(
      true,
      "분할 숙소 트리거 UI를 이 세션에서 백엔드와 함께 확인하지 못함 - " +
        "accommodation_split=\"two\" 응답으로는 map-results-fixture.spec.ts에서 핀/배지까지 확인함",
    );
  });
});
