import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

// 랜딩 빠른 시작 -> 일정 만들기 폼(F1 버그 2). 도시 목록(GET
// /rule-itinerary/options)이 아직 오기 전, 폼의 "목록에 없는 도시 지우기"
// 검사가 빈 목록을 보고 빠른 시작 도시를 지우던 문제를 고정한다. 응답
// 가로채기로 백엔드 없이 돈다.

const dirname = path.dirname(fileURLToPath(import.meta.url));
const baseOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8")) as {
  cities: Array<Record<string, unknown>>;
};

// 기존 fixture(서울·부산·제주)에 전주를 더하고, 제주에 실제 응답처럼
// default_day_transport="car"를 붙인다.
const OPTIONS = {
  cities: [
    ...baseOptions.cities.map((city) =>
      city.city === "jeju" ? { ...city, default_day_transport: "car" } : { ...city, default_day_transport: "transit" },
    ),
    {
      continent: "asia",
      country: "korea",
      city: "jeonju",
      aliases: ["jeonju", "전주"],
      accommodation_type_counts: { 호텔: 10 },
      recommended_max_days: 19,
      default_day_transport: "transit",
    },
  ],
};

async function routeLanding(page: Page, options: { optionsDelayMs?: number; delayOnlyOnPlanner?: boolean } = {}) {
  // 랜딩의 기록 섹션 - 이 테스트의 관심사가 아니라 빈 목록으로 끊는다.
  await page.route(/:8000\/community-feed\/journals(\?.*)?$/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], total: 0, page: 1, page_size: 3 }),
    }),
  );
  let optionsCallCount = 0;
  await page.route(/:8000\/rule-itinerary\/options$/, async (route) => {
    optionsCallCount += 1;
    // 첫 호출은 랜딩, 두 번째부터는 /planner 폼 - 폼 쪽 응답만 늦춘다.
    const isPlannerCall = optionsCallCount > 1;
    if (options.optionsDelayMs && (!options.delayOnlyOnPlanner || isPlannerCall)) {
      await new Promise((resolve) => setTimeout(resolve, options.optionsDelayMs));
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(OPTIONS) });
  });
}

async function quickStart(page: Page, city: string, duration: string) {
  await page.goto("/");
  const [citySelect, durationSelect] = await page.locator(".lp-quickstart-field select").all();
  await expect(citySelect).toBeEnabled({ timeout: 10000 });
  await citySelect.selectOption(city);
  await durationSelect.selectOption(duration);
  await page.getByRole("button", { name: "일정 만들기 시작" }).click();
  await page.waitForURL(/\/planner/);
}

test.describe("랜딩 빠른 시작 -> 일정 만들기 폼(응답 가로채기, 백엔드 불필요)", () => {
  test("전주·2박 3일로 시작하면 전주 카드가 선택돼 있고 [다음]이 활성이다", async ({ page }) => {
    await routeLanding(page);
    await quickStart(page, "jeonju", "2박 3일");

    const jeonjuCard = page.locator(".tc-city-card", { hasText: "전주" });
    await expect(jeonjuCard).toHaveClass(/is-selected/, { timeout: 10000 });
    await expect(page.getByRole("button", { name: "다음", exact: true })).toBeEnabled();
  });

  test("도시 목록 응답이 늦게 와도 전주 카드가 선택된 채로 남는다", async ({ page }) => {
    await routeLanding(page, { optionsDelayMs: 2500, delayOnlyOnPlanner: true });
    await quickStart(page, "jeonju", "2박 3일");

    // 목록이 오기 전(로딩 중)에도 도시가 지워지지 않아야 하고, 도착한 뒤엔
    // 전주 카드가 선택 상태로 그려진다.
    const jeonjuCard = page.locator(".tc-city-card", { hasText: "전주" });
    await expect(jeonjuCard).toHaveClass(/is-selected/, { timeout: 15000 });
    await expect(page.getByRole("button", { name: "다음", exact: true })).toBeEnabled();
  });

  test("제주로 시작하면 2단계 이동수단이 자동차로 시작한다(목록이 늦게 와도)", async ({ page }) => {
    await routeLanding(page, { optionsDelayMs: 2000, delayOnlyOnPlanner: true });
    await quickStart(page, "jeju", "2박 3일");

    await expect(page.locator(".tc-city-card", { hasText: "제주" })).toHaveClass(/is-selected/, { timeout: 15000 });
    await page.getByRole("button", { name: "다음", exact: true }).click();
    await expect(page.getByText("언제·누구와", { exact: true })).toBeVisible({ timeout: 10000 });

    await expect(page.getByRole("button", { name: "렌터카·자차" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: "대중교통" })).toHaveAttribute("aria-pressed", "false");

    // 일자별 배정도 자동차로 채워져 있다 - 대중교통을 켜면 일자별 줄이
    // 나타나고(새 수단은 마지막 날에만 배정), 앞의 날들은 자동차 그대로다.
    await page.getByRole("button", { name: "대중교통" }).click();
    for (const day of [1, 2]) {
      const group = page.getByRole("group", { name: `${day}일차 이동수단` });
      await expect(group.getByRole("button", { name: "렌터카·자차" })).toHaveAttribute("aria-pressed", "true");
    }
  });

  test("랜딩을 거치지 않고 /planner로 바로 들어오면 도시가 비어 있다", async ({ page }) => {
    await routeLanding(page);
    await page.goto("/planner");
    await expect(page.locator(".tc-city-card").first()).toBeVisible({ timeout: 10000 });
    await expect(page.locator(".tc-city-card.is-selected")).toHaveCount(0);
  });
});
