import { apiClient } from "../../../shared/api/client";

export type PlaceImage = {
  url: string;
  license: "kogl1";
  source: string;
};

export type PlaceItem = {
  title: string;
  activity_tags: string[];
  image: PlaceImage | null;
};

export type CityPlaces = {
  city: string;
  places: PlaceItem[];
};

export type SeasonalFeedResponse = {
  cities: CityPlaces[];
};

function isPlaceImage(value: unknown): value is PlaceImage {
  if (!value || typeof value !== "object") {
    return false;
  }
  const image = value as Record<string, unknown>;
  return typeof image.url === "string" && image.license === "kogl1";
}

function isPlaceItem(value: unknown): value is PlaceItem {
  if (!value || typeof value !== "object") {
    return false;
  }
  const item = value as Record<string, unknown>;
  return typeof item.title === "string" && Array.isArray(item.activity_tags);
}

function isCityPlaces(value: unknown): value is CityPlaces {
  if (!value || typeof value !== "object") {
    return false;
  }
  const city = value as Record<string, unknown>;
  return typeof city.city === "string" && Array.isArray(city.places);
}

function normalizePlaceItem(payload: unknown): PlaceItem | null {
  if (!isPlaceItem(payload)) {
    return null;
  }
  return {
    title: payload.title,
    activity_tags: payload.activity_tags.filter((tag): tag is string => typeof tag === "string"),
    image: isPlaceImage(payload.image) ? payload.image : null,
  };
}

function normalizeCityPlaces(payload: unknown): CityPlaces | null {
  if (!isCityPlaces(payload)) {
    return null;
  }
  return {
    city: payload.city,
    places: payload.places.map(normalizePlaceItem).filter((place): place is PlaceItem => place !== null),
  };
}

function normalizeSeasonalFeedResponse(payload: unknown): SeasonalFeedResponse {
  if (!payload || typeof payload !== "object") {
    throw new Error("탐색 정보 응답 형식이 올바르지 않아요.");
  }
  const data = payload as Partial<SeasonalFeedResponse>;
  return {
    cities: Array.isArray(data.cities)
      ? data.cities.map(normalizeCityPlaces).filter((city): city is CityPlaces => city !== null)
      : [],
  };
}

export async function getSeasonalFeed(): Promise<SeasonalFeedResponse> {
  const response = await apiClient.get<unknown>("/seasonal-feed");
  return normalizeSeasonalFeedResponse(response.data);
}
