import { expect, test } from "@playwright/test";
import { loginViaDemoFlow } from "./auth-helpers";

// EmptyState 리디자인(A-3) - 카드 박스·장식 점선을 없앴다. 실제 쓰는
// 화면 중 로그인이 필요한 곳(trip-list.tsx, /trips)에서 깨지지 않는지
// 한 곳만 실제로 확인한다(auth-helpers.ts의 데모 로그인 우회로 ProtectedRoute
// 레이스를 피한다). 나머지 사용처(profile/trip-memory-*)는 구조상 같은
// 패턴이라 코드 리뷰로 확인했다.
test("여행 목록이 비어 있으면 박스 없는 EmptyState가 보인다", async ({ page }) => {
  await page.route(/:8000\/trips$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: "[]" }),
  );
  await loginViaDemoFlow(page);
  await page.getByRole("link", { name: "내 여행", exact: true }).click();

  const emptyState = page.locator(".empty-state");
  await expect(emptyState).toBeVisible();
  await expect(emptyState.getByRole("heading", { name: "아직 만든 여행이 없어요." })).toBeVisible();
  // 2026-12-03: 위쪽 소개 박스에도 같은 버튼이 있어 중복이라 EmptyState
  // 쪽 버튼은 뺐다(설명 문구는 유지) - 화면 전체엔 버튼이 하나만 남는다.
  await expect(emptyState.getByRole("link", { name: "새 여행 만들기" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "새 여행 만들기" })).toHaveCount(1);
  // 더 이상 .card(테두리+배경 박스)로 감싸지 않는다.
  await expect(page.locator(".card.empty-state")).toHaveCount(0);

  await expect(page).toHaveScreenshot("trips-empty-state.png", { maxDiffPixelRatio: 0.05 });
});
