import type { Page } from "@playwright/test";

// ProtectedRoute 안의 화면(예: /community, /trips)에 로그인 상태로
// 들어가는 방법 - AuthProvider.isAuthenticated가 useState(false)로
// 시작해서 useEffect로 한 박자 늦게 true가 되기 때문에, localStorage에
// 토큰을 미리 심어둬도 page.goto로 그 경로에 바로 들어가면
// ProtectedRoute의 첫 렌더가 그 전에 이미 /login으로 Navigate해
// 버린다(실제로 확인함 - 이 세션의 과제 범위 밖이라 고치지 않은
// 알려진 문제, map-trip-detail.spec.ts의 같은 사유 참고).
//
// 대신 로그인 페이지에서 실제 "카카오로 시작하기" 버튼을 눌러
// signInDemo()가 호출된 바로 그 렌더에서 navigate()하게 하면(페이지
// 새로고침이 아니라 SPA 내부 네비게이션) isAuthenticated가 이미
// true인 채로 라우팅되어 이 레이스를 피한다. 이후 보호된 화면으로
// 이동할 때도 반드시 헤더의 실제 <Link>를 눌러야 한다 - page.goto로
// 다시 전체 새로고침하면 같은 레이스가 재현된다.
export async function loginViaDemoFlow(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByRole("button", { name: "카카오로 시작하기" }).click();
}
