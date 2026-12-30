import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { apiClient } from "../../../shared/api/client";
import { SafeImage } from "../../../shared/components/media/safe-image";
import { toHttpsImageUrl } from "../../../shared/media-url";
import { PRICE_REFERENCE_PERIOD, formatApproxManwon, formatApproxManwonRange } from "../../../shared/pricing";
import { createItineraryItem } from "../../itinerary/api/create-itinerary-item";
import { WeatherBanner } from "../../itinerary/components/weather-banner";
import { createTrip } from "../../trips/api/create-trip";
import { GonnyMap, addAccommodationPinDay, type MapLine, type MapPin } from "../../../shared/map";
import {
  createItineraryDocDownload,
  createItineraryPrintPreview,
  revokeItineraryExportUrl,
} from "../../../shared/itinerary-export";
import {
  applySlotSwap,
  buildSaveItemsPayload,
  getActiveAlternativePlaceId,
  getEffectiveItem,
  hasAnySlotSwap,
  isAlternativeNameUsedElsewhere,
  isSlotSwapped,
  revertSlotSwap,
  type SlotAlternative,
  type SlotSwapMap,
} from "../utils/slot-swaps";
import {
  applyMealSwap,
  buildMealKey,
  getActiveMealAlternativeId,
  getEffectiveMeal,
  hasAnyMealSwap,
  isMealNameUsedElsewhere,
  isMealSwapped,
  revertMealSwap,
  type MealSwapMap,
} from "../utils/meal-swaps";
import { computeTimelineTravelHints, type TimelineRow } from "../utils/timeline-hints";
import {
  applyAccommodationSwap,
  getEffectiveStayAccommodation,
  hasAnyAccommodationSwap,
  isStaySwapped,
  revertAccommodationSwap,
  shouldHideAccommodationBoundaryConnector,
  shouldHideAccommodationNearPreviousReason,
  shouldHideDayTravelTotal,
  shouldShowAccommodationEndLegStale,
  shouldShowAccommodationStartLegStale,
  type AccommodationAlternative,
  type AccommodationSwapMap,
} from "../utils/accommodation-swap";
import {
  buildTripCreateAccommodationFields,
  formatStayCardTitle,
  getDayAccommodationStays,
} from "../utils/accommodation-stays";
import {
  buildRecalculateRequestPayload,
  canBuildFixedSlotsForRecalculate,
  type AccommodationStayForRecalculate,
} from "../utils/recalculate-request";
import {
  addDaysToISODate,
  buildDurationLabel,
  feasibleArrivalsForDeparture,
  feasibleDeparturesForArrival,
  formatDateRangeLabel,
  formatDurationLabel,
  isDayTripCombinationFeasible,
  toLocalISODate,
} from "../utils/trip-duration";
import { DateRangeCalendar } from "./date-range-calendar";

type CatalogCityOption = {
  continent: string;
  country: string;
  city: string;
  aliases: string[];
  accommodation_type_counts?: Partial<Record<AccommodationTypeLabel, number>>;
  // 장소가 3슬롯을 다 채울 수 있는 최대 일수(기본 0 = 안내 없음). 0/없음이면
  // 표시하지 않는다 - 넘겨도 오류는 아니고 식사 위주 빈 날이 생길 뿐이다.
  recommended_max_days?: number;
  // city_profiles.CityProfile에서 채워진다(Gonny 공통 규칙 V1,
  // 2026.12.16) - 응답에 없을 수도 있어 둘 다 optional이다. 이 폼의
  // cityKo 표시명 표는 이 필드와 무관하게 그대로 둔다(범위 밖).
  city_label?: string;
  default_day_transport?: "transit" | "car";
};

type RuleItineraryCatalogResponse = {
  cities?: CatalogCityOption[];
};

type TimeSlot = "morning" | "afternoon" | "evening";
// First day's arrival time-of-day / last day's departure time-of-day -
// null means "no restriction" (omitted from the request entirely, see
// handleGenerate). Matches the backend's RuleItineraryRequest.
type ArrivalPeriod = "morning" | "afternoon" | "evening" | "night";
type DeparturePeriod = "before_lunch" | "afternoon" | "evening_or_later";
type BudgetBand = "low" | "medium" | "high";
type TripStyle = "tight" | "easy" | "near-stay" | "mobility-first";
type CompanionType = "solo" | "couple" | "friend" | "family";
type TripConcept =
  | "food"
  | "shopping"
  | "relax"
  | "sightseeing"
  | "culture"
  | "nature"
  | "activity"
  | "nightlife"
  | "onsen"
  | "walk"
  | "sports";

// 백엔드 PlaceData.booking - null/undefined는 "예약 안내 없음"(아무것도
// 렌더링하지 않음), 구버전 응답에도 안전하다.
type BookingHint = "required" | "recommended";

// A fact-based "why this place" tag - see the backend's RuleReason. code is
// a stable key (not shown to the user); label is the ready-to-display
// Korean text and is rendered verbatim, never re-translated or scored.
type RuleReason = {
  code: string;
  label: string;
};

// 장소 사진 한 장 - offline으로 수집된 TourAPI 사진(scripts/fetch_place_images.py,
// Gonny_Backend/docs/place_images.md 참고)만 들어온다. license는 공공누리
// 제1유형("kogl1") 고정 - 2026-12-03 결정으로 3유형은 제외했다. 유형을
// 확인할 수 없는 사진은 백엔드가 애초에 수집하지 않으므로 그 외 값은 없다.
type RulePlaceImage = {
  url: string;
  license: "kogl1";
  source: string;
};

// One other place that could fill this same slot instead - see the
// backend's RuleSlotAlternative (PR #104). Always a non-empty place_id
// (unlike RuleItineraryItem, which has no id), since the slot-swap feature
// needs to tell alternatives apart even when two happen to share a name.
type RuleSlotAlternative = {
  place_id: string;
  place_name: string;
  category: string;
  area: string;
  notes: string;
  average_cost_krw?: number | null;
  // 구버전 응답(캐시 등)에는 없을 수 있어 옵셔널 - 없거나 null이면
  // 예약 안내를 표시하지 않는다(labelBookingHint).
  booking?: BookingHint | null;
  // 지도 핀 좌표(구버전 응답에는 없을 수 있어 옵셔널) - 카탈로그에
  // 좌표가 없는 장소는 null.
  latitude?: number | null;
  longitude?: number | null;
  // 구버전 응답(캐시 등)에는 없을 수 있어 옵셔널 - 사진이 없는 장소는
  // null(자리표시 박스를 만들지 않는다, SlotAlternativesPanel 참고).
  image?: RulePlaceImage | null;
};

type RuleItineraryItem = {
  day_number: number;
  time_slot: TimeSlot;
  // POST /rule-itinerary/recalculate용 장소 식별자(PR #109) - 구버전 응답
  // (캐시 등)에는 없을 수 있어 옵셔널. 비어 있는 항목이 하나라도 있으면
  // "바뀐 일정으로 다시 계산" 버튼을 보여주지 않는다 - 아래
  // canBuildFixedSlotsForRecalculate 참고.
  place_id?: string | null;
  place_name: string;
  category: string;
  area: string;
  notes: string;
  // Straight-line travel-time estimate from the previous slot's place, in
  // minutes - null for a day's first slot or a full-day place (see the
  // backend's RuleItineraryItem docstring).
  travel_minutes_from_previous: number | null;
  // Representative adult admission in KRW (0 = confirmed free, null = unknown).
  average_cost_krw?: number | null;
  // Up to 3 reasons this place was recommended, backend priority order.
  // Absent on a response from before this field existed (e.g. a cached
  // result) - normalizeGenerateResponse defaults it to [], never throws.
  reasons: RuleReason[];
  // Up to 3 other places for this same slot - absent on a response from
  // before this field existed, normalizeGenerateResponse defaults it to
  // [] the same way it does reasons. Always [] for a full-day item.
  alternatives: RuleSlotAlternative[];
  // 구버전 응답(캐시 등)에는 없을 수 있어 옵셔널 - RuleSlotAlternative.booking과
  // 같은 "없으면 표시 안 함" 규칙.
  booking?: BookingHint | null;
  // RuleSlotAlternative.latitude/longitude와 같은 계약 - 지도 핀 좌표.
  latitude?: number | null;
  longitude?: number | null;
};

type RuleDayDurationWarning = {
  day_number: number;
  estimated_total_minutes: number;
  message: string;
};

type RuleClosedDayExclusion = {
  day_number: number;
  place_name: string;
  message: string;
};

// 경보 하나의 affected_place_names를 "그 장소가 놓인 슬롯마다 1개씩" 펼친
// 항목 - see the backend's RuleWeatherAffectedItem (PR #115). place_id는
// RuleSlotAlternative와 달리 항상 채워진다(경보가 가리키는 실제 장소라
// 식별자가 늘 있음).
type RuleWeatherAffectedItem = {
  time_slot: TimeSlot;
  place_id: string;
  place_name: string;
  swap_candidates: RuleSlotAlternative[];
};

type RuleWeatherAlert = {
  day_number: number;
  condition: "rain" | "snow";
  precipitation_mm: number;
  affected_place_names: string[];
  suggested_alternatives: string[];
  // PR #115 - 구버전 응답(캐시 등)에는 없을 수 있어 옵셔널. 없거나 비어
  // 있으면 WeatherBanner가 suggested_alternatives 배지 표시로 폴백한다.
  affected_items?: RuleWeatherAffectedItem[];
};

// Field shape deliberately mirrors RuleItineraryItem (minus category,
// which every meal implicitly is "food") - see the backend's
// RuleMealRecommendation schema. Recommended independently per day,
// outside the morning/afternoon/evening slot competition - same spirit
// as accommodation_recommendation being separate from items, just
// repeated per day instead of once for the whole trip.
type RuleMealRecommendation = {
  day_number: number;
  meal_type: "breakfast" | "lunch" | "dinner";
  // PR #118 - 구버전 응답(캐시 등)에는 없을 수 있어 옵셔널. recalculate의
  // fixed_meals로 이 식사를 고정할 때 쓴다(RuleItineraryItem.place_id와
  // 같은 왕복 용도).
  place_id?: string | null;
  place_name: string;
  area: string;
  notes: string;
  travel_minutes_from_previous: number | null;
  // True only for breakfast - the catalog has almost no verified opening
  // hours for food places, so a breakfast pick is a keyword guess that
  // may not actually be open that early. Always false for lunch/dinner.
  hours_unverified: boolean;
  // See RuleItineraryItem.reasons - meals only ever carry a travel-based
  // or meal-time-fit reason.
  reasons: RuleReason[];
  // PR #118 - 없거나 비어 있으면(구버전 포함) "다른 추천" 패널을 그리지
  // 않는다. category는 항상 "food".
  alternatives?: RuleSlotAlternative[];
  // RuleSlotAlternative.latitude/longitude와 같은 계약 - 지도 핀 좌표.
  latitude?: number | null;
  longitude?: number | null;
};

// One day's at-a-glance load - see the backend's RuleDaySummary. Covers
// every day 1..days, including an empty (e.g. arrival) day at
// place_count=0 - never an "intensity" label, just the raw numbers.
type RuleDaySummary = {
  day_number: number;
  place_count: number;
  area_count: number;
  activity_minutes: number;
  travel_minutes: number | null;
  travel_is_partial: boolean;
  transport_mode: "transit" | "car" | null;
};

// Per-day "did we manage to check the weather" status - see the
// backend's RuleDayWeatherStatus. Independent of weather_alerts (which
// stays rain/snow-banner-only, unchanged by this feature).
type WeatherCheckStatus = "checked" | "out_of_range" | "past" | "unavailable" | "no_start_date";
type WeatherCondition = "clear" | "cloudy" | "rain" | "snow";

type RuleDayWeatherStatus = {
  day_number: number;
  date: string | null;
  status: WeatherCheckStatus;
  condition: WeatherCondition | null;
  min_temp_c: number | null;
  max_temp_c: number | null;
};

// view(숙소 조망)는 데이터 신뢰도 문제로 이번 범위에서 표시하지 않는다.
type AccommodationRecommendation = {
  id: string;
  name: string;
  accommodation_type: string;
  checkin_time?: string | null;
  checkout_time?: string | null;
  // 백엔드가 항상 null로 내려준다(시기별 가격 편차가 커 화면에 보여주지
  // 않기로 함) - 응답 호환을 위해 필드만 유지, 렌더링하지 않는다.
  average_price_krw?: number | null;
  // 지도 숙소 핀 좌표 - AccommodationData에 이미 있어 백엔드 변경 없이
  // 내려온다(구버전 응답 대비 옵셔널).
  latitude?: number | null;
  longitude?: number | null;
};

// 숙소 분할(#133) - 트립의 숙소 구역 하나. night n은 [start_night,
// start_night+nights) 구간에 속한다. day_numbers는 그 stay가 출발/도착
// 숙소가 되는 날짜들(체크아웃 날은 두 stay 모두에 들어간다) - 참고용으로만
// 쓰고, 실제 날짜별 출발/도착 판정은 getDayAccommodationStays(순수 함수,
// start_night/nights만 읽음)로 한다.
type AccommodationStay = {
  stay_index: number;
  start_night: number;
  nights: number;
  day_numbers: number[];
  accommodation: AccommodationRecommendation | null;
  alternatives: AccommodationAlternative[];
};

type RuleCostEstimate = {
  min_krw: number;
  max_krw: number;
  priced_place_count: number;
  unpriced_place_count: number;
  accommodation_included: boolean;
  nights: number;
  travelers: number;
};

// The trip-level mode the user actually picks per day (no "walk" - that's
// a per-leg day_travel option, not a day plan). Matches the backend's
// RuleItineraryRequest.transport_by_day.
type DayTransportMode = "transit" | "car";
type TransportMode = "walk" | "transit" | "car";
type TravelEstimateSource = "estimate" | "api";
type TravelLegPointKind = "accommodation" | "place" | "meal";

type RuleTravelOption = {
  mode: TransportMode;
  minutes: number;
};

type RuleTravelLeg = {
  day_number: number;
  from_name: string;
  to_name: string;
  from_kind: TravelLegPointKind;
  to_kind: TravelLegPointKind;
  distance_km: number;
  options: RuleTravelOption[];
  source: TravelEstimateSource;
};

// A day only appears here when expected_leg_count > 0 (the backend's
// itinerary genuinely has something to estimate for that day) - legs can
// still be a partial (or empty) subset of expected_leg_count when some
// place/accommodation lacks coordinates, see missing_leg_count.
type RuleDayTravel = {
  day_number: number;
  legs: RuleTravelLeg[];
  transit_total_minutes: number;
  car_total_minutes: number;
  expected_leg_count: number;
  missing_leg_count: number;
};

// POST /rule-itinerary/compare-transport (see the backend's
// RuleTransportComparisonResponse) - read-only, computed and returned
// as-is by the server; nothing here is recomputed on the frontend.
type TransportComparisonScenario = "all_transit" | "all_car";

type RuleTransportScenarioTotals = {
  transport_by_day: DayTransportMode[] | null;
  total_travel_minutes: number | null;
  any_partial: boolean;
};

type RuleTransportComparisonDay = {
  day_number: number;
  base_mode: DayTransportMode | null;
  scenario_mode: DayTransportMode | null;
  base_travel_minutes: number | null;
  scenario_travel_minutes: number | null;
  base_partial: boolean;
  scenario_partial: boolean;
  only_in_base: string[];
  only_in_scenario: string[];
};

type RuleTransportComparison = {
  scenario: TransportComparisonScenario;
  transport_by_day: DayTransportMode[];
  total_travel_minutes: number | null;
  any_partial: boolean;
  // scenario total - base total; null whenever either side's total is
  // null (see RuleTransportScenarioTotals.total_travel_minutes).
  travel_minutes_delta: number | null;
  same_places: boolean;
  days: RuleTransportComparisonDay[];
  meal_changes: number;
};

type RuleTransportComparisonResponse = {
  base: RuleTransportScenarioTotals;
  comparisons: RuleTransportComparison[];
};

type FeaturedVideo = {
  video_id: string;
  title: string;
  channel: string;
  view_count_text: string;
  published?: string | null;
  youtube_url?: string | null;
  embed_url?: string | null;
  thumbnail_url?: string | null;
};

type RuleItineraryResponse = {
  continent: string;
  country: string;
  city: string;
  travelers: number;
  nights: number;
  days: number;
  budget_band: BudgetBand;
  concepts: TripConcept[];
  style: TripStyle;
  companion_type: CompanionType;
  featured_video?: FeaturedVideo | null;
  items: RuleItineraryItem[];
  day_duration_warnings: RuleDayDurationWarning[];
  closed_day_exclusions: RuleClosedDayExclusion[];
  weather_alerts: RuleWeatherAlert[];
  weather_status: RuleDayWeatherStatus[];
  accommodation_recommendation: AccommodationRecommendation | null;
  // Up to 3 other stays, same ranking accommodation_recommendation itself
  // came from (see the backend's accommodation_scoring.rank_accommodations)
  // - absent on a response from before this field existed,
  // normalizeGenerateResponse defaults it to [].
  accommodation_alternatives: AccommodationAlternative[];
  // #133 - 길이 1이면 accommodation_recommendation/_alternatives와 완전히
  // 같은 내용(stay 0 하나)을 가리킨다. 응답에 없거나(구버전 캐시) 비정상
  // 항목만 있으면 normalizeGenerateResponse가 accommodation_recommendation
  // 하나로 길이 1 stays를 만들어 폴백한다 - 절대 비어있지 않은 추천을
  // 빈 stays로 보여주지 않는다.
  accommodation_stays: AccommodationStay[];
  // "two"/"auto"를 골랐지만 분할 없이 한 곳으로 처리된 이유 - 분할이
  // 실제로 됐거나 "single"을 선택했으면 null.
  accommodation_split_note: string | null;
  meal_recommendations: RuleMealRecommendation[];
  estimated_cost: RuleCostEstimate | null;
  day_travel: RuleDayTravel[];
  transport_by_day: DayTransportMode[] | null;
  arrival_period: ArrivalPeriod | null;
  departure_period: DeparturePeriod | null;
  include_breakfast: boolean;
  day_summaries: RuleDaySummary[];
};

type PlannerFormState = {
  city: string;
  travelers: number;
  start_date: string;
  duration_label: string;
  budget_band: BudgetBand;
  concepts: TripConcept[];
  style: TripStyle;
  companion_type: CompanionType;
  accommodation_types: AccommodationTypeLabel[];
  accommodation_budget_band: BudgetBand | null;
  // #133 - "single"(기본, 한 곳)이면 요청에 안 보낸다(handleGenerate 참고),
  // 기존 요청 payload와 완전히 같아야 하므로. nights < 3이면(나뉠 수
  // 없음) 항상 "single"로 되돌린다 - updateField의 duration_label 분기.
  accommodation_split: AccommodationSplitMode;
  // Modes the user has toggled on (at least one, always). transport_by_day
  // is the day-by-day assignment actually sent to the backend - its length
  // always equals the trip's day count (nights + 1).
  transport_modes: DayTransportMode[];
  transport_by_day: DayTransportMode[];
  // null means "no restriction" - omitted from the request entirely (see
  // handleGenerate), same as transport_by_day being absent server-side.
  arrival_period: ArrivalPeriod | null;
  departure_period: DeparturePeriod | null;
  include_breakfast: boolean;
};

const STEP_COUNT = 4;
const conceptOptions: TripConcept[] = [
  "food",
  "shopping",
  "relax",
  "sightseeing",
  "culture",
  "nature",
  "activity",
  "nightlife",
  "onsen",
  "walk",
  "sports",
];
const budgetOptions: BudgetBand[] = ["low", "medium", "high"];
// 숙소 등급(가격이 아니라 선호) - 과거엔 토글을 켜야 선택지가 나왔지만, 이제는
// 처음부터 보이는 4개 선택지다. budgetOptions/labelBudget/budgetIntensityLabel은
// 활동 예산 쪽 문구라서 여기선 재사용하지 않는다.
const accommodationGradeOptions: { value: BudgetBand | null; label: string; description: string }[] = [
  { value: null, label: "상관없음", description: "등급은 따로 고려하지 않아요" },
  { value: "low", label: "실속", description: "가성비 위주 숙소" },
  { value: "medium", label: "보통", description: "무난한 중간 등급 숙소" },
  { value: "high", label: "고급", description: "호텔급·고급 숙소" },
];
type AccommodationTypeLabel = "호텔" | "모텔" | "호스텔" | "펜션·민박" | "콘도미니엄";
const accommodationTypeOptions: AccommodationTypeLabel[] = ["호텔", "모텔", "호스텔", "펜션·민박", "콘도미니엄"];
// #133 - 백엔드 RuleItineraryRequest.accommodation_split과 같은 3가지 값.
// MIN_NIGHTS_FOR_ACCOMMODATION_SPLIT 미만(1~2박)이면 서버가 어차피 한 곳으로
// 처리하므로, 폼에서도 이 선택지 자체를 숨긴다(아래 selectedNights 비교).
type AccommodationSplitMode = "single" | "two" | "auto";
const MIN_NIGHTS_FOR_ACCOMMODATION_SPLIT = 3;
const accommodationSplitOptions: { value: AccommodationSplitMode; label: string; description: string }[] = [
  { value: "single", label: "한 곳에서 계속 머물기", description: "지금처럼 숙소를 한 곳만 추천해요" },
  { value: "two", label: "두 곳으로 나누기", description: "이동이 줄 수 있는 두 곳으로 나눠서 추천해요" },
  { value: "auto", label: "알아서 정해 주세요", description: "이동이 확실히 줄 때만 숙소를 나눠요" },
];
const styleOptions: TripStyle[] = ["tight", "easy", "near-stay", "mobility-first"];
const companionOptions: CompanionType[] = ["solo", "couple", "friend", "family"];
// 일정 생성 중 단계 표시(마감 디테일) - 서버가 단계 정보를 주지 않아서
// 시간 기반으로만 넘긴다. handleGenerate 근처 useEffect 참고.
const GENERATE_STAGES = ["장소를 고르고 있어요", "동선을 계산하고 있어요", "날씨를 확인하고 있어요"];
const travelerOptions = [
  { value: 1, label: "혼자 여행" },
  { value: 2, label: "둘이서 여행" },
  { value: 3, label: "셋이서 여행" },
  { value: 4, label: "넷이서 여행" },
  { value: 5, label: "5인 이상 여행" },
];
// 여행 날짜 빠른 선택 칩 - 나중에 바꾸기 쉽게 상수로 둔다(5박 6일은
// 의도적으로 뺀 목록 - 작업 지시 그대로).
const QUICK_DURATION_OPTIONS: { nights: number; label: string }[] = [
  { nights: 0, label: "당일치기" },
  { nights: 1, label: "1박 2일" },
  { nights: 2, label: "2박 3일" },
  { nights: 3, label: "3박 4일" },
  { nights: 4, label: "4박 5일" },
  { nights: 6, label: "6박 7일" },
];
// Trip.budget is a required integer on save, but the planner no longer
// collects a won amount. 0 is what the backend's report/expense code
// already treats as "no budget set" (see TripService.get_trip_report).
const UNSET_TRIP_BUDGET = 0;

const initialForm: PlannerFormState = {
  city: "",
  travelers: 2,
  // 로컬(브라우저) 자정 기준 오늘 - toISOString()은 쓰지 않는다(KST에서
  // UTC 자정 전후로 하루 밀리는 문제, trip-duration.ts 모듈 설명 참고).
  start_date: toLocalISODate(new Date()),
  duration_label: "2박 3일",
  budget_band: "medium",
  concepts: ["sightseeing", "food"],
  style: "easy",
  companion_type: "friend",
  accommodation_types: [],
  accommodation_budget_band: null,
  accommodation_split: "single",
  transport_modes: ["transit"],
  transport_by_day: ["transit", "transit", "transit"],
  arrival_period: null,
  departure_period: null,
  include_breakfast: false,
};

// 4단계(랜딩) 히어로의 한 줄 입력바가 navigate("/planner", { state: {
// quickStart } })로 넘기는 값을 초기 폼에 반영한다 - city/duration_label/
// companion_type 세 필드만, 나머지는 전부 initialForm 그대로다. state가
// 없거나 값이 이상하면(직접 주소로 들어온 경우 등) 조용히 initialForm을
// 그대로 쓴다.
function resolveInitialForm(locationState: unknown): PlannerFormState {
  if (!locationState || typeof locationState !== "object" || !("quickStart" in locationState)) {
    return initialForm;
  }
  const quickStart = (locationState as { quickStart?: unknown }).quickStart;
  if (!quickStart || typeof quickStart !== "object") {
    return initialForm;
  }
  const { city, duration_label, companion_type } = quickStart as Record<string, unknown>;
  const nextCity = typeof city === "string" && city ? city : initialForm.city;
  const nextDurationLabel =
    typeof duration_label === "string" && duration_label ? duration_label : initialForm.duration_label;
  // 일자별 이동수단도 빠른 시작으로 정해진 도시·기간에 맞춰 시작한다 - 도시
  // 목록(default_day_transport)은 아직 안 받았으니 우선 코드 기본값(제주만
  // 자동차)으로 채우고, 목록이 도착하면 TripCreateForm의 effect가 그 도시의
  // default_day_transport로 한 번 더 맞춘다(사용자가 이미 바꿨으면 그대로 둔다).
  const days = parseNights(nextDurationLabel) + 1;
  const defaultMode = defaultDayTravelMode(nextCity);
  return {
    ...initialForm,
    city: nextCity,
    duration_label: nextDurationLabel,
    companion_type: companionOptions.includes(companion_type as CompanionType)
      ? (companion_type as CompanionType)
      : initialForm.companion_type,
    transport_modes: [defaultMode],
    transport_by_day: Array.from({ length: days }, () => defaultMode),
  };
}

const cityKo: Record<string, string> = {
  bangkok: "방콕",
  barcelona: "바르셀로나",
  busan: "부산",
  chiangmai: "치앙마이",
  fukuoka: "후쿠오카",
  gangneung: "강릉",
  gyeongju: "경주",
  jeju: "제주",
  jeonju: "전주",
  kyoto: "교토",
  osaka: "오사카",
  paris: "파리",
  rome: "로마",
  seoul: "서울",
  singapore: "싱가포르",
  sokcho: "속초",
  taipei: "타이베이",
  tokyo: "도쿄",
  vladivostok: "블라디보스토크",
  yeosu: "여수",
};

function toCityLabel(value: string) {
  return cityKo[value] ?? value;
}

// 현재 아무 데서도 호출하지 않는 죽은 코드지만(labelTripConcept만 쓰인다),
// 새 컨셉이 "자연" 폴백으로 잘못 떨어지지 않도록 labelTripConcept과 똑같이
// 맞춰 둔다.
function labelConcept(value: TripConcept) {
  if (value === "food") return "미식";
  if (value === "shopping") return "쇼핑";
  if (value === "relax") return "휴양";
  if (value === "sightseeing") return "관광";
  if (value === "culture") return "문화";
  if (value === "activity") return "액티비티";
  if (value === "nightlife") return "나이트라이프";
  if (value === "onsen") return "온천";
  if (value === "walk") return "걷기·산책";
  if (value === "sports") return "레저·스포츠";
  return "자연";
}

function labelTripConcept(value: TripConcept) {
  if (value === "food") return "미식";
  if (value === "shopping") return "쇼핑";
  if (value === "relax") return "휴양";
  if (value === "sightseeing") return "관광";
  if (value === "culture") return "문화";
  if (value === "activity") return "액티비티";
  if (value === "nightlife") return "나이트라이프";
  if (value === "onsen") return "온천";
  if (value === "walk") return "걷기·산책";
  if (value === "sports") return "레저·스포츠";
  return "자연";
}

function labelBudget(value: BudgetBand) {
  if (value === "low") return "가볍게";
  if (value === "medium") return "균형 있게";
  return "조금 더 여유 있게";
}

function budgetIntensityLabel(value: BudgetBand) {
  if (value === "low") return "숙소와 식사를 합리적으로 고르는 절약형";
  if (value === "medium") return "가격과 만족도의 균형을 맞춘 기본형";
  return "숙소와 경험에 여유를 더한 프리미엄형";
}

function budgetHint(value: BudgetBand) {
  if (value === "low") return "가성비 좋은 동선으로 추천해요.";
  if (value === "medium") return "비용과 만족도를 함께 챙겨요.";
  return "조금 더 편안한 경험을 우선해요.";
}

function labelStyle(value: TripStyle) {
  if (value === "tight") return "꽉 차게";
  if (value === "easy") return "여유 있게";
  if (value === "near-stay") return "숙소 근처 중심";
  return "이동 편의 우선";
}

function labelStyleDesc(value: TripStyle) {
  if (value === "tight") return "핵심 장소를 빠르게 많이 둘러봐요.";
  if (value === "easy") return "이동 부담을 줄이고 흐름을 부드럽게 잡아요.";
  if (value === "near-stay") return "한 지역에 머물며 편하게 즐겨요.";
  return "동선 효율과 접근성을 우선해요.";
}

// 도시 표시 이름(toCityLabel) 뒤에 붙는 한국어 주제 조사(은/는) - 마지막
// 글자의 받침 유무로 고른다("서울은"/"부산은"/"제주는" 전부 올바르게).
function withTopicParticle(label: string) {
  const lastChar = label[label.length - 1] ?? "";
  const code = lastChar.codePointAt(0) ?? 0;
  if (code < 0xac00 || code > 0xd7a3) {
    return `${label}는`;
  }
  const hasFinalConsonant = (code - 0xac00) % 28 !== 0;
  return `${label}${hasFinalConsonant ? "은" : "는"}`;
}

function labelCompanion(value: CompanionType) {
  if (value === "solo") return "혼자";
  if (value === "couple") return "커플";
  if (value === "friend") return "친구";
  return "가족";
}

function labelCompanionDesc(value: CompanionType) {
  if (value === "solo") return "혼자 움직이기 부담 없는 일정";
  if (value === "couple") return "분위기와 여유를 살린 일정";
  if (value === "friend") return "함께 즐기기 좋은 활기 있는 일정";
  return "무리 없이 둘러보기 좋은 일정";
}

function labelTimeSlot(value: TimeSlot) {
  if (value === "morning") return "오전";
  if (value === "afternoon") return "오후";
  return "저녁";
}

const arrivalPeriodOptions: Array<ArrivalPeriod | null> = [null, "morning", "afternoon", "evening", "night"];
const departurePeriodOptions: Array<DeparturePeriod | null> = [null, "before_lunch", "afternoon", "evening_or_later"];

function labelArrivalPeriod(value: ArrivalPeriod | null) {
  if (value === null) return "상관없음";
  if (value === "morning") return "오전";
  if (value === "afternoon") return "오후(점심 이후)";
  if (value === "evening") return "저녁";
  return "밤";
}

function labelDeparturePeriod(value: DeparturePeriod | null) {
  if (value === null) return "상관없음";
  if (value === "before_lunch") return "점심 전";
  if (value === "afternoon") return "오후";
  return "저녁 이후";
}

// The slot(s) arrival_period/departure_period excludes, for the "비워진
// 칸" banner shown on day 1 / the last day - see services/arrival_departure.py
// on the backend for the authoritative rule this mirrors (display only,
// no scheduling logic lives here).
function arrivalEmptySlotLabel(value: ArrivalPeriod | null): string | null {
  if (value === "afternoon") return "오전";
  if (value === "evening") return "오전·오후";
  if (value === "night") return "하루 종일";
  return null;
}

function departureEmptySlotLabel(value: DeparturePeriod | null): string | null {
  if (value === "afternoon") return "저녁";
  if (value === "before_lunch") return "오후·저녁";
  return null;
}

function labelMealType(value: RuleMealRecommendation["meal_type"]) {
  if (value === "breakfast") return "아침";
  if (value === "lunch") return "점심";
  return "저녁";
}

function labelWeatherCondition(value: WeatherCondition) {
  if (value === "clear") return "맑음";
  if (value === "cloudy") return "흐림";
  if (value === "rain") return "비";
  return "눈";
}

function formatDayWeatherLine(status: RuleDayWeatherStatus | undefined): string | null {
  if (!status || status.status !== "checked" || !status.condition) {
    return null;
  }
  const conditionLabel = labelWeatherCondition(status.condition);
  if (status.min_temp_c == null || status.max_temp_c == null) {
    return `날씨 예보: ${conditionLabel}`;
  }
  return `날씨 예보: ${conditionLabel} · ${status.min_temp_c}°~${status.max_temp_c}°`;
}

// "장소 N곳 · 활동 약 H시간 M분 · [대중교통/자동차] 이동 약 H시간 M분[ 이상] · 지역 N곳"
// - see RuleDaySummary. Never an intensity/judgement label, only the raw
// counts the backend already computed; "약" always precedes a duration
// since both are estimates (activity_minutes sums catalog durations,
// travel_minutes is the existing day_travel estimate).
function formatActivityMinutesSegment(activityMinutes: number): string | null {
  if (activityMinutes <= 0) {
    return null;
  }
  const hours = Math.floor(activityMinutes / 60);
  const minutes = activityMinutes % 60;
  if (hours === 0) {
    return `활동 약 ${minutes}분`;
  }
  if (minutes === 0) {
    return `활동 약 ${hours}시간`;
  }
  return `활동 약 ${hours}시간 ${minutes}분`;
}

function formatDaySummaryTravelSegment(summary: RuleDaySummary): string | null {
  if (summary.travel_minutes == null) {
    return null;
  }
  const modePrefix = summary.transport_mode === "transit" ? "대중교통 " : summary.transport_mode === "car" ? "자동차 " : "";
  const suffix = summary.travel_is_partial ? " 이상" : "";
  return `${modePrefix}이동 약 ${formatTravelMinutesLabel(summary.travel_minutes)}${suffix}`;
}

// hideTravelSegment: 숙소가 바뀌면 summary.travel_minutes(숙소 출발/복귀
// 구간 포함 - 백엔드 확인한 사실, shouldHideDayTravelTotal 참고)도 낡은
// 값이라 그 세그먼트만 빼고 보여준다(장소·활동·지역 수는 숙소와 무관해
// 그대로 둔다).
function formatDaySummaryLine(summary: RuleDaySummary, hideTravelSegment = false): string {
  const segments = [`장소 ${summary.place_count}곳`];
  const activitySegment = formatActivityMinutesSegment(summary.activity_minutes);
  if (activitySegment) {
    segments.push(activitySegment);
  }
  const travelSegment = hideTravelSegment ? null : formatDaySummaryTravelSegment(summary);
  if (travelSegment) {
    segments.push(travelSegment);
  }
  segments.push(`지역 ${summary.area_count}곳`);
  return segments.join(" · ");
}

// Place-level category codes shown as a chip on each item card. Every
// TripConcept value reuses labelTripConcept's exact wording; the rest are
// PlaceData.activity_type_codes values that can appear in item.category
// but are never a selectable trip concept (confirmed against real
// seoul/busan/jeju generation results - see the PR description). Any
// code not listed here omits the chip entirely rather than showing the
// raw English string.
const NON_CONCEPT_CATEGORY_LABELS: Partial<Record<string, string>> = {
  theme_park: "테마파크",
  local_experience: "현지 체험",
};

function labelPlaceCategory(value: string): string | null {
  if ((conceptOptions as string[]).includes(value)) {
    return labelTripConcept(value as TripConcept);
  }
  return NON_CONCEPT_CATEGORY_LABELS[value] ?? null;
}

// buildDurationLabel/buildEndDate는 이제 ../utils/trip-duration에서
// 가져온다(로컬 날짜 계산으로 교체 - requirements #1).
function parseNights(value: string) {
  const match = value.match(/(\d+)\s*박/);
  if (!match) {
    return 2;
  }

  return Number(match[1]);
}

function isCatalogCityOption(value: unknown): value is CatalogCityOption {
  if (!value || typeof value !== "object") {
    return false;
  }

  const option = value as Record<string, unknown>;
  return (
    typeof option.continent === "string" &&
    typeof option.country === "string" &&
    typeof option.city === "string" &&
    Array.isArray(option.aliases)
  );
}

function isRuleReason(value: unknown): value is RuleReason {
  if (!value || typeof value !== "object") {
    return false;
  }

  const reason = value as Record<string, unknown>;
  return typeof reason.code === "string" && typeof reason.label === "string";
}

function isRulePlaceImage(value: unknown): value is RulePlaceImage {
  if (!value || typeof value !== "object") {
    return false;
  }
  const image = value as Record<string, unknown>;
  return typeof image.url === "string" && image.license === "kogl1";
}

function isRuleSlotAlternative(value: unknown): value is RuleSlotAlternative {
  if (!value || typeof value !== "object") {
    return false;
  }

  const alternative = value as Record<string, unknown>;
  return (
    typeof alternative.place_id === "string" &&
    typeof alternative.place_name === "string" &&
    typeof alternative.category === "string" &&
    typeof alternative.area === "string" &&
    typeof alternative.notes === "string" &&
    (alternative.booking === undefined || alternative.booking === null || typeof alternative.booking === "string") &&
    (alternative.image === undefined || alternative.image === null || isRulePlaceImage(alternative.image))
  );
}

function isRuleItineraryItem(value: unknown): value is RuleItineraryItem {
  if (!value || typeof value !== "object") {
    return false;
  }

  const item = value as Record<string, unknown>;
  return (
    typeof item.day_number === "number" &&
    typeof item.time_slot === "string" &&
    typeof item.place_name === "string" &&
    typeof item.category === "string" &&
    typeof item.area === "string" &&
    typeof item.notes === "string" &&
    (item.travel_minutes_from_previous === null || typeof item.travel_minutes_from_previous === "number") &&
    (item.place_id === undefined || item.place_id === null || typeof item.place_id === "string") &&
    (item.reasons === undefined || Array.isArray(item.reasons)) &&
    (item.alternatives === undefined || item.alternatives === null || Array.isArray(item.alternatives)) &&
    (item.booking === undefined || item.booking === null || typeof item.booking === "string")
  );
}

function isRuleDayDurationWarning(value: unknown): value is RuleDayDurationWarning {
  if (!value || typeof value !== "object") {
    return false;
  }

  const warning = value as Record<string, unknown>;
  return (
    typeof warning.day_number === "number" &&
    typeof warning.estimated_total_minutes === "number" &&
    typeof warning.message === "string"
  );
}

function isRuleClosedDayExclusion(value: unknown): value is RuleClosedDayExclusion {
  if (!value || typeof value !== "object") {
    return false;
  }

  const exclusion = value as Record<string, unknown>;
  return (
    typeof exclusion.day_number === "number" &&
    typeof exclusion.place_name === "string" &&
    typeof exclusion.message === "string"
  );
}

function isRuleWeatherAffectedItem(value: unknown): value is RuleWeatherAffectedItem {
  if (!value || typeof value !== "object") {
    return false;
  }

  const item = value as Record<string, unknown>;
  return (
    typeof item.time_slot === "string" &&
    typeof item.place_id === "string" &&
    typeof item.place_name === "string" &&
    Array.isArray(item.swap_candidates)
  );
}

function isRuleWeatherAlert(value: unknown): value is RuleWeatherAlert {
  if (!value || typeof value !== "object") {
    return false;
  }

  const alert = value as Record<string, unknown>;
  return (
    typeof alert.day_number === "number" &&
    (alert.condition === "rain" || alert.condition === "snow") &&
    typeof alert.precipitation_mm === "number" &&
    Array.isArray(alert.affected_place_names) &&
    alert.affected_place_names.every((name) => typeof name === "string") &&
    Array.isArray(alert.suggested_alternatives) &&
    alert.suggested_alternatives.every((name) => typeof name === "string") &&
    (alert.affected_items === undefined || alert.affected_items === null || Array.isArray(alert.affected_items))
  );
}

function isRuleMealRecommendation(value: unknown): value is RuleMealRecommendation {
  if (!value || typeof value !== "object") {
    return false;
  }

  const meal = value as Record<string, unknown>;
  return (
    typeof meal.day_number === "number" &&
    (meal.meal_type === "breakfast" || meal.meal_type === "lunch" || meal.meal_type === "dinner") &&
    (meal.place_id === undefined || meal.place_id === null || typeof meal.place_id === "string") &&
    typeof meal.place_name === "string" &&
    typeof meal.area === "string" &&
    typeof meal.notes === "string" &&
    (meal.travel_minutes_from_previous === null || typeof meal.travel_minutes_from_previous === "number") &&
    (meal.hours_unverified === undefined || typeof meal.hours_unverified === "boolean") &&
    (meal.reasons === undefined || Array.isArray(meal.reasons)) &&
    (meal.alternatives === undefined || meal.alternatives === null || Array.isArray(meal.alternatives))
  );
}

function isRuleDaySummary(value: unknown): value is RuleDaySummary {
  if (!value || typeof value !== "object") {
    return false;
  }

  const summary = value as Record<string, unknown>;
  return (
    typeof summary.day_number === "number" &&
    typeof summary.place_count === "number" &&
    typeof summary.area_count === "number" &&
    typeof summary.activity_minutes === "number" &&
    (summary.travel_minutes === null || typeof summary.travel_minutes === "number") &&
    typeof summary.travel_is_partial === "boolean" &&
    (summary.transport_mode === null || summary.transport_mode === "transit" || summary.transport_mode === "car")
  );
}

function isWeatherCheckStatus(value: unknown): value is WeatherCheckStatus {
  return (
    value === "checked" ||
    value === "out_of_range" ||
    value === "past" ||
    value === "unavailable" ||
    value === "no_start_date"
  );
}

function isWeatherCondition(value: unknown): value is WeatherCondition {
  return value === "clear" || value === "cloudy" || value === "rain" || value === "snow";
}

function isRuleDayWeatherStatus(value: unknown): value is RuleDayWeatherStatus {
  if (!value || typeof value !== "object") {
    return false;
  }

  const status = value as Record<string, unknown>;
  return (
    typeof status.day_number === "number" &&
    (status.date === null || typeof status.date === "string") &&
    isWeatherCheckStatus(status.status) &&
    (status.condition === null || isWeatherCondition(status.condition)) &&
    (status.min_temp_c === null || typeof status.min_temp_c === "number") &&
    (status.max_temp_c === null || typeof status.max_temp_c === "number")
  );
}

function isArrivalPeriod(value: unknown): value is ArrivalPeriod {
  return value === "morning" || value === "afternoon" || value === "evening" || value === "night";
}

function isDeparturePeriod(value: unknown): value is DeparturePeriod {
  return value === "before_lunch" || value === "afternoon" || value === "evening_or_later";
}

function isAccommodationRecommendation(value: unknown): value is AccommodationRecommendation {
  if (!value || typeof value !== "object") {
    return false;
  }

  const accommodation = value as Record<string, unknown>;
  return (
    typeof accommodation.id === "string" &&
    typeof accommodation.name === "string" &&
    typeof accommodation.accommodation_type === "string"
  );
}

function isAccommodationStay(value: unknown): value is AccommodationStay {
  if (!value || typeof value !== "object") {
    return false;
  }

  const stay = value as Record<string, unknown>;
  return (
    typeof stay.stay_index === "number" &&
    typeof stay.start_night === "number" &&
    typeof stay.nights === "number" &&
    Array.isArray(stay.day_numbers) &&
    stay.day_numbers.every((day) => typeof day === "number") &&
    (stay.accommodation === null || isAccommodationRecommendation(stay.accommodation)) &&
    Array.isArray(stay.alternatives) &&
    stay.alternatives.every(isAccommodationRecommendation)
  );
}

function isRuleCostEstimate(value: unknown): value is RuleCostEstimate {
  if (!value || typeof value !== "object") {
    return false;
  }

  const estimate = value as Record<string, unknown>;
  return (
    typeof estimate.min_krw === "number" &&
    typeof estimate.max_krw === "number" &&
    typeof estimate.priced_place_count === "number" &&
    typeof estimate.unpriced_place_count === "number" &&
    typeof estimate.accommodation_included === "boolean"
  );
}

function isRuleTravelOption(value: unknown): value is RuleTravelOption {
  if (!value || typeof value !== "object") {
    return false;
  }

  const option = value as Record<string, unknown>;
  return (
    (option.mode === "walk" || option.mode === "transit" || option.mode === "car") &&
    typeof option.minutes === "number"
  );
}

function isTravelLegPointKind(value: unknown): value is TravelLegPointKind {
  return value === "accommodation" || value === "place" || value === "meal";
}

function isRuleTravelLeg(value: unknown): value is RuleTravelLeg {
  if (!value || typeof value !== "object") {
    return false;
  }

  const leg = value as Record<string, unknown>;
  return (
    typeof leg.day_number === "number" &&
    typeof leg.from_name === "string" &&
    typeof leg.to_name === "string" &&
    isTravelLegPointKind(leg.from_kind) &&
    isTravelLegPointKind(leg.to_kind) &&
    typeof leg.distance_km === "number" &&
    Array.isArray(leg.options) &&
    leg.options.every(isRuleTravelOption) &&
    (leg.source === "estimate" || leg.source === "api")
  );
}

function isRuleDayTravel(value: unknown): value is RuleDayTravel {
  if (!value || typeof value !== "object") {
    return false;
  }

  const day = value as Record<string, unknown>;
  return (
    typeof day.day_number === "number" &&
    Array.isArray(day.legs) &&
    day.legs.every(isRuleTravelLeg) &&
    typeof day.transit_total_minutes === "number" &&
    typeof day.car_total_minutes === "number" &&
    typeof day.expected_leg_count === "number" &&
    typeof day.missing_leg_count === "number"
  );
}

function isDayTransportModeArray(value: unknown): value is DayTransportMode[] {
  return Array.isArray(value) && value.every((item) => item === "transit" || item === "car");
}

function isTransportComparisonScenario(value: unknown): value is TransportComparisonScenario {
  return value === "all_transit" || value === "all_car";
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isRuleTransportScenarioTotals(value: unknown): value is RuleTransportScenarioTotals {
  if (!value || typeof value !== "object") {
    return false;
  }

  const totals = value as Record<string, unknown>;
  return (
    (totals.transport_by_day === null || isDayTransportModeArray(totals.transport_by_day)) &&
    (totals.total_travel_minutes === null || typeof totals.total_travel_minutes === "number") &&
    typeof totals.any_partial === "boolean"
  );
}

function isRuleTransportComparisonDay(value: unknown): value is RuleTransportComparisonDay {
  if (!value || typeof value !== "object") {
    return false;
  }

  const day = value as Record<string, unknown>;
  return (
    typeof day.day_number === "number" &&
    (day.base_mode === null || day.base_mode === "transit" || day.base_mode === "car") &&
    (day.scenario_mode === null || day.scenario_mode === "transit" || day.scenario_mode === "car") &&
    (day.base_travel_minutes === null || typeof day.base_travel_minutes === "number") &&
    (day.scenario_travel_minutes === null || typeof day.scenario_travel_minutes === "number") &&
    typeof day.base_partial === "boolean" &&
    typeof day.scenario_partial === "boolean" &&
    (day.only_in_base === undefined || isStringArray(day.only_in_base)) &&
    (day.only_in_scenario === undefined || isStringArray(day.only_in_scenario))
  );
}

function isRuleTransportComparison(value: unknown): value is RuleTransportComparison {
  if (!value || typeof value !== "object") {
    return false;
  }

  const comparison = value as Record<string, unknown>;
  return (
    isTransportComparisonScenario(comparison.scenario) &&
    isDayTransportModeArray(comparison.transport_by_day) &&
    (comparison.total_travel_minutes === null || typeof comparison.total_travel_minutes === "number") &&
    typeof comparison.any_partial === "boolean" &&
    (comparison.travel_minutes_delta === null || typeof comparison.travel_minutes_delta === "number") &&
    typeof comparison.same_places === "boolean" &&
    Array.isArray(comparison.days) &&
    comparison.days.every(isRuleTransportComparisonDay) &&
    typeof comparison.meal_changes === "number"
  );
}

// Throws (treated as the "failed to load" state by the caller) only when
// the response is missing its required `base` totals - an individual
// malformed comparison entry is filtered out instead, same permissive
// style as every other list field in normalizeGenerateResponse.
function normalizeCompareTransportResponse(payload: unknown): RuleTransportComparisonResponse {
  if (!payload || typeof payload !== "object") {
    throw new Error("비교 응답 형식이 올바르지 않아요.");
  }

  const data = payload as Record<string, unknown>;
  if (!isRuleTransportScenarioTotals(data.base)) {
    throw new Error("비교 응답 형식이 올바르지 않아요.");
  }

  const comparisons = Array.isArray(data.comparisons) ? data.comparisons.filter(isRuleTransportComparison) : [];
  return {
    base: data.base,
    comparisons: comparisons.map((comparison) => ({
      ...comparison,
      days: comparison.days.map((day) => ({
        ...day,
        only_in_base: day.only_in_base ?? [],
        only_in_scenario: day.only_in_scenario ?? [],
      })),
    })),
  };
}

function formatCostLabel(value: number) {
  return value === 0 ? "무료" : `${value.toLocaleString("ko-KR")}원`;
}

// recommended는 추정값이라 단정하지 않는 문구를 쓴다 - required만 확정
// 안내. null/undefined면 아무것도 보여주지 않는다(호출부에서 처리).
function labelBookingHint(booking: BookingHint | null | undefined): string | null {
  if (booking === "required") return "사전 예약 필요";
  if (booking === "recommended") return "예약을 권장해요";
  return null;
}

// 예상 비용 금액이 1인 기준이 아니라 전체 인원 합계라는 걸 보조 문구에
// 밝힌다 - travelers===1이면 "합계"라는 표현이 어색해 "1인 기준"으로
// 쓴다.
function formatTravelersCostLabel(travelers: number) {
  return travelers === 1 ? "1인 기준" : `${travelers}인 합계`;
}

function normalizeCatalogResponse(payload: unknown) {
  if (!payload || typeof payload !== "object") {
    return [];
  }

  const data = payload as RuleItineraryCatalogResponse;
  if (!Array.isArray(data.cities)) {
    return [];
  }

  return data.cities.filter(isCatalogCityOption);
}

function normalizeGenerateResponse(payload: unknown): RuleItineraryResponse {
  if (!payload || typeof payload !== "object") {
    throw new Error("일정 생성 응답 형식이 올바르지 않아요.");
  }

  const data = payload as Partial<RuleItineraryResponse>;
  if (!Array.isArray(data.items)) {
    throw new Error("생성된 일정 항목이 없어요.");
  }

  const items = data.items.filter(isRuleItineraryItem).map((item) => ({
    ...item,
    // Missing/null on an older response (pre-PR #109) - normalized to
    // null rather than left undefined, so every call site can do a plain
    // truthiness/typeof check (see canBuildFixedSlotsForRecalculate).
    place_id: typeof item.place_id === "string" ? item.place_id : null,
    reasons: Array.isArray(item.reasons) ? item.reasons.filter(isRuleReason) : [],
    // Missing/null on an older cached response (pre-PR #104) - never
    // throws, same permissive default as reasons above.
    alternatives: Array.isArray(item.alternatives) ? item.alternatives.filter(isRuleSlotAlternative) : [],
  }));
  if (items.length === 0) {
    throw new Error("생성된 일정 항목을 해석하지 못했어요.");
  }

  const nights = typeof data.nights === "number" ? data.nights : 0;
  const days = typeof data.days === "number" ? data.days : 0;
  const accommodation_recommendation = isAccommodationRecommendation(data.accommodation_recommendation)
    ? data.accommodation_recommendation
    : null;
  const accommodation_alternatives = Array.isArray(data.accommodation_alternatives)
    ? data.accommodation_alternatives.filter(isAccommodationRecommendation)
    : [];
  // #133 - 응답에 accommodation_stays가 없거나(구버전 캐시) 전부 비정상이면
  // accommodation_recommendation 하나로 길이 1 stays를 만들어 폴백한다 -
  // 화면은 항상 stays를 보고 그리므로, 이 폴백이 없으면 추천 숙소가 있어도
  // 숙소 카드가 아예 안 보이게 된다.
  const parsedStays = Array.isArray(data.accommodation_stays) ? data.accommodation_stays.filter(isAccommodationStay) : [];
  const accommodation_stays: AccommodationStay[] =
    parsedStays.length > 0
      ? parsedStays
      : accommodation_recommendation
        ? [
            {
              stay_index: 0,
              start_night: 1,
              nights,
              day_numbers: Array.from({ length: days }, (_, index) => index + 1),
              accommodation: accommodation_recommendation,
              alternatives: accommodation_alternatives,
            },
          ]
        : [];

  return {
    continent: typeof data.continent === "string" ? data.continent : "",
    country: typeof data.country === "string" ? data.country : "",
    city: typeof data.city === "string" ? data.city : "",
    travelers: typeof data.travelers === "number" ? data.travelers : 0,
    nights,
    days,
    budget_band: (data.budget_band as BudgetBand) ?? "medium",
    concepts: Array.isArray(data.concepts) ? (data.concepts as TripConcept[]) : [],
    style: (data.style as TripStyle) ?? "easy",
    companion_type: (data.companion_type as CompanionType) ?? "friend",
    featured_video:
      data.featured_video && typeof data.featured_video === "object" ? (data.featured_video as FeaturedVideo) : null,
    items,
    day_duration_warnings: Array.isArray(data.day_duration_warnings)
      ? data.day_duration_warnings.filter(isRuleDayDurationWarning)
      : [],
    closed_day_exclusions: Array.isArray(data.closed_day_exclusions)
      ? data.closed_day_exclusions.filter(isRuleClosedDayExclusion)
      : [],
    weather_alerts: Array.isArray(data.weather_alerts)
      ? data.weather_alerts.filter(isRuleWeatherAlert).map((alert) => ({
          ...alert,
          // 구버전 응답(필드 자체가 없음)은 빈 배열로 취급한다 - 과제
          // constraint.
          affected_items: Array.isArray(alert.affected_items)
            ? alert.affected_items.filter(isRuleWeatherAffectedItem).map((item) => ({
                ...item,
                swap_candidates: Array.isArray(item.swap_candidates)
                  ? item.swap_candidates.filter(isRuleSlotAlternative)
                  : [],
              }))
            : [],
        }))
      : [],
    weather_status: Array.isArray(data.weather_status) ? data.weather_status.filter(isRuleDayWeatherStatus) : [],
    accommodation_recommendation,
    accommodation_alternatives,
    accommodation_stays,
    accommodation_split_note:
      typeof data.accommodation_split_note === "string" ? data.accommodation_split_note : null,
    meal_recommendations: Array.isArray(data.meal_recommendations)
      ? data.meal_recommendations.filter(isRuleMealRecommendation).map((meal) => ({
          ...meal,
          place_id: typeof meal.place_id === "string" ? meal.place_id : null,
          hours_unverified: meal.hours_unverified ?? false,
          reasons: Array.isArray(meal.reasons) ? meal.reasons.filter(isRuleReason) : [],
          alternatives: Array.isArray(meal.alternatives) ? meal.alternatives.filter(isRuleSlotAlternative) : [],
        }))
      : [],
    estimated_cost: isRuleCostEstimate(data.estimated_cost) ? data.estimated_cost : null,
    day_travel: Array.isArray(data.day_travel) ? data.day_travel.filter(isRuleDayTravel) : [],
    transport_by_day: isDayTransportModeArray(data.transport_by_day) ? data.transport_by_day : null,
    arrival_period: isArrivalPeriod(data.arrival_period) ? data.arrival_period : null,
    departure_period: isDeparturePeriod(data.departure_period) ? data.departure_period : null,
    include_breakfast: typeof data.include_breakfast === "boolean" ? data.include_breakfast : false,
    day_summaries: Array.isArray(data.day_summaries) ? data.day_summaries.filter(isRuleDaySummary) : [],
  };
}

function groupByDay(items: RuleItineraryItem[]) {
  return items.reduce<Array<{ day: number; items: RuleItineraryItem[] }>>((groups, item) => {
    const current = groups.find((group) => group.day === item.day_number);
    if (current) {
      current.items.push(item);
      return groups;
    }

    groups.push({ day: item.day_number, items: [item] });
    return groups;
  }, []);
}

type DayMealsByType = {
  breakfast?: RuleMealRecommendation;
  lunch?: RuleMealRecommendation;
  dinner?: RuleMealRecommendation;
};

function groupMealsByDay(meals: RuleMealRecommendation[]) {
  const byDay = new Map<number, DayMealsByType>();
  for (const meal of meals) {
    const entry = byDay.get(meal.day_number) ?? {};
    if (meal.meal_type === "breakfast") {
      entry.breakfast = meal;
    } else if (meal.meal_type === "lunch") {
      entry.lunch = meal;
    } else {
      entry.dinner = meal;
    }
    byDay.set(meal.day_number, entry);
  }
  return byDay;
}

// --- Mode-aware day travel (day_travel) ------------------------------------

function defaultDayTravelMode(city: string, cityOptions: CatalogCityOption[] = []): "transit" | "car" {
  const match = cityOptions.find((option) => option.city === city)?.default_day_transport;
  if (match === "transit" || match === "car") {
    return match;
  }
  return city === "jeju" ? "car" : "transit";
}

// --- Transport mode selection (trip-create form) ---------------------------

function labelTransportModeChoice(mode: DayTransportMode) {
  return mode === "transit" ? "대중교통" : "렌터카·자차";
}

function summarizeTransportByDay(transportByDay: DayTransportMode[]) {
  if (transportByDay.length === 0) {
    return "";
  }
  const allSame = transportByDay.every((mode) => mode === transportByDay[0]);
  if (allSame) {
    return labelTransportModeChoice(transportByDay[0]);
  }
  return transportByDay.map((mode, index) => `${index + 1}일차 ${labelTransportModeChoice(mode)}`).join(" · ");
}

// Resizes transport_by_day to match a new day count, truncating or padding
// with the last entry, and swaps any entry that's no longer in
// allowedModes (e.g. the day count shrank/changed independent of mode
// selection) for allowedModes[0].
function resizeTransportByDay(
  current: DayTransportMode[],
  days: number,
  allowedModes: DayTransportMode[],
): DayTransportMode[] {
  const fallback = allowedModes[0] ?? "transit";
  const sanitized = current.map((mode) => (allowedModes.includes(mode) ? mode : fallback));
  if (sanitized.length === days) {
    return sanitized;
  }
  if (sanitized.length > days) {
    return sanitized.slice(0, days);
  }
  const lastMode = sanitized[sanitized.length - 1] ?? fallback;
  return [...sanitized, ...Array.from({ length: days - sanitized.length }, () => lastMode)];
}

function labelTransportMode(mode: "transit" | "car") {
  return mode === "transit" ? "대중교통" : "자동차";
}

function formatTravelMinutesLabel(totalMinutes: number) {
  if (totalMinutes < 60) {
    return `${totalMinutes}분`;
  }
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return minutes > 0 ? `${hours}시간 ${minutes}분` : `${hours}시간`;
}

function formatApproxMinutes(totalMinutes: number) {
  return `약 ${formatTravelMinutesLabel(totalMinutes)}`;
}

function labelTransportComparisonScenario(scenario: TransportComparisonScenario) {
  return scenario === "all_transit" ? "모든 날 대중교통으로 이동하면" : "모든 날 자동차로 이동하면";
}

// The one sentence at the top of each scenario card - see the task spec's
// exact wording. Only ever reads base/comparison totals as given by the
// server, never recomputes a delta itself.
function buildTransportCompareTravelLines(
  base: RuleTransportScenarioTotals,
  comparison: RuleTransportComparison,
): string[] {
  const bothComplete = !base.any_partial && !comparison.any_partial;
  if (bothComplete && comparison.travel_minutes_delta !== null) {
    const delta = comparison.travel_minutes_delta;
    if (delta === 0) {
      return ["이동 시간이 거의 같아요."];
    }
    const direction = delta < 0 ? "줄어요" : "늘어요";
    const baseLabel = base.total_travel_minutes !== null ? formatApproxMinutes(base.total_travel_minutes) : "알 수 없음";
    const scenarioLabel =
      comparison.total_travel_minutes !== null ? formatApproxMinutes(comparison.total_travel_minutes) : "알 수 없음";
    return [`이동 시간이 ${formatApproxMinutes(Math.abs(delta))} ${direction} (현재 ${baseLabel} → ${scenarioLabel})`];
  }

  const lines = ["일부 구간의 이동시간을 계산하지 못해 정확한 차이는 알 수 없어요."];
  const totalsParts: string[] = [];
  if (base.total_travel_minutes !== null) {
    totalsParts.push(`현재 ${formatApproxMinutes(base.total_travel_minutes)} 이상`);
  }
  if (comparison.total_travel_minutes !== null) {
    totalsParts.push(`시나리오 ${formatApproxMinutes(comparison.total_travel_minutes)} 이상`);
  }
  if (totalsParts.length > 0) {
    lines.push(totalsParts.join(" / "));
  }
  return lines;
}

function buildTransportComparePlaceChangeLines(comparison: RuleTransportComparison): string[] {
  return comparison.days
    .filter((day) => day.only_in_base.length > 0 || day.only_in_scenario.length > 0)
    .map((day) => {
      const parts: string[] = [];
      if (day.only_in_base.length > 0) {
        parts.push(`빠지는 장소 ${day.only_in_base.join(", ")}`);
      }
      if (day.only_in_scenario.length > 0) {
        parts.push(`새로 들어가는 장소 ${day.only_in_scenario.join(", ")}`);
      }
      return `${day.day_number}일차: ${parts.join(" · ")}`;
    });
}

function formatComparisonDayMinutesCell(minutes: number | null, isPartial: boolean): string {
  if (minutes === null) {
    return "계산 불가";
  }
  return isPartial ? `${formatApproxMinutes(minutes)} 이상` : formatApproxMinutes(minutes);
}

function formatComparisonDayModeCell(baseMode: DayTransportMode | null, scenarioMode: DayTransportMode | null) {
  const baseLabel = baseMode ? labelTransportMode(baseMode) : "-";
  const scenarioLabel = scenarioMode ? labelTransportMode(scenarioMode) : "-";
  return baseLabel === scenarioLabel ? baseLabel : `${baseLabel} → ${scenarioLabel}`;
}

// Legs are matched by (kind, name) on both ends, never by position - a day
// with a dropped (coordinate-missing) leg would otherwise shift every
// later leg out of alignment with the cards it's meant to sit between.
function travelLegKey(fromKind: TravelLegPointKind, fromName: string, toKind: TravelLegPointKind, toName: string) {
  return `${fromKind}::${fromName}::${toKind}::${toName}`;
}

type DayTimelineEntry =
  | { type: "item"; item: RuleItineraryItem }
  | { type: "meal"; meal: RuleMealRecommendation };

// Point-in-day order the backend builds a day in: [breakfast] -> morning
// -> [lunch] -> afternoon -> [dinner] -> evening (see the backend's
// RuleItineraryService._build_day_sequence_with_kind). Sorting by this
// key - rather than assuming lunch always follows a "morning" entry and
// dinner always follows an "afternoon" entry - is what makes dinner show
// up correctly on a day with no afternoon slot at all (e.g. an evening
// arrival_period), which the old adjacency-based logic missed.
const TIMELINE_SORT_KEY: Record<string, number> = {
  breakfast: 0,
  morning: 1,
  lunch: 2,
  afternoon: 3,
  dinner: 4,
  evening: 5,
};

function timelineEntrySortKey(entry: DayTimelineEntry): number {
  return TIMELINE_SORT_KEY[entry.type === "item" ? entry.item.time_slot : entry.meal.meal_type];
}

function buildDayTimelineEntries(items: RuleItineraryItem[], dayMeals: DayMealsByType | undefined): DayTimelineEntry[] {
  const entries: DayTimelineEntry[] = items.map((item) => ({ type: "item", item }));
  if (dayMeals?.breakfast) {
    entries.push({ type: "meal", meal: dayMeals.breakfast });
  }
  if (dayMeals?.lunch) {
    entries.push({ type: "meal", meal: dayMeals.lunch });
  }
  if (dayMeals?.dinner) {
    entries.push({ type: "meal", meal: dayMeals.dinner });
  }
  // Array.prototype.sort is a stable sort in all modern JS engines, so
  // entries that land on the same key (there's no such case today, but
  // nothing here guarantees one of comparable items can't) keep their
  // original relative order instead of being shuffled.
  return entries.sort((left, right) => timelineEntrySortKey(left) - timelineEntrySortKey(right));
}

function dayTimelineEntryKind(entry: DayTimelineEntry): "place" | "meal" {
  return entry.type === "item" ? "place" : "meal";
}

function dayTimelineEntryName(entry: DayTimelineEntry): string {
  return entry.type === "item" ? entry.item.place_name : entry.meal.place_name;
}

// 지도 핀 id(공백 포함 가능)를 타임라인 DOM의 id 속성으로 쓸 수 있게 한다.
function htmlIdForMapPin(pinId: string): string {
  return `map-pin-${pinId.replace(/\s+/g, "-")}`;
}

const MEAL_TYPE_LABEL: Record<RuleMealRecommendation["meal_type"], string> = {
  breakfast: "아침식사",
  lunch: "점심식사",
  dinner: "저녁식사",
};

type ResultMapData = { pins: MapPin[]; lines: MapLine[]; missingCoordinateCount: number };

// 지도 핀/선 - 교체(slotSwaps/mealSwaps/accommodationSwaps)가 적용된
// "지금 보여야 하는" 장소로 계산한다(타임라인과 같은 getEffective* 규칙).
// 숙소 핀은 stay_index 기준으로 트립 전체에서 1개(분할이면 2개)만 만들고,
// 활동/식사 핀은 day_number 기준으로 매 일자 별도 핀을 만든다(같은
// 장소가 여러 날 추천돼도 날짜별로 따로 보여야 하므로).
function buildResultMapData(params: {
  days: number;
  totalNights: number;
  itemsByDay: Map<number, RuleItineraryItem[]>;
  mealsByDay: Map<number, DayMealsByType>;
  accommodationStays: AccommodationStay[];
  slotSwaps: SlotSwapMap;
  mealSwaps: MealSwapMap;
  accommodationSwaps: AccommodationSwapMap;
}): ResultMapData {
  const { days, totalNights, itemsByDay, mealsByDay, accommodationStays, slotSwaps, mealSwaps, accommodationSwaps } = params;
  const pins: MapPin[] = [];
  const lines: MapLine[] = [];
  const addedPinIds = new Set<string>();
  // 좌표 없는 "서로 다른 장소" 수를 세는 집합 - 숙소는 매일 시작/끝에서
  // 두 번씩, 종일 일정 장소는 슬롯(아침/오후/저녁)마다 한 번씩 같은
  // 항목을 다시 거쳐가므로, 발생 횟수를 그대로 더하면 실제보다 훨씬
  // 많이 집계된다(요구사항 6). 숙소는 stay_index, 장소는 place_id(없으면
  // 이름)로 키를 둔다.
  const missingCoordinateKeys = new Set<string>();

  // 숙소 핀 id -> 핀 - 같은 숙소를 여러 날 거쳐 가도 핀은 하나이고,
  // 거쳐 가는 일차만 dayNumbers에 더한다(지도 일차 필터에서 분할 숙소 중
  // 그날 출발·도착 숙소만 진하게 두는 데 쓴다).
  const accommodationPinsById = new Map<string, MapPin>();

  function addAccommodationPin(
    stay: AccommodationStay | null,
    stayLabel: string | null,
    day: number,
  ): [number, number] | null {
    const accommodation = stay?.accommodation
      ? getEffectiveStayAccommodation(stay.accommodation, accommodationSwaps, stay.stay_index)
      : null;
    if (!stay || !accommodation) return null;
    if (accommodation.latitude == null || accommodation.longitude == null) {
      missingCoordinateKeys.add(`stay-${stay.stay_index}`);
      return null;
    }
    const id = `accommodation-${stay.stay_index}`;
    if (!addedPinIds.has(id)) {
      addedPinIds.add(id);
      const pin: MapPin = {
        id,
        latitude: accommodation.latitude,
        longitude: accommodation.longitude,
        kind: "accommodation",
        // 숙소는 특정 일차에 속하지 않는다 - 필터·흐림은 dayNumbers로 판단.
        dayNumber: 0,
        stayLabel: stayLabel ?? undefined,
        ariaLabel: stayLabel ? `숙소 ${stayLabel}, ${accommodation.name}` : `숙소, ${accommodation.name}`,
        placeName: accommodation.name,
      };
      pins.push(pin);
      accommodationPinsById.set(id, pin);
    }
    const pin = accommodationPinsById.get(id);
    if (pin) addAccommodationPinDay(pin, day);
    return [accommodation.longitude, accommodation.latitude];
  }

  const showStayLabels = accommodationStays.length > 1;

  for (let day = 1; day <= days; day += 1) {
    const rawItems = itemsByDay.get(day) ?? [];
    const effItems = rawItems.map((item) => getEffectiveItem(item, slotSwaps));
    const rawDayMeals = mealsByDay.get(day);
    const effDayMeals: DayMealsByType | undefined = rawDayMeals
      ? {
          breakfast: rawDayMeals.breakfast ? getEffectiveMeal(rawDayMeals.breakfast, mealSwaps) : undefined,
          lunch: rawDayMeals.lunch ? getEffectiveMeal(rawDayMeals.lunch, mealSwaps) : undefined,
          dinner: rawDayMeals.dinner ? getEffectiveMeal(rawDayMeals.dinner, mealSwaps) : undefined,
        }
      : undefined;
    const entries = buildDayTimelineEntries(effItems, effDayMeals);
    if (entries.length === 0) continue;

    const { start: startStay, end: endStay } = getDayAccommodationStays(accommodationStays, totalNights, day);

    const startPoint = addAccommodationPin(
      startStay,
      showStayLabels && startStay ? String(accommodationStays.indexOf(startStay) + 1) : null,
      day,
    );

    let activityOrder = 0;
    // 종일 일정 장소는 슬롯(아침/오후/저녁)마다 entries에 따로 들어있지만
    // 지도엔 핀 하나뿐이라, 바로 앞 항목과 같은 장소면 번호를 올리지
    // 않는다(요구사항 6) - 핀 자체는 addedPinIds로 이미 중복 생성을 막고
    // 있었지만 번호 카운터는 그 보호를 안 받고 있었다.
    let previousItemPlaceKey: string | null = null;

    // 구간별 "재계산 안 됨"(A-4) - 타임라인의 hideIncomingTravel(교체한
    // 항목으로 들어오는/나가는 구간)과 숙소 경계 stale 판정(accommodation-
    // swap.ts)을 그대로 재사용해, 그날 선 전체가 아니라 실제로 낡은
    // 구간만 회색이 되게 한다.
    const timelineRows: TimelineRow[] = entries.map((entry) =>
      entry.type === "item"
        ? { kind: "item", dayNumber: day, timeSlot: entry.item.time_slot }
        : { kind: "meal", dayNumber: day, mealType: entry.meal.meal_type },
    );
    const travelHints = computeTimelineTravelHints(timelineRows, slotSwaps, mealSwaps);
    const startStaySwapped = startStay != null && isStaySwapped(accommodationSwaps, startStay.stay_index);
    const endStaySwapped = endStay != null && isStaySwapped(accommodationSwaps, endStay.stay_index);

    const segmentPoints: [number, number][] = [];
    const segmentStale: boolean[] = [];
    // 좌표가 없어 점을 못 찍은 행의 교체 여부는 다음 점이 찍히는 구간에
    // 이어서 합친다 - 좌표 없는 행이 중간에 끼어도 그 교체 신호가
    // 사라지지 않게.
    let pendingCarryStale = false;
    let firstTimelinePointPushed = false;

    function pushSegmentPoint(point: [number, number], staleIncoming: boolean) {
      if (segmentPoints.length > 0) {
        segmentStale.push(staleIncoming);
      }
      segmentPoints.push(point);
    }

    if (startPoint) pushSegmentPoint(startPoint, false);

    entries.forEach((entry, index) => {
      const hint = travelHints[index];
      let point: [number, number] | null = null;

      if (entry.type === "item") {
        const { item } = entry;
        const placeKey = `place-${item.place_id ?? item.place_name}`;
        if (placeKey !== previousItemPlaceKey) activityOrder += 1;
        previousItemPlaceKey = placeKey;
        if (item.latitude == null || item.longitude == null) {
          missingCoordinateKeys.add(placeKey);
        } else {
          const id = `activity-${day}-${item.place_id ?? `${item.time_slot}-${item.place_name}`}`;
          if (!addedPinIds.has(id)) {
            addedPinIds.add(id);
            pins.push({
              id,
              latitude: item.latitude,
              longitude: item.longitude,
              kind: "activity",
              dayNumber: day,
              order: activityOrder,
              ariaLabel: `${day}일차 ${activityOrder}번째, ${item.place_name}`,
              placeName: item.place_name,
            });
          }
          point = [item.longitude, item.latitude];
        }
      } else {
        const { meal } = entry;
        if (meal.latitude == null || meal.longitude == null) {
          missingCoordinateKeys.add(`place-${meal.place_id ?? meal.place_name}`);
        } else {
          const id = `meal-${day}-${meal.meal_type}`;
          if (!addedPinIds.has(id)) {
            addedPinIds.add(id);
            pins.push({
              id,
              latitude: meal.latitude,
              longitude: meal.longitude,
              kind: "meal",
              dayNumber: day,
              ariaLabel: `${day}일차 ${MEAL_TYPE_LABEL[meal.meal_type]}, ${meal.place_name}`,
              placeName: meal.place_name,
            });
          }
          point = [meal.longitude, meal.latitude];
        }
      }

      if (point) {
        let staleIncoming = hint.hideIncomingTravel || pendingCarryStale;
        if (!firstTimelinePointPushed && startPoint) staleIncoming = staleIncoming || startStaySwapped;
        pushSegmentPoint(point, staleIncoming);
        pendingCarryStale = false;
        firstTimelinePointPushed = true;
      } else {
        pendingCarryStale = pendingCarryStale || hint.hideIncomingTravel;
      }
    });

    const endPoint = addAccommodationPin(
      endStay,
      showStayLabels && endStay ? String(accommodationStays.indexOf(endStay) + 1) : null,
      day,
    );
    if (endPoint) {
      const lastEntry = entries[entries.length - 1];
      const lastRowSwapped =
        lastEntry.type === "item" ? isSlotSwapped(slotSwaps, lastEntry.item) : isMealSwapped(mealSwaps, lastEntry.meal);
      pushSegmentPoint(endPoint, endStaySwapped || lastRowSwapped || pendingCarryStale);
    }

    for (let segmentIndex = 0; segmentIndex < segmentPoints.length - 1; segmentIndex += 1) {
      lines.push({
        id: `day-${day}-seg-${segmentIndex}`,
        dayNumber: day,
        points: [segmentPoints[segmentIndex], segmentPoints[segmentIndex + 1]],
        stale: segmentStale[segmentIndex],
      });
    }
  }

  return { pins, lines, missingCoordinateCount: missingCoordinateKeys.size };
}

function DayTravelPanel({
  dayTravel,
  mode,
  onModeChange,
  hideTotal = false,
}: {
  dayTravel: RuleDayTravel;
  mode: "transit" | "car";
  onModeChange: (mode: "transit" | "car") => void;
  // 숙소가 바뀌면 이 합계(숙소 출발/복귀 구간이 포함된 값 - 백엔드
  // _build_day_travel 확인한 사실, accommodation-swap.ts의
  // shouldHideDayTravelTotal 참고)는 낡은 값이라 숨긴다.
  hideTotal?: boolean;
}) {
  const otherMode: "transit" | "car" = mode === "transit" ? "car" : "transit";
  const selectedTotal = mode === "transit" ? dayTravel.transit_total_minutes : dayTravel.car_total_minutes;
  const otherTotal = mode === "transit" ? dayTravel.car_total_minutes : dayTravel.transit_total_minutes;
  const hasLegs = dayTravel.legs.length > 0;

  return (
    <div className="tc-day-mode">
      <div aria-label="이동수단 선택" className="tc-segment" role="group">
        {(["transit", "car"] as const).map((option) => (
          <button
            aria-pressed={mode === option}
            className={mode === option ? "tc-segment-btn is-selected" : "tc-segment-btn"}
            key={option}
            onClick={() => onModeChange(option)}
            type="button"
          >
            {labelTransportMode(option)}
          </button>
        ))}
      </div>
      {hideTotal ? (
        <p className="tc-day-mode-summary">
          <strong>이동 합계 재계산 안 됨</strong>
          <span>숙소 이동 구간 포함 값은 재계산되지 않았어요</span>
        </p>
      ) : hasLegs ? (
        <p className="tc-day-mode-summary">
          <strong>
            이동 합계 {dayTravel.missing_leg_count > 0 ? "최소 " : ""}약 {formatTravelMinutesLabel(selectedTotal)}
          </strong>
          <span>
            {labelTransportMode(otherMode)} 약 {formatTravelMinutesLabel(otherTotal)}
          </span>
        </p>
      ) : (
        <div className="tc-alert tc-alert-info">이동시간 정보가 부족해요</div>
      )}
      {hasLegs && dayTravel.missing_leg_count > 0 ? (
        <div className="tc-alert tc-alert-warning">
          일부 구간 정보 없음 ({dayTravel.missing_leg_count}개 구간 제외)
        </div>
      ) : null}
    </div>
  );
}

function TravelConnectorRow({
  leg,
  mode,
  label,
}: {
  leg: RuleTravelLeg;
  mode: "transit" | "car";
  label?: string;
}) {
  const modeOption = leg.options.find((option) => option.mode === mode);
  const walkOption = leg.options.find((option) => option.mode === "walk");
  const otherMode: "transit" | "car" = mode === "transit" ? "car" : "transit";
  const otherOption = leg.options.find((option) => option.mode === otherMode);
  const useWalk = walkOption != null && modeOption != null && walkOption.minutes <= modeOption.minutes;
  const primaryText = useWalk
    ? `도보 약 ${walkOption.minutes}분`
    : modeOption
      ? `${labelTransportMode(mode)} 약 ${modeOption.minutes}분`
      : null;

  return (
    <div className="tc-connector">
      {label ? <span className="tc-connector-label">{label}</span> : null}
      {primaryText ? <span className="tc-connector-primary">{primaryText}</span> : null}
      {otherOption ? (
        <span>
          {labelTransportMode(otherMode)} 약 {otherOption.minutes}분
        </span>
      ) : null}
    </div>
  );
}

// 장소당 배지를 하나만 보여준다(A-5) - 이 우선순위에 없는 코드(예:
// concept_match, pace_fit, indoor_ok, community_good)는 뒤로 밀린다.
// "비가 오면 indoor_ok를 time_fit보다 앞에" 요청은 날씨 상태를 이 함수가
// 알 수 없어, indoor_ok를 평소에도 time_fit보다 앞에 둬서 만족시킨다.
const REASON_PRIORITY = [
  "near_previous",
  "transit_friendly",
  "indoor_ok",
  "time_fit",
  "companion_fit",
  "budget_fit",
];

function pickPrimaryReason(reasons: RuleReason[]): RuleReason | null {
  if (reasons.length === 0) {
    return null;
  }
  // Array.prototype.sort는 안정 정렬이라, 우선순위 목록에 없는 코드끼리는
  // 서버가 보낸 순서 그대로 유지된다.
  const ranked = [...reasons].sort((left, right) => {
    const leftRank = REASON_PRIORITY.indexOf(left.code);
    const rightRank = REASON_PRIORITY.indexOf(right.code);
    return (leftRank === -1 ? REASON_PRIORITY.length : leftRank) - (rightRank === -1 ? REASON_PRIORITY.length : rightRank);
  });
  return ranked[0];
}

// 가장 구체적인 이유 하나만 "· 문구" 텍스트로 보여준다(A-5) - 서버
// 라벨을 그대로 쓰되, 고르는 건 여기서 한다. 이유가 없으면 아무것도
// 그리지 않는다(빈 줄도 남기지 않음).
function ReasonChips({ reasons }: { reasons: RuleReason[] }) {
  const primary = pickPrimaryReason(reasons);
  if (!primary) {
    return null;
  }

  return <p className="tc-reason-text">· {primary.label}</p>;
}

// "다른 추천" 칩 목록 - alternatives가 없으면(대안 없음, full-day 항목) 영역
// 자체를 그리지 않는다. 이미 다른 슬롯에서 쓰이고 있는 이름은 비활성화한다
// (단, 지금 이 슬롯에 이미 적용된 대안 자신은 제외 - 자기 자신과 겹친다고
// 비활성화하지 않는다).
function SlotAlternativesPanel({
  alternatives,
  activeAlternativePlaceId,
  isNameUsedElsewhere,
  onSelect,
  onRevert,
}: {
  alternatives: RuleSlotAlternative[];
  activeAlternativePlaceId: string | null;
  isNameUsedElsewhere: (placeName: string) => boolean;
  onSelect: (alternative: RuleSlotAlternative) => void;
  onRevert: () => void;
}) {
  // 기본 접힘(B-4) - 장소마다 칩 3개가 항상 펼쳐져 있으면 화면이 2배로
  // 길어진다. 이미 대안으로 바꾼 상태라면 지금 고른 걸 바로 보여주려고
  // 펼친 채로 시작한다.
  const [isExpanded, setIsExpanded] = useState(Boolean(activeAlternativePlaceId));
  // 사진 로드가 실패한 대안은 썸네일 영역째로 접는다(자리표시 박스를
  // 남기지 않음) - SafeImage 자체는 자기 자신만 숨기므로, 칩의 레이아웃
  // (사진 있음 스타일)까지 되돌리는 건 여기서 추적한다.
  const [failedImagePlaceIds, setFailedImagePlaceIds] = useState<Set<string>>(new Set());

  if (alternatives.length === 0) {
    return null;
  }

  if (!isExpanded) {
    return (
      <button className="tc-alt-reveal-toggle" onClick={() => setIsExpanded(true)} type="button">
        다른 장소 보기
      </button>
    );
  }

  return (
    <div className="tc-alt-panel">
      <span className="tc-alt-label">다른 추천</span>
      <div className="tc-chip-row">
        {alternatives.map((alternative) => {
          const isActive = alternative.place_id === activeAlternativePlaceId;
          const isDisabled = !isActive && isNameUsedElsewhere(alternative.place_name);
          const image =
            alternative.image && !failedImagePlaceIds.has(alternative.place_id) ? alternative.image : null;
          const imageUrl = image ? toHttpsImageUrl(image.url) : null;
          return (
            <button
              aria-pressed={isActive}
              className={`tc-chip tc-alt-chip ${imageUrl ? "tc-alt-chip-with-image" : ""} ${isActive ? "is-selected" : ""}`}
              disabled={isDisabled}
              key={alternative.place_id}
              onClick={() => onSelect(alternative)}
              title={isDisabled ? "이미 다른 일정에 쓰이고 있어요" : undefined}
              type="button"
            >
              {imageUrl ? (
                <SafeImage
                  alt=""
                  className="tc-alt-chip-thumb"
                  onError={() =>
                    setFailedImagePlaceIds((previous) => new Set(previous).add(alternative.place_id))
                  }
                  src={imageUrl}
                />
              ) : null}
              <span className="tc-alt-chip-text">
                <span>
                  {alternative.place_name}
                  <span className="tc-alt-chip-area"> · {alternative.area}</span>
                  {labelBookingHint(alternative.booking) ? (
                    <span className="tc-alt-chip-area"> · {labelBookingHint(alternative.booking)}</span>
                  ) : null}
                </span>
                {image ? <span className="tc-alt-chip-source">사진: {image.source}</span> : null}
              </span>
            </button>
          );
        })}
        {activeAlternativePlaceId ? (
          <button className="tc-btn tc-btn-ghost tc-alt-revert" onClick={onRevert} type="button">
            원래 추천으로 되돌리기
          </button>
        ) : null}
      </div>
    </div>
  );
}

// "다른 숙소" 칩 목록 - 대안이 없으면(풀이 작아 2~4위가 없는 경우) 영역
// 자체를 그리지 않는다. 활동 슬롯과 달리 숙소는 트립 전체에 하나뿐이라
// "다른 슬롯에서 이미 쓰임" 같은 중복 비활성화 규칙이 없다.
function AccommodationAlternativesPanel({
  alternatives,
  activeAlternativeId,
  onSelect,
  onRevert,
}: {
  alternatives: AccommodationAlternative[];
  activeAlternativeId: string | null;
  onSelect: (alternative: AccommodationAlternative) => void;
  onRevert: () => void;
}) {
  if (alternatives.length === 0) {
    return null;
  }

  return (
    <div className="tc-alt-panel">
      <span className="tc-alt-label">다른 숙소</span>
      <div className="tc-chip-row">
        {alternatives.map((alternative) => {
          const isActive = alternative.id === activeAlternativeId;
          return (
            <button
              aria-pressed={isActive}
              className={`tc-chip tc-alt-chip ${isActive ? "is-selected" : ""}`}
              key={alternative.id}
              onClick={() => onSelect(alternative)}
              type="button"
            >
              {alternative.name}
              <span className="tc-alt-chip-area">
                {" "}
                · {alternative.accommodation_type}
              </span>
            </button>
          );
        })}
        {activeAlternativeId ? (
          <button className="tc-btn tc-btn-ghost tc-alt-revert" onClick={onRevert} type="button">
            원래 추천 숙소로 되돌리기
          </button>
        ) : null}
      </div>
    </div>
  );
}

const GONNY_INTRO_LINES = [
  "선택하신 취향·동행·예산·여행 속도를 기준으로 장소를 골라요.",
  "하루 안에서는 서로 가까운 장소를 묶고, 선택한 이동 수단 기준으로 이동 시간을 계산해요.",
  "각 장소 아래 태그는 그 장소를 고른 근거예요.",
  "이동 시간은 거리와 평균 속도로 추정한 값이라 실제와 다를 수 있어요.",
  // 외부 AI API나 학습된 모델을 쓰지 않는다는 원칙(런타임엔 템플릿 +
  // 변수 방식) 그대로 - "학습한 모델" 같은 부정확한 표현을 쓰지 않는다.
  "AI 외부 서비스를 호출하지 않고 Gonny가 정해둔 규칙과 조건으로 일정을 만들어요.",
];

function GonnyIntro({ isOpen, onToggle }: { isOpen: boolean; onToggle: () => void }) {
  return (
    <div className="tc-intro">
      <button aria-expanded={isOpen} className="tc-intro-text-toggle" onClick={onToggle} type="button">
        Gonny가 일정을 짜는 방식
      </button>
      {isOpen ? (
        <ul className="tc-intro-list">
          {GONNY_INTRO_LINES.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

type TransportCompareStatus = "idle" | "loading" | "success" | "error";

// Server-computed comparison, rendered as-is (see
// buildTransportCompareTravelLines etc.) - never a "더 좋아요"/"추천해요"
// style judgement, only the numbers/facts the backend already produced.
function TransportCompareCard({
  isOpen,
  onToggle,
  status,
  data,
  onCompare,
  expandedScenarios,
  onToggleScenarioDetail,
}: {
  isOpen: boolean;
  onToggle: () => void;
  status: TransportCompareStatus;
  data: RuleTransportComparisonResponse | null;
  onCompare: () => void;
  expandedScenarios: Record<string, boolean>;
  onToggleScenarioDetail: (scenario: TransportComparisonScenario) => void;
}) {
  return (
    <div className="tc-card tc-compare-card">
      <button aria-expanded={isOpen} className="tc-intro-toggle" onClick={onToggle} type="button">
        <span>이동 수단을 바꾸면?</span>
        <span aria-hidden="true">{isOpen ? "접기" : "더 보기"}</span>
      </button>
      {isOpen ? (
        <div className="tc-compare-body">
          {status === "idle" ? (
            <button className="tc-btn tc-btn-secondary" onClick={onCompare} type="button">
              비교해 보기
            </button>
          ) : null}
          {status === "loading" ? (
            <div role="status">
              <button className="tc-btn tc-btn-secondary" disabled type="button">
                비교하는 중…
              </button>
            </div>
          ) : null}
          {status === "error" ? (
            <div role="alert">
              <div className="tc-alert tc-alert-danger" style={{ marginBottom: 12 }}>
                비교를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.
              </div>
              <button className="tc-btn tc-btn-secondary" onClick={onCompare} type="button">
                다시 시도
              </button>
            </div>
          ) : null}
          {status === "success" && data ? (
            data.comparisons.length === 0 ? (
              <p className="tc-note" role="status">
                비교할 다른 이동 수단이 없어요.
              </p>
            ) : (
              <div className="tc-compare-scenario-list">
                {data.comparisons.map((comparison) => (
                  <TransportCompareScenarioCard
                    base={data.base}
                    comparison={comparison}
                    isDetailOpen={expandedScenarios[comparison.scenario] ?? false}
                    key={comparison.scenario}
                    onToggleDetail={() => onToggleScenarioDetail(comparison.scenario)}
                  />
                ))}
              </div>
            )
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function TransportCompareScenarioCard({
  base,
  comparison,
  isDetailOpen,
  onToggleDetail,
}: {
  base: RuleTransportScenarioTotals;
  comparison: RuleTransportComparison;
  isDetailOpen: boolean;
  onToggleDetail: () => void;
}) {
  const travelLines = buildTransportCompareTravelLines(base, comparison);
  const placeChangeLines = buildTransportComparePlaceChangeLines(comparison);

  return (
    <div className="tc-compare-scenario">
      <h3 className="tc-compare-scenario-title">{labelTransportComparisonScenario(comparison.scenario)}</h3>
      {travelLines.map((line, index) => (
        <p className="tc-compare-scenario-line" key={`travel-${index}`}>
          {line}
        </p>
      ))}
      <p className="tc-compare-scenario-line">
        {comparison.same_places ? "방문하는 장소는 같아요." : "일부 장소가 달라져요."}
      </p>
      {placeChangeLines.map((line, index) => (
        <p className="tc-compare-scenario-line tc-compare-scenario-sub" key={`place-${index}`}>
          {line}
        </p>
      ))}
      {comparison.meal_changes > 0 ? (
        <p className="tc-compare-scenario-line">식사 장소가 달라지는 날: {comparison.meal_changes}일</p>
      ) : null}
      <p className="tc-compare-scenario-disclaimer">
        이동 시간은 거리와 평균 속도로 추정한 값이라 실제와 다를 수 있어요.
      </p>
      <button
        aria-expanded={isDetailOpen}
        className="tc-compare-detail-toggle"
        onClick={onToggleDetail}
        type="button"
      >
        {isDetailOpen ? "일자별 이동 시간 접기" : "일자별 이동 시간 보기"}
      </button>
      {isDetailOpen ? (
        <div className="tc-compare-day-table">
          {comparison.days.map((day) => (
            <div className="tc-compare-day-row" key={day.day_number}>
              <span className="tc-compare-day-number">{day.day_number}일차</span>
              <span className="tc-compare-day-mode">
                {formatComparisonDayModeCell(day.base_mode, day.scenario_mode)}
              </span>
              <span className="tc-compare-day-minutes">
                {formatComparisonDayMinutesCell(day.base_travel_minutes, day.base_partial)}
                {" → "}
                {formatComparisonDayMinutesCell(day.scenario_travel_minutes, day.scenario_partial)}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function MealCard({
  meal,
  showTravelTime = true,
  visibleReasons,
  changedNote = false,
  activeAlternativePlaceId,
  isNameUsedElsewhere,
  onSelect,
  onRevert,
}: {
  meal: RuleMealRecommendation; // effective(교체 반영) 식사
  showTravelTime?: boolean;
  // hint.hidePrecedingNearPreviousReason 반영 - 생략하면 meal.reasons 그대로.
  visibleReasons?: RuleReason[];
  // 사용자가 고정하지 않았는데 재계산으로 이 식사의 추천이 바뀌었는지.
  changedNote?: boolean;
  activeAlternativePlaceId: string | null;
  isNameUsedElsewhere: (placeName: string) => boolean;
  onSelect: (alternative: RuleSlotAlternative) => void;
  onRevert: () => void;
}) {
  const note = splitNoteLines(meal.notes);
  const reasons = visibleReasons ?? meal.reasons;

  return (
    <div className="tc-stop is-meal">
      <div className="tc-stop-time">
        <span>{labelMealType(meal.meal_type)}</span>
      </div>
      <div className="tc-stop-body">
        {showTravelTime && meal.travel_minutes_from_previous !== null ? (
          <p className="tc-stop-fallback-travel">이전 장소에서 약 {meal.travel_minutes_from_previous}분 이동</p>
        ) : null}
        <div className="tc-stop-name-row">
          <strong className="tc-stop-name">{meal.place_name}</strong>
          <span className="tc-stop-chip">식사</span>
        </div>
        <p className="tc-stop-area">{meal.area}</p>
        <ReasonChips reasons={reasons} />
        {meal.hours_unverified ? (
          <p className="tc-meal-hours-note">영업시간은 방문 전에 직접 확인해 주세요</p>
        ) : null}
        {note.headline ? <p className="tc-stop-note-lead">{note.headline}</p> : null}
        {note.details.map((line, index) => (
          <p key={`${meal.place_name}-note-${index}`} className="tc-stop-note-line">
            {line}
          </p>
        ))}
        {changedNote ? (
          <p className="tc-meal-hours-note">재계산하면서 추천 식당이 바뀌었어요</p>
        ) : null}
        {meal.place_id && meal.alternatives && meal.alternatives.length > 0 ? (
          <SlotAlternativesPanel
            activeAlternativePlaceId={activeAlternativePlaceId}
            alternatives={meal.alternatives}
            isNameUsedElsewhere={isNameUsedElsewhere}
            onRevert={onRevert}
            onSelect={onSelect}
          />
        ) : null}
      </div>
    </div>
  );
}

function countDistinctAreas(items: RuleItineraryItem[]) {
  return new Set(items.map((item) => item.area)).size;
}

function summarizeRoute(items: RuleItineraryItem[]) {
  if (items.length === 0) {
    return "";
  }

  const highlights = items.slice(0, 3).map((item) => item.place_name);
  return highlights.join(" · ");
}

// stay별로 "지금 화면에 표시 중인" 숙소 - 교체됐으면 그 대안, 아니면 원래
// 그 stay의 추천 숙소. handleRecalculate와 handleSaveTrip 둘 다 "저장/재계산
// 요청에 보낼 숙소"를 이 식 하나로 통일한다(과제 constraint - 중복 정의
// 금지). stay가 한 곳(또는 없음)일 때도 길이 0~1짜리 배열로 같은 모양을
// 쓴다 - 호출부가 길이로 분기한다(resolveDisplayedAccommodationId 참고).
function resolveEffectiveAccommodationStays(
  stays: AccommodationStay[],
  swaps: AccommodationSwapMap,
): { stayIndex: number; nights: number; accommodation: AccommodationAlternative | null }[] {
  return stays.map((stay) => ({
    stayIndex: stay.stay_index,
    nights: stay.nights,
    accommodation: stay.accommodation
      ? getEffectiveStayAccommodation(stay.accommodation, swaps, stay.stay_index)
      : null,
  }));
}

// 기존 단일 숙소 경로(accommodation_id)에 쓸 id - stay가 하나 이하일 때만
// 의미가 있다(stay가 여러 곳이면 호출부가 stay_nights/stay_accommodation_ids
// 경로를 대신 쓴다 - buildRecalculateRequestPayload 참고).
function resolveDisplayedAccommodationId(
  effectiveStays: { accommodation: AccommodationAlternative | null }[],
): string | null {
  return effectiveStays[0]?.accommodation?.id ?? null;
}

function splitNoteLines(note: string) {
  const lines = note
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);

  return {
    headline: lines[0] ?? "",
    details: lines.slice(1),
  };
}

export function TripCreateForm() {
  const navigate = useNavigate();
  const location = useLocation();
  const [form, setForm] = useState<PlannerFormState>(() => resolveInitialForm(location.state));
  // 랜딩 빠른 시작으로 도시가 정해진 채 들어왔으면, 도시 목록이 도착했을 때
  // 그 도시의 default_day_transport로 일자별 이동수단을 한 번 맞춘다. 사용자가
  // 그 전에 이동수단이나 도시를 직접 바꾸면 false로 내려 덮어쓰지 않는다.
  const quickStartTransportPendingRef = useRef(form.city !== "");
  const [catalog, setCatalog] = useState<CatalogCityOption[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [currentStep, setCurrentStep] = useState(1);
  const [isGenerating, setIsGenerating] = useState(false);
  const [generateStageIndex, setGenerateStageIndex] = useState<number | null>(null);
  const [isSavingTrip, setIsSavingTrip] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<RuleItineraryResponse | null>(null);
  const [dayTravelMode, setDayTravelMode] = useState<Record<number, "transit" | "car">>({});
  const [docDownload, setDocDownload] = useState<{ href: string; filename: string } | null>(null);
  const [printPreview, setPrintPreview] = useState<{ href: string; filename: string } | null>(null);
  const [isIntroOpen, setIsIntroOpen] = useState(false);
  const [lastGeneratePayload, setLastGeneratePayload] = useState<Record<string, unknown> | null>(null);
  const [isTransportCompareOpen, setIsTransportCompareOpen] = useState(false);
  const [transportCompareStatus, setTransportCompareStatus] = useState<TransportCompareStatus>("idle");
  const [transportCompareData, setTransportCompareData] = useState<RuleTransportComparisonResponse | null>(null);
  const [transportCompareExpandedScenarios, setTransportCompareExpandedScenarios] = useState<Record<string, boolean>>(
    {},
  );
  // 슬롯별 "다른 추천" 교체 상태 - 결과 화면의 로컬 상태로만 관리한다
  // (localStorage 등 영속 저장은 쓰지 않는다 - 과제 constraint). 아래
  // useEffect가 새 result마다(새로 생성하거나 handleEditAgain으로 폼에
  // 돌아가도) 초기화한다.
  const [slotSwaps, setSlotSwaps] = useState<SlotSwapMap>({});
  // 식사별 "다른 추천" 교체 상태 - slotSwaps와 독립적인 별도 상태(서로
  // 읽지 않는다), 같은 시점(아래 useEffect)에 같이 초기화된다.
  const [mealSwaps, setMealSwaps] = useState<MealSwapMap>({});
  // 숙소 교체 상태(#133 - stay_index별) - activity 슬롯과 독립적인 별도
  // 상태(slotSwaps와 서로 읽지 않는다), 같은 시점(아래 useEffect)에 같이
  // 초기화된다. 키가 없는 stay는 원래 추천 숙소 그대로.
  const [accommodationSwaps, setAccommodationSwaps] = useState<AccommodationSwapMap>({});
  // 지도 - 타임라인 hover로 핀을 강조하고(hoveredMapPinId), 핀 클릭으로
  // 타임라인 해당 행을 스크롤+잠깐 강조한다(flashedTimelineMapPinId).
  const [hoveredMapPinId, setHoveredMapPinId] = useState<string | null>(null);
  const [flashedTimelineMapPinId, setFlashedTimelineMapPinId] = useState<string | null>(null);
  // "바뀐 일정으로 다시 계산"(POST /rule-itinerary/recalculate, PR #109) 상태.
  // isRecalculating은 중복 호출 방지용, recalculateError는 결과 화면 안
  // 버튼 근처에 보여줄 실패 메시지 - handleGenerate 실패와 달리 result는
  // 지우지 않는다(과제 constraint).
  const [isRecalculating, setIsRecalculating] = useState(false);
  const [recalculateError, setRecalculateError] = useState("");
  // 사용자가 고정하지 않았는데 재계산으로 추천이 바뀐 식사의 키
  // (meal-swaps.ts의 buildMealKey) 집합 - handleRecalculate가 재계산
  // 직전/직후 식사를 비교해 채운다. 다음 재계산·새 /generate·[다시 입력]
  // 에서 지워지고(아래 useEffect), 사용자가 그 식사를 직접 교체하면
  // handleSelectMealAlternative가 그 키만 지운다.
  const [changedMealKeys, setChangedMealKeys] = useState<Set<string>>(new Set());
  // 재계산 성공 직후에만 세팅 - 아래 useEffect가 이 값을 보고 새 result에
  // changedMealKeys를 적용한다(dayTravelMode의 preserveDayTravelModeOnNextResultRef
  // 와 같은 패턴). 새 /generate 결과에서는 세팅되지 않으므로 빈 Set으로
  // 초기화된다.
  const pendingChangedMealKeysRef = useRef<Set<string> | null>(null);
  // 재계산 성공 직후에만 true로 세팅 - 아래 dayTravelMode useEffect가 이
  // 플래그를 보고 "기본값으로 초기화"를 한 번 건너뛴다(사용자가 고른
  // 일차별 이동수단 토글을 재계산 후에도 유지하기 위함 - 과제 constraint).
  // 새 /generate 결과에서는 이 플래그가 세팅되지 않으므로 기존대로
  // 초기화된다.
  const preserveDayTravelModeOnNextResultRef = useRef(false);
  // 당일치기(0박)로 바뀌면 숙소 관련 선택을 요청에서 완전히 빼야 하므로
  // 폼 값도 비운다 - 다시 1박 이상으로 돌아왔을 때 방금 전 선택을
  // 복원하기 위해 직전 값을 여기 들고 있는다(updateField의 duration_label
  // 분기 참고). 세션 중 한 번도 당일치기였던 적이 없으면 null.
  const savedAccommodationPrefsRef = useRef<{
    accommodation_types: AccommodationTypeLabel[];
    accommodation_budget_band: BudgetBand | null;
  } | null>(null);
  const hasResult = result !== null;

  useEffect(() => {
    setSlotSwaps({});
    setMealSwaps({});
    setAccommodationSwaps({});
    setRecalculateError("");
    if (pendingChangedMealKeysRef.current) {
      setChangedMealKeys(pendingChangedMealKeysRef.current);
      pendingChangedMealKeysRef.current = null;
    } else {
      setChangedMealKeys(new Set());
    }
  }, [result]);

  useEffect(() => {
    if (!result) {
      setDayTravelMode({});
      return;
    }

    if (preserveDayTravelModeOnNextResultRef.current) {
      preserveDayTravelModeOnNextResultRef.current = false;
      return;
    }

    const defaults: Record<number, "transit" | "car"> = {};
    for (const dayTravel of result.day_travel) {
      defaults[dayTravel.day_number] =
        result.transport_by_day?.[dayTravel.day_number - 1] ?? defaultDayTravelMode(result.city, catalog);
    }
    setDayTravelMode(defaults);
  }, [result, catalog]);

  // "한 번 가져온 결과는 같은 일정에 대해 재사용하고, 일정을 다시 만들면
  // 초기화한다" - every new result (a fresh generate, or clearing back to
  // the form) drops whatever comparison was fetched for the previous one.
  useEffect(() => {
    setTransportCompareStatus("idle");
    setTransportCompareData(null);
    setTransportCompareExpandedScenarios({});
  }, [result]);

  useEffect(() => {
    async function loadCatalog() {
      setCatalogLoading(true);
      setError("");

      try {
        const response = await apiClient.get<unknown>("/rule-itinerary/options");
        const nextCatalog = normalizeCatalogResponse(response.data);
        setCatalog(nextCatalog);

        if (nextCatalog.length === 0) {
          setError("도시 목록을 아직 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.");
        }
      } catch (loadError) {
        const nextError = loadError instanceof Error ? loadError.message : "도시 목록을 불러오지 못했어요.";
        setCatalog([]);
        setError(nextError);
      } finally {
        setCatalogLoading(false);
      }
    }

    void loadCatalog();
  }, []);

  const cities = useMemo(
    () => [...catalog].sort((left, right) => toCityLabel(left.city).localeCompare(toCityLabel(right.city), "ko")),
    [catalog],
  );

  const groupedItems = useMemo(() => groupByDay(result?.items ?? []), [result]);
  const itemsByDay = useMemo(() => new Map(groupedItems.map((group) => [group.day, group.items])), [groupedItems]);
  const mealsByDay = useMemo(() => groupMealsByDay(result?.meal_recommendations ?? []), [result]);
  const dayTravelByDay = useMemo(
    () => new Map((result?.day_travel ?? []).map((dayTravel) => [dayTravel.day_number, dayTravel])),
    [result],
  );
  const weatherStatusByDay = useMemo(
    () => new Map((result?.weather_status ?? []).map((status) => [status.day_number, status])),
    [result],
  );
  const outOfRangeWeatherDays = useMemo(
    () =>
      (result?.weather_status ?? [])
        .filter((status) => status.status === "out_of_range")
        .map((status) => status.day_number),
    [result],
  );
  const hasUnavailableWeatherDay = (result?.weather_status ?? []).some((status) => status.status === "unavailable");
  // 날씨 요약 카드(오른쪽 패널)에 보여줄 유효한 날짜가 하나라도 있는지 -
  // 하나도 없으면(전부 unavailable/out_of_range 등) 카드 안에 회색 한
  // 줄만 보여준다(B-3, 별도 경고 박스 대신).
  const hasAnyWeatherLine = result
    ? Array.from({ length: result.days }, (_, index) => index + 1).some(
        (dayNumber) => formatDayWeatherLine(weatherStatusByDay.get(dayNumber)) !== null,
      )
    : false;
  const daySummaryByDay = useMemo(
    () => new Map((result?.day_summaries ?? []).map((summary) => [summary.day_number, summary])),
    [result],
  );
  const allTravelLegs = useMemo(
    () => (result?.day_travel ?? []).flatMap((dayTravel) => dayTravel.legs),
    [result],
  );
  const showTravelEstimateNotice =
    allTravelLegs.length > 0 && allTravelLegs.every((leg) => leg.source === "estimate");
  const selectedNights = parseNights(form.duration_label);
  const totalAreaCount = result ? countDistinctAreas(result.items) : 0;
  // #133 - stay별로 교체 상태를 적용한 "지금 화면에 보여야 하는" 숙소
  // 목록. 트립 전체 기준 "뭐라도 바뀌었는지"는 hasAnyAccommodationSwap로,
  // 날짜별/카드별 판정은 개별 stay_index로 isStaySwapped를 쓴다 - 아래
  // 일차 루프와 숙소 카드 목록이 각각 필요한 stay만 본다.
  const effectiveAccommodationStays = useMemo(
    () => resolveEffectiveAccommodationStays(result?.accommodation_stays ?? [], accommodationSwaps),
    [result, accommodationSwaps],
  );
  // 지도 핀/선 - 별도 fetch 없이 기존 교체 상태로부터 매 렌더 파생한다.
  // day_number <-> stay 매핑은 start_night가 필요해(getDayAccommodationStays)
  // effectiveAccommodationStays(단순화된 모양, start_night 없음)가 아니라
  // 원본 result.accommodation_stays를 쓰고, 교체된 숙소 데이터 자체는
  // getEffectiveStayAccommodation으로 그 안에서 직접 해석한다.
  const resultMapData = useMemo<ResultMapData>(
    () =>
      result
        ? buildResultMapData({
            days: result.days,
            totalNights: selectedNights,
            itemsByDay,
            mealsByDay,
            accommodationStays: result.accommodation_stays,
            slotSwaps,
            mealSwaps,
            accommodationSwaps,
          })
        : { pins: [], lines: [], missingCoordinateCount: 0 },
    [result, selectedNights, itemsByDay, mealsByDay, slotSwaps, mealSwaps, accommodationSwaps],
  );
  const anyAccommodationSwapped = hasAnyAccommodationSwap(accommodationSwaps);
  const canRecalculate = result !== null && canBuildFixedSlotsForRecalculate(result.items);
  const selectedCatalogCity = cities.find((option) => option.city === form.city);
  const availableAccommodationTypes = accommodationTypeOptions.filter(
    (type) => (selectedCatalogCity?.accommodation_type_counts?.[type] ?? 0) > 0,
  );
  const endDate = addDaysToISODate(form.start_date, selectedNights);
  const isDayTrip = selectedNights === 0;
  const unusedSelectedTransportModes = form.transport_modes.filter(
    (mode) => !form.transport_by_day.includes(mode),
  );
  const hasTransportAssignmentGap = form.transport_modes.length > 1 && unusedSelectedTransportModes.length > 0;
  const hasJejuTransitDay = form.city === "jeju" && form.transport_by_day.includes("transit");

  useEffect(() => {
    if (!form.city) {
      return;
    }
    // 도시 목록을 아직 받는 중이거나(첫 렌더엔 빈 배열) 못 받았으면(오류·빈
    // 응답) "목록에 없다"고 판단할 근거가 없다 - 랜딩 빠른 시작으로 받은
    // 도시가 목록 도착 전에 지워지던 문제(F1 버그 2). 목록을 받은 뒤 정말
    // 없을 때만 지운다.
    if (catalogLoading || cities.length === 0) {
      return;
    }

    const cityStillVisible = cities.some((option) => option.city === form.city);
    if (!cityStillVisible) {
      setForm((prev) => {
        const defaultMode = defaultDayTravelMode("", catalog);
        const days = parseNights(prev.duration_label) + 1;
        return {
          ...prev,
          city: "",
          accommodation_types: [],
          transport_modes: [defaultMode],
          transport_by_day: Array.from({ length: days }, () => defaultMode),
        };
      });
    }
  }, [catalogLoading, cities, form.city]);

  // 빠른 시작 도시의 기본 이동수단을 도시 목록 도착 후 한 번 맞춘다(목록이
  // 늦게 와도 같다). 목록에 그 도시가 없으면 위 effect가 도시를 지운다.
  useEffect(() => {
    if (!quickStartTransportPendingRef.current || catalogLoading || catalog.length === 0) {
      return;
    }
    quickStartTransportPendingRef.current = false;
    if (!catalog.some((option) => option.city === form.city)) {
      return;
    }
    const defaultMode = defaultDayTravelMode(form.city, catalog);
    setForm((prev) => {
      const days = parseNights(prev.duration_label) + 1;
      return {
        ...prev,
        transport_modes: [defaultMode],
        transport_by_day: Array.from({ length: days }, () => defaultMode),
      };
    });
  }, [catalog, catalogLoading, form.city]);

  useEffect(() => {
    const previousDocHref = docDownload?.href;
    const previousPrintHref = printPreview?.href;

    if (!result) {
      setDocDownload(null);
      setPrintPreview(null);
      return () => {
        revokeItineraryExportUrl(previousDocHref);
        revokeItineraryExportUrl(previousPrintHref);
      };
    }

    const labels = {
      cityLabel: toCityLabel(result.city),
      budgetLabel: labelBudget(result.budget_band),
      styleLabel: labelStyle(result.style),
      companionLabel: labelCompanion(result.companion_type),
      conceptLabels: result.concepts.map(labelTripConcept),
      timeSlotLabel: (value: string) => labelTimeSlot(value as TimeSlot),
    };

    const nextDocDownload = createItineraryDocDownload(result, labels);
    const nextPrintPreview = createItineraryPrintPreview(result, labels);

    setDocDownload(nextDocDownload);
    setPrintPreview(nextPrintPreview);

    return () => {
      revokeItineraryExportUrl(previousDocHref);
      revokeItineraryExportUrl(previousPrintHref);
      revokeItineraryExportUrl(nextDocDownload.href);
      revokeItineraryExportUrl(nextPrintPreview.href);
    };
  }, [result]);

  // duration_label이 바뀔 때(여행 기간 자체가 바뀔 때) 같이 조정해야 하는
  // 다른 필드들 - updateField("duration_label", ...)와 달력의 onChange
  // (시작일+박수를 한 번에 확정) 둘 다 이 로직을 타야 해서 분리했다.
  const applyNightsSideEffects = (prev: PlannerFormState, nights: number): Partial<PlannerFormState> => {
    const days = nights + 1;
    const patch: Partial<PlannerFormState> = {
      transport_by_day: resizeTransportByDay(prev.transport_by_day, days, prev.transport_modes),
    };
    // #133 - 1~2박으로 줄이면 숙소 구성 선택지 자체가 숨겨지므로, 값도
    // "한 곳"으로 되돌린다(숨겨진 선택을 그대로 들고 있다가 나중에
    // 다시 보일 때 어색하게 남는 걸 막는다).
    if (nights < MIN_NIGHTS_FOR_ACCOMMODATION_SPLIT) {
      patch.accommodation_split = "single";
    }

    const wasDayTrip = parseNights(prev.duration_label) === 0;
    const isNowDayTrip = nights === 0;
    if (isNowDayTrip && !wasDayTrip) {
      // 당일치기로 들어가는 순간의 숙소 선택을 저장해 둔다 - 숙소 관련
      // 입력 자체를 숨기고 요청에서도 빼야 하므로(requirements #6).
      savedAccommodationPrefsRef.current = {
        accommodation_types: prev.accommodation_types,
        accommodation_budget_band: prev.accommodation_budget_band,
      };
      patch.accommodation_types = [];
      patch.accommodation_budget_band = null;
    } else if (!isNowDayTrip && wasDayTrip && savedAccommodationPrefsRef.current) {
      // 다시 1박 이상으로 돌아오면 직전 선택을 복원한다.
      patch.accommodation_types = savedAccommodationPrefsRef.current.accommodation_types;
      patch.accommodation_budget_band = savedAccommodationPrefsRef.current.accommodation_budget_band;
    }

    const nextArrival = (patch.arrival_period ?? prev.arrival_period) as ArrivalPeriod | null;
    const nextDeparture = (patch.departure_period ?? prev.departure_period) as DeparturePeriod | null;
    if (isNowDayTrip && !isDayTripCombinationFeasible(nextArrival, nextDeparture)) {
      // 당일치기로 바뀌며 기존 도착·출발 조합이 더는 불가능해지면 출발
      // 선택을 비운다(requirements #6 - "이미 고른 출발이 불가능해지면
      // 출발 선택을 비운다").
      patch.departure_period = null;
    }

    return patch;
  };

  const updateField = <K extends keyof PlannerFormState>(key: K, value: PlannerFormState[K]) => {
    if (key === "city") {
      quickStartTransportPendingRef.current = false;
    }
    setForm((prev) => {
      const next: PlannerFormState = { ...prev, [key]: value };

      if (key === "city") {
        const defaultMode = defaultDayTravelMode(value as string, catalog);
        const days = parseNights(prev.duration_label) + 1;
        next.accommodation_types = [];
        next.transport_modes = [defaultMode];
        next.transport_by_day = Array.from({ length: days }, () => defaultMode);
      }

      if (key === "duration_label") {
        Object.assign(next, applyNightsSideEffects(prev, parseNights(value as string)));
      }

      // 당일치기일 때만 도착·출발 조합 제약이 있다 - 방금 바꾼 쪽 때문에
      // 이미 골라둔 반대쪽이 더는 불가능해지면 반대쪽을 비운다(requirements
      // #6, 양방향 동일 규칙).
      if (parseNights(next.duration_label) === 0) {
        if (key === "arrival_period" && !isDayTripCombinationFeasible(next.arrival_period, prev.departure_period)) {
          next.departure_period = null;
        }
        if (key === "departure_period" && !isDayTripCombinationFeasible(prev.arrival_period, next.departure_period)) {
          next.arrival_period = null;
        }
      }

      return next;
    });
  };

  // 달력에서 시작일~종료일(또는 당일치기)을 한 번에 확정했을 때 - 두 필드
  // (start_date, duration_label)를 한 번의 setForm으로 같이 바꿔야
  // updateField를 두 번 호출할 때 생기는 중간 상태(옛 시작일 + 새 박수 등)
  // 없이 항상 유효한 값을 유지한다(requirements #2).
  const handleDateRangeChange = (nextStartDate: string, nextNights: number) => {
    setForm((prev) => ({
      ...prev,
      start_date: nextStartDate,
      duration_label: buildDurationLabel(nextNights),
      ...applyNightsSideEffects(prev, nextNights),
    }));
  };

  const toggleAccommodationType = (type: AccommodationTypeLabel) => {
    setForm((prev) => ({
      ...prev,
      accommodation_types: prev.accommodation_types.includes(type)
        ? prev.accommodation_types.filter((item) => item !== type)
        : [...prev.accommodation_types, type],
    }));
  };

  const toggleTransportMode = (mode: DayTransportMode) => {
    quickStartTransportPendingRef.current = false;
    setForm((prev) => {
      const days = parseNights(prev.duration_label) + 1;
      const isSelected = prev.transport_modes.includes(mode);

      if (days === 1) {
        // Only one mode chip can be active on a 1-day trip - picking the
        // other one swaps the selection instead of adding to it.
        if (isSelected) {
          return prev;
        }
        return { ...prev, transport_modes: [mode], transport_by_day: [mode] };
      }

      if (isSelected) {
        if (prev.transport_modes.length === 1) {
          // At least one mode must always stay selected.
          return prev;
        }
        const nextModes = prev.transport_modes.filter((item) => item !== mode);
        const fallback = nextModes[0];
        return {
          ...prev,
          transport_modes: nextModes,
          transport_by_day: prev.transport_by_day.map((assigned) => (assigned === mode ? fallback : assigned)),
        };
      }

      // Turning a new mode on: keep the existing day assignments, but make
      // sure the newly enabled mode is actually used somewhere (the last
      // day) rather than appearing selected with zero days assigned.
      const nextByDay = [...prev.transport_by_day];
      if (nextByDay.length > 0 && !nextByDay.includes(mode)) {
        nextByDay[nextByDay.length - 1] = mode;
      }
      return {
        ...prev,
        transport_modes: [...prev.transport_modes, mode],
        transport_by_day: nextByDay,
      };
    });
  };

  const setDayTransportMode = (dayIndex: number, mode: DayTransportMode) => {
    quickStartTransportPendingRef.current = false;
    setForm((prev) => {
      const nextByDay = [...prev.transport_by_day];
      nextByDay[dayIndex] = mode;
      return { ...prev, transport_by_day: nextByDay };
    });
  };

  const toggleConcept = (concept: TripConcept) => {
    setForm((prev) => {
      const hasConcept = prev.concepts.includes(concept);
      const nextConcepts = hasConcept
        ? prev.concepts.filter((item) => item !== concept)
        : [...prev.concepts, concept];

      return {
        ...prev,
        concepts: nextConcepts.length > 0 ? nextConcepts : ["sightseeing"],
      };
    });
  };

  // Shared with handleCompareTransport, which must POST the exact same
  // body to /compare-transport (see lastGeneratePayload) - never
  // recomputed or drifted from what /generate itself was called with.
  const buildGenerateRequestPayload = () => {
    const {
      accommodation_types,
      accommodation_budget_band,
      accommodation_split,
      transport_modes,
      arrival_period,
      departure_period,
      include_breakfast,
      ...planForm
    } = form;
    return {
      ...planForm,
      travelers: Number(form.travelers) || 2,
      ...(accommodation_types.length > 0 ? { accommodation_types } : {}),
      ...(accommodation_budget_band ? { accommodation_budget_band } : {}),
      // "single"(기본)이면 안 보낸다 - 기존 요청 payload와 완전히 같아야
      // 한다(#133 과제 constraint).
      ...(accommodation_split !== "single" ? { accommodation_split } : {}),
      ...(arrival_period ? { arrival_period } : {}),
      ...(departure_period ? { departure_period } : {}),
      ...(include_breakfast ? { include_breakfast } : {}),
    };
  };

  // 1초 안에 응답이 오면 cleanup이 아직 안 울린 타이머를 전부 지워서
  // 단계 표시 자체가 안 뜬다(깜빡임 방지). 응답이 오면 isGenerating이
  // false로 바뀌어 다음 렌더에서 즉시 null로 되돌아간다.
  useEffect(() => {
    if (!isGenerating) {
      setGenerateStageIndex(null);
      return;
    }
    const timers = GENERATE_STAGES.map((_, index) =>
      window.setTimeout(() => setGenerateStageIndex(index), 1000 + index * 1200),
    );
    return () => {
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [isGenerating]);

  const handleGenerate = async () => {
    setIsGenerating(true);
    setError("");
    setMessage("");

    try {
      const payload = buildGenerateRequestPayload();
      const response = await apiClient.post<unknown>("/rule-itinerary/generate", payload);

      const nextResult = normalizeGenerateResponse(response.data);
      setResult(nextResult);
      setLastGeneratePayload(payload);
      setCurrentStep(STEP_COUNT);
      // 결과가 이미 화면에 나와 있어 별도 안내 문구를 띄우지 않는다(B-3).
    } catch (generateError) {
      const nextError =
        generateError instanceof Error ? generateError.message : "일정을 만들지 못했어요. 잠시 후 다시 시도해 주세요.";
      setResult(null);
      setLastGeneratePayload(null);
      setError(nextError);
    } finally {
      setIsGenerating(false);
    }
  };

  // FastAPI의 422 detail 메시지를 꺼낸다 - 같은 패턴을 이미
  // features/trips/api/update-trip-favorite.ts가 쓰고 있다(axios
  // AxiosError에는 response.data.detail만 있고 error.message는 일반
  // 문구라, 이 프로젝트에서 서버 detail을 보여줄 때 쓰는 공통 관례).
  function extractErrorDetail(error: unknown, fallback: string): string {
    if (
      typeof error === "object" &&
      error !== null &&
      "response" in error &&
      typeof (error as { response?: { data?: { detail?: string } } }).response?.data?.detail === "string"
    ) {
      return (error as { response: { data: { detail: string } } }).response.data.detail;
    }
    return fallback;
  }

  const handleRecalculate = async () => {
    if (!result || !lastGeneratePayload || isRecalculating) {
      return;
    }

    setRecalculateError("");

    // stay가 여러 곳이면(#133) accommodation_id 대신 stay_nights/
    // stay_accommodation_ids를 보낸다 - 백엔드가 둘을 같이 받으면 거부하므로
    // accommodationId는 stay가 하나 이하일 때만 쓴다
    // (buildRecalculateRequestPayload가 accommodationStays 길이로 스스로
    // 분기하지만, 여기서도 명시적으로 하나만 골라 보낸다).
    const accommodationStaysForRecalculate: AccommodationStayForRecalculate[] = effectiveAccommodationStays.map(
      (stay) => ({ nights: stay.nights, accommodationId: stay.accommodation?.id ?? null }),
    );
    const accommodationId = resolveDisplayedAccommodationId(effectiveAccommodationStays);
    const assembly = buildRecalculateRequestPayload({
      basePayload: lastGeneratePayload,
      items: result.items,
      slotSwaps,
      accommodationId,
      accommodationStays: accommodationStaysForRecalculate,
      meals: result.meal_recommendations,
      mealSwaps,
    });
    if (!assembly.ok) {
      setRecalculateError(assembly.reason);
      return;
    }

    // 재계산 직전 화면에 보이던(교체 반영된) 식사 스냅샷 - 사용자가 고정하지
    // 않은 식사가 재계산 후 달라졌는지 비교할 기준이다. 사용자가 직접 고른
    // (mealSwaps에 있는) 식사는 fixed_meals로 그대로 고정되므로 비교 대상이
    // 아니다. place_id가 없는 구버전 식사는 비교에서 뺀다(과제 constraint).
    const previousMealSnapshot = new Map<string, string>();
    for (const meal of result.meal_recommendations) {
      const key = buildMealKey(meal.day_number, meal.meal_type);
      if (mealSwaps[key]) {
        continue;
      }
      const effectivePlaceId = getEffectiveMeal(meal, mealSwaps).place_id;
      if (effectivePlaceId) {
        previousMealSnapshot.set(key, effectivePlaceId);
      }
    }

    setIsRecalculating(true);

    try {
      const response = await apiClient.post<unknown>("/rule-itinerary/recalculate", assembly.payload);
      const nextResult = normalizeGenerateResponse(response.data);

      const nextChangedMealKeys = new Set<string>();
      for (const [key, previousPlaceId] of previousMealSnapshot) {
        const nextMeal = nextResult.meal_recommendations.find(
          (meal) => buildMealKey(meal.day_number, meal.meal_type) === key,
        );
        if (nextMeal?.place_id && nextMeal.place_id !== previousPlaceId) {
          nextChangedMealKeys.add(key);
        }
      }
      pendingChangedMealKeysRef.current = nextChangedMealKeys;

      preserveDayTravelModeOnNextResultRef.current = true;
      setResult(nextResult);
      setMessage("바뀐 일정으로 다시 계산했어요.");
    } catch (recalculateErrorCaught) {
      setRecalculateError(
        extractErrorDetail(recalculateErrorCaught, "일정을 다시 계산하지 못했어요. 잠시 후 다시 시도해 주세요."),
      );
    } finally {
      setIsRecalculating(false);
    }
  };

  const handleCompareTransport = async () => {
    if (!lastGeneratePayload) {
      return;
    }

    setTransportCompareStatus("loading");
    try {
      const response = await apiClient.post<unknown>("/rule-itinerary/compare-transport", lastGeneratePayload);
      const normalized = normalizeCompareTransportResponse(response.data);
      setTransportCompareData(normalized);
      setTransportCompareStatus("success");
    } catch {
      setTransportCompareData(null);
      setTransportCompareStatus("error");
    }
  };

  const handleToggleTransportCompareScenarioDetail = (scenario: TransportComparisonScenario) => {
    setTransportCompareExpandedScenarios((previous) => ({
      ...previous,
      [scenario]: !previous[scenario],
    }));
  };

  const handleEditAgain = () => {
    setResult(null);
    setLastGeneratePayload(null);
    setMessage("");
    setError("");
    setCurrentStep(STEP_COUNT);
  };

  // item은 항상 원본(RuleItineraryItem) - day_number/time_slot만 키로 쓰고
  // alternatives는 교체와 무관하게 원본 그대로이므로, 이미 교체된 슬롯에서
  // 다른 대안을 또 고르는 것도 그대로 동작한다("교체 → 다른 대안 → 되돌리기
  // 반복 가능" - 과제 constraint).
  const handleSelectAlternative = (item: RuleItineraryItem, alternative: RuleSlotAlternative) => {
    setSlotSwaps((previous) => applySlotSwap(previous, item, alternative));
  };

  const handleRevertAlternative = (item: RuleItineraryItem) => {
    setSlotSwaps((previous) => revertSlotSwap(previous, item));
  };

  // meal은 항상 원본(RuleMealRecommendation) - activity와 같은 이유로
  // alternatives는 교체와 무관하게 원본 그대로 쓴다. 사용자가 이 식사를
  // 직접 교체하면 "재계산으로 바뀌었어요" 안내(changedMealKeys)는 더 이상
  // 맞지 않으므로 그 키만 지운다(과제 constraint) - 되돌리기는 건드리지
  // 않는다(되돌리기가 가능한 식사는 애초에 changedMealKeys에 없다: 그
  // 안내는 사용자가 고정하지 않은 식사에만 붙고, 고정하지 않은 식사는
  // mealSwaps에 없어 "되돌리기" 버튼 자체가 안 보인다).
  const handleSelectMealAlternative = (meal: RuleMealRecommendation, alternative: RuleSlotAlternative) => {
    setMealSwaps((previous) => applyMealSwap(previous, meal, alternative));
    setChangedMealKeys((previous) => {
      const key = buildMealKey(meal.day_number, meal.meal_type);
      if (!previous.has(key)) {
        return previous;
      }
      const next = new Set(previous);
      next.delete(key);
      return next;
    });
  };

  const handleRevertMealAlternative = (meal: RuleMealRecommendation) => {
    setMealSwaps((previous) => revertMealSwap(previous, meal));
  };

  // 지도 핀 클릭 -> 타임라인의 같은 항목으로 스크롤 + 1초 강조(--brand-soft).
  const handleMapPinClick = (pinId: string) => {
    const element = document.getElementById(htmlIdForMapPin(pinId));
    element?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "center",
    });
    setFlashedTimelineMapPinId(pinId);
    window.setTimeout(() => {
      setFlashedTimelineMapPinId((current) => (current === pinId ? null : current));
    }, 1000);
  };

  // 날씨 경보 배너용 - affected item은 RuleItineraryItem 전체가 아니라
  // (day_number, time_slot)만 있으므로 applySlotSwap/revertSlotSwap이
  // 실제로 쓰는 키 형태만 받는다. slotSwaps를 공유하므로 일반 "다른 추천"
  // 패널(handleSelectAlternative/handleRevertAlternative)과 동일하게
  // 동작한다.
  const handleSelectWeatherAlternative = (
    affectedItem: Pick<RuleItineraryItem, "day_number" | "time_slot">,
    alternative: RuleSlotAlternative,
  ) => {
    setSlotSwaps((previous) => applySlotSwap(previous, affectedItem, alternative));
  };

  const handleRevertWeatherAlternative = (affectedItem: Pick<RuleItineraryItem, "day_number" | "time_slot">) => {
    setSlotSwaps((previous) => revertSlotSwap(previous, affectedItem));
  };

  const handleSaveTrip = async () => {
    if (!result) {
      return;
    }

    setIsSavingTrip(true);
    setError("");

    try {
      // #135 - stay가 2곳 이상이면 stays를, 아니면(기존과 완전히 같게)
      // accommodation_id만(숙소가 없으면 아무 키도 없음) 보낸다 - 둘을
      // 같이 보내면 서버가 422로 거부한다.
      const createdTrip = await createTrip({
        title: `${toCityLabel(result.city)} ${formatDurationLabel(result.nights)} 일정`,
        destination: result.city,
        start_date: form.start_date,
        end_date: endDate,
        budget: UNSET_TRIP_BUDGET,
        travel_style: result.style,
        companion_type: result.companion_type,
        ...buildTripCreateAccommodationFields(effectiveAccommodationStays),
      });

      // 화면에 표시된(교체 반영된) 값으로 저장한다 - payload 형태(5개 필드)는
      // 그대로다 (과제 constraint).
      for (const item of buildSaveItemsPayload(result.items, slotSwaps)) {
        await createItineraryItem(String(createdTrip.id), item);
      }

      navigate(`/trips/${createdTrip.id}`);
    } catch (saveError) {
      const nextError = extractErrorDetail(
        saveError,
        saveError instanceof Error ? saveError.message : "여행 저장에 실패했어요.",
      );
      setError(nextError);
    } finally {
      setIsSavingTrip(false);
    }
  };

  const stepLabels = ["여행지", "기본 정보", "여행 스타일", "확인 및 생성"];

  return (
    <div className="tc-root">
      <div className={`tc-shell ${hasResult ? "tc-shell-wide" : ""}`}>
        {!hasResult ? (
          <>
            <h1 className="tc-title">어떤 여행을 떠나볼까요?</h1>
            <p className="tc-subtitle">도시와 기간, 취향을 고르면 하루하루 일정을 만들어 드려요.</p>

            <div className="tc-progress">
              <span className="tc-progress-label">
                {currentStep}/{STEP_COUNT} · {stepLabels[currentStep - 1]}
              </span>
              <div
                aria-label="단계 진행"
                aria-valuemax={STEP_COUNT}
                aria-valuemin={1}
                aria-valuenow={currentStep}
                className="tc-progress-track"
                role="progressbar"
              >
                {[1, 2, 3, 4].map((step) => (
                  <span
                    aria-current={step === currentStep ? "step" : undefined}
                    className={`tc-progress-seg ${step < currentStep ? "is-done" : step === currentStep ? "is-current" : ""}`}
                    key={step}
                  />
                ))}
              </div>
            </div>

            <div className="tc-form-body">
              <div className="tc-card">
                {currentStep === 1 ? (
                  <div className="tc-stack">
                    <div>
                      <h2 className="tc-stage-title">어느 도시로 떠나시나요?</h2>
                    </div>

                    {catalogLoading ? (
                      <p className="tc-note">도시 목록을 불러오고 있어요.</p>
                    ) : cities.length === 0 ? (
                      <p className="tc-note">표시할 도시가 없어요.</p>
                    ) : (
                      <div className="tc-city-grid" role="radiogroup" aria-label="여행지 선택">
                        {cities.map((option) => (
                          <button
                            aria-checked={form.city === option.city}
                            className={`tc-city-card ${form.city === option.city ? "is-selected" : ""}`}
                            key={option.city}
                            onClick={() => updateField("city", option.city)}
                            role="radio"
                            type="button"
                          >
                            {toCityLabel(option.city)}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ) : null}

                {currentStep === 2 ? (
                  <div className="tc-stack">
                    <div>
                      <h2 className="tc-stage-title">기본 정보</h2>
                      <p className="tc-stage-subtitle">기간과 인원, 예산 톤을 정하면 일정이 그에 맞게 짜여요.</p>
                    </div>

                    <section className="tc-field-group">
                      <h3 className="tc-field-group-title">언제·누구와</h3>
                      <div className="tc-field-group-cols">
                        <div className="tc-field">
                          <span className="tc-field-label">여행 날짜</span>
                          <span className="tc-field-sublabel">빠른 선택</span>
                          <div className="tc-chip-row tc-chip-row-compact" role="radiogroup" aria-label="여행 날짜 빠른 선택">
                            {QUICK_DURATION_OPTIONS.map((option) => (
                              <button
                                aria-checked={selectedNights === option.nights}
                                className={`tc-chip ${selectedNights === option.nights ? "is-selected" : ""}`}
                                key={option.nights}
                                onClick={() => updateField("duration_label", buildDurationLabel(option.nights))}
                                role="radio"
                                type="button"
                              >
                                {option.label}
                              </button>
                            ))}
                          </div>
                          <DateRangeCalendar nights={selectedNights} onChange={handleDateRangeChange} startDate={form.start_date} />
                          <p className="tc-note">
                            {formatDurationLabel(selectedNights)} · {formatDateRangeLabel(form.start_date, endDate)}
                          </p>
                          {selectedCatalogCity?.recommended_max_days && selectedNights + 1 > selectedCatalogCity.recommended_max_days ? (
                            <p className="tc-note">
                              {withTopicParticle(toCityLabel(selectedCatalogCity.city))} {selectedCatalogCity.recommended_max_days}
                              일차까지 장소를 채울 수 있어요. 그 이후 날은 식사 중심이거나 비어 있을 수 있어요.
                            </p>
                          ) : null}
                        </div>

                        <div className="tc-field">
                          <span className="tc-field-label">여행 인원</span>
                          <div className="tc-chip-row" role="radiogroup" aria-label="여행 인원">
                            {travelerOptions.map((option) => (
                              <button
                                aria-checked={form.travelers === option.value}
                                className={`tc-chip ${form.travelers === option.value ? "is-selected" : ""}`}
                                key={option.value}
                                onClick={() => updateField("travelers", option.value)}
                                role="radio"
                                type="button"
                              >
                                {option.label}
                              </button>
                            ))}
                          </div>
                        </div>
                      </div>
                    </section>

                    <section className="tc-field-group">
                      <h3 className="tc-field-group-title">시간</h3>
                      <div className="tc-field">
                        <div className="tc-field">
                          <span className="tc-field-label">도착 시간</span>
                          <div className="tc-chip-row" role="radiogroup" aria-label="도착 시간">
                            {arrivalPeriodOptions.map((option) => {
                              const isInfeasible =
                                isDayTrip &&
                                option !== null &&
                                !feasibleArrivalsForDeparture(form.departure_period).includes(option);
                              return (
                                <button
                                  aria-checked={form.arrival_period === option}
                                  className={`tc-chip ${form.arrival_period === option ? "is-selected" : ""}`}
                                  disabled={isInfeasible}
                                  key={option ?? "none"}
                                  onClick={() => updateField("arrival_period", option)}
                                  role="radio"
                                  title={isInfeasible ? "당일치기는 도착 후 이어지는 시간대에만 출발할 수 있어요" : undefined}
                                  type="button"
                                >
                                  {labelArrivalPeriod(option)}
                                </button>
                              );
                            })}
                          </div>
                          <p className="tc-note">도착 시간에 맞춰 첫날 일정이 줄어들어요.</p>
                          {isDayTrip ? (
                            <p className="tc-note">당일치기는 도착 후 이어지는 시간대에만 출발할 수 있어요.</p>
                          ) : null}
                        </div>

                        <div className="tc-field">
                          <span className="tc-field-label">출발 시간</span>
                          <div className="tc-chip-row" role="radiogroup" aria-label="출발 시간">
                            {departurePeriodOptions.map((option) => {
                              const isInfeasible =
                                isDayTrip &&
                                option !== null &&
                                !feasibleDeparturesForArrival(form.arrival_period).includes(option);
                              return (
                                <button
                                  aria-checked={form.departure_period === option}
                                  className={`tc-chip ${form.departure_period === option ? "is-selected" : ""}`}
                                  disabled={isInfeasible}
                                  key={option ?? "none"}
                                  onClick={() => updateField("departure_period", option)}
                                  role="radio"
                                  title={isInfeasible ? "당일치기는 도착 후 이어지는 시간대에만 출발할 수 있어요" : undefined}
                                  type="button"
                                >
                                  {labelDeparturePeriod(option)}
                                </button>
                              );
                            })}
                          </div>
                          <p className="tc-note">출발 시간에 맞춰 마지막 날 일정이 줄어들어요.</p>
                        </div>

                        <label className="tc-toggle-row">
                          <input
                            checked={form.include_breakfast}
                            onChange={(event) => updateField("include_breakfast", event.target.checked)}
                            type="checkbox"
                          />
                          <span>아침 식사도 추천받기</span>
                        </label>
                        <p className="tc-note">
                          아침에 문을 열 가능성이 높은 시장·카페 위주로 추천해요. 영업시간은 직접 확인이 필요해요.
                        </p>
                      </div>
                    </section>

                    <section className="tc-field-group">
                      <h3 className="tc-field-group-title">예산과 숙소</h3>
                      <div className="tc-field">
                        <span className="tc-field-label">활동 예산 (숙소 제외)</span>
                        <div className="tc-choice-grid tc-choice-grid-3">
                          {budgetOptions.map((option) => (
                            <button
                              aria-checked={form.budget_band === option}
                              className={`tc-choice-card ${form.budget_band === option ? "is-selected" : ""}`}
                              key={option}
                              onClick={() => updateField("budget_band", option)}
                              role="radio"
                              type="button"
                            >
                              <strong>{labelBudget(option)}</strong>
                              <small>{budgetIntensityLabel(option)}</small>
                              <span>{budgetHint(option)}</span>
                            </button>
                          ))}
                        </div>
                        <p className="tc-note">
                          입장료·식사 등 활동 비용 기준이에요. 숙소 가격은 시기별로 달라 직접 확인해 주세요.
                        </p>
                      </div>

                      {!isDayTrip && availableAccommodationTypes.length > 0 ? (
                        <div className="tc-field">
                          <span className="tc-field-label">숙소 유형 (선택, 여러 개 가능)</span>
                          <div className="tc-chip-row">
                            {availableAccommodationTypes.map((type) => (
                              <button
                                aria-pressed={form.accommodation_types.includes(type)}
                                className={`tc-chip ${form.accommodation_types.includes(type) ? "is-selected" : ""}`}
                                key={type}
                                onClick={() => toggleAccommodationType(type)}
                                type="button"
                              >
                                {type} {selectedCatalogCity?.accommodation_type_counts?.[type]}
                              </button>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {!isDayTrip ? (
                        <div className="tc-field">
                          <span className="tc-field-label">숙소 등급 (선택)</span>
                          <p className="tc-note">가격이 아니라 등급을 골라요. 가격은 예약 사이트에서 확인해 주세요.</p>
                          <div className="tc-choice-grid tc-choice-grid-4">
                            {accommodationGradeOptions.map((option) => (
                              <button
                                aria-checked={form.accommodation_budget_band === option.value}
                                className={`tc-choice-card ${form.accommodation_budget_band === option.value ? "is-selected" : ""}`}
                                key={option.label}
                                onClick={() => updateField("accommodation_budget_band", option.value)}
                                role="radio"
                                type="button"
                              >
                                <strong>{option.label}</strong>
                                <small>{option.description}</small>
                              </button>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {selectedNights >= MIN_NIGHTS_FOR_ACCOMMODATION_SPLIT ? (
                        <div className="tc-field">
                          <span className="tc-field-label">숙소 구성 (선택)</span>
                          <p className="tc-note">
                            숙소를 옮기면 이동 거리가 줄 수 있어요. 가운데 숙소는 2박 이상 머물고, 3~4박은 최대
                            2곳, 5박 이상은 최대 3곳까지 나뉘어요. "알아서"는 이동이 확실히 줄 때만 숙소를 나눠요.
                            숙소 가격은 시기별로 차이가 커 여기서도 보여드리지 않아요.
                          </p>
                          <div className="tc-choice-grid tc-choice-grid-3">
                            {accommodationSplitOptions.map((option) => (
                              <button
                                aria-checked={form.accommodation_split === option.value}
                                className={`tc-choice-card ${form.accommodation_split === option.value ? "is-selected" : ""}`}
                                key={option.value}
                                onClick={() => updateField("accommodation_split", option.value)}
                                role="radio"
                                type="button"
                              >
                                <strong>{option.label}</strong>
                                <small>{option.description}</small>
                              </button>
                            ))}
                          </div>
                        </div>
                      ) : null}
                    </section>

                    <section className="tc-field-group">
                      <h3 className="tc-field-group-title">이동수단</h3>
                      <div className="tc-field">
                        <span className="tc-field-label">이동수단 (최소 1개)</span>
                        <div className="tc-chip-row">
                          {(["transit", "car"] as DayTransportMode[]).map((mode) => (
                            <button
                              aria-pressed={form.transport_modes.includes(mode)}
                              className={`tc-chip ${form.transport_modes.includes(mode) ? "is-selected" : ""}`}
                              key={mode}
                              onClick={() => toggleTransportMode(mode)}
                              type="button"
                            >
                              {labelTransportModeChoice(mode)}
                            </button>
                          ))}
                        </div>

                        {form.transport_modes.length > 1 ? (
                          <div className="tc-day-assign-list">
                            {form.transport_by_day.map((assignedMode, dayIndex) => (
                              <div className="tc-day-assign-row" key={dayIndex}>
                                <span>{dayIndex + 1}일차</span>
                                <div aria-label={`${dayIndex + 1}일차 이동수단`} className="tc-segment" role="group">
                                  {form.transport_modes.map((mode) => (
                                    <button
                                      aria-pressed={assignedMode === mode}
                                      className={`tc-segment-btn ${assignedMode === mode ? "is-selected" : ""}`}
                                      key={mode}
                                      onClick={() => setDayTransportMode(dayIndex, mode)}
                                      type="button"
                                    >
                                      {labelTransportModeChoice(mode)}
                                    </button>
                                  ))}
                                </div>
                              </div>
                            ))}
                          </div>
                        ) : null}

                        {hasTransportAssignmentGap ? (
                          <div className="tc-alert tc-alert-warning">
                            선택한 이동수단({unusedSelectedTransportModes.map(labelTransportModeChoice).join(", ")})이
                            하루도 배정되지 않았어요. 적어도 하루는 배정해야 일정을 생성할 수 있어요.
                          </div>
                        ) : null}
                        {hasJejuTransitDay ? (
                          <div className="tc-alert tc-alert-info">제주는 대중교통 이동에 시간이 오래 걸릴 수 있어요.</div>
                        ) : null}
                      </div>
                    </section>
                  </div>
                ) : null}

                {currentStep === 3 ? (
                  <div className="tc-stack">
                    <div>
                      <h2 className="tc-stage-title">여행 스타일</h2>
                      <p className="tc-stage-subtitle">원하는 분위기와 동행 유형에 맞춰 추천 기준을 바꿔요.</p>
                    </div>

                    <div className="tc-field">
                      <span className="tc-field-label">관심 테마</span>
                      <div className="tc-chip-row">
                        {conceptOptions.map((concept) => (
                          <button
                            aria-pressed={form.concepts.includes(concept)}
                            className={`tc-chip ${form.concepts.includes(concept) ? "is-selected" : ""}`}
                            key={concept}
                            onClick={() => toggleConcept(concept)}
                            type="button"
                          >
                            {labelTripConcept(concept)}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="tc-field">
                      <span className="tc-field-label">일정 운영 방식</span>
                      <p className="tc-note">동선을 얼마나 촘촘하게 짤지, 이동을 어떻게 다룰지 정해요.</p>
                      <div className="tc-choice-grid tc-choice-grid-2" role="radiogroup" aria-label="일정 운영 방식">
                        {styleOptions.map((option) => (
                          <button
                            aria-checked={form.style === option}
                            className={`tc-choice-card ${form.style === option ? "is-selected" : ""}`}
                            key={option}
                            onClick={() => updateField("style", option)}
                            role="radio"
                            type="button"
                          >
                            <strong>{labelStyle(option)}</strong>
                            <span>{labelStyleDesc(option)}</span>
                          </button>
                        ))}
                      </div>
                    </div>

                    <div className="tc-field">
                      <span className="tc-field-label">누구와 함께 가나요?</span>
                      <p className="tc-note">같은 도시라도 동행 유형에 따라 추천 장소와 페이스가 달라져요.</p>
                      <div className="tc-choice-grid tc-choice-grid-2" role="radiogroup" aria-label="동행 유형">
                        {companionOptions.map((option) => (
                          <button
                            aria-checked={form.companion_type === option}
                            className={`tc-choice-card ${form.companion_type === option ? "is-selected" : ""}`}
                            key={option}
                            onClick={() => updateField("companion_type", option)}
                            role="radio"
                            type="button"
                          >
                            <strong>{labelCompanion(option)}</strong>
                            <span>{labelCompanionDesc(option)}</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                ) : null}

                {currentStep === 4 ? (
                  <div className="tc-stack">
                    <div>
                      <h2 className="tc-stage-title">확인 후 일정 생성</h2>
                      <p className="tc-stage-subtitle">입력한 조건을 마지막으로 확인하고 바로 생성할 수 있어요.</p>
                    </div>

                    <div className="tc-summary-grid">
                      <div className="tc-summary-item">
                        <span className="tc-summary-label">여행지</span>
                        <span className="tc-summary-value">{form.city ? toCityLabel(form.city) : "자동 선택"}</span>
                        <span className="tc-summary-note">선택한 도시 기준으로 일정을 생성해요.</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">기간과 인원</span>
                        <span className="tc-summary-value">
                          {formatDurationLabel(selectedNights)} · {form.travelers === 5 ? "5인 이상" : `${form.travelers}명`}
                        </span>
                        <span className="tc-summary-note">일정 길이에 맞춰 하루 단위로 나눠 생성해요.</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">활동 예산 (숙소 제외)</span>
                        <span className="tc-summary-value">{labelBudget(form.budget_band)}</span>
                        <span className="tc-summary-note">{budgetIntensityLabel(form.budget_band)}</span>
                      </div>

                      {form.accommodation_types.length > 0 ? (
                        <div className="tc-summary-item">
                          <span className="tc-summary-label">숙소 유형</span>
                          <span className="tc-summary-value">{form.accommodation_types.join(", ")}</span>
                          <span className="tc-summary-note">선택한 유형 안에서 추천해요.</span>
                        </div>
                      ) : null}

                      {form.accommodation_budget_band ? (
                        <div className="tc-summary-item">
                          <span className="tc-summary-label">숙소 등급</span>
                          <span className="tc-summary-value">
                            {accommodationGradeOptions.find((option) => option.value === form.accommodation_budget_band)
                              ?.label ?? ""}
                          </span>
                        </div>
                      ) : null}

                      {form.accommodation_split !== "single" ? (
                        <div className="tc-summary-item">
                          <span className="tc-summary-label">숙소 구성</span>
                          <span className="tc-summary-value">
                            {accommodationSplitOptions.find((option) => option.value === form.accommodation_split)
                              ?.label ?? ""}
                          </span>
                        </div>
                      ) : null}

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">스타일</span>
                        <span className="tc-summary-value">{labelStyle(form.style)}</span>
                        <span className="tc-summary-note">{form.concepts.map(labelTripConcept).join(", ")}</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">이동수단</span>
                        <span className="tc-summary-value">{summarizeTransportByDay(form.transport_by_day)}</span>
                        <span className="tc-summary-note">하루에 한 수단만 선택할 수 있어요.</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">도착 시간</span>
                        <span className="tc-summary-value">{labelArrivalPeriod(form.arrival_period)}</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">출발 시간</span>
                        <span className="tc-summary-value">{labelDeparturePeriod(form.departure_period)}</span>
                      </div>

                      <div className="tc-summary-item">
                        <span className="tc-summary-label">아침 식사</span>
                        <span className="tc-summary-value">{form.include_breakfast ? "포함" : "미포함"}</span>
                      </div>
                    </div>

                    {hasTransportAssignmentGap ? (
                      <div className="tc-alert tc-alert-warning">
                        선택한 이동수단을 모두 최소 하루는 배정해야 일정을 생성할 수 있어요.
                      </div>
                    ) : null}

                    <button
                      className="tc-btn tc-btn-primary"
                      disabled={isGenerating || hasTransportAssignmentGap}
                      onClick={handleGenerate}
                      type="button"
                    >
                      {isGenerating ? "일정을 만들고 있어요…" : "일정 만들기"}
                    </button>
                    {generateStageIndex !== null ? (
                      <div aria-live="polite" className="tc-generate-progress">
                        <span aria-hidden="true" className="tc-generate-progress-dots">
                          <i className={generateStageIndex >= 0 ? "is-active" : ""} />
                          <i className={generateStageIndex >= 1 ? "is-active" : ""} />
                          <i className={generateStageIndex >= 2 ? "is-active" : ""} />
                        </span>
                        <span>{GENERATE_STAGES[generateStageIndex]}</span>
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>

              {message ? <div className="tc-alert tc-alert-success">{message}</div> : null}
              {error ? <div className="tc-alert tc-alert-danger">{error}</div> : null}
            </div>

            <div className="tc-step-nav">
              <button
                className="tc-btn tc-btn-secondary"
                disabled={currentStep === 1}
                onClick={() => setCurrentStep((step) => Math.max(1, step - 1))}
                type="button"
              >
                이전
              </button>
              <button
                className="tc-btn tc-btn-primary"
                disabled={currentStep === STEP_COUNT || (currentStep === 1 && !form.city)}
                onClick={() => setCurrentStep((step) => Math.min(STEP_COUNT, step + 1))}
                type="button"
              >
                다음
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="tc-result-header">
              <div className="tc-result-header-row">
                <h1 className="tc-result-title">{toCityLabel(result.city)} 일정이 준비됐어요</h1>
                <button className="tc-text-link-button" onClick={handleEditAgain} type="button">
                  조건 바꾸기
                </button>
              </div>
              <p className="tc-result-meta">
                {[
                  toCityLabel(result.city),
                  result.nights === 0 ? "당일치기" : `${result.nights}박 ${result.days}일`,
                  `${labelCompanion(result.companion_type)} ${result.travelers}명`,
                  labelBudget(result.budget_band),
                  ...result.concepts.map((concept) => labelTripConcept(concept)),
                  `장소 ${result.items.length}곳`,
                  `${totalAreaCount}개 권역`,
                ].join(" · ")}
              </p>
            </div>

            <div className="tc-result-layout">
              <div className="tc-result-main">
              {outOfRangeWeatherDays.length > 0 ? (
                <div className="tc-alert tc-alert-info" style={{ marginBottom: 16 }}>
                  {outOfRangeWeatherDays.map((day) => `${day}일차`).join("·")}는 아직 날씨 예보로 확인할 수 없어요.
                  출발 5일 전쯤 다시 확인해 보세요.
                </div>
              ) : null}
              {hasAnySlotSwap(slotSwaps) || anyAccommodationSwapped || hasAnyMealSwap(mealSwaps) ? (
                <div className="tc-alert tc-alert-info" style={{ marginBottom: 16 }}>
                  <p>장소나 식사, 숙소를 바꾼 일정은 이동 시간·식사·숙소·비용·날씨가 다시 계산되지 않았어요.</p>
                  {canRecalculate ? (
                    <button
                      aria-busy={isRecalculating}
                      className="tc-btn tc-btn-secondary"
                      disabled={isRecalculating}
                      onClick={handleRecalculate}
                      style={{ marginTop: 8, justifySelf: "start" }}
                      type="button"
                    >
                      {isRecalculating ? "다시 계산하고 있어요…" : "바뀐 일정으로 다시 계산"}
                    </button>
                  ) : null}
                </div>
              ) : null}
              {recalculateError ? (
                <div className="tc-alert tc-alert-danger" style={{ marginBottom: 16 }}>
                  {recalculateError}
                </div>
              ) : null}
              {Array.from({ length: result.days }, (_, index) => index + 1).map((dayNumber) => {
                // 일차 색(--day-1~6) 순환 - 타임라인 세로선과 일차 라벨에
                // 같은 색을 써서 "이 구간이 며칠째인지"가 한눈에 보이게 한다.
                // 선(border)과 글자색은 대비가 달라 각각 -text 짝을 따로 쓴다.
                const dayIndex = ((dayNumber - 1) % 6) + 1;
                const dayColorStyle = {
                  "--day-color": `var(--day-${dayIndex})`,
                  "--day-color-text": `var(--day-${dayIndex}-text)`,
                } as CSSProperties;
                const dayItems = itemsByDay.get(dayNumber) ?? [];
                const effectiveDayItems = dayItems.map((item) => getEffectiveItem(item, slotSwaps));
                const weatherLine = formatDayWeatherLine(weatherStatusByDay.get(dayNumber));
                const daySummary = daySummaryByDay.get(dayNumber);
                const isFirstDay = dayNumber === 1;
                const isLastDay = dayNumber === result.days;
                // A 1-day trip has days === 1, so isFirstDay and isLastDay
                // are both true then - both banners can apply at once
                // (the backend intersects both rules into that single
                // day's slots, but each restriction is still worth
                // explaining on its own).
                const arrivalSlotLabel = isFirstDay ? arrivalEmptySlotLabel(result.arrival_period) : null;
                const departureSlotLabel = isLastDay ? departureEmptySlotLabel(result.departure_period) : null;

                // 도착 시간대가 "밤"이면 첫날 전체 슬롯이 제외되므로 이
                // 케이스만 명확히 "도착일이라 비어있다"고 말할 수 있다 -
                // 그 외(장소가 바닥난 30박 근처 등)는 아래 일반 렌더로
                // 넘어가 식사가 있으면 그대로 보여주고, 안내 문구만
                // 부드럽게 바꾼다(requirements #8).
                const isFullyExcludedByArrival = isFirstDay && arrivalSlotLabel === "하루 종일";

                if (dayItems.length === 0 && isFullyExcludedByArrival) {
                  return (
                    <div className="tc-day-card" key={dayNumber} style={dayColorStyle}>
                      <div className="tc-day-head">
                        <div>
                          <h3 className="tc-day-title">{dayNumber}일차</h3>
                          {weatherLine ? <p className="tc-day-weather">{weatherLine}</p> : null}
                        </div>
                      </div>
                      <div className="tc-alert tc-alert-info">
                        이날은 도착일이에요. 숙소에서 쉬면서 여행을 시작해 보세요.
                      </div>
                    </div>
                  );
                }

                const dayTravel = dayTravelByDay.get(dayNumber);
                const mode = dayTravelMode[dayNumber] ?? defaultDayTravelMode(result.city, catalog);
                const dayMeals = mealsByDay.get(dayNumber);
                // 교체 반영(effective) 식사 - 활동의 effectiveDayItems와 같은
                // 패턴. buildDayTimelineEntries/travelLegKey가 이 교체된
                // place_name/area 등을 그대로 쓰게 된다.
                const effectiveDayMeals: DayMealsByType | undefined = dayMeals
                  ? {
                      breakfast: dayMeals.breakfast ? getEffectiveMeal(dayMeals.breakfast, mealSwaps) : undefined,
                      lunch: dayMeals.lunch ? getEffectiveMeal(dayMeals.lunch, mealSwaps) : undefined,
                      dinner: dayMeals.dinner ? getEffectiveMeal(dayMeals.dinner, mealSwaps) : undefined,
                    }
                  : undefined;
                // #133 - 이 날짜의 첫 구간(숙소→첫 장소)/마지막 구간(마지막
                // 장소→숙소)을 담당하는 stay. day_travel 레그의 from_name/
                // to_name은 이미 이 stay들의 "원래"(교체 전) 숙소 이름을
                // 쓰고 있으므로(백엔드가 그렇게 내려준다), 레그 조회는 항상
                // 원래 이름으로 하고 - 교체됐으면 hideStartLegConnector/
                // hideEndLegConnector가 true가 되어 애초에 안 쓰인다.
                const { start: startStay, end: endStay } = getDayAccommodationStays(
                  result.accommodation_stays,
                  result.nights,
                  dayNumber,
                );
                const startAccommodationName = startStay?.accommodation?.name ?? undefined;
                const endAccommodationName = endStay?.accommodation?.name ?? undefined;
                const startStaySwapped = startStay ? isStaySwapped(accommodationSwaps, startStay.stay_index) : false;
                const endStaySwapped = endStay ? isStaySwapped(accommodationSwaps, endStay.stay_index) : false;
                const dayAccommodationIsSwapped = startStaySwapped || endStaySwapped;
                // 체크아웃 날(출발 stay ≠ 도착 stay) 안내에 쓸, "화면에 보이는"
                // (교체 반영된) 이전/새 숙소 이름.
                const isAccommodationChangeDay =
                  startStay !== null && endStay !== null && startStay.stay_index !== endStay.stay_index;
                const effectiveStartAccommodationName = startStay?.accommodation
                  ? getEffectiveStayAccommodation(startStay.accommodation, accommodationSwaps, startStay.stay_index).name
                  : null;
                const effectiveEndAccommodationName = endStay?.accommodation
                  ? getEffectiveStayAccommodation(endStay.accommodation, accommodationSwaps, endStay.stay_index).name
                  : null;
                // 그 날 밤 묵는 숙소 한 줄(숙소가 2곳 이상일 때만) - d일차
                // 밤은 d박째 숙소다(endStay가 바로 그 night min(dayNumber,
                // nights)의 stay라, 위에서 이미 계산해 둔 값을 그대로
                // 재사용한다). 마지막 날(박수+1일차)은 묵지 않으므로 아예
                // 보여주지 않는다. 이사 날은 아래 "이 날 숙소를 옮겨요"
                // 안내가 이미 그날 밤 숙소를 알려주므로 중복해서 보여주지
                // 않는다.
                const dayAccommodationName =
                  effectiveAccommodationStays.length >= 2 &&
                  dayNumber <= result.nights &&
                  !isAccommodationChangeDay
                    ? effectiveEndAccommodationName
                    : null;
                const timelineEntries = buildDayTimelineEntries(effectiveDayItems, effectiveDayMeals);
                // 판정은 "활동 슬롯 배열의 이전 항목"이 아니라 "타임라인
                // 순서상 바로 앞 행"(식사 포함) 기준이어야 한다 - 교체된
                // 활동/식사 바로 뒤가 다른 종류의 행일 수 있기 때문(PR #105의
                // 버그, PR #119에서 식사 교체에도 같은 규칙 적용).
                const timelineRows: TimelineRow[] = timelineEntries.map((entry) =>
                  entry.type === "item"
                    ? { kind: "item", dayNumber: entry.item.day_number, timeSlot: entry.item.time_slot }
                    : { kind: "meal", dayNumber: entry.meal.day_number, mealType: entry.meal.meal_type },
                );
                const travelHints = computeTimelineTravelHints(timelineRows, slotSwaps, mealSwaps);
                const legByKey = new Map<string, RuleTravelLeg>();
                for (const leg of dayTravel?.legs ?? []) {
                  legByKey.set(travelLegKey(leg.from_kind, leg.from_name, leg.to_kind, leg.to_name), leg);
                }
                const firstEntry = timelineEntries[0];
                const lastEntry = timelineEntries[timelineEntries.length - 1];
                // 그 날의 "맨 처음 활동 항목" - firstEntry와 다를 수 있다
                // (아침 식사가 먼저 그려지면 firstEntry는 식사 행이다). 숙소
                // 교체 시 "숙소에서 N분" reason 칩을 숨길 대상 판정에 쓴다.
                const firstActivityEntry = timelineEntries.find((entry) => entry.type === "item");
                // 교체된 활동/식사 자신으로 들어오는 이동 정보는 앞 행이
                // 무엇이든(숙소 포함) 숨긴다는 원칙을 하루 경계(숙소 출발/복귀
                // 커넥터)에도 그대로 적용한다. 숙소가 바뀌었을 때도 같은
                // 경계가 낡은 값이 된다(accommodation-swap.ts 참고) -
                // 활동/식사/숙소 모두 독립적으로 판정해 OR로 합친다. 하루의
                // 첫/마지막 행이 식사일 수도 있어(아침 식사가 먼저 그려지거나,
                // 저녁 식사가 마지막 행일 때) item/meal 둘 다 본다.
                const firstRowSwapped =
                  firstEntry?.type === "item"
                    ? isSlotSwapped(slotSwaps, firstEntry.item)
                    : firstEntry?.type === "meal"
                      ? isMealSwapped(mealSwaps, firstEntry.meal)
                      : false;
                const lastRowSwapped =
                  lastEntry?.type === "item"
                    ? isSlotSwapped(slotSwaps, lastEntry.item)
                    : lastEntry?.type === "meal"
                      ? isMealSwapped(mealSwaps, lastEntry.meal)
                      : false;
                const hideStartLegConnector = shouldHideAccommodationBoundaryConnector(
                  startStaySwapped,
                  firstRowSwapped,
                );
                const hideEndLegConnector = shouldHideAccommodationBoundaryConnector(
                  endStaySwapped,
                  lastRowSwapped,
                );
                const startLeg =
                  startAccommodationName && firstEntry && !hideStartLegConnector
                    ? legByKey.get(
                        travelLegKey(
                          "accommodation",
                          startAccommodationName,
                          dayTimelineEntryKind(firstEntry),
                          dayTimelineEntryName(firstEntry),
                        ),
                      )
                    : undefined;
                const endLeg =
                  endAccommodationName && lastEntry && !hideEndLegConnector
                    ? legByKey.get(
                        travelLegKey(
                          dayTimelineEntryKind(lastEntry),
                          dayTimelineEntryName(lastEntry),
                          "accommodation",
                          endAccommodationName,
                        ),
                      )
                    : undefined;

                return (
                <div
                  className={`tc-day-card${isAccommodationChangeDay ? " is-stay-boundary" : ""}`}
                  key={dayNumber}
                  style={dayColorStyle}
                >
                  <div className="tc-day-head">
                    <div>
                      <h3 className="tc-day-title">{dayNumber}일차</h3>
                      {dayAccommodationName ? <p className="tc-day-weather">숙소: {dayAccommodationName}</p> : null}
                      {daySummary && daySummary.place_count > 0 ? (
                        <p className="tc-day-summary-line">
                          {formatDaySummaryLine(daySummary, shouldHideDayTravelTotal(dayAccommodationIsSwapped))}
                          {dayAccommodationIsSwapped ? (
                            <span className="tc-day-summary-note"> · 이동 시간 재계산 안 됨</span>
                          ) : daySummary.travel_is_partial ? (
                            <span className="tc-day-summary-note"> (일부 구간 제외)</span>
                          ) : null}
                        </p>
                      ) : null}
                      {dayItems.length > 0 ? <p className="tc-day-route">{summarizeRoute(effectiveDayItems)}</p> : null}
                      {weatherLine ? <p className="tc-day-weather">{weatherLine}</p> : null}
                    </div>
                  </div>
                  {dayItems.length === 0 ? (
                    <p className="tc-note" style={{ marginBottom: 12 }}>
                      이 날은 추천할 장소가 부족해요. 식사 위주로 구성됐어요.
                    </p>
                  ) : null}
                  {isAccommodationChangeDay ? (
                    <div className="tc-alert tc-alert-info" style={{ marginBottom: 12 }}>
                      이 날 숙소를 옮겨요: {effectiveStartAccommodationName} → {effectiveEndAccommodationName}
                    </div>
                  ) : null}
                  {arrivalSlotLabel ? (
                    <div className="tc-alert tc-alert-info" style={{ marginBottom: 12 }}>
                      도착 시간에 맞춰 {arrivalSlotLabel} 일정은 넣지 않았어요.
                    </div>
                  ) : null}
                  {departureSlotLabel ? (
                    <div className="tc-alert tc-alert-info" style={{ marginBottom: 12 }}>
                      출발 시간에 맞춰 {departureSlotLabel} 일정은 넣지 않았어요.
                    </div>
                  ) : null}
                  {dayTravel ? (
                    <DayTravelPanel
                      dayTravel={dayTravel}
                      hideTotal={shouldHideDayTravelTotal(dayAccommodationIsSwapped)}
                      mode={mode}
                      onModeChange={(nextMode) =>
                        setDayTravelMode((previous) => ({ ...previous, [dayNumber]: nextMode }))
                      }
                    />
                  ) : null}
                  {result.day_duration_warnings
                    .filter((warning) => warning.day_number === dayNumber)
                    .map((warning) => (
                      <div className="tc-alert tc-alert-warning" key={`duration-warning-${warning.day_number}`} style={{ marginBottom: 12 }}>
                        {warning.message}
                      </div>
                    ))}
                  {result.closed_day_exclusions
                    .filter((exclusion) => exclusion.day_number === dayNumber)
                    .map((exclusion) => (
                      <div
                        className="tc-alert tc-alert-info"
                        key={`closed-day-exclusion-${exclusion.day_number}-${exclusion.place_name}`}
                        style={{ marginBottom: 12 }}
                      >
                        {exclusion.message}
                      </div>
                    ))}
                  {result.weather_alerts
                    .filter((alert) => alert.day_number === dayNumber)
                    .map((alert) => (
                      <WeatherBanner
                        alert={alert}
                        getActiveSwapPlaceId={(affectedItem) =>
                          getActiveAlternativePlaceId(slotSwaps, {
                            day_number: alert.day_number,
                            time_slot: affectedItem.time_slot,
                          })
                        }
                        isSwapNameUsedElsewhere={(affectedItem, candidateName) =>
                          isAlternativeNameUsedElsewhere(
                            result.items,
                            slotSwaps,
                            { day_number: alert.day_number, time_slot: affectedItem.time_slot },
                            candidateName,
                          )
                        }
                        key={`weather-alert-${alert.day_number}-${alert.condition}`}
                        onRevertSwap={(affectedItem) =>
                          handleRevertWeatherAlternative({ day_number: alert.day_number, time_slot: affectedItem.time_slot })
                        }
                        onSelectSwap={(affectedItem, candidate) =>
                          handleSelectWeatherAlternative(
                            { day_number: alert.day_number, time_slot: affectedItem.time_slot },
                            candidate,
                          )
                        }
                      />
                    ))}
                  <div className="tc-timeline">
                    {/* 첫 활동이 교체됐을 때의 "재계산 안 됨"은 아래 .map()의
                        index 0 처리(hint.hideIncomingTravel, 자기 자신이
                        교체됨)가 이미 그린다 - 여기서 또 그리면 중복된다.
                        그래서 숙소만 바뀐 경우(첫 활동은 그대로)에만 여기서
                        따로 보여준다 - shouldShowAccommodationStartLegStale
                        참고. startLeg 자체는 둘 중 하나라도 바뀌면
                        undefined이므로(위 계산부) 연결 실패로 자연히 아무것도
                        안 그려지는 일은 없다(이 블록이 그 자리를 대신 채운다). */}
                    {shouldShowAccommodationStartLegStale(startStaySwapped, firstRowSwapped) ? (
                      <p className="tc-stop-travel-stale">이동 시간 재계산 안 됨</p>
                    ) : startLeg ? (
                      <TravelConnectorRow
                        label={`숙소에서 출발 · ${startAccommodationName}`}
                        leg={startLeg}
                        mode={mode}
                      />
                    ) : null}
                    {timelineEntries.map((entry, index) => {
                      const previousEntry = index > 0 ? timelineEntries[index - 1] : null;
                      const connectorLeg = previousEntry
                        ? legByKey.get(
                            travelLegKey(
                              dayTimelineEntryKind(previousEntry),
                              dayTimelineEntryName(previousEntry),
                              dayTimelineEntryKind(entry),
                              dayTimelineEntryName(entry),
                            ),
                          )
                        : undefined;
                      // 타임라인 순서상 바로 앞 행 기준 판정(활동/식사 공통) -
                      // 교체된 활동 바로 뒤가 식사 행이어도 그 식사 행의
                      // 이동정보가 낡은 값으로 남지 않는다 (이전엔 활동 배열
                      // 기준으로만 봐서 식사가 끼면 틀렸었다).
                      const hint = travelHints[index];

                      if (entry.type === "item") {
                        const item = entry.item; // effective (swap-applied) item
                        const note = splitNoteLines(item.notes);
                        const hideTravel = hint.hideIncomingTravel;
                        const showFallbackTravelTime =
                          !hideTravel && !connectorLeg && item.travel_minutes_from_previous !== null;
                        const categoryLabel = labelPlaceCategory(item.category);
                        const activeAlternativePlaceId = getActiveAlternativePlaceId(slotSwaps, item);
                        // "직전 장소에서 N분" reason 칩(code: "near_previous")은
                        // 바로 앞 행이 교체된 활동일 때만 낡은 값이 된다 - 이
                        // 항목 자신이 교체됐다면 reasons는 이미 []
                        // (getEffectiveItem)라 이 필터는 그 경우 아무 영향이
                        // 없다. 그 날의 첫 활동 항목이면 "숙소에서 N분"
                        // 변형일 수 있어, 숙소가 바뀌었을 때도 같은 code를
                        // 지운다(accommodation-swap.ts 참고).
                        const hideNearPreviousReason =
                          hint.hidePrecedingNearPreviousReason ||
                          shouldHideAccommodationNearPreviousReason(entry === firstActivityEntry, startStaySwapped);
                        const visibleReasons = hideNearPreviousReason
                          ? item.reasons.filter((reason) => reason.code !== "near_previous")
                          : item.reasons;
                        const itemMapPinId = `activity-${dayNumber}-${item.place_id ?? `${item.time_slot}-${item.place_name}`}`;

                        return (
                          <Fragment key={`${dayNumber}-${item.time_slot}`}>
                            {hideTravel ? (
                              <p className="tc-stop-travel-stale">이동 시간 재계산 안 됨</p>
                            ) : connectorLeg ? (
                              <TravelConnectorRow leg={connectorLeg} mode={mode} />
                            ) : null}
                            <div
                              id={htmlIdForMapPin(itemMapPinId)}
                              className={`tc-stop${flashedTimelineMapPinId === itemMapPinId ? " tc-map-flash" : ""}`}
                              onMouseEnter={() => setHoveredMapPinId(itemMapPinId)}
                              onMouseLeave={() => setHoveredMapPinId(null)}
                            >
                              <div className="tc-stop-time">
                                <span>{labelTimeSlot(item.time_slot)}</span>
                              </div>
                              <div className="tc-stop-body">
                                {showFallbackTravelTime ? (
                                  <p className="tc-stop-fallback-travel">
                                    이전 장소에서 약 {item.travel_minutes_from_previous}분 이동
                                  </p>
                                ) : null}
                                <div className="tc-stop-name-row">
                                  <strong className="tc-stop-name">{item.place_name}</strong>
                                  {categoryLabel ? <span className="tc-stop-chip">{categoryLabel}</span> : null}
                                </div>
                                <p className="tc-stop-area">{item.area}</p>
                                {item.average_cost_krw != null ? (
                                  <p className="tc-stop-cost">{formatCostLabel(item.average_cost_krw)}</p>
                                ) : null}
                                {labelBookingHint(item.booking) ? (
                                  <p className="tc-stop-note-line">{labelBookingHint(item.booking)}</p>
                                ) : null}
                                <ReasonChips reasons={visibleReasons} />
                                {note.headline ? <p className="tc-stop-note-lead">{note.headline}</p> : null}
                                {note.details.map((line, lineIndex) => (
                                  <p key={`${item.place_name}-note-${lineIndex}`} className="tc-stop-note-line">
                                    {line}
                                  </p>
                                ))}
                                <SlotAlternativesPanel
                                  activeAlternativePlaceId={activeAlternativePlaceId}
                                  alternatives={item.alternatives}
                                  isNameUsedElsewhere={(placeName) =>
                                    isAlternativeNameUsedElsewhere(result.items, slotSwaps, item, placeName)
                                  }
                                  onRevert={() => handleRevertAlternative(item)}
                                  onSelect={(alternative) => handleSelectAlternative(item, alternative)}
                                />
                              </div>
                            </div>
                          </Fragment>
                        );
                      }

                      const meal = entry.meal; // effective (swap-applied) meal
                      const hideTravel = hint.hideIncomingTravel;
                      const showFallbackTravelTime =
                        !hideTravel && !connectorLeg && meal.travel_minutes_from_previous !== null;
                      const activeMealAlternativeId = getActiveMealAlternativeId(mealSwaps, meal);
                      // "직전 장소에서 N분" reason 칩은 바로 앞 행이 교체된
                      // 활동/식사일 때만 낡은 값이 된다 - 이 식사 자신이
                      // 교체됐다면 reasons는 이미 [](getEffectiveMeal)라 이
                      // 필터는 그 경우 아무 영향이 없다. 식사는 숙소 바로
                      // 다음에 오지 않으므로(previous_place는 항상 활동이거나
                      // 없음 - 백엔드 _nearest_activity_before/after 참고)
                      // "숙소에서 N분" 변형은 해당되지 않는다.
                      const visibleMealReasons = hint.hidePrecedingNearPreviousReason
                        ? meal.reasons.filter((reason) => reason.code !== "near_previous")
                        : meal.reasons;
                      const mealChanged = changedMealKeys.has(buildMealKey(meal.day_number, meal.meal_type));
                      const mealMapPinId = `meal-${dayNumber}-${meal.meal_type}`;

                      return (
                        <Fragment key={`${dayNumber}-meal-${meal.meal_type}`}>
                          {hideTravel ? (
                            <p className="tc-stop-travel-stale">이동 시간 재계산 안 됨</p>
                          ) : connectorLeg ? (
                            <TravelConnectorRow leg={connectorLeg} mode={mode} />
                          ) : null}
                          <div
                            id={htmlIdForMapPin(mealMapPinId)}
                            className={flashedTimelineMapPinId === mealMapPinId ? "tc-map-flash" : undefined}
                            onMouseEnter={() => setHoveredMapPinId(mealMapPinId)}
                            onMouseLeave={() => setHoveredMapPinId(null)}
                          >
                          <MealCard
                            activeAlternativePlaceId={activeMealAlternativeId}
                            changedNote={mealChanged}
                            isNameUsedElsewhere={(placeName) =>
                              isMealNameUsedElsewhere(
                                result.meal_recommendations,
                                mealSwaps,
                                meal,
                                placeName,
                                result.items.map((item) => getEffectiveItem(item, slotSwaps).place_name),
                              )
                            }
                            meal={meal}
                            onRevert={() => handleRevertMealAlternative(meal)}
                            onSelect={(alternative) => handleSelectMealAlternative(meal, alternative)}
                            showTravelTime={showFallbackTravelTime}
                            visibleReasons={visibleMealReasons}
                          />
                          </div>
                        </Fragment>
                      );
                    })}
                    {endAccommodationName &&
                    lastEntry &&
                    shouldShowAccommodationEndLegStale(endStaySwapped, lastRowSwapped) ? (
                      <p className="tc-stop-travel-stale">이동 시간 재계산 안 됨</p>
                    ) : endLeg ? (
                      <TravelConnectorRow label={`숙소로 복귀 · ${endAccommodationName}`} leg={endLeg} mode={mode} />
                    ) : null}
                  </div>
                </div>
                );
              })}

              <GonnyIntro isOpen={isIntroOpen} onToggle={() => setIsIntroOpen((previous) => !previous)} />

            <TransportCompareCard
              data={transportCompareData}
              expandedScenarios={transportCompareExpandedScenarios}
              isOpen={isTransportCompareOpen}
              onCompare={handleCompareTransport}
              onToggle={() => setIsTransportCompareOpen((previous) => !previous)}
              onToggleScenarioDetail={handleToggleTransportCompareScenarioDetail}
              status={transportCompareStatus}
            />

            {showTravelEstimateNotice ? (
              <p className="tc-footnote">
                이동시간은 직선거리 기반 추정치예요. 실제 경로와 교통 상황에 따라 달라질 수 있어요.
              </p>
            ) : null}
              </div>

              <aside className="tc-result-side">
                <GonnyMap
                  pins={resultMapData.pins}
                  lines={resultMapData.lines}
                  selectedPinId={hoveredMapPinId}
                  onPinClick={handleMapPinClick}
                  heightPx={420}
                  missingCoordinateCount={resultMapData.missingCoordinateCount}
                />
                {result.accommodation_split_note ? (
                  <div className="tc-alert tc-alert-info">{result.accommodation_split_note}</div>
                ) : null}
                {effectiveAccommodationStays.length === 1 && effectiveAccommodationStays[0].accommodation ? (
                  <div className="tc-card">
                    <p className="tc-section-label">추천 숙소</p>
                    <p className="tc-section-value">{effectiveAccommodationStays[0].accommodation.name}</p>
                    <p className="tc-section-note">
                      {[
                        effectiveAccommodationStays[0].accommodation.accommodation_type,
                        effectiveAccommodationStays[0].accommodation.checkin_time
                          ? `체크인 ${effectiveAccommodationStays[0].accommodation.checkin_time}`
                          : null,
                        effectiveAccommodationStays[0].accommodation.checkout_time
                          ? `체크아웃 ${effectiveAccommodationStays[0].accommodation.checkout_time}`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                    <p className="tc-section-note" style={{ marginTop: 10 }}>
                      숙소 가격은 시기별로 차이가 커 보여드리지 않아요. 가격은 직접 확인해 주세요.
                    </p>
                    <AccommodationAlternativesPanel
                      activeAlternativeId={accommodationSwaps[0]?.id ?? null}
                      alternatives={result.accommodation_stays[0]?.alternatives ?? result.accommodation_alternatives}
                      onRevert={() => setAccommodationSwaps((previous) => revertAccommodationSwap(previous, 0))}
                      onSelect={(alternative) =>
                        setAccommodationSwaps((previous) => applyAccommodationSwap(previous, 0, alternative))
                      }
                    />
                  </div>
                ) : effectiveAccommodationStays.length >= 2 ? (
                  effectiveAccommodationStays.map((stay, index) =>
                    stay.accommodation ? (
                      <div className="tc-card" key={stay.stayIndex}>
                        <p className="tc-section-label">{formatStayCardTitle(index + 1, result.accommodation_stays[index])}</p>
                        <p className="tc-section-value">{stay.accommodation.name}</p>
                        <p className="tc-section-note">
                          {[
                            stay.accommodation.accommodation_type,
                            stay.accommodation.checkin_time ? `체크인 ${stay.accommodation.checkin_time}` : null,
                            stay.accommodation.checkout_time ? `체크아웃 ${stay.accommodation.checkout_time}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </p>
                        {index === effectiveAccommodationStays.length - 1 ? (
                          <p className="tc-section-note" style={{ marginTop: 10 }}>
                            숙소 가격은 시기별로 차이가 커 보여드리지 않아요. 가격은 직접 확인해 주세요.
                          </p>
                        ) : null}
                        <AccommodationAlternativesPanel
                          activeAlternativeId={accommodationSwaps[stay.stayIndex]?.id ?? null}
                          alternatives={result.accommodation_stays[index]?.alternatives ?? []}
                          onRevert={() => setAccommodationSwaps((previous) => revertAccommodationSwap(previous, stay.stayIndex))}
                          onSelect={(alternative) =>
                            setAccommodationSwaps((previous) => applyAccommodationSwap(previous, stay.stayIndex, alternative))
                          }
                        />
                      </div>
                    ) : null,
                  )
                ) : null}

                {result.estimated_cost ? (
                  <div className="tc-card">
                    <p className="tc-section-label">예상 비용</p>
                    <p className="tc-section-value">
                      {formatApproxManwonRange(result.estimated_cost.min_krw, result.estimated_cost.max_krw)}
                    </p>
                    <p className="tc-section-note">참고 가격 · {PRICE_REFERENCE_PERIOD} 확인 · 변동될 수 있어요</p>
                    <p className="tc-section-note">
                      {formatTravelersCostLabel(result.estimated_cost.travelers)} · 입장료 확인{" "}
                      {result.estimated_cost.priced_place_count}곳 기준 · 식당·교통비 제외
                    </p>
                    {result.estimated_cost.unpriced_place_count > 0 ? (
                      <p className="tc-section-note">
                        가격 미확인 {result.estimated_cost.unpriced_place_count}곳은 상한으로 가정
                      </p>
                    ) : null}
                    <p className="tc-section-note">숙박비는 포함되지 않아요. 숙소 가격은 직접 확인해 주세요.</p>
                  </div>
                ) : null}

                {hasAnyWeatherLine || hasUnavailableWeatherDay ? (
                  <div className="tc-card">
                    <p className="tc-section-label">날씨 요약</p>
                    {hasAnyWeatherLine ? (
                      <div className="tc-weather-summary">
                        {Array.from({ length: result.days }, (_, index) => index + 1).map((dayNumber) => {
                          const line = formatDayWeatherLine(weatherStatusByDay.get(dayNumber));
                          return (
                            <p className="tc-weather-summary-row" key={`weather-summary-${dayNumber}`}>
                              <span>{dayNumber}일차</span>
                              <span>{line ? line.replace("날씨 예보: ", "") : "아직 확인 불가"}</span>
                            </p>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="tc-section-note">날씨 정보를 불러오지 못했어요.</p>
                    )}
                  </div>
                ) : null}

                {message ? (
                  <div className="tc-alert tc-alert-success">{message}</div>
                ) : null}
                {error ? (
                  <div className="tc-alert tc-alert-danger">{error}</div>
                ) : null}

                <div className="tc-result-actions">
                  <button
                    className="tc-btn tc-btn-primary tc-btn-block"
                    disabled={isSavingTrip}
                    onClick={handleSaveTrip}
                    type="button"
                  >
                    {isSavingTrip ? "여행 저장 중..." : "이 일정으로 여행 저장"}
                  </button>
                  {docDownload || printPreview ? (
                    <div className="tc-result-download-row">
                      {docDownload ? (
                        <a download={docDownload.filename} href={docDownload.href}>
                          문서로 받기
                        </a>
                      ) : null}
                      {printPreview ? (
                        <a href={printPreview.href} rel="noreferrer" target="_blank">
                          PDF로 받기
                        </a>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </aside>
            </div>

            {import.meta.env.DEV ? (
              <details className="tc-raw-panel">
                <summary>원본 JSON 보기 (개발 모드 전용)</summary>
                <pre>{JSON.stringify(result, null, 2)}</pre>
              </details>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}
