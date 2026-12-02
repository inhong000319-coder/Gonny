import { expect, test } from "@playwright/test";

// 좌표 집계("좌표가 없는 장소 n곳")/번호 매기기 버그 고정 테스트
// (요구사항 6) - GET /share/{token} 응답을 가로채 백엔드도 유효한
// 토큰도 필요 없이 재현한다(/trips/:id와 달리 이 라우트는
// ProtectedRoute가 아니라 토큰 문자열 자체가 뭐든 상관없다). 경복궁은
// 종일 일정처럼 같은 장소명이 슬롯(아침/오후/저녁) 3행에 걸쳐 있고,
// 다른궁은 좌표 없는 장소가 똑같이 3행으로 있는 경우다.
const SHARED_TRIP_FIXTURE = {
  title: "테스트 여행",
  destination: "서울",
  start_date: "2026-01-01",
  end_date: "2026-01-03",
  companion_type: "solo",
  accommodation_name: null,
  accommodation_type: null,
  stays: [],
  itinerary_items: [
    { id: 1, day_number: 1, time_slot: "morning", place_name: "경복궁", category: "관광", notes: "", latitude: 37.579617, longitude: 126.977041 },
    { id: 2, day_number: 1, time_slot: "afternoon", place_name: "경복궁", category: "관광", notes: "", latitude: 37.579617, longitude: 126.977041 },
    { id: 3, day_number: 1, time_slot: "evening", place_name: "경복궁", category: "관광", notes: "", latitude: 37.579617, longitude: 126.977041 },
    { id: 4, day_number: 1, time_slot: "evening", place_name: "창덕궁", category: "관광", notes: "", latitude: 37.5794, longitude: 126.991 },
    { id: 5, day_number: 2, time_slot: "morning", place_name: "다른궁", category: "관광", notes: "", latitude: null, longitude: null },
    { id: 6, day_number: 2, time_slot: "afternoon", place_name: "다른궁", category: "관광", notes: "", latitude: null, longitude: null },
    { id: 7, day_number: 2, time_slot: "evening", place_name: "다른궁", category: "관광", notes: "", latitude: null, longitude: null },
  ],
};

test.describe("공유 화면 지도 - 좌표 집계/번호 매기기 (응답 가로채기, 백엔드 불필요)", () => {
  test("종일 일정 3행은 핀 1개·번호 1개로 묶이고, 좌표 없는 장소도 서로 다른 장소 기준 1곳으로 센다", async ({ page }) => {
    // 호스트:포트까지 지정해야 한다 - 포트 없는 글롭은 프론트 자체
    // 라우트(5173)의 문서 내비게이션까지 같이 가로채 버린다.
    await page.route(/:8000\/share\/test-token$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(SHARED_TRIP_FIXTURE) }),
    );

    await page.goto("/share/test-token");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });

    // 경복궁(3행, 종일 일정 모양)은 핀 1개·번호 1 - 뒤이은 창덕궁이 2로
    // 바로 이어져야 한다(건너뛰면 안 됨, 예전 버그는 4였을 것).
    await expect(mapRoot.locator(".gonny-map-pin")).toHaveCount(2, { timeout: 15000 });
    const orders = await mapRoot.locator(".gonny-map-pin--activity").evaluateAll((els) => els.map((el) => el.textContent));
    expect([...orders].sort()).toEqual(["1", "2"]);

    // 다른궁(좌표 없음, 3행)은 "서로 다른 장소" 기준 1곳으로만 센다
    // (예전 버그는 3곳으로 셌을 것).
    await expect(page.getByText("좌표가 없는 장소 1곳은 지도에 표시되지 않아요.")).toBeVisible();
  });

  // A-3 - 숙소 좌표가 응답에 실려 오면(백엔드가 accommodation_id로
  // 채운 값) 공유 화면도 숙소 핀(집 아이콘)과 숙소<->장소 점선을
  // 그려야 한다. 분할 숙소(2곳)면 숫자 배지도 붙는다. 공유 화면은
  // 읽기 전용이라 핀 클릭 -> 스크롤만 확인한다(hover 연동 없음).
  test("숙소 좌표가 있으면 집 아이콘 핀과 점선이 그려지고, 분할 숙소는 배지가 붙는다", async ({ page }) => {
    const fixture = {
      ...SHARED_TRIP_FIXTURE,
      // 숙소1(1박째)->숙소2(2박째) 전환이라 2일차에도 항목이 있어야
      // 2일차 처리에서 "시작 숙소"로 숙소1, "복귀 숙소"로 숙소2가 모두
      // 잡힌다(day-accommodation.ts의 "d일차 밤은 d박째 숙소" 규칙).
      itinerary_items: [
        SHARED_TRIP_FIXTURE.itinerary_items[0],
        { id: 101, day_number: 2, time_slot: "morning", place_name: "다른 장소", category: "관광", notes: "", latitude: 37.6, longitude: 126.99 },
      ],
      stays: [
        {
          stay_index: 0,
          start_night: 1,
          nights: 1,
          accommodation_name: "테스트 호텔 1",
          accommodation_type: "hotel",
          latitude: 37.58,
          longitude: 126.98,
        },
        {
          stay_index: 1,
          start_night: 2,
          nights: 1,
          accommodation_name: "테스트 호텔 2",
          accommodation_type: "hotel",
          latitude: 37.57,
          longitude: 126.97,
        },
      ],
    };
    await page.route(/:8000\/share\/test-token-stays$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture) }),
    );

    await page.goto("/share/test-token-stays");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });
    // 핀은 지도 load 이후 별도 effect에서 붙는다 - "떠 있다"만으로는
    // 아직 핀이 안 붙었을 수 있어 ready까지 기다려야 안정적이다(플레이키
    // 발견, 세션 중 가끔 0개로 실패하는 것을 확인함).
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    const accommodationPins = mapRoot.locator(".gonny-map-pin--accommodation");
    await expect(accommodationPins).toHaveCount(2);
    // 집 아이콘(인라인 svg) - 텍스트가 아니다.
    await expect(accommodationPins.first().locator("svg")).toHaveCount(1);
    // 분할 숙소(2곳)라 순번 배지가 붙는다.
    const badgeTexts = await accommodationPins.locator(".gonny-map-pin-badge").evaluateAll((els) =>
      els.map((el) => el.textContent),
    );
    expect([...badgeTexts].sort()).toEqual(["1", "2"]);
  });

  test("숙소가 한 곳이면 배지가 없다", async ({ page }) => {
    const fixture = {
      ...SHARED_TRIP_FIXTURE,
      itinerary_items: [SHARED_TRIP_FIXTURE.itinerary_items[0]],
      stays: [
        {
          stay_index: 0,
          start_night: 1,
          nights: 2,
          accommodation_name: "테스트 호텔",
          accommodation_type: "hotel",
          latitude: 37.58,
          longitude: 126.98,
        },
      ],
    };
    await page.route(/:8000\/share\/test-token-single-stay$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fixture) }),
    );

    await page.goto("/share/test-token-single-stay");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    const accommodationPin = mapRoot.locator(".gonny-map-pin--accommodation");
    await expect(accommodationPin).toHaveCount(1);
    await expect(accommodationPin.locator(".gonny-map-pin-badge")).toHaveCount(0);
  });

  test("핀 클릭 -> 그 항목 줄이 스크롤되고 잠깐 강조된다", async ({ page }) => {
    await page.route(/:8000\/share\/test-token-click$/, (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(SHARED_TRIP_FIXTURE) }),
    );

    await page.goto("/share/test-token-click");
    const mapRoot = page.locator(".gonny-map-root.sp-map");
    await expect(mapRoot).toBeVisible({ timeout: 15000 });

    const firstPin = mapRoot.locator(".gonny-map-pin--activity").first();
    await firstPin.click();
    await expect(page.locator(".sp-map-flash")).toHaveCount(1);
  });
});

// 공유 화면(S-07) 지도 - 실제 백엔드 + 유효한 공유 토큰이 있어야 한다.
// 이 세션에선 토큰을 발급할 방법(저장된 여행 + 공유 링크 생성)을 거쳐야
// 해서 고정 토큰을 쓸 수 없었다 - 전체를 "확인 못함"으로 남긴다. 토큰이
// 있으면 아래 형태로 돌릴 수 있다.
test.describe("공유 화면 지도 (백엔드 + 유효한 토큰 필요)", () => {
  test.skip(true, "이 세션에서 공유 토큰을 발급/확인하지 못했다 - 확인 못함");

  test("읽기 전용 지도가 뜨고 일차 필터만 동작한다", async ({ page }) => {
    const token = process.env.PLAYWRIGHT_SHARE_TOKEN ?? "";
    await page.goto(`/share/${token}`);
    const mapRoot = page.locator(".sp-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot.locator(".maplibregl-ctrl-zoom-in")).toHaveCount(1);
    // 읽기 전용 - 핀 클릭으로 뭔가 바뀌는 동작이 없어야 한다(스크롤 대상인
    // 타임라인 항목 자체가 이 화면엔 별도로 강조되지 않음).
  });
});
