import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";
import { loginViaDemoFlow } from "./auth-helpers";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const samplePhoto = readFileSync(path.join(dirname, "fixtures/sample-photo.jpg"));

// 커뮤니티 홈 사진(A-1)·빈 화면(A-3) - /community는 ProtectedRoute
// 안에 있다. page.goto로 바로 들어가면 AuthProvider의 isAuthenticated
// 레이스 때문에 /login으로 튕긴다(auth-helpers.ts 참고) - 데모
// 로그인 후 헤더의 실제 <Link>를 눌러 SPA 네비게이션으로 들어간다.
async function interceptUploads(page: Page) {
  await page.route(/:8000\/uploads\/.*$/, (route) =>
    route.fulfill({ status: 200, contentType: "image/jpeg", body: samplePhoto }),
  );
}

async function waitForImageLoaded(page: Page, selector: string) {
  await page.waitForFunction((sel) => {
    const img = document.querySelector(sel);
    return img instanceof HTMLImageElement && img.complete && img.naturalWidth > 0;
  }, selector);
}

function journal(overrides: Record<string, unknown>) {
  return {
    id: 1,
    trip_id: 1,
    trip_title: "제주 가족여행",
    destination: "제주",
    title: "제주 2박3일 다녀왔어요",
    diary_text: "숙소도 좋고 날씨도 좋아서 정말 만족스러운 여행이었어요.",
    reflection_text: null,
    content_blocks: [],
    image_urls: [],
    overall_rating: 5,
    view_count: 120,
    recommendation_count: 34,
    created_at: "2026-11-01T00:00:00Z",
    reactions: [],
    ...overrides,
  };
}

const WITH_IMAGE = journal({
  content_blocks: [{ id: "b1", type: "image", url: "/uploads/sample-photo.jpg" }],
  image_urls: ["/uploads/sample-photo.jpg"],
});

const WITHOUT_IMAGE = journal({ id: 2, title: "서울 당일치기 다녀왔어요" });

async function routeFeed(
  page: Page,
  options: { topItems: unknown[]; feedItems: unknown[]; places: unknown[] },
) {
  await interceptUploads(page);
  await page.route(/:8000\/community-feed\/journals(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: options.topItems, total: options.topItems.length, page: 1, page_size: 5 }),
    }),
  );
  await page.route(/:8000\/community-feed(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ journals: options.feedItems, reviews: [] }),
    }),
  );
  await page.route(/:8000\/community-feed\/places\/top$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(options.places) }),
  );
  // 데모 로그인 상태라 useTripsQuery(사이드바 "게시글/댓글/여행" 통계용)가
  // 실제로 호출된다 - 이 테스트의 관심사가 아니라 빈 배열로 끊는다.
  await page.route(/:8000\/trips$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "[]" }),
  );
}

test.describe("커뮤니티 홈 사진·빈 화면(응답 가로채기 - 백엔드 불필요)", () => {
  test("사진이 있으면 인기글 2단 구성 + 새 기록 썸네일이 보인다", async ({ page }) => {
    await routeFeed(page, {
      topItems: [WITH_IMAGE],
      feedItems: [WITH_IMAGE, WITHOUT_IMAGE],
      places: [{ id: 1, city: "seoul", place_name: "경복궁", review_count: 12, average_rating: 4.5, top_tags: ["가족"] }],
    });
    await loginViaDemoFlow(page);
    await page.getByRole("link", { name: "커뮤니티", exact: true }).click();

    const featureCard = page.locator(".cm-feature-card");
    await expect(featureCard).toHaveClass(/cm-feature-card--with-image/);
    await waitForImageLoaded(page, ".cm-feature-media img");
    await expect(featureCard.locator(".cm-feature-media img")).toBeVisible();

    // 새 기록 목록 - 사진 있는 행만 썸네일, 없는 행은 썸네일이 없다.
    const thumbs = page.locator(".cm-latest-list .cm-latest-thumb");
    await expect(thumbs).toHaveCount(1);
    await waitForImageLoaded(page, ".cm-latest-thumb");

    await expect(page).toHaveScreenshot("community-home-with-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("사진이 전혀 없으면 텍스트만 자연스럽게 보이고 깨진 아이콘이 없다", async ({ page }) => {
    await routeFeed(page, {
      topItems: [WITHOUT_IMAGE],
      feedItems: [WITHOUT_IMAGE],
      places: [{ id: 1, city: "seoul", place_name: "경복궁", review_count: 12, average_rating: 4.5, top_tags: ["가족"] }],
    });
    await loginViaDemoFlow(page);
    await page.getByRole("link", { name: "커뮤니티", exact: true }).click();

    const featureCard = page.locator(".cm-feature-card");
    await expect(featureCard).toBeVisible();
    await expect(featureCard).not.toHaveClass(/cm-feature-card--with-image/);
    await expect(page.locator(".cm-feature-media")).toHaveCount(0);
    await expect(page.locator(".cm-latest-thumb")).toHaveCount(0);
    await expect(page.locator("img")).toHaveCount(0);

    await expect(page).toHaveScreenshot("community-home-without-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("인기글·새 기록·핫한 장소가 모두 비어 있으면 안내 한 줄만 보인다", async ({ page }) => {
    await routeFeed(page, { topItems: [], feedItems: [], places: [] });
    await loginViaDemoFlow(page);
    await page.getByRole("link", { name: "커뮤니티", exact: true }).click();

    await expect(page.getByText("아직 공개된 여행기록이 없어요.")).toBeVisible();
    await expect(page.getByRole("button", { name: "여행기록 남기기" })).toBeVisible();
    // 세 섹션 틀(제목·링크 포함)이 아예 안 보인다.
    await expect(page.getByText("이번 주 인기 여행기록")).toHaveCount(0);
    await expect(page.getByText("지금 핫한 장소들")).toHaveCount(0);
    await expect(page.getByText("새로 올라온 여행기록")).toHaveCount(0);
  });
});
