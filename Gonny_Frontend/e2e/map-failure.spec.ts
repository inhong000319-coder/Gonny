import { expect, test } from "@playwright/test";

// 스타일 URL이 잘못됐을 때(요청 실패) 지도 자리는 실패 문구로 바뀌고,
// 나머지 화면(검색/폼 등)은 그대로 동작해야 한다. 랜딩 페이지로
// 확인한다 - 백엔드 없이도 뜨는 유일한 지도 화면이라 가장 안정적으로
// 재현 가능하다.
test.describe("지도 로딩 실패 처리", () => {
  test("스타일 요청이 실패하면 실패 문구가 뜨고 나머지 화면은 그대로 동작한다", async ({ page }) => {
    await page.route("**/map/gonny-style.json", (route) => route.fulfill({ status: 500, body: "fail" }));

    await page.goto("/");

    await expect(page.getByText("지도를 불러오지 못했어요. 일정은 그대로 볼 수 있어요.")).toBeVisible();

    // 지도 실패와 무관하게 나머지 화면(퀵스타트 폼)은 정상 동작해야 한다.
    const citySelect = page.locator(".lp-quickstart-field select").first();
    await expect(citySelect).toBeEnabled();
    await citySelect.selectOption("busan");
    await expect(citySelect).toHaveValue("busan");
  });

  test("WebGL을 쓸 수 없으면 같은 실패 처리로 간다", async ({ page }) => {
    await page.addInitScript(() => {
      const proto = HTMLCanvasElement.prototype as unknown as Record<string, unknown>;
      const original = proto.getContext as (...args: unknown[]) => unknown;
      proto.getContext = function (this: HTMLCanvasElement, type: string, ...rest: unknown[]) {
        if (type === "webgl" || type === "webgl2" || type === "experimental-webgl") return null;
        return original.apply(this, [type, ...rest]);
      };
    });

    await page.goto("/");
    await expect(page.getByText("지도를 불러오지 못했어요. 일정은 그대로 볼 수 있어요.")).toBeVisible();
  });

  // load 이후 타일 하나만 실패해도 지도를 꺼뜨리면 안 된다(요구사항 2).
  // 랜딩 히어로는 비상호작용이라 로드 후 새 타일 요청을 만들 방법이
  // 없어서, 상호작용 지도(공유 화면, GET /share/{token} 응답만 가로채
  // 백엔드/로그인 없이 띄운다)에서 지도가 뜬 뒤 확대 버튼으로 새 타일을
  // 요청하게 만들고, 그 요청들을 전부 abort시킨다.
  test("지도가 뜬 뒤 타일 요청 일부가 실패해도 실패 문구로 바뀌지 않는다", async ({ page }) => {
    const fixture = {
      title: "테스트 여행",
      destination: "서울",
      start_date: "2026-01-01",
      end_date: "2026-01-02",
      companion_type: "solo",
      accommodation_name: null,
      accommodation_type: null,
      stays: [],
      itinerary_items: [
        {
          id: 1,
          day_number: 1,
          time_slot: "morning",
          place_name: "경복궁",
          category: "관광",
          notes: "",
          latitude: 37.579617,
          longitude: 126.977041,
        },
      ],
    };
    // 호스트:포트까지 지정해야 한다 - 포트 없는 글롭은 프론트 자체 라우트
    // (5173)의 문서 내비게이션까지 같이 가로채 버린다.
    await page.route(/:8000\/share\/test-token$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture) }),
    );

    await page.goto("/share/test-token");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });
    // 핀이 뜬 걸로 지도가 완전히 load됐음을 확인한 뒤에야 타일 요청을
    // 막는다 - load 이전에 막으면 지도가 아예 못 뜬다(별개 문제).
    await expect(mapRoot.locator(".gonny-map-pin")).toHaveCount(1, { timeout: 15000 });

    await page.route("**/*.pbf", (route) => route.abort());
    await mapRoot.getByRole("button", { name: "확대" }).click();
    await page.waitForTimeout(2000);

    // 타일 abort와 무관하게 실패 문구로 바뀌지 않고 지도가 그대로 떠 있어야 한다.
    await expect(page.getByText("지도를 불러오지 못했어요. 일정은 그대로 볼 수 있어요.")).toHaveCount(0);
    await expect(mapRoot).toBeVisible();
  });
});
