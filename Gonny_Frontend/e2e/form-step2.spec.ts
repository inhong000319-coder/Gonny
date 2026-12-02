import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const fixtureOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8"));

// 폼 2단계(B-1 달력 안내 문구, B-2 시간 묶음 라벨) - 응답 가로채기로
// 백엔드 없이 돈다(결과 화면까지는 안 가도 되는 범위).
async function goToStep2(page: Page) {
  await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
  );
  await page.goto("/planner");
  await page.getByRole("radio", { name: "서울" }).click();
  await page.getByRole("button", { name: "다음", exact: true }).click();
  await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
}

test.describe("폼 2단계 - 달력 안내 문구 3단계(B-1)", () => {
  test("아무것도 안 고르면 '시작일을 선택해 주세요.'", async ({ page }) => {
    await goToStep2(page);
    await expect(page.getByText("시작일을 선택해 주세요.", { exact: true })).toBeVisible();
  });

  test("시작일만 고르면 종료일 안내로 바뀐다", async ({ page }) => {
    await goToStep2(page);
    // 오늘 날짜가 기본 포커스라 아무 활성 날짜나 하나 누른다.
    await page.locator(".tc-calendar-grid button:not(:disabled)").first().click();
    await expect(page.getByText("종료일을 선택해 주세요", { exact: false })).toBeVisible();
  });

  test("둘 다 고르면 '다시 고르려면 시작일을 눌러 주세요.'로 바뀐다", async ({ page }) => {
    await goToStep2(page);
    const enabledDays = page.locator(".tc-calendar-grid button:not(:disabled)");
    await enabledDays.first().click();
    // 시작일 다음으로 활성화된 날짜(2일 뒤)를 눌러 범위를 완성한다.
    await enabledDays.nth(2).click();
    await expect(page.getByText("시작일을 선택해 주세요.", { exact: true })).toHaveCount(0);
    await expect(page.getByText("종료일을 선택해 주세요", { exact: false })).toHaveCount(0);
    await expect(page.getByText("다시 고르려면 시작일을 눌러 주세요.")).toBeVisible();
  });
});

test.describe("폼 2단계 - 도착/출발 시간 라벨 중복 제거(B-2)", () => {
  test("'도착·출발 시간' 묶음 라벨이 없고, 도착/출발 시간이 각자의 라벨이다", async ({ page }) => {
    await goToStep2(page);

    await expect(page.getByText("도착·출발 시간")).toHaveCount(0);
    await expect(page.getByText("도착 시간", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("출발 시간", { exact: true }).first()).toBeVisible();
    await expect(page.getByRole("radiogroup", { name: "도착 시간" })).toBeVisible();
    await expect(page.getByRole("radiogroup", { name: "출발 시간" })).toBeVisible();
  });
});
