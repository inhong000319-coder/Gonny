from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# PlaceData.mvp_tier 값 중 하나 - 메인 추천 풀에는 기본적으로 들어가지 않고
# 대안·우천 대체 후보로만 쓰이는 장소(부산 확장 278곳 등). 요청 컨셉이
# place.theme_tags와 겹치면 메인 풀로 승격된다 - see
# rule_planner/services/place_pool.is_main_pool_member.
ALTERNATE_TIER = "alternate"

ACTIVITY_TYPE_CODE_MAP = {
    "나이트라이프": "nightlife",
    "문화·역사": "culture",
    "미식": "food",
    "쇼핑": "shopping",
    "액티비티": "activity",
    "온천": "onsen",
    "자연·트레킹": "nature",
    "휴양·힐링": "relax",
}

VISUAL_FEATURE_CODE_MAP = {
    "포토스팟": "photo",
    "야경": "night_view",
}


class FeaturedVideoData(BaseModel):
    video_id: str
    title: str
    channel: str
    view_count_text: str
    published: str | None = None
    youtube_url: str | None = None
    embed_url: str | None = None
    thumbnail_url: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True)


class PlaceData(BaseModel):
    id: str
    name: str
    activity_type: list[str]
    mood: list[str] = Field(default_factory=list)
    mood_evening_override: list[str] = Field(default_factory=list)
    visual_feature: list[str] = Field(default_factory=list)
    budget_level: list[str]
    suitable_for: list[str]
    time_fit: list[str]
    area: str
    duration_hours: int = Field(ge=1, le=12)
    priority: int = Field(ge=1, le=10)
    pace: list[str]
    mobility: list[str]
    summary: str
    latitude: float | None = None
    longitude: float | None = None
    # Optional - only populated for the restaurant entities researched via
    # local_only/data/*_restaurants_geocoded.csv (see
    # scripts/merge_restaurant_data.py). None for every place without a
    # sourced Google rating, which the rating-aware scoring bonus (see
    # slot_scoring.google_rating_bonus_score) treats as neutral (0), never
    # a penalty - most of the existing catalog will stay None.
    google_rating: float | None = None
    google_rating_count: int | None = None
    # 성인 기준 대표 입장료/이용료(원). 0은 무료로 확인된 경우, None은 조사했지만
    # 확정된 금액을 찾지 못한 경우. 미식(food) 활동유형 장소에는 의도적으로 채우지 않음 -
    # 메뉴별 가격 편차가 커서 이 필드의 스코프 밖.
    average_cost_krw: int | None = None
    content_id: str | None = None
    # Raw TourAPI usetime/restdate text, stored verbatim - these are
    # free-form prose (e.g. "09:00~18:00(입장마감 17:30)"), not a
    # structured schedule, so we don't attempt to parse them into a
    # per-weekday structure (accuracy can't be guaranteed for arbitrary
    # prose formats across venue types).
    open_hours: str | None = None
    closed_days: str | None = None
    official_url: str | None = None
    booking_hint: str | None = None
    # Weather-feature (F04) prerequisite data - indoor/outdoor/mixed
    # classification and whether even light rain warrants surfacing an
    # indoor alternative (e.g. beaches, observation decks, ride-based
    # activities). Only the 109 Seoul/Busan/Jeju places have been
    # classified so far (see local_only/data/indoor_outdoor_classification.csv) -
    # every other city's catalog (Tokyo, Bangkok, Paris, etc.) has no
    # classification yet, so this must stay optional rather than required;
    # setting=None means "not yet classified", not "unknown/mixed".
    # rain_sensitive_light defaults to False, meaning "only worth
    # reconsidering once rain is moderate or heavier" - the actual weather
    # lookup/alternative-recommendation logic is not part of this
    # data-only pass.
    setting: Literal["indoor", "outdoor", "mixed"] | None = None
    rain_sensitive_light: bool = False
    is_active: bool = True
    # True for every place by default. False only for the small set of
    # non-restaurant "food"-tagged places confirmed unsuitable as a meal
    # (cafe/dessert/tea-only, no real lunch/dinner facility - see
    # local_only/reports/non_restaurant_meal_investigation.md) - checked by
    # RuleItineraryService._pick_meal_place's food_candidates filter, and
    # (as of the non-restaurant-food-places-activity-candidates fix) by
    # is_activity_candidate below, which lets these 9 places compete for an
    # activity slot instead of never appearing in an itinerary at all.
    meal_eligible: bool = True
    mvp_tier: str = "standard"
    full_day_recommended: bool = False
    full_day_notes: dict[str, list[str]] = Field(default_factory=dict)
    slot_bias: dict[str, int] = Field(default_factory=dict)
    mood_keywords: list[str] = Field(default_factory=list)
    highlight_tags: list[str] = Field(default_factory=list)
    note_templates: list[str] = Field(default_factory=list)
    # 1~12월 중 이 장소가 어울리는 달. 비어 있으면(기본값) 연중 제약 없음 -
    # see rule_planner/services/place_pool.is_in_season. 기존 카탈로그
    # JSON에는 이 필드가 없으므로 전부 빈 리스트로 로드된다(연중 무관).
    season_months: list[int] = Field(default_factory=list)
    # 예약 필요 여부 힌트 - None은 "조사하지 않음/해당 없음". booking_hint(자유
    # 텍스트)와 별개로, 프런트가 구조화된 배지를 보여줄 수 있게 추가.
    booking: Literal["required", "recommended"] | None = None
    # alternate 등급 장소가 특정 요청 컨셉(walk/sports 등)과 겹칠 때 메인
    # 풀로 승격되는 데 쓰는 테마 태그 - activity_type/concept_tags와는 별도
    # 축이다. 비어 있으면(기본값) 승격 대상이 아니다.
    theme_tags: list[str] = Field(default_factory=list)

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("season_months")
    @classmethod
    def _validate_season_months(cls, value: list[int]) -> list[int]:
        for month in value:
            if not 1 <= month <= 12:
                raise ValueError(f"season_months는 1~12만 허용합니다: {month}")
        return sorted(set(value))

    @property
    def activity_type_codes(self) -> list[str]:
        return [ACTIVITY_TYPE_CODE_MAP.get(value, value) for value in self.activity_type]

    @property
    def concept_tags(self) -> list[str]:
        tags = [*self.activity_type_codes, *[VISUAL_FEATURE_CODE_MAP.get(value, value) for value in self.visual_feature]]
        deduped: list[str] = []
        for tag in tags:
            if tag and tag not in deduped:
                deduped.append(tag)
        return deduped

    @property
    def is_activity_candidate(self) -> bool:
        """Whether this place may compete for a morning/afternoon/evening
        activity slot - the single source of truth for the "food places are
        excluded from activities" rule, used by every activity candidate
        pool (RuleItineraryService._build_items, weather_alerts.py's swap
        candidates, slot_alternatives.py's "다른 추천") and by
        recalculate.py's fixed_slots validation.

        True for every non-"food" place, and also true for a "food"-tagged
        place that isn't meal_eligible (e.g. a cafe/market confirmed
        unsuitable as a meal, see meal_eligible's own docstring) - that
        place just can't win a meal slot, nothing stops it from being a
        sightseeing/relax stop instead. False only for an actual restaurant
        (food-tagged and meal_eligible).

        Does not check is_active - every call site already applies its own
        is_active filter alongside this, same as before this property
        existed.
        """
        return "food" not in self.concept_tags or not self.meal_eligible


class CityPlaceCatalog(BaseModel):
    continent: str
    country: str
    city: str
    continent_label: str | None = None
    country_label: str | None = None
    city_label: str | None = None
    aliases: list[str] = Field(default_factory=list)
    default_days: int = 3
    featured_video: FeaturedVideoData | None = None
    places: list[PlaceData]

    model_config = ConfigDict(str_strip_whitespace=True)


class DestinationSummary(BaseModel):
    continent: str
    country: str
    city: str
    continent_label: str | None = None
    country_label: str | None = None
    city_label: str | None = None
    total_places: int
    active_places: int
    activity_places: int


class DestinationListResponse(BaseModel):
    destinations: list[DestinationSummary]


class UpdatePlaceActiveRequest(BaseModel):
    is_active: bool


class CreatePlaceRequest(PlaceData):
    model_config = ConfigDict(str_strip_whitespace=True)


class CreateDestinationRequest(BaseModel):
    continent: str
    country: str
    city: str
    continent_label: str | None = None
    country_label: str | None = None
    city_label: str | None = None
    aliases: list[str] = Field(default_factory=list)
    default_days: int = Field(default=3, ge=1, le=14)

    model_config = ConfigDict(str_strip_whitespace=True)


class CatalogCityOption(BaseModel):
    continent: str
    country: str
    city: str
    # 사람이 읽는 한글 표시명(city_profiles.CityProfile.label_ko) - 프로필이
    # 없는 도시(해외 도시 등 아직 프로필을 안 만든 곳)는 None, 프론트가
    # 기존 하드코딩 표(cityKo 등)로 대체한다.
    city_label: str | None = None
    # 일정 생성 폼이 날짜별 이동수단을 처음 보여줄 때 쓰는 기본값("transit"
    # 또는 "car") - city_profiles.CityProfile.default_day_transport. 사용자가
    # 날짜별로 바꾸는 동작 자체는 이 필드와 무관하다.
    default_day_transport: str = "transit"
    aliases: list[str]
    accommodation_type_counts: dict[str, int] = Field(default_factory=dict)
    # 장소를 가득 채워 추천할 수 있는 최대 일수의 근사치(#139) - 같은
    # 장소를 한 일정에 한 번만 쓰는 규칙 때문에, 이 날 수를 넘기면 활동
    # 장소가 바닥나 빈 날이 생기기 시작한다는 뜻이다. 계산은
    # DestinationCatalogRepository.compute_recommended_max_days 참고.
    recommended_max_days: int = 0
