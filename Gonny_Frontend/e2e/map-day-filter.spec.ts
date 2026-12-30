import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Locator, type Page, test } from "@playwright/test";
import { loginViaDemoFlow } from "./auth-helpers";

// 지도 일차 필터(F1 버그 1) - 숙소 핀은 특정 일차에 속하지 않으므로
// ① 필터 버튼에 "0일차"가 없고 ② 일차를 골라도 숙소 핀은 흐려지지 않으며
// (분할 숙소면 그날 출발·도착 숙소만 진하게) ③ 일차를 고르면 화면 범위에
// 진하게 남은 숙소 핀도 들어간다. 결과·공유·상세 세 화면 모두 응답
// 가로채기로 백엔드 없이 돈다.

const dirname = path.dirname(fileURLToPath(import.meta.url));
const fixtureOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8"));
const fixtureSeoul = JSON.parse(readFileSync(path.join(dirname, "fixtures/seoul-2n3d-friend.json"), "utf-8"));
const fixtureJejuSplit = JSON.parse(readFileSync(path.join(dirname, "fixtures/jeju-3n4d-friend-split.json"), "utf-8"));

const DIMMED = /gonny-map-pin--dimmed/;

async function waitForMapReady(mapRoot: Locator) {
  await expect(mapRoot).toBeVisible({ timeout: 15000 });
  await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });
}

async function readFilterButtonNames(mapRoot: Locator): Promise<string[]> {
  return mapRoot
    .getByRole("group", { name: "일차 필터" })
    .getByRole("button")
    .evaluateAll((els) => els.map((el) => (el.textContent ?? "").trim()));
}

async function generateFixtureItinerary(page: Page, city: "서울" | "제주", itineraryFixture: unknown) {
  await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
  );
  await page.route(/:8000\/rule-itinerary\/generate$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(itineraryFixture) }),
  );

  await page.goto("/planner");
  await page.getByRole("radio", { name: city }).click();
  // 단계 제목 확인은 map-results-fixture.spec.ts와 같은 방식.
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("여행 스타일", { exact: true })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("확인 및 생성")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "일정 만들기" }).click();
  await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 15000 });
  const mapRoot = page.locator(".tc-result-side .gonny-map-root");
  await waitForMapReady(mapRoot);
  return mapRoot;
}

// 지도 카메라(fitBounds 애니메이션)가 끝난 뒤의 화면 범위에 그 좌표가
// 들어 있는지 - 테스트 빌드에서만 노출되는 window.__gonnyMap으로 읽는다.
async function boundsContain(page: Page, lngLat: [number, number]): Promise<boolean> {
  return page.evaluate(([lng, lat]) => {
    const map = (window as unknown as { __gonnyMap?: import("maplibre-gl").Map }).__gonnyMap;
    if (!map || map.isMoving()) return false;
    return map.getBounds().contains([lng, lat]);
  }, lngLat);
}

// 공유·상세 화면용 - 1박째 숙소1, 2박째 숙소2(분할). 상세·공유 화면은
// "d일차의 첫 구간은 d-1박째 숙소, 마지막 구간은 d박째 숙소" 규칙이라
// 1일차는 숙소1만, 2일차는 숙소1(출발)·숙소2(도착)가 모두 그날 숙소다.
const SPLIT_STAYS = [
  { stay_index: 0, start_night: 1, nights: 1, accommodation_id: "acc-1", accommodation_name: "테스트 호텔 1", accommodation_type: "호텔", latitude: 37.58, longitude: 126.98 },
  { stay_index: 1, start_night: 2, nights: 1, accommodation_id: "acc-2", accommodation_name: "테스트 호텔 2", accommodation_type: "호텔", latitude: 37.52, longitude: 127.05 },
];
const SPLIT_ITEMS = [
  { id: 1, trip_id: 101, day_number: 1, time_slot: "morning", place_name: "경복궁", category: "관광", notes: "", latitude: 37.579617, longitude: 126.977041 },
  { id: 2, trip_id: 101, day_number: 1, time_slot: "afternoon", place_name: "창덕궁", category: "관광", notes: "", latitude: 37.5794, longitude: 126.991 },
  { id: 3, trip_id: 101, day_number: 2, time_slot: "morning", place_name: "남산서울타워", category: "관광", notes: "", latitude: 37.5512, longitude: 126.9882 },
];

async function expectSplitStayDimming(mapRoot: Locator) {
  const stay1 = mapRoot.getByRole("button", { name: "숙소 1, 테스트 호텔 1" });
  const stay2 = mapRoot.getByRole("button", { name: "숙소 2, 테스트 호텔 2" });

  await mapRoot.getByRole("button", { name: "1일차", exact: true }).click();
  await expect(stay1).not.toHaveClass(DIMMED);
  await expect(stay2).toHaveClass(DIMMED);

  await mapRoot.getByRole("button", { name: "2일차", exact: true }).click();
  await expect(stay1).not.toHaveClass(DIMMED);
  await expect(stay2).not.toHaveClass(DIMMED);

  await mapRoot.getByRole("button", { name: "전체", exact: true }).click();
  await expect(mapRoot.locator(".gonny-map-pin--dimmed")).toHaveCount(0);
}

test.describe("지도 일차 필터 - 숙소 핀(응답 가로채기, 백엔드 불필요)", () => {
  test("결과 화면(숙소 1곳): 0일차 버튼이 없고, 일차를 골라도 숙소 핀은 진하며 화면 범위에 들어간다", async ({
    page,
  }) => {
    const mapRoot = await generateFixtureItinerary(page, "서울", fixtureSeoul);

    expect(await readFilterButtonNames(mapRoot)).toEqual(["전체", "1일차", "2일차", "3일차"]);

    const accommodationPin = mapRoot.locator(".gonny-map-pin--accommodation");
    await expect(accommodationPin).toHaveCount(1);
    const accommodation = fixtureSeoul.accommodation_stays[0].accommodation;

    for (const day of [1, 2, 3]) {
      const dayButton = mapRoot.getByRole("button", { name: `${day}일차`, exact: true });
      await dayButton.click();
      await expect(dayButton).toHaveAttribute("aria-pressed", "true");
      // 다른 일차 핀은 흐려지지만 숙소 핀은 그대로 진하다.
      await expect(mapRoot.locator(".gonny-map-pin--activity.gonny-map-pin--dimmed").first()).toBeVisible();
      await expect(accommodationPin).not.toHaveClass(DIMMED);
      await expect
        .poll(() => boundsContain(page, [accommodation.longitude, accommodation.latitude]), { timeout: 10000 })
        .toBe(true);
    }
  });

  test("결과 화면(분할 숙소, 제주): 그 일차에 출발·도착하는 숙소만 진하다", async ({ page }) => {
    const mapRoot = await generateFixtureItinerary(page, "제주", fixtureJejuSplit);

    expect(await readFilterButtonNames(mapRoot)).toEqual(["전체", "1일차", "2일차", "3일차", "4일차"]);

    // 결과 응답의 accommodation_stays[].day_numbers(그 숙소가 쓰이는 일차)가
    // 기준 - 숙소 핀 배지/접근성 라벨의 순번은 accommodation_stays 순서다.
    const stays = fixtureJejuSplit.accommodation_stays as Array<{
      day_numbers: number[];
      accommodation: { name: string };
    }>;
    for (const day of [1, 2, 3, 4]) {
      await mapRoot.getByRole("button", { name: `${day}일차`, exact: true }).click();
      for (const [index, stay] of stays.entries()) {
        const pin = mapRoot.getByRole("button", { name: `숙소 ${index + 1}, ${stay.accommodation.name}` });
        if (stay.day_numbers.includes(day)) {
          await expect(pin, `${day}일차 숙소 ${index + 1}`).not.toHaveClass(DIMMED);
        } else {
          await expect(pin, `${day}일차 숙소 ${index + 1}`).toHaveClass(DIMMED);
        }
      }
    }
  });

  test("공유 화면(분할 숙소): 0일차 버튼이 없고, 그 일차 숙소만 진하다", async ({ page }) => {
    const fixture = {
      title: "테스트 여행",
      destination: "서울",
      start_date: "2026-01-01",
      end_date: "2026-01-03",
      companion_type: "solo",
      accommodation_name: null,
      accommodation_type: null,
      stays: SPLIT_STAYS,
      itinerary_items: SPLIT_ITEMS,
    };
    await page.route(/:8000\/share\/test-token-day-filter$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture) }),
    );

    await page.goto("/share/test-token-day-filter");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await waitForMapReady(mapRoot);

    expect(await readFilterButtonNames(mapRoot)).toEqual(["전체", "1일차", "2일차"]);
    await expectSplitStayDimming(mapRoot);
  });

  test("여행 상세(분할 숙소): 0일차 버튼이 없고, 그 일차 숙소만 진하다", async ({ page }) => {
    const detail = {
      id: 101,
      title: "테스트 여행",
      destination: "서울",
      start_date: "2026-01-01",
      end_date: "2026-01-03",
      budget: 0,
      travel_style: "easy",
      companion_type: "solo",
      is_favorite: false,
      created_at: "2026-01-01T00:00:00",
      stays: SPLIT_STAYS,
      itinerary_items: SPLIT_ITEMS,
    };
    const { itinerary_items: _items, ...listItem } = detail;
    void _items;
    // 상세 화면이 함께 부르는 부가 API(경비·커뮤니티 등)는 이 테스트의
    // 관심사가 아니라 빈 응답으로 끊는다. 순서상 나중에 등록한 route가
    // 먼저 맞으므로 넓은 패턴을 먼저 등록한다.
    await page.route(/:8000\/trips\/101\/.+$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: "[]" }),
    );
    await page.route(/:8000\/trips\/101$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(detail) }),
    );
    await page.route(/:8000\/trips$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([listItem]) }),
    );

    // /trips/:id는 ProtectedRoute라 auth-helpers.ts의 데모 로그인 후 SPA
    // 내부 링크로만 들어간다(page.goto로 새로고침하면 /login으로 튕긴다).
    await loginViaDemoFlow(page);
    await page.getByRole("link", { name: "내 여행", exact: true }).click();
    await page.getByRole("link", { name: "일정 보기" }).first().click();
    await page.waitForURL(/\/trips\/101$/);

    const mapRoot = page.locator(".td-side .gonny-map-root");
    await waitForMapReady(mapRoot);

    expect(await readFilterButtonNames(mapRoot)).toEqual(["전체", "1일차", "2일차"]);
    await expectSplitStayDimming(mapRoot);
  });
});
