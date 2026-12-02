import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

const dirname = path.dirname(fileURLToPath(import.meta.url));
const fixtureOptions = JSON.parse(readFileSync(path.join(dirname, "fixtures/rule-itinerary-options.json"), "utf-8"));
const fixtureItinerary = JSON.parse(readFileSync(path.join(dirname, "fixtures/seoul-2n3d-friend.json"), "utf-8"));

// 결과 화면 카드 껍데기 제거(B-3) - 실제 백엔드 없이도 돌아가도록
// POST /rule-itinerary/generate·GET /rule-itinerary/options 응답을
// 가로챈다(map-share.spec.ts와 같은 기법). fixtures/의 두 JSON은 실제
// RuleItineraryService(순수 규칙 기반, 외부 API 호출 없음)를 코드로
// 직접 호출해 만든 진짜 응답이다(세션 내 1회성 스크립트, 커밋에는
// 결과 JSON만 남음).
async function generateFixtureItinerary(page: Page) {
  await page.route(/:8000\/rule-itinerary\/options$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureOptions) }),
  );
  await page.route(/:8000\/rule-itinerary\/generate$/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixtureItinerary) }),
  );

  await page.goto("/planner");
  await page.getByRole("radio", { name: "서울" }).click();
  await page.getByRole("button", { name: "다음", exact: true }).click();
  // 2단계(언제·누구와/시간/예산과 숙소/이동수단) - 기본값(2박3일, 대중교통
  // 등)이 이미 유효해 그대로 다음으로 넘어간다.
  await expect(page.getByText("언제·누구와")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  // 3단계(관심 테마/일정 운영 방식/동행) - 기본값 그대로.
  await expect(page.getByText("여행 스타일", { exact: true })).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "다음", exact: true }).click();
  // 4단계(확인 및 생성).
  await expect(page.getByText("확인 및 생성")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "일정 만들기" }).click();
  await expect(page.locator(".tc-result-layout")).toBeVisible({ timeout: 15000 });
}

test.describe("결과 화면 레이아웃(B-3, 응답 가로채기 - 백엔드 불필요)", () => {
  test("제목 -> 메타 -> 1일차가 바로 시작하고, 카드 제목/테두리가 없다", async ({ page }) => {
    await generateFixtureItinerary(page);

    // "일차별 추천 동선" 제목·설명을 없앴다.
    await expect(page.getByText("일차별 추천 동선")).toHaveCount(0);
    await expect(page.getByText("오전, 오후, 저녁 흐름으로 끊어서 보기 쉽게 정리했어요.")).toHaveCount(0);

    // 제목 -> 메타 -> 1일차 순서로 바로 이어진다(사이에 카드가 없다).
    const main = page.locator(".tc-result-main");
    await expect(main.locator(".tc-day-card").first()).toBeVisible();
    const firstDayTitle = main.locator(".tc-day-card").first().locator(".tc-day-title");
    await expect(firstDayTitle).toHaveText("1일차");

    // 일차 블록이 더 이상 .tc-card(테두리+배경) 안에 있지 않다.
    await expect(page.locator(".tc-card").filter({ has: page.locator(".tc-day-card") })).toHaveCount(0);
  });

  test("'Gonny가 일정을 짜는 방식'은 일정 맨 아래, 박스 없는 텍스트 버튼이다", async ({ page }) => {
    await generateFixtureItinerary(page);

    // 예전 문구("Gonny는 이렇게 일정을 짜요")는 더 이상 없다.
    await expect(page.getByText("Gonny는 이렇게 일정을 짜요")).toHaveCount(0);

    const toggle = page.getByRole("button", { name: "Gonny가 일정을 짜는 방식" });
    await expect(toggle).toBeVisible();
    // 박스(.tc-card) 안에 있지 않다.
    await expect(page.locator(".tc-card").filter({ has: toggle })).toHaveCount(0);

    // 마지막 일차 다음(즉, 모든 .tc-day-card 뒤)에 위치한다.
    const introBox = page.locator(".tc-intro");
    const dayCards = page.locator(".tc-day-card");
    const dayCount = await dayCards.count();
    const lastDayBox = await dayCards.nth(dayCount - 1).boundingBox();
    const introBoxRect = await introBox.boundingBox();
    expect(introBoxRect!.y).toBeGreaterThan(lastDayBox!.y);

    await toggle.click();
    await expect(page.getByText("선택하신 취향·동행·예산·여행 속도를 기준으로 장소를 골라요.")).toBeVisible();
  });

  test("오른쪽 지도 패널 시작 높이가 왼쪽 1일차 시작과 맞는다", async ({ page }) => {
    await generateFixtureItinerary(page);

    const mapRoot = page.locator(".tc-result-side .gonny-map-root");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });
    // 지도 자체(React.lazy + Suspense)가 스켈레톤 -> 실제 지도로 바뀌며
    // 한 번 더 레이아웃이 흔들릴 수 있어 그 교체가 끝나길 기다린다.
    await expect(page.locator(".gonny-map-skeleton")).toHaveCount(0, { timeout: 15000 });
    // .tc-result-side는 position: sticky라, 스크롤이 조금이라도 된
    // 상태에서 재면 "고정된" 위치가 잡혀 원래 그리드 정렬과 다르게
    // 보인다 - 맨 위로 스크롤한 뒤 재야 둘 다 같은 기준(그리드 상단)으로 비교된다.
    await page.evaluate(() => window.scrollTo(0, 0));

    await expect
      .poll(async () => (await mapRoot.boundingBox()) !== null, { timeout: 10000 })
      .toBe(true);
    const firstDayBox = await page.locator(".tc-day-card").first().boundingBox();
    const mapBox = await mapRoot.boundingBox();
    expect(firstDayBox).not.toBeNull();
    expect(mapBox).not.toBeNull();
    // sticky 패널 정렬 - 완전히 같은 픽셀일 필요는 없지만(내부 여백 차이),
    // 눈에 띄게 어긋나면 안 된다(8px 이내).
    expect(Math.abs(firstDayBox!.y - mapBox!.y)).toBeLessThanOrEqual(8);
  });
});

test.describe("'다른 장소 보기' 링크 스타일(B-4, 응답 가로채기 - 백엔드 불필요)", () => {
  test("왼쪽 정렬·보통 굵기·--muted 색이고, 설명 문장과 시작선이 맞는다", async ({ page }) => {
    await generateFixtureItinerary(page);

    const toggle = page.getByRole("button", { name: "다른 장소 보기" }).first();
    await expect(toggle).toBeVisible();

    const style = await toggle.evaluate((el) => {
      const cs = getComputedStyle(el);
      return { fontWeight: cs.fontWeight, textAlign: cs.textAlign, color: cs.color };
    });
    expect(Number(style.fontWeight)).toBeLessThanOrEqual(400);
    expect(style.textAlign).toBe("left");
    // --tc-muted 토큰 값(회색) - 진한 브랜드 초록(#0f766e 계열)이 아니다.
    expect(style.color).not.toMatch(/15, *118, *110/);

    const toggleBox = await toggle.boundingBox();
    const noteLine = page
      .locator(".tc-stop")
      .filter({ has: page.getByRole("button", { name: "다른 장소 보기" }) })
      .first()
      .locator(".tc-stop-note-lead, .tc-stop-note-line")
      .first();
    const noteBox = await noteLine.boundingBox();
    if (noteBox) {
      expect(Math.abs(toggleBox!.x - noteBox.x)).toBeLessThanOrEqual(2);
    }
  });
});
