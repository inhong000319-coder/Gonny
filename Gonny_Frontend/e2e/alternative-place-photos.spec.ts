import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const samplePhoto = readFileSync(path.join(dirname, "fixtures/sample-photo.jpg"));
const fixtureOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8"));
const fixtureItinerary = JSON.parse(readFileSync(path.join(dirname, "fixtures/seoul-2n3d-friend.json"), "utf-8"));

// 대안 장소 선택 화면(장소 사진) - 실제 RuleItineraryService로 다시 만든
// fixture라 1일차 오전(코엑스)의 대안 중 하나(bongeunsa-temple)는 실제로
// 수집된 TourAPI 사진을, 다른 하나(seonjeongneung)는 사진이 없는 상태를
// 그대로 들고 있다(scripts/fetch_place_images.py 실행 결과, 재생성
// 스크립트는 1회성이라 커밋에는 JSON 결과만 남음). TourAPI 이미지
// 호스트로 가는 요청은 로컬 픽스처 JPG로 바꿔 실제 외부 이미지를
// 불러오지 않는다(지난 "로드 전에 스냅샷" 실수를 막기 위해 로드 완료도
// 기다린다).
async function interceptTourApiImages(page: Page) {
  await page.route(/tong\.visitkorea\.or\.kr\/.*$/, (route) =>
    route.fulfill({ status: 200, contentType: "image/jpeg", body: samplePhoto }),
  );
}

async function waitForImageLoaded(page: Page, selector: string) {
  await page.waitForFunction((sel) => {
    const img = document.querySelector(sel);
    return img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0;
  }, selector);
}

async function generateFixtureItinerary(page: Page) {
  await interceptTourApiImages(page);
  await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
  );
  await page.route(/:8000\/rule-itinerary\/generate$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureItinerary) }),
  );

  await page.goto("/planner");
  await page.getByRole("radio", { name: "서울" }).click();
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("여행 스타일", { exact: true })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("확인 및 생성")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "일정 만들기" }).click();
  await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 15000 });
}

test.describe("대안 장소 선택 화면의 사진(응답 가로채기 - 백엔드 불필요)", () => {
  test("사진 있는 대안은 썸네일 + 출처 표기, 사진 없는 대안은 텍스트만", async ({ page }) => {
    await generateFixtureItinerary(page);

    const toggle = page.getByRole("button", { name: "다른 장소 보기" }).first();
    await toggle.click();

    const panel = page.locator(".tc-alt-panel").first();
    const chips = panel.locator(".tc-alt-chip");
    await expect(chips).toHaveCount(3);

    const withImage = panel.locator(".tc-alt-chip-with-image");
    await expect(withImage).toHaveCount(2);
    await waitForImageLoaded(page, ".tc-alt-chip-with-image .tc-alt-chip-thumb");

    const thumbs = panel.locator(".tc-alt-chip-thumb");
    await expect(thumbs).toHaveCount(2);
    for (const thumb of await thumbs.all()) {
      const box = await thumb.boundingBox();
      expect(box!.width).toBeGreaterThanOrEqual(56);
      expect(box!.width).toBeLessThanOrEqual(64);
    }

    // 사진이 있는 대안 2곳에만 출처 표기가 붙는다(자리표시 박스 없음).
    await expect(panel.getByText("사진: 한국관광공사")).toHaveCount(2);

    // 사진 없는 대안(seonjeongneung)은 일반 텍스트 칩 그대로다.
    const plainChip = chips.filter({ hasNotText: "사진: 한국관광공사" });
    await expect(plainChip).toHaveCount(1);
    await expect(plainChip.locator("img")).toHaveCount(0);
  });

  test("사진 로드가 실패하면 자리표시 박스 없이 텍스트 칩으로 남는다", async ({ page }) => {
    // 이미지 호스트 요청을 전부 실패시켜 onError 경로를 확인한다.
    await page.route(/tong\.visitkorea\.or\.kr\/.*$/, (route) => route.fulfill({ status: 404 }));
    await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
    );
    await page.route(/:8000\/rule-itinerary\/generate$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureItinerary) }),
    );

    await page.goto("/planner");
    await page.getByRole("radio", { name: "서울" }).click();
    await page.getByRole("button", { name: "다음", exact: true }).click();
    await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: "다음", exact: true }).click();
    await expect(page.getByText("여행 스타일", { exact: true })).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: "다음", exact: true }).click();
    await expect(page.getByText("확인 및 생성")).toBeVisible({ timeout: 10000 });
    await page.getByRole("button", { name: "일정 만들기" }).click();
    await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 15000 });

    const toggle = page.getByRole("button", { name: "다른 장소 보기" }).first();
    await toggle.click();

    const panel = page.locator(".tc-alt-panel").first();
    await expect(panel.locator(".tc-alt-chip")).toHaveCount(3);
    // 로드가 실패했으니 썸네일도 "사진 있음" 레이아웃도 남지 않는다.
    await expect(panel.locator("img")).toHaveCount(0, { timeout: 10000 });
    await expect(panel.locator(".tc-alt-chip-with-image")).toHaveCount(0);
  });
});
