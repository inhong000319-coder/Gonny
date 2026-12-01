// MapLibre 기본 UI 문구(영어)를 한국어로 패치한다 - Map 생성 옵션
// locale에 그대로 넘긴다. 다른 화면에서도 같은 문구를 쓰도록 여기
// 상수로 둔다(gonny-map-core.tsx 외에 직접 maplibre-gl을 쓰는 곳이
// 생기면 이걸 재사용한다).
export const GONNY_MAP_LOCALE: Record<string, string> = {
  "CooperativeGesturesHandler.WindowsHelpText": "Ctrl 키를 누른 채 스크롤하면 지도를 확대·축소할 수 있어요",
  "CooperativeGesturesHandler.MacHelpText": "⌘ 키를 누른 채 스크롤하면 지도를 확대·축소할 수 있어요",
  "CooperativeGesturesHandler.MobileHelpText": "두 손가락으로 지도를 움직일 수 있어요",
  "NavigationControl.ZoomIn": "확대",
  "NavigationControl.ZoomOut": "축소",
  "AttributionControl.ToggleAttribution": "출처 보기",
  "Map.Title": "여행 동선 지도",
  "Marker.Title": "지도 핀",
};
