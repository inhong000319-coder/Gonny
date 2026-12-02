import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const samplePhoto = readFileSync(path.join(dirname, "fixtures/sample-photo.jpg"));

// 랜딩 "다녀온 뒤엔 나만의 기록을 남겨요" 섹션의 사진(A-1)·빈 상태 예시
// 카드(A-3) - 백엔드 없이 응답 가로채기로 돈다. 랜딩은 ProtectedRoute
// 밖이라(community-home-photos.spec.ts와 달리) 로그인 없이도 열린다.
async function routeJournals(page: Page, items: unknown[]) {
  await page.route(/:8000\/uploads\/.*$/, (route) =>
    route.fulfill({ status: 200, contentType: "image/jpeg", body: samplePhoto }),
  );
  await page.route(/:8000\/community-feed\/journals(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items, total: items.length, page: 1, page_size: 3 }),
    }),
  );
}

async function waitForImageLoaded(page: Page, selector: string) {
  await page.waitForFunction((sel) => {
    const img = document.querySelector(sel);
    return img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0;
  }, selector);
}

test.describe("랜딩 기록 섹션(응답 가로채기 - 백엔드 불필요)", () => {
  test("공개된 기록이 있으면 썸네일이 있는 카드가 보인다", async ({ page }) => {
    await routeJournals(page, [
      {
        id: 1,
        trip_id: 1,
        trip_title: "제주 가족여행",
        destination: "제주",
        title: "제주 2박3일 다녀왔어요",
        diary_text: "",
        reflection_text: null,
        content_blocks: [{ id: "b1", type: "image", url: "/uploads/sample-photo.jpg" }],
        image_urls: ["/uploads/sample-photo.jpg"],
        overall_rating: 5,
        view_count: 10,
        recommendation_count: 3,
        created_at: "2026-11-01T00:00:00Z",
        reactions: [],
      },
    ]);
    await page.goto("/");

    const card = page.locator(".lp-journal-card").first();
    await expect(card).toBeVisible();
    await expect(card.locator(".lp-journal-thumb")).toBeVisible();
    await waitForImageLoaded(page, ".lp-journal-thumb");
    await expect(page.locator(".lp-journal-example")).toHaveCount(0);
  });

  test("공개된 기록이 없으면 예시 목업 카드가 보이고 숫자·사진은 없다", async ({ page }) => {
    await routeJournals(page, []);
    await page.goto("/");

    await expect(page.getByText("이런 모습으로 남아요")).toBeVisible();
    const exampleCard = page.locator(".lp-journal-card-example");
    await expect(exampleCard).toBeVisible();
    await expect(exampleCard.locator("img")).toHaveCount(0);
    // 조회수·추천수 같은 지어낸 숫자는 넣지 않는다("2박 3일" 같은 일반
    // 설명 문구의 숫자는 통계가 아니라 제외 대상이 아니다).
    await expect(exampleCard.getByText(/추천|조회/)).toHaveCount(0);
    await expect(page.locator(".lp-journal-list")).toHaveCount(0);

    const journalVisual = page
      .locator(".lp-feature-visual")
      .filter({ has: page.locator(".lp-journal-example") });
    await expect(journalVisual).toHaveScreenshot("landing-journal-empty.png", { maxDiffPixelRatio: 0.05 });
  });
});
