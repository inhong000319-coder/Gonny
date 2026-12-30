export type MapPinKind = "activity" | "meal" | "accommodation";

export type MapPin = {
  id: string;
  latitude: number;
  longitude: number;
  kind: MapPinKind;
  /** 활동·식사 핀의 일차 - 핀 색과 일차 필터에 쓴다. 숙소 핀은 특정
   * 일차에 속하지 않아 0을 넣고, 색·필터 버튼·흐림 판단에 쓰지 않는다
   * (숙소는 dayNumbers로 판단 - day-filter.ts). */
  dayNumber: number;
  /** 숙소 핀에만: 이 숙소에서 출발하거나 이 숙소로 돌아오는 일차 목록.
   * 분할 숙소에서 일차를 골랐을 때 어느 숙소를 진하게 둘지 정한다. 없으면
   * 항상 진하게 둔다. */
  dayNumbers?: number[];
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
