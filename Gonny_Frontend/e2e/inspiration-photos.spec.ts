import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const samplePhoto = readFileSync(path.join(dirname, "fixtures/sample-photo.jpg"));

// 탐색 사진 카드(A-2, 2026-12-03 정적 데이터 전환) - 백엔드 없이 응답
// 가로채기로 돈다. TourAPI 이미지 호스트(tong.visitkorea.or.kr)로 가는
// 요청도 로컬 픽스처 JPG로 바꾼다(실제 외부 이미지를 불러오지 않는다).
// <img> 로드 완료를 기다린 뒤에만 단언한다.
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

function place(title: string, activityTags: string[], withPhoto: boolean) {
  return {
    title,
    activity_tags: activityTags,
    image: withPhoto
      ? { url: "http://tong.visitkorea.or.kr/cms/resource/sample.jpg", license: "kogl1", source: "한국관광공사" }
      : null,
  };
}

async function routeSeasonalFeed(page: Page, body: unknown) {
  await interceptTourApiImages(page);
  await page.route(/:8000\/seasonal-feed$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }),
  );
}

test.describe("탐색 사진 카드(응답 가로채기 - 백엔드 불필요)", () => {
  test("사진이 3곳 이상인 도시는 3열 카드 그리드 + 출처 표기가 보인다", async ({ page }) => {
    await routeSeasonalFeed(page, {
      cities: [
        {
          city: "seoul",
          places: [
            place("경복궁", ["문화·역사"], true),
            place("명동", ["쇼핑"], true),
            place("남산타워", ["야경"], true),
          ],
        },
      ],
    });
    await page.goto("/inspiration");

    const cards = page.locator(".ip-destination-card");
    await expect(cards).toHaveCount(3);
    await waitForImageLoaded(page, ".ip-destination-photo img");
    await expect(page.getByText("문화·역사")).toBeVisible();
    await expect(page.locator(".ip-photo-source")).toBeVisible();
    await expect(page.locator(".chip-list")).toHaveCount(0);

    await expect(page).toHaveScreenshot("inspiration-with-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("사진이 3곳 미만인 도시는 칩 목록으로 보인다(사진 몇 장만 덜렁 놓이지 않는다)", async ({ page }) => {
    await routeSeasonalFeed(page, {
      cities: [
        {
          city: "jeju",
          places: [place("성산일출봉", [], false), place("한라산", [], false), place("우도", [], false)],
        },
      ],
    });
    await page.goto("/inspiration");

    await expect(page.locator(".ip-destination-card")).toHaveCount(0);
    await expect(page.locator(".chip-list .chip")).toHaveCount(3);
    // 사진을 하나도 안 보여줬으니 출처 표기가 없다.
    await expect(page.locator(".ip-photo-source")).toHaveCount(0);
    await expect(page.locator("img")).toHaveCount(0);

    await expect(page).toHaveScreenshot("inspiration-without-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("사진 있는 도시와 없는 도시가 섞이면 섹션별로 다르게 보이고 출처 표기는 한 번만 보인다", async ({ page }) => {
    await routeSeasonalFeed(page, {
      cities: [
        {
          city: "seoul",
          places: [place("경복궁", [], true), place("명동", [], true), place("남산타워", [], true)],
        },
        {
          city: "jeju",
          places: [place("성산일출봉", [], false), place("한라산", [], false)],
        },
      ],
    });
    await page.goto("/inspiration");

    await expect(page.getByRole("heading", { name: "서울", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "제주", exact: true })).toBeVisible();
    await expect(page.locator(".ip-destination-card")).toHaveCount(3);
    await expect(page.locator(".chip-list .chip")).toHaveCount(2);
    await expect(page.locator(".ip-photo-source")).toHaveCount(1);
  });

  test("장소가 없는 도시는 섹션 자체가 없다", async ({ page }) => {
    await routeSeasonalFeed(page, {
      cities: [
        {
          city: "busan",
          places: [place("해운대", [], true), place("감천문화마을", [], true), place("용두산공원", [], true)],
        },
      ],
    });
    await page.goto("/inspiration");

    await expect(page.getByRole("heading", { name: "부산", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "서울", exact: true })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "제주", exact: true })).toHaveCount(0);
  });
});
