import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const samplePhoto = readFileSync(path.join(dirname, "fixtures/sample-photo.jpg"));

// 탐색 사진 카드(A-2) - 백엔드 없이 응답 가로채기로 돈다. TourAPI
// 이미지 호스트(tong.visitkorea.or.kr)로 가는 요청도 로컬 픽스처 JPG로
// 바꾼다(실제 외부 이미지를 불러오지 않는다). 지난번 "로드 전에
// 스냅샷" 실수를 막기 위해 <img> 로드 완료를 기다린 뒤에만 단언한다.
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

function destination(city: string, title: string, withPhoto: boolean) {
  return {
    title,
    city,
    address: `${city} 어딘가`,
    image_url: withPhoto ? "http://tong.visitkorea.or.kr/cms/resource/sample.jpg" : null,
  };
}

function festival(city: string, title: string, withPhoto: boolean) {
  return {
    title,
    city,
    start_date: "2026-12-01",
    end_date: "2026-12-31",
    address: `${city} 어딘가`,
    image_url: withPhoto ? "http://tong.visitkorea.or.kr/cms/resource/festival.jpg" : null,
  };
}

async function routeSeasonalFeed(page: Page, body: unknown) {
  await interceptTourApiImages(page);
  await page.route(/:8000\/seasonal-feed$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }),
  );
}

test.describe("탐색 사진 카드(응답 가로채기 - 백엔드 불필요)", () => {
  test("사진이 3곳 이상이면 3열 카드 그리드 + 출처 표기가 보인다", async ({ page }) => {
    await routeSeasonalFeed(page, {
      season: "winter",
      popular_destinations: [
        destination("seoul", "경복궁", true),
        destination("busan", "해운대", true),
        destination("jeju", "성산일출봉", true),
      ],
      festivals: [festival("seoul", "서울빛초롱축제", false)],
    });
    await page.goto("/inspiration");

    const cards = page.locator(".ip-destination-card");
    await expect(cards).toHaveCount(3);
    await waitForImageLoaded(page, ".ip-destination-photo img");
    await expect(page.getByText("사진 출처:")).toBeVisible();
    await expect(page.locator(".chip-list")).toHaveCount(0);

    await expect(page).toHaveScreenshot("inspiration-with-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("사진이 3의 배수가 아니면 끝에서 잘라 마지막 줄을 비우지 않는다", async ({ page }) => {
    await routeSeasonalFeed(page, {
      season: "winter",
      popular_destinations: [
        destination("seoul", "경복궁", true),
        destination("seoul", "남산타워", true),
        destination("busan", "해운대", true),
        destination("jeju", "성산일출봉", true),
      ],
      festivals: [],
    });
    await page.goto("/inspiration");

    // 사진 있는 곳이 4곳이지만 3의 배수(3)로 잘라서 보여준다.
    await expect(page.locator(".ip-destination-card")).toHaveCount(3);
    await expect(page.getByText("경복궁")).toBeVisible();
    await expect(page.getByText("남산타워")).toBeVisible();
    await expect(page.getByText("해운대")).toBeVisible();
    await expect(page.getByText("성산일출봉")).toHaveCount(0);
  });

  test("사진이 3곳 미만이면 기존 칩 목록으로 보인다(사진 몇 장만 덜렁 놓이지 않는다)", async ({ page }) => {
    await routeSeasonalFeed(page, {
      season: "winter",
      popular_destinations: [
        destination("seoul", "경복궁", true),
        destination("seoul", "남산타워", false),
        destination("busan", "해운대", false),
      ],
      festivals: [festival("seoul", "서울빛초롱축제", false)],
    });
    await page.goto("/inspiration");

    await expect(page.locator(".ip-destination-card")).toHaveCount(0);
    await expect(page.locator(".chip-list .chip")).toHaveCount(3);
    // 사진을 하나도 안 보여줬으니 이 섹션엔 출처 표기가 없다.
    await expect(page.getByText("사진 출처:")).toHaveCount(0);
    await expect(page.locator("img")).toHaveCount(0);

    await expect(page).toHaveScreenshot("inspiration-without-photos.png", { maxDiffPixelRatio: 0.05 });
  });

  test("축제 캘린더 - 사진 있는 행만 96px 썸네일 + 출처 표기", async ({ page }) => {
    await routeSeasonalFeed(page, {
      season: "winter",
      popular_destinations: [],
      festivals: [festival("seoul", "서울빛초롱축제", true), festival("busan", "부산불꽃축제", false)],
    });
    await page.goto("/inspiration");

    const rows = page.locator(".ip-festival-row");
    await expect(rows).toHaveCount(2);
    await expect(page.locator(".ip-festival-thumb")).toHaveCount(1);
    await waitForImageLoaded(page, ".ip-festival-thumb");
    await expect(page.getByText("사진 출처:")).toBeVisible();
  });
});
