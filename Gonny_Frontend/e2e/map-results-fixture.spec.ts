import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const fixtureOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8"));
const fixtureSeoul = JSON.parse(readFileSync(path.join(dirname, "fixtures/seoul-2n3d-friend.json"), "utf-8"));
const fixtureJejuSplit = JSON.parse(readFileSync(path.join(dirname, "fixtures/jeju-3n4d-friend-split.json"), "utf-8"));

// 결과 화면 지도(A-2/A-3/A-4) - map-results.spec.ts의 "백엔드 필요" 블록과
// 달리, 응답 가로채기(map-share.spec.ts와 같은 기법)로 실제 백엔드 없이
// 돈다. fixtures/의 JSON은 RuleItineraryService(순수 규칙 기반, 외부 API
// 호출 없음)를 코드로 직접 호출해 만든 진짜 응답이다 - 제주 분할 숙소는
// accommodation_split="two" 요청으로 실제 분할 로직이 만든 응답.
async function generateFixtureItinerary(page: Page, city: "서울" | "제주", itineraryFixture: unknown) {
  await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
  );
  await page.route(/:8000\/rule-itinerary\/generate$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(itineraryFixture) }),
  );

  await page.goto("/planner");
  await page.getByRole("radio", { name: city }).click();
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("여행 스타일", { exact: true })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("확인 및 생성")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "일정 만들기" }).click();
  await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 15000 });
  const mapRoot = page.locator(".tc-result-side .gonny-map-root");
  await expect(mapRoot).toBeVisible({ timeout: 15000 });
  await expect(page.locator(".gonny-map-skeleton")).toHaveCount(0, { timeout: 15000 });
  await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });
  return mapRoot;
}

test.describe("결과 화면 지도(응답 가로채기 - 백엔드 불필요)", () => {
  test("A-2: 숙소 핀에 집 아이콘이 있다", async ({ page }) => {
    const mapRoot = await generateFixtureItinerary(page, "서울", fixtureSeoul);
    const accommodationPin = mapRoot.locator(".gonny-map-pin--accommodation").first();
    await expect(accommodationPin).toBeVisible();
    await expect(accommodationPin.locator("svg")).toHaveCount(1);
  });

  test("A-4: 장소 교체는 그날 선 전체가 아니라 닿은 구간만 회색이 되고, 재계산 후 원래대로 돌아온다", async ({
    page,
  }) => {
    await page.route(/:8000\/rule-itinerary\/recalculate$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureSeoul) }),
    );
    const mapRoot = await generateFixtureItinerary(page, "서울", fixtureSeoul);

    async function readDay1StaleCounts() {
      return page.evaluate(() => {
        const map = (window as unknown as { __gonnyMap?: import("maplibre-gl").Map }).__gonnyMap;
        const features = map?.querySourceFeatures("gonny-lines").filter((f) => f.properties?.dayColorIndex === 1) ?? [];
        return { total: features.length, stale: features.filter((f) => f.properties?.stale === true).length };
      });
    }

    const before = await readDay1StaleCounts();
    expect(before.stale).toBe(0);
    expect(before.total).toBeGreaterThan(1);

    // 1일차 첫 장소의 "다른 장소 보기" -> 대안 하나 선택.
    const firstStop = page.locator(".tc-stop").first();
    await firstStop.getByRole("button", { name: "다른 장소 보기" }).click();
    await firstStop.locator(".tc-alt-chip").first().click();

    // 선 데이터가 바뀐 뒤 다시 idle+타일로드를 기다리는 과정(gonny-map-
    // core.tsx의 선 effect)이 있어, 지도가 갱신될 때까지 폴링한다.
    await expect.poll(async () => (await readDay1StaleCounts()).stale, { timeout: 10000 }).toBeGreaterThan(0);
    const afterSwap = await readDay1StaleCounts();
    expect(afterSwap.stale).toBeLessThan(afterSwap.total);

    await page.getByRole("button", { name: "바뀐 일정으로 다시 계산" }).click();
    await expect(page.getByRole("button", { name: "다시 계산하고 있어요…" })).toHaveCount(0, { timeout: 15000 });

    await expect.poll(async () => (await readDay1StaleCounts()).stale, { timeout: 10000 }).toBe(0);
  });

  test("분할 숙소(제주, accommodation_split=two) - 숙소 핀 2개(집 아이콘 + 순번 배지)", async ({ page }) => {
    const mapRoot = await generateFixtureItinerary(page, "제주", fixtureJejuSplit);

    const accommodationPins = mapRoot.locator(".gonny-map-pin--accommodation");
    await expect(accommodationPins).toHaveCount(2);
    await expect(accommodationPins.first().locator("svg")).toHaveCount(1);
    const badgeTexts = await accommodationPins.locator(".gonny-map-pin-badge").evaluateAll((els) =>
      els.map((el) => el.textContent),
    );
    expect([...badgeTexts].sort()).toEqual(["1", "2"]);
  });
});
