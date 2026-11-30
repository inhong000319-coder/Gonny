export type MapPinKind = "activity" | "meal" | "accommodation";

export type MapPin = {
  id: string;
  latitude: number;
  longitude: number;
  kind: MapPinKind;
  /** 일차색 결정에 쓴다(숙소 핀은 모양이 달라 색에 쓰지 않는다). */
  dayNumber: number;
  /** 활동 핀에만 표시하는 그날의 방문 순번. */
  order?: number;
  /** 분할 숙소일 때 "1"/"2" 같은 표시. */
  stayLabel?: string;
  /** 접근성 라벨 전체 문구 - "1일차 2번째, 현대 모터스튜디오 서울" 형태. */
  ariaLabel: string;
  /** 타임라인에 보여줄 장소 이름(핀 클릭 시 스크롤 대상 식별에도 사용). */
  placeName: string;
};

export type MapLine = {
  id: string;
  dayNumber: number;
  /** [경도, 위도] 순서 - 숙소 -> 장소 -> … -> 숙소 순서로 이미 정렬된 좌표. */
  points: [number, number][];
  /** 이 구간이 교체 후 재계산되지 않아 신뢰할 수 없을 때 true - 회색 점선으로 그린다. */
  stale?: boolean;
};

export type GonnyMapProps = {
  pins: MapPin[];
  lines: MapLine[];
  selectedPinId?: string | null;
  onPinHover?: (id: string | null) => void;
  onPinClick?: (id: string) => void;
  /** false면 완전히 정적인 "그림"으로 쓴다(랜딩 히어로) - 일차 필터·확대
   * 버튼도 숨긴다. */
  interactive?: boolean;
  heightPx: number;
  className?: string;
};
