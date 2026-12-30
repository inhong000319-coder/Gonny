import { useEffect, useRef, useState } from "react";
import {
  AttributionControl,
  LngLatBounds,
  Map as MaplibreMap,
  Marker,
  NavigationControl,
  setWorkerUrl,
  type ExpressionSpecification,
  type GeoJSONSource,
} from "maplibre-gl";
// maplibre-gl이 자기 번들 안에서 new URL(..., import.meta.url)로 워커
// 경로를 스스로 찾게 두면, 이 컴포넌트가 React.lazy로 별도 청크에 실려
// 비동기로 로드될 때 그 경로가 깨져("Worker failed to load") 지도가
// 실패 상태로 빠지는 문제가 있었다(확인함 - 빌드된 청크 안엔 워커 파일이
// 따로 안 나왔음). Vite의 ?url로 워커 파일 자체를 정적 자산으로 받아
// 명시적으로 지정해 해결한다.
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "./gonny-map.css";
import { resolveMapStyleUrl } from "./map-style-url";
import { dayColorIndex, getDayTextColorVar, resolveDayColorHexByIndex } from "./day-color";
import { countAccommodationPins, getDayFocusPins, getFilterDayNumbers, isPinDimmed } from "./day-filter";
import { GONNY_MAP_LOCALE } from "./locale";
import type { GonnyMapProps, MapPin } from "./types";

setWorkerUrl(maplibreWorkerUrl);

const STYLE_LOAD_TIMEOUT_MS = 10000;
const LINES_SOURCE_ID = "gonny-lines";
const LINES_LAYER_ID = "gonny-lines-layer";

// E2E가 실제 프로덕션 빌드(playwright.config.ts 참고)로 돌기 때문에
// import.meta.env.DEV로는 못 가른다 - 테스트 빌드에서만 세팅하는 별도
// 플래그로, 실제 배포 빌드(.env.example에 없음)에는 노출되지 않는다.
const EXPOSE_MAP_DEBUG = import.meta.env.VITE_EXPOSE_MAP_DEBUG === "true";

type GonnyMapDebugWindow = Window & { __gonnyMap?: MaplibreMap };

// load 이벤트는 스타일 파싱까지만 보장하고, 화면에 보이는 타일이 전부
// 그려졌는지는 보장하지 않는다 - idle(큐가 빈 상태)이 되고서도
// areTilesLoaded()가 아직 false면(막 새 타일 요청이 들어간 경우) 다음
// idle까지 다시 기다린다.
function scheduleIdleReadyCheck(map: MaplibreMap, markReady: () => void) {
  const check = () => {
    if (map.areTilesLoaded()) {
      markReady();
    } else {
      map.once("idle", check);
    }
  };
  map.once("idle", check);
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function isWebglSupported(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

function pinKindLabel(pin: MapPin): string {
  if (pin.kind === "activity") return pin.order != null ? String(pin.order) : "";
  return "";
}

// 숙소 핀 전용 집 아이콘 - 고정된 정적 마크업이라 el.innerHTML에 그대로
// 써도 안전하다(사용자 데이터를 끼워 넣지 않음). 다른 UI 아이콘과 선
// 굵기를 맞춰 stroke-width 1.6, 끝은 둥글게.
const ACCOMMODATION_PIN_ICON =
  '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.6" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  '<path d="M4 11.5 12 4l8 7.5" />' +
  '<path d="M6 10.5V19a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8.5" />' +
  "</svg>";

function buildBounds(pins: MapPin[]): LngLatBounds | null {
  if (pins.length === 0) return null;
  const bounds = new LngLatBounds();
  for (const pin of pins) bounds.extend([pin.longitude, pin.latitude]);
  return bounds;
}

function linesToGeoJson(lines: GonnyMapProps["lines"]): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: lines
      .filter((line) => line.points.length >= 2)
      .map((line) => ({
        type: "Feature",
        properties: { dayColorIndex: dayColorIndex(line.dayNumber), stale: Boolean(line.stale) },
        geometry: { type: "LineString", coordinates: line.points },
      })),
  };
}

export default function GonnyMapCore({
  pins,
  lines,
  selectedPinId,
  onPinHover,
  onPinClick,
  interactive = true,
  heightPx,
  className,
  onError,
}: GonnyMapProps & { onError: (reason: string) => void }) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MaplibreMap | null>(null);
  const markersRef = useRef<Map<string, Marker>>(new Map());
  const hasFitInitialBounds = useRef(false);
  const [activeDay, setActiveDay] = useState<number | "all">("all");
  const [mapLoaded, setMapLoaded] = useState(false);
  const [mapState, setMapState] = useState<"loading" | "ready" | "error">("loading");

  // 숙소 핀(dayNumber 0)은 빼고 모은다 - "0일차" 버튼이 생기지 않게(day-filter.ts).
  const dayNumbers = getFilterDayNumbers(pins);

  // --- 지도 생성(마운트 1회) ---
  useEffect(() => {
    if (!isWebglSupported()) {
      setMapState("error");
      onError("webgl-unsupported");
      return;
    }
    if (!containerRef.current) return;

    const map = new MaplibreMap({
      container: containerRef.current,
      style: resolveMapStyleUrl(),
      center: [127.0, 36.5],
      zoom: 6,
      attributionControl: false,
      dragRotate: false,
      pitchWithRotate: false,
      touchPitch: false,
      maxPitch: 0,
      cooperativeGestures: interactive,
      interactive,
      localIdeographFontFamily: "'Pretendard Variable', sans-serif",
      locale: GONNY_MAP_LOCALE,
    });
    mapRef.current = map;

    // 출처 표기는 상호작용 여부와 무관하게 항상 붙인다(라이선스 요건) -
    // 정적 지도(interactive=false)는 compact 토글 버튼을 누를 수 없으니
    // 처음부터 펼친 상태(compact: false)로 보여준다. 확대/축소 버튼은
    // 상호작용 지도에만.
    map.addControl(new AttributionControl({ compact: interactive }), "bottom-right");
    if (interactive) {
      map.addControl(new NavigationControl({ showCompass: false, showZoom: true }), "top-right");
    }

    let timedOut = false;
    let hasLoaded = false;
    const timeoutId = window.setTimeout(() => {
      timedOut = true;
      setMapState("error");
      onError("timeout");
    }, STYLE_LOAD_TIMEOUT_MS);

    map.on("load", () => {
      if (timedOut) return;
      hasLoaded = true;
      window.clearTimeout(timeoutId);
      map.addSource(LINES_SOURCE_ID, { type: "geojson", data: linesToGeoJson([]) });
      const dayColors = resolveDayColorHexByIndex();
      map.addLayer({
        id: LINES_LAYER_ID,
        type: "line",
        source: LINES_SOURCE_ID,
        layout: { "line-cap": "round" },
        paint: {
          "line-width": 2,
          "line-dasharray": [2, 2],
          "line-opacity": 0.8,
          "line-color": [
            "case",
            ["get", "stale"],
            "#9ca3a0",
            [
              "match",
              ["get", "dayColorIndex"],
              1,
              dayColors[0],
              2,
              dayColors[1],
              3,
              dayColors[2],
              4,
              dayColors[3],
              5,
              dayColors[4],
              6,
              dayColors[5],
              dayColors[0],
            ],
          ] as ExpressionSpecification,
        },
      });
      setMapLoaded(true);
      if (EXPOSE_MAP_DEBUG) {
        (window as GonnyMapDebugWindow).__gonnyMap = map;
      }
      scheduleIdleReadyCheck(map, () => setMapState("ready"));
    });

    // load 이전(스타일 JSON 자체를 못 불러온 경우 등)은 지도를 아예 못
    // 띄운다는 뜻이라 실패 문구로 바꾼다. load 이후엔 타일 하나·글꼴
    // 조각 하나만 실패해도 MapLibre가 error를 내므로, 이미 뜬 지도를
    // 그 때문에 꺼뜨리지 않고 경고만 남긴다.
    map.on("error", (event) => {
      if (hasLoaded) {
        // eslint-disable-next-line no-console
        console.warn("GonnyMap tile/resource error (지도는 유지)", event?.error);
        return;
      }
      // eslint-disable-next-line no-console
      console.error("GonnyMap error", event?.error);
      setMapState("error");
      onError("style-or-tile-error");
    });

    return () => {
      window.clearTimeout(timeoutId);
      for (const marker of markersRef.current.values()) marker.remove();
      markersRef.current.clear();
      if (EXPOSE_MAP_DEBUG && (window as GonnyMapDebugWindow).__gonnyMap === map) {
        delete (window as GonnyMapDebugWindow).__gonnyMap;
      }
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --- 핀(DOM 마커) 갱신 ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded) return;

    const nextIds = new Set(pins.map((pin) => pin.id));
    const accommodationPinCount = countAccommodationPins(pins);
    for (const [id, marker] of markersRef.current.entries()) {
      if (!nextIds.has(id)) {
        marker.remove();
        markersRef.current.delete(id);
      }
    }

    for (const pin of pins) {
      let marker = markersRef.current.get(pin.id);
      if (!marker) {
        const el = document.createElement("button");
        el.type = "button";
        el.className = `gonny-map-pin gonny-map-pin--${pin.kind}`;
        // 핀 배경·선택 링은 흰 숫자와의 대비 때문에 --day-N이 아니라
        // --day-N-text를 쓴다(요구사항 4) - 지도 선(점선)은 --day-N 그대로.
        // 숙소 핀은 특정 일차에 속하지 않아 일차색을 넣지 않는다(선택 링은
        // CSS 기본값 --brand).
        if (pin.kind !== "accommodation") {
          el.style.setProperty("--pin-day-color", getDayTextColorVar(pin.dayNumber));
        }
        if (pin.kind === "accommodation") {
          el.innerHTML = ACCOMMODATION_PIN_ICON;
          if (pin.stayLabel) {
            const badge = document.createElement("span");
            badge.className = "gonny-map-pin-badge";
            badge.textContent = pin.stayLabel;
            el.appendChild(badge);
          }
        } else {
          el.textContent = pinKindLabel(pin);
        }
        el.setAttribute("aria-label", pin.ariaLabel);
        if (interactive) {
          el.addEventListener("mouseenter", () => onPinHover?.(pin.id));
          el.addEventListener("mouseleave", () => onPinHover?.(null));
          el.addEventListener("focus", () => onPinHover?.(pin.id));
          el.addEventListener("blur", () => onPinHover?.(null));
          el.addEventListener("click", () => onPinClick?.(pin.id));
        } else {
          el.tabIndex = -1;
        }
        marker = new Marker({ element: el }).setLngLat([pin.longitude, pin.latitude]).addTo(map);
        markersRef.current.set(pin.id, marker);
      } else {
        marker.setLngLat([pin.longitude, pin.latitude]);
      }

      const el = marker.getElement();
      const isSelected = selectedPinId === pin.id;
      const isDimmed = isPinDimmed(pin, activeDay, accommodationPinCount);
      el.classList.toggle("gonny-map-pin--selected", isSelected);
      el.classList.toggle("gonny-map-pin--dimmed", isDimmed);
    }
  }, [pins, mapLoaded, selectedPinId, activeDay, interactive, onPinHover, onPinClick]);

  // --- 선(GeoJSON) 갱신 ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded) return;
    const source = map.getSource(LINES_SOURCE_ID) as GeoJSONSource | undefined;
    source?.setData(linesToGeoJson(lines));
    if (map.getLayer(LINES_LAYER_ID)) {
      const opacityExpr: ExpressionSpecification =
        activeDay === "all"
          ? (["literal", 0.8] as unknown as ExpressionSpecification)
          : ["case", ["==", ["get", "dayColorIndex"], dayColorIndex(activeDay)], 0.8, 0.3];
      map.setPaintProperty(LINES_LAYER_ID, "line-opacity", opacityExpr);
    }
    // 선 데이터/페인트가 바뀌면 다시 렌더링해야 하니, 그 렌더가 끝나고
    // 타일까지 다 떴는지 한 번 더 확인한다(data-map-state가 갱신 중에도
    // "ready"로 고정돼 있지 않게).
    scheduleIdleReadyCheck(map, () => setMapState("ready"));
  }, [lines, mapLoaded, activeDay]);

  // --- 최초 진입 시에만 전체 범위로 fitBounds ---
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapLoaded || hasFitInitialBounds.current || pins.length === 0) return;
    const bounds = buildBounds(pins);
    if (!bounds) return;
    hasFitInitialBounds.current = true;
    // 처음 보여주는 범위라 애니메이션 없이 바로 맞춘다(움직임 민감 설정과 무관).
    map.fitBounds(bounds, { padding: 48, duration: 0, maxZoom: 16 });
    // 카메라가 움직이면 새 타일이 필요할 수 있다 - 다시 idle을 기다린다.
    scheduleIdleReadyCheck(map, () => setMapState("ready"));
  }, [pins, mapLoaded]);

  function handleSelectDay(day: number | "all") {
    setActiveDay(day);
    const map = mapRef.current;
    if (!map) return;
    // 그 일차의 활동·식사 핀과, 그날 진하게 남는 숙소 핀을 함께 넣는다.
    const targetPins = getDayFocusPins(pins, day);
    const bounds = buildBounds(targetPins);
    if (!bounds) return;
    if (prefersReducedMotion()) {
      map.jumpTo({ center: bounds.getCenter() });
      map.fitBounds(bounds, { padding: 48, duration: 0 });
    } else {
      map.fitBounds(bounds, { padding: 48, duration: 500 });
    }
    scheduleIdleReadyCheck(map, () => setMapState("ready"));
  }

  return (
    <div
      className={`gonny-map-root${className ? ` ${className}` : ""}`}
      style={{ height: heightPx }}
      data-map-state={mapState}
    >
      <div ref={containerRef} className="gonny-map-canvas" />
      {interactive && dayNumbers.length > 1 ? (
        <div className="gonny-map-day-filter" role="group" aria-label="일차 필터">
          <button type="button" aria-pressed={activeDay === "all"} onClick={() => handleSelectDay("all")}>
            전체
          </button>
          {dayNumbers.map((day) => (
            <button key={day} type="button" aria-pressed={activeDay === day} onClick={() => handleSelectDay(day)}>
              {day}일차
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
