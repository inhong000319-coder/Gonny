// #135 - 분할 저장된 여행의 숙소 구역 하나. 백엔드가 항상 포함시키며(숙소
// 없으면 빈 배열), 구버전 응답(필드 자체가 없음)은 호출부가 []로 취급한다.
export type TripStayDto = {
  stay_index: number;
  start_night: number;
  nights: number;
  accommodation_id: string;
  accommodation_name: string;
  accommodation_type: string;
  // 저장 당시엔 좌표를 안 들고 있다 - 응답 시점에 숙소 카탈로그에서
  // accommodation_id로 찾아 채운다(백엔드 get_trip_detail). 못 찾으면 null.
  latitude?: number | null;
  longitude?: number | null;
};

export type TripsListItemDto = {
  id: number;
  title: string;
  destination: string;
  start_date: string;
  end_date: string;
  budget: number;
  travel_style: string;
  companion_type: string;
  is_favorite: boolean;
  created_at: string;
  // 구버전 응답이나 숙소 없이 저장된 여행에서는 없거나 null. 이번 작업
  // 범위상 여행 목록 페이지에는 표시하지 않는다 - 타입만 맞춘다.
  accommodation_id?: string | null;
  accommodation_name?: string | null;
  accommodation_type?: string | null;
  // 없으면(구버전 응답) [] 취급 - get-trips.ts의 매퍼가 그렇게 정규화한다.
  stays?: TripStayDto[];
};

// GET /trips/{id}/accommodation-options 항목 (PR #113) - 좌표·편의시설
// 등은 없음(선택 목록용으로 일부러 좁힌 응답). 정렬은 서버가
// (accommodation_type, area, name) 순으로 고정해서 보낸다.
export type TripAccommodationOptionDto = {
  id: string;
  name: string;
  accommodation_type: string;
  area: string;
  average_price_krw: number | null;
};

export type TripDetailItemDto = {
  id: number;
  trip_id: number;
  day_number: number;
  time_slot: string;
  place_name: string;
  category: string;
  notes?: string | null;
  // 저장 당시엔 좌표를 안 들고 있다 - 응답 시점에 목적지 카탈로그에서
  // 장소명으로 찾아 채운다(백엔드 get_trip_detail). 못 찾으면 null.
  latitude?: number | null;
  longitude?: number | null;
};

export type TripDetailResponseDto = {
  id: number;
  title: string;
  destination: string;
  start_date: string;
  end_date: string;
  budget: number;
  travel_style: string;
  companion_type: string;
  is_favorite: boolean;
  itinerary_items: TripDetailItemDto[];
  created_at: string;
  // 구버전 응답이나 숙소 없이 저장된 여행에서는 없거나 null.
  accommodation_id?: string | null;
  accommodation_name?: string | null;
  accommodation_type?: string | null;
  // 없으면(구버전 응답) [] 취급.
  stays?: TripStayDto[];
};
