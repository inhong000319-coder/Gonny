import { expect, test } from "@playwright/test";

// 한글 라벨 확인 - 랜딩 히어로 지도(서울, 백엔드 불필요)를 확대해
// 지명 라벨이 한글로 보이는지 스크린샷으로 남긴다. 부산 해운대·제주
// 애월은 실제 생성된 일정이 그 동네에 떨어진다는 보장이 없어(백엔드
// 알고리즘이 결정) 이 스펙만으로는 재현할 수 없다 - PR에 "확인 못함"으로
// 남긴다.
//
// 스크린샷은 사람이 눈으로만 확인하는 값이라 자동 실패를 못 잡는다 -
// window.__gonnyMap(테스트 빌드 전용, gonny-map-core.tsx 참고)으로 실제
// MapLibre 인스턴스를 꺼내 queryRenderedFeatures로 도로·장소 라벨
// 레이어가 실제로 렌더링되고, 그중 한글 라벨이 있는지 비시각적으로도
// 확인한다.
test.describe("지도 한글 라벨", () => {
  test("서울(경복궁 인근) 확대 시 라벨이 한글로 보인다", async ({ page }) => {
    await page.goto("/");
    const mapRoot = page.locator(".lp-mock-map .gonny-map-root");
    await expect(mapRoot).toBeVisible();
    await expect(mapRoot).toHaveAttribute("data-map-state", "ready", { timeout: 30000 });

    const rendered = await page.evaluate(() => {
      const map = (window as unknown as { __gonnyMap?: import("maplibre-gl").Map }).__gonnyMap;
      if (!map) return null;
      const features = map.queryRenderedFeatures();
      const roadFeatureCount = features.filter(
        (feature) => feature.sourceLayer === "transportation" && feature.geometry.type === "LineString",
      ).length;
      const labelFeatures = features.filter((feature) => feature.layer?.type === "symbol");
      const koreanLabel = labelFeatures.find((feature) => {
        const props = feature.properties ?? {};
        const name = props["name:ko"] ?? props.name;
        return typeof name === "string" && /[가-힣]/.test(name);
      });
      return {
        roadFeatureCount,
        labelFeatureCount: labelFeatures.length,
        koreanLabel: koreanLabel ? (koreanLabel.properties?.["name:ko"] ?? koreanLabel.properties?.name) : null,
      };
    });

    expect(rendered, "window.__gonnyMap이 노출돼야 한다(테스트 빌드 전용)").not.toBeNull();
    expect(rendered?.roadFeatureCount ?? 0).toBeGreaterThan(0);
    expect(rendered?.labelFeatureCount ?? 0).toBeGreaterThan(0);
    expect(rendered?.koreanLabel).not.toBeNull();

    await expect(mapRoot).toHaveScreenshot("seoul-gyeongbokgung-korean-labels.png", { maxDiffPixelRatio: 0.1 });
  });
});
