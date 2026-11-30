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
});
