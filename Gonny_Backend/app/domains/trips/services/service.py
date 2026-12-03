from __future__ import annotations

import io
import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from fastapi import HTTPException, status
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.settings import settings
from app.domains.rule_planner.services.accommodation_scoring import load_city_accommodations
from app.domains.rule_planner.services.accommodation_split import allowed_partitions
from app.domains.rule_planner.services.travel_estimate import haversine_distance_km
from app.domains.trips.schemas import (
    ExpenseCreate,
    ExpenseCreateResponse,
    ExpenseItem,
    ExpenseListData,
    ExpenseSummaryData,
    ShareLinkCreateRequest,
    ShareLinkResponse,
    TripAccommodationOption,
    TripAccommodationUpdate,
    TripCategoryBreakdownItem,
    TripCreate,
    TripDetailResponse,
    TripFavoriteUpdate,
    TripReportResponse,
    TripRetrospectiveUpdate,
    TripStayInput,
)
from app.schemas.itinerary import ItineraryItemImage
from app.models.expense import Expense
from app.models.itinerary import ItineraryItem
from app.models.trip import Trip
from app.models.trip_stay import TripStay

SHARE_TOKEN_BYTES = 32

DESTINATIONS_DIR = Path(__file__).resolve().parents[4] / "app" / "data" / "destinations"
PLACE_IMAGES_DIR = Path(__file__).resolve().parents[4] / "app" / "data" / "place_images"
# 2026-12-03 결정: 공공누리 1유형만 쓴다(3유형 제외) - 전환 전에 모아둔
# kogl3가 데이터 파일에 남아 있어도(재조회가 한도에 걸렸을 때) 여기서 걸러낸다.
_VALID_PLACE_IMAGE_LICENSES = {"kogl1"}
TIME_SLOT_ORDER = {"morning": 0, "afternoon": 1, "evening": 2}
TIME_SLOT_LABELS = {"morning": "오전", "afternoon": "오후", "evening": "저녁"}
# Fewer than this many matched-and-adjacent legs isn't enough to call a
# total distance meaningful - see _compute_trip_distance().
MIN_DISTANCE_SEGMENTS = 2

# Expense.category string used by the frontend's expenseCategoryOptions for
# lodging spend. Accommodation prices vary too much by season to show a
# trustworthy estimate up front (see rule_planner/services/cost_estimate.py),
# so actual lodging *expenses* the traveler logs themselves are kept out of
# every budget comparison (ExpenseSummaryData/ExpenseCreateResponse's
# remaining/usage figures, TripReportResponse.budget_diff_pct, the PDF's
# "총 지출"/"예산 대비") and reported separately via lodging_spent instead.
# The category breakdown table still lists it like any other category.
LODGING_EXPENSE_CATEGORY = "숙박"

# ReportLab's built-in fonts (Helvetica etc.) have no Korean glyphs and
# silently render Korean text as blank/garbled boxes.
#
# A UnicodeCIDFont (e.g. "HYSMyeongJo-Medium") was tried first, but it
# doesn't embed any font data - it just references a standard CID font
# name and relies on the *viewer* to substitute a local Korean font at
# render time. `pdffonts` on the generated PDF confirms this: the font
# shows up with "emb no", and poppler has to log a substitution ("Couldn't
# find a font for 'HYSMyeongJo-Medium', subst is 'Batang'"). That
# substitution only works if the machine opening the PDF happens to have
# a Korean font installed - on a plain Linux server/container without one,
# poppler (and many other viewers) render the text as nothing at all,
# leaving only the table borders visible.
#
# TTFont actually embeds the font program's glyph outlines into the PDF
# (subset to only the glyphs used), so every viewer can render the text
# correctly with zero dependency on the host's installed fonts. Nanum
# Gothic (SIL Open Font License 1.1 - see app/assets/fonts/OFL.txt) is
# vendored here for that reason rather than relying on a system font.
PDF_FONT_NAME = "NanumGothic"
PDF_FONT_PATH = Path(__file__).resolve().parents[4] / "app" / "assets" / "fonts" / "NanumGothic-Regular.ttf"
pdfmetrics.registerFont(TTFont(PDF_FONT_NAME, str(PDF_FONT_PATH)))


def _compute_share_expires_at(expires_in: str, *, now: datetime | None = None) -> datetime | None:
    """1d/7d -> a concrete UTC expiry; "unlimited" -> None (no expiry)."""
    reference = now or datetime.now(timezone.utc)
    if expires_in == "1d":
        return reference + timedelta(days=1)
    if expires_in == "7d":
        return reference + timedelta(days=7)
    return None


def _is_share_link_expired(expires_at: datetime | None, *, now: datetime | None = None) -> bool:
    """None means "no expiry" (unlimited), never expired.

    SQLite (used for local/dev DBs) doesn't preserve tzinfo on
    DateTime(timezone=True) columns, so a value read back from the DB can
    be naive even though it was written as timezone-aware - comparing it
    against an aware "now" would raise TypeError. Match awareness instead
    of assuming either side.
    """
    if expires_at is None:
        return False
    if now is not None:
        reference = now
    else:
        reference = datetime.now(timezone.utc) if expires_at.tzinfo else datetime.utcnow()
    return expires_at < reference


def _normalize_place_name(name: str) -> str:
    """Whitespace-insensitive, case-insensitive comparison key - mirrors
    external_clients.py's _collapse_whitespace(), same rationale (our data
    and catalog data don't always agree on spacing for the same place)."""
    return re.sub(r"\s+", "", name).lower()


def _load_city_place_coordinates(city: str) -> dict[str, tuple[float, float]]:
    """Best-effort {normalized_name: (lat, lng)} for one destination_catalog
    city file. Returns {} if the file doesn't exist (city isn't one of our
    catalog cities, or is simply unrecognized free text - Trip.destination
    has no enum/foreign-key constraint) or fails to parse - never raises,
    matching this codebase's established graceful-degradation pattern."""
    path = DESTINATIONS_DIR / f"{city}.json"
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}

    coordinates: dict[str, tuple[float, float]] = {}
    for place in payload.get("places", []):
        name = place.get("name")
        latitude = place.get("latitude")
        longitude = place.get("longitude")
        if not name or latitude is None or longitude is None:
            continue
        coordinates[_normalize_place_name(name)] = (float(latitude), float(longitude))
    return coordinates


def _attach_itinerary_coordinates(response: TripDetailResponse) -> TripDetailResponse:
    """Backfills latitude/longitude on each saved itinerary item from the
    destination city's catalog JSON, by place name (same best-effort
    lookup _compute_trip_distance already uses) - the DB itself stores no
    coordinates (see ItineraryItem), so this runs at read time only, on
    every GET /trips/{id} and GET /share/{token} response. A place name
    the catalog doesn't recognize (freehand edits, a since-removed place,
    an unrecognized destination) just keeps latitude/longitude as None -
    never guessed."""
    coordinates = _load_city_place_coordinates(response.destination)
    if not coordinates:
        return response
    items = [
        item.model_copy(update={"latitude": point[0], "longitude": point[1]})
        if (point := coordinates.get(_normalize_place_name(item.place_name))) is not None
        else item
        for item in response.itinerary_items
    ]
    return response.model_copy(update={"itinerary_items": items})


def _load_city_place_images(city: str) -> dict[str, ItineraryItemImage]:
    """Best-effort {normalized_name: ItineraryItemImage} for one
    destination_catalog city, merging destinations/{city}.json (place_id
    -> name) with place_images/{city}.json (place_id -> photo) - the
    latter collected OFFLINE by scripts/fetch_place_images.py (TourAPI
    detailImage2/detailCommon2, read-only - see docs/place_images.md).
    TourAPI is never called here or at any other read time. Returns {}
    if either file is missing or fails to parse - same best-effort,
    never-raises contract as _load_city_place_coordinates."""
    destinations_path = DESTINATIONS_DIR / f"{city}.json"
    images_path = PLACE_IMAGES_DIR / f"{city}.json"
    if not destinations_path.exists() or not images_path.exists():
        return {}
    try:
        destinations_payload = json.loads(destinations_path.read_text(encoding="utf-8"))
        images_by_place_id = json.loads(images_path.read_text(encoding="utf-8"))
    except Exception:
        return {}

    images_by_name: dict[str, ItineraryItemImage] = {}
    for place in destinations_payload.get("places", []):
        name = place.get("name")
        entry = images_by_place_id.get(place.get("id"))
        if not name or not entry:
            continue
        url = entry.get("url")
        license_code = entry.get("license")
        if not url or license_code not in _VALID_PLACE_IMAGE_LICENSES:
            continue
        images_by_name[_normalize_place_name(name)] = ItineraryItemImage(url=url, license=license_code)
    return images_by_name


def _attach_itinerary_images(response: TripDetailResponse) -> TripDetailResponse:
    """Backfills `image` on each saved itinerary item from the offline-
    collected place photo catalog, by place name (same best-effort
    lookup _attach_itinerary_coordinates uses) - the DB stores no photo
    data, so this runs at read time only, on every GET /trips/{id} and
    GET /share/{token} response. A place name without a licensed photo
    (not covered yet, or genuinely has none) just keeps image=None -
    never a placeholder."""
    images = _load_city_place_images(response.destination)
    if not images:
        return response
    items = [
        item.model_copy(update={"image": image})
        if (image := images.get(_normalize_place_name(item.place_name))) is not None
        else item
        for item in response.itinerary_items
    ]
    return response.model_copy(update={"itinerary_items": items})


def _attach_stay_coordinates(response: TripDetailResponse) -> TripDetailResponse:
    """Backfills latitude/longitude on each saved stay from the
    destination city's accommodation catalog, matched by accommodation_id -
    unlike _attach_itinerary_coordinates (name-based), ids are stable
    catalog identifiers here, so an id-based lookup is both simpler and
    more reliable. The DB itself stores no coordinates, so this runs at
    read time only, on every GET /trips/{id} and GET /share/{token}
    response. An accommodation_id the catalog no longer has (a since-
    removed accommodation, a legacy free-text save) just keeps
    latitude/longitude as None - never guessed."""
    if not response.stays:
        return response
    coordinates = {
        accommodation.id: (accommodation.latitude, accommodation.longitude)
        for accommodation in load_city_accommodations(response.destination)
    }
    if not coordinates:
        return response
    stays = [
        stay.model_copy(update={"latitude": point[0], "longitude": point[1]})
        if (point := coordinates.get(stay.accommodation_id)) is not None
        else stay
        for stay in response.stays
    ]
    return response.model_copy(update={"stays": stays})


def _compute_trip_distance(
    itinerary_items: list[ItineraryItem], city: str
) -> tuple[float | None, int, int]:
    """Returns (total_km, matched_place_count, total_place_count).

    total_km is None ("정보 없음") whenever fewer than MIN_DISTANCE_SEGMENTS
    consecutive pairs (in visit order) both matched a catalog place - a
    single lucky matched pair isn't a trustworthy "total distance", and
    reporting 0km for an unmatched trip would be a false claim rather
    than an honest "we don't know". Items are ordered by (day_number,
    time_slot, id) to approximate actual visit order; a gap where either
    side of a pair is unmatched simply contributes no distance for that
    leg (not an error - matched_place_count/total_place_count tell the
    caller how much of the trip that covers).
    """
    total_place_count = len(itinerary_items)
    coordinates = _load_city_place_coordinates(city)
    if not coordinates or total_place_count == 0:
        return None, 0, total_place_count

    ordered_items = sorted(
        itinerary_items,
        key=lambda item: (item.day_number, TIME_SLOT_ORDER.get(item.time_slot, 3), item.id),
    )
    matched_points = [coordinates.get(_normalize_place_name(item.place_name)) for item in ordered_items]
    matched_place_count = sum(1 for point in matched_points if point is not None)

    total_km = 0.0
    segment_count = 0
    for previous_point, point in zip(matched_points, matched_points[1:]):
        if previous_point is None or point is None:
            continue
        total_km += haversine_distance_km(previous_point[0], previous_point[1], point[0], point[1])
        segment_count += 1

    if segment_count < MIN_DISTANCE_SEGMENTS:
        return None, matched_place_count, total_place_count
    return round(total_km, 1), matched_place_count, total_place_count


def _compute_category_breakdown(expenses: list[Expense]) -> list[TripCategoryBreakdownItem]:
    """Shared by get_trip_report() and the PDF export so both surfaces
    agree on the same numbers from the same expense rows."""
    category_totals: dict[str, int] = {}
    for expense in expenses:
        category_totals[expense.category] = category_totals.get(expense.category, 0) + expense.amount_krw
    return [
        TripCategoryBreakdownItem(category=category, amount_krw=amount) for category, amount in category_totals.items()
    ]


def _build_report_insights(
    *,
    budget: int,
    total_spent: int,
    visited_count: int,
    distance_km: float | None,
    category_breakdown: list[TripCategoryBreakdownItem],
) -> list[str]:
    """Rule-based sentence templates over real computed numbers - no LLM
    call, per this project's "no external AI at request time" principle.
    Each insight only appears when its underlying data actually exists;
    never padded out to hit a target count with fabricated content."""
    insights: list[str] = []

    if budget > 0:
        usage_pct = round((total_spent / budget) * 100)
        insights.append(f"예산의 {usage_pct}%를 사용했어요.")

    if visited_count > 0:
        insights.append(f"총 {visited_count}곳을 방문했어요.")

    if distance_km is not None:
        insights.append(f"총 {distance_km}km를 이동했어요.")

    if category_breakdown:
        top_category = max(category_breakdown, key=lambda item: item.amount_krw)
        insights.append(f"'{top_category.category}' 항목에 가장 많이 지출했어요 ({top_category.amount_krw:,}원).")

    return insights


def _format_stay_night_range(start_night: int, nights: int) -> str:
    end_night = start_night + nights - 1
    return f"{start_night}박째" if nights == 1 else f"{start_night}~{end_night}박째"


def _resolve_pdf_accommodation_lines(trip: Trip) -> list[str]:
    """One line per effective stay for _build_trip_pdf_bytes - mirrors
    TripResponse._synthesize_legacy_stay's fallback (real TripStay rows if
    any, else a single synthesized stay from the legacy accommodation_*
    columns, else no accommodation at all) so the PDF and the JSON
    response never disagree on how many stays a trip has. A single stay
    (real or synthesized) keeps the exact pre-#135 "숙소: 이름 (유형)"
    line - only 2+ stays switch to the numbered "숙소 N (...박째): ..." form."""
    if trip.stays:
        stays = [
            (stay.start_night, stay.nights, stay.accommodation_name, stay.accommodation_type)
            for stay in trip.stays
        ]
    elif trip.accommodation_name:
        total_nights = max((trip.end_date - trip.start_date).days, 1)
        stays = [(1, total_nights, trip.accommodation_name, trip.accommodation_type)]
    else:
        return []

    if len(stays) == 1:
        start_night, nights, name, accommodation_type = stays[0]
        line = f"{name} ({accommodation_type})" if accommodation_type else name
        return [f"숙소: {line}"]

    lines = []
    for index, (start_night, nights, name, accommodation_type) in enumerate(stays):
        line = f"{name} ({accommodation_type})" if accommodation_type else name
        lines.append(f"숙소 {index + 1} ({_format_stay_night_range(start_night, nights)}): {line}")
    return lines


def _build_trip_pdf_bytes(
    *,
    trip: Trip,
    itinerary_items: list[ItineraryItem],
    total_spent: int,
    lodging_spent: int,
    category_breakdown: list[TripCategoryBreakdownItem],
) -> bytes:
    """Renders the trip's saved itinerary + budget summary to an A4 PDF.

    Only fields that actually exist on Trip/ItineraryItem are used - no
    address, operating hours, or contact info, since none of that is
    stored anywhere yet. Accommodation (name/type) is shown as a single
    line right above the itinerary when the trip has one saved.

    total_spent/budget 대비(예산 대비)는 숙박(LODGING_EXPENSE_CATEGORY) 지출을
    뺀 금액이다 - lodging_spent로 따로 한 줄 보여준다.
    """
    title_style = ParagraphStyle("Title", fontName=PDF_FONT_NAME, fontSize=20, leading=26)
    meta_style = ParagraphStyle("Meta", fontName=PDF_FONT_NAME, fontSize=10, textColor=colors.grey, leading=14)
    heading_style = ParagraphStyle(
        "Heading", fontName=PDF_FONT_NAME, fontSize=14, leading=20, spaceBefore=14, spaceAfter=6
    )
    day_style = ParagraphStyle("Day", fontName=PDF_FONT_NAME, fontSize=12, leading=16, spaceBefore=8, spaceAfter=4)
    body_style = ParagraphStyle("Body", fontName=PDF_FONT_NAME, fontSize=10, leading=14)

    elements = [
        Paragraph(trip.title, title_style),
        Paragraph(f"{trip.destination} · {trip.start_date.isoformat()} ~ {trip.end_date.isoformat()}", meta_style),
    ]
    for accommodation_line in _resolve_pdf_accommodation_lines(trip):
        elements.append(Paragraph(accommodation_line, meta_style))
    elements.append(Spacer(1, 10 * mm))
    elements.append(Paragraph("일정", heading_style))

    if not itinerary_items:
        elements.append(Paragraph("저장된 일정이 없어요.", body_style))
    else:
        items_by_day: dict[int, list[ItineraryItem]] = {}
        for item in itinerary_items:
            items_by_day.setdefault(item.day_number, []).append(item)

        for day_number in sorted(items_by_day):
            elements.append(Paragraph(f"Day {day_number}", day_style))
            day_items = sorted(items_by_day[day_number], key=lambda item: TIME_SLOT_ORDER.get(item.time_slot, 3))
            rows = [["시간대", "장소", "카테고리"]] + [
                [TIME_SLOT_LABELS.get(item.time_slot, item.time_slot), item.place_name, item.category]
                for item in day_items
            ]
            table = Table(rows, colWidths=[25 * mm, 90 * mm, 35 * mm])
            table.setStyle(
                TableStyle(
                    [
                        ("FONTNAME", (0, 0), (-1, -1), PDF_FONT_NAME),
                        ("FONTSIZE", (0, 0), (-1, -1), 10),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.lightgrey),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ]
                )
            )
            elements.append(table)

    elements.append(Paragraph("예산 요약", heading_style))
    budget_rows = [
        ["총 예산", f"{trip.budget:,}원"],
        ["총 지출 (숙박 제외)", f"{total_spent:,}원"],
        ["숙박 지출", f"{lodging_spent:,}원"],
    ]
    if trip.budget:
        diff_pct = round(((total_spent - trip.budget) / trip.budget) * 100, 1)
        budget_rows.append(["예산 대비 (숙박 제외)", f"{diff_pct:+.1f}%"])
    budget_table = Table(budget_rows, colWidths=[40 * mm, 60 * mm])
    budget_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), PDF_FONT_NAME),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.lightgrey),
            ]
        )
    )
    elements.append(budget_table)

    if category_breakdown:
        elements.append(Spacer(1, 4 * mm))
        category_rows = [["카테고리", "금액"]] + [
            [item.category, f"{item.amount_krw:,}원"] for item in category_breakdown
        ]
        category_table = Table(category_rows, colWidths=[40 * mm, 60 * mm])
        category_table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), PDF_FONT_NAME),
                    ("FONTSIZE", (0, 0), (-1, -1), 10),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.lightgrey),
                ]
            )
        )
        elements.append(category_table)
        if any(item.category == LODGING_EXPENSE_CATEGORY for item in category_breakdown):
            elements.append(Spacer(1, 2 * mm))
            elements.append(Paragraph("* 숙박 지출은 위 예산 비교 대상에 포함되지 않아요.", meta_style))
    else:
        elements.append(Paragraph("기록된 지출이 없어요.", body_style))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        title=trip.title,
    )
    doc.build(elements)
    return buffer.getvalue()


def _resolve_accommodation_snapshot(
    destination: str, accommodation_id: str | None
) -> tuple[str | None, str | None]:
    """Looks up accommodation_id in destination's accommodation list and
    returns the (name, accommodation_type) snapshot to store - shared by
    TripService.create_trip and update_trip_accommodation so the lookup
    and 422 behavior can never drift between the two. accommodation_id=None
    short-circuits to (None, None), no lookup (destination need not even
    have accommodation data in that case)."""
    if accommodation_id is None:
        return None, None

    accommodations = load_city_accommodations(destination)
    accommodation = next((a for a in accommodations if a.id == accommodation_id), None)
    if accommodation is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"알 수 없는 숙소 id예요: {accommodation_id}",
        )
    return accommodation.name, accommodation.accommodation_type


class ResolvedStay(NamedTuple):
    stay_index: int
    start_night: int
    nights: int
    accommodation_id: str
    accommodation_name: str
    accommodation_type: str


def _validate_and_resolve_stays(
    *,
    destination: str,
    start_date: date,
    end_date: date,
    accommodation_id: str | None,
    stays: list[TripStayInput] | None,
) -> list[ResolvedStay] | None:
    """Structural validation for TripCreate.stays (#135), same "never
    re-scores, just checks the shape" spirit as the #133 rule_planner
    recalculate validators - raises HTTPException(422) on the first rule
    violated. Returns None (meaning "use the legacy accommodation_id path
    instead") when stays itself is None; the caller never needs to check
    which branch it's in beyond that.

    Reuses accommodation_split.allowed_partitions - the exact same
    middle-stay-min-2-nights/max-stay-count rule #133 already enforces for
    a generated itinerary, so a trip can never be saved with a split its
    own rule_planner wouldn't have produced in the first place.

    #140: a day trip (start_date == end_date, 0 nights) has no
    accommodation at all - checked before the `stays is None` early
    return below so it applies to *both* the legacy accommodation_id path
    and the stays path, not just the latter.
    """
    if (end_date - start_date).days == 0 and (accommodation_id is not None or stays is not None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="당일치기 여행에는 숙소를 지정할 수 없어요.",
        )
    if stays is None:
        return None
    if accommodation_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="accommodation_id와 stays를 동시에 보낼 수 없어요.",
        )
    if not stays:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="stays는 최소 1개 이상이어야 해요.")

    total_nights = (end_date - start_date).days
    if total_nights < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="숙박일수가 0 이하인 여행은 숙소를 나눠 저장할 수 없어요.",
        )

    requested_nights = tuple(stay.nights for stay in stays)
    if sum(requested_nights) != total_nights:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"stays의 박수 합({sum(requested_nights)})이 여행 기간({total_nights}박)과 달라요.",
        )
    if requested_nights not in allowed_partitions(total_nights):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"허용되지 않는 숙소 분할이에요: {list(requested_nights)}",
        )

    resolved: list[ResolvedStay] = []
    start_night = 1
    previous_accommodation_id: str | None = None
    for index, stay in enumerate(stays):
        if stay.accommodation_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{index}번째 stay에 accommodation_id가 없어요.",
            )
        if stay.accommodation_id == previous_accommodation_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"인접한 stay가 같은 숙소일 수 없어요: {stay.accommodation_id}",
            )
        name, accommodation_type = _resolve_accommodation_snapshot(destination, stay.accommodation_id)
        resolved.append(
            ResolvedStay(
                stay_index=index,
                start_night=start_night,
                nights=stay.nights,
                accommodation_id=stay.accommodation_id,
                accommodation_name=name or "",
                accommodation_type=accommodation_type or "",
            )
        )
        previous_accommodation_id = stay.accommodation_id
        start_night += stay.nights
    return resolved


class TripService:
    def create_trip(self, *, db: Session, request: TripCreate) -> Trip:
        # #135 - resolved_stays is None for every request that doesn't use
        # the new `stays` field (every trip saved before this feature, and
        # every single-accommodation save since) - that path creates no
        # TripStay rows at all, exactly as before. Only an explicit
        # `stays` list ever creates rows; a plain accommodation_id never
        # does, even when it would structurally be "just one stay" - this
        # keeps the overwhelmingly common single-accommodation save a
        # pure no-op for this feature, and lets TripResponse's read-time
        # synthesis (see schemas.py) be the ONE place that turns legacy
        # columns into a stays view, rather than maintaining two writers
        # for the same "one stay" shape.
        resolved_stays = _validate_and_resolve_stays(
            destination=request.destination,
            start_date=request.start_date,
            end_date=request.end_date,
            accommodation_id=request.accommodation_id,
            stays=request.stays,
        )

        if resolved_stays is not None:
            first = resolved_stays[0]
            accommodation_id = first.accommodation_id
            accommodation_name = first.accommodation_name
            accommodation_type = first.accommodation_type
        else:
            accommodation_id = request.accommodation_id
            accommodation_name, accommodation_type = _resolve_accommodation_snapshot(
                request.destination, request.accommodation_id
            )

        db_trip = Trip(
            title=request.title or f"{request.destination} 여행",
            destination=request.destination,
            start_date=request.start_date,
            end_date=request.end_date,
            budget=request.budget,
            travel_style=request.travel_style,
            companion_type=request.companion_type,
            accommodation_id=accommodation_id,
            accommodation_name=accommodation_name,
            accommodation_type=accommodation_type,
        )
        if resolved_stays is not None:
            db_trip.stays = [
                TripStay(
                    stay_index=stay.stay_index,
                    start_night=stay.start_night,
                    nights=stay.nights,
                    accommodation_id=stay.accommodation_id,
                    accommodation_name=stay.accommodation_name,
                    accommodation_type=stay.accommodation_type,
                )
                for stay in resolved_stays
            ]
        db.add(db_trip)
        db.commit()
        db.refresh(db_trip)
        return db_trip

    def list_trips(self, *, db: Session) -> list[Trip]:
        return db.query(Trip).order_by(Trip.id.desc()).all()

    def get_trip_or_404(self, *, db: Session, trip_id: int) -> Trip:
        trip = db.query(Trip).filter(Trip.id == trip_id).first()
        if trip is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trip not found")
        return trip

    def get_trip_detail(self, *, db: Session, trip_id: int) -> TripDetailResponse:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)
        response = _attach_itinerary_coordinates(TripDetailResponse.model_validate(trip))
        response = _attach_itinerary_images(response)
        return _attach_stay_coordinates(response)

    def get_shared_trip_detail(self, *, db: Session, token: str) -> TripDetailResponse:
        trip = self.get_trip_by_share_token(db=db, token=token)
        response = _attach_itinerary_coordinates(TripDetailResponse.model_validate(trip))
        response = _attach_itinerary_images(response)
        return _attach_stay_coordinates(response)

    def update_trip_favorite(
        self,
        *,
        db: Session,
        trip_id: int,
        payload: TripFavoriteUpdate,
    ) -> Trip:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        if payload.is_favorite and not trip.is_favorite:
            favorite_count = db.query(func.count(Trip.id)).filter(Trip.is_favorite.is_(True)).scalar() or 0
            if favorite_count >= 3:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="즐겨찾기 여행은 최대 3개까지 등록할 수 있어요.",
                )

        trip.is_favorite = payload.is_favorite
        db.commit()
        db.refresh(trip)
        return trip

    def list_accommodation_options(self, *, db: Session, trip_id: int) -> list[TripAccommodationOption]:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        # #140 - a day trip never has anywhere to stay, so there's nothing
        # to offer as a candidate either (and no destination accommodation
        # lookup needed at all).
        if trip.end_date == trip.start_date:
            return []

        accommodations = load_city_accommodations(trip.destination)
        options = [
            TripAccommodationOption(
                id=accommodation.id,
                name=accommodation.name,
                accommodation_type=accommodation.accommodation_type,
                area=accommodation.area,
                # Lodging prices vary too much by season to show a
                # trustworthy number (see rule_planner/services/
                # cost_estimate.py) - never surfaced here, even for the 27
                # accommodations with a confirmed average_price_krw.
                average_price_krw=None,
            )
            for accommodation in accommodations
        ]
        # (type, area, name) - fixed, deterministic order; no "distance
        # from reference point" or any other scoring, since this list has
        # no itinerary/reference point of its own to score against (see
        # accommodation_scoring.rank_accommodations for the ranking
        # generation itself uses, which this endpoint deliberately
        # doesn't reproduce).
        options.sort(key=lambda option: (option.accommodation_type, option.area, option.name))
        return options

    def update_trip_accommodation(
        self,
        *,
        db: Session,
        trip_id: int,
        payload: TripAccommodationUpdate,
    ) -> Trip:
        """#135: payload.stay_index (default 0) picks which stay changes.
        accommodation_id=None still means "clear everything" regardless of
        stay_index - a partial clear (one stay's accommodation unset,
        others kept) isn't supported, same as the pre-#135 contract this
        extends (a trip's accommodation was always all-or-nothing)."""
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        if payload.accommodation_id is None:
            for stay in list(trip.stays):
                db.delete(stay)
            trip.accommodation_id = None
            trip.accommodation_name = None
            trip.accommodation_type = None
            db.commit()
            db.refresh(trip)
            return trip

        # #140 - a day trip has no accommodation to set (clearing one
        # above is still a harmless no-op for a day trip, so only this
        # "set an id" branch needs the guard).
        if trip.end_date == trip.start_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="당일치기 여행에는 숙소를 지정할 수 없어요.",
            )

        accommodation_name, accommodation_type = _resolve_accommodation_snapshot(
            trip.destination, payload.accommodation_id
        )
        stay_index = payload.stay_index
        existing_stays = {stay.stay_index: stay for stay in trip.stays}

        if existing_stays:
            if stay_index not in existing_stays:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"존재하지 않는 stay_index예요: {stay_index}",
                )
            neighbor_accommodation_ids = {
                stay.accommodation_id
                for index, stay in existing_stays.items()
                if index in (stay_index - 1, stay_index + 1)
            }
            if payload.accommodation_id in neighbor_accommodation_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="인접한 stay와 같은 숙소로 바꿀 수 없어요.",
                )
            target = existing_stays[stay_index]
            target.accommodation_id = payload.accommodation_id
            target.accommodation_name = accommodation_name or ""
            target.accommodation_type = accommodation_type or ""
        else:
            # 레거시(또는 단일 accommodation_id로 저장된) 여행 - 합성되는
            # stay는 언제나 하나(stay_index=0)뿐이다.
            if stay_index != 0:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"존재하지 않는 stay_index예요: {stay_index}",
                )
            total_nights = max((trip.end_date - trip.start_date).days, 1)
            db.add(
                TripStay(
                    trip_id=trip.id,
                    stay_index=0,
                    start_night=1,
                    nights=total_nights,
                    accommodation_id=payload.accommodation_id,
                    accommodation_name=accommodation_name or "",
                    accommodation_type=accommodation_type or "",
                )
            )

        if stay_index == 0:
            trip.accommodation_id = payload.accommodation_id
            trip.accommodation_name = accommodation_name
            trip.accommodation_type = accommodation_type

        db.commit()
        db.refresh(trip)
        return trip

    def create_share_link(
        self,
        *,
        db: Session,
        trip_id: int,
        payload: ShareLinkCreateRequest,
    ) -> ShareLinkResponse:
        """Issues (or re-issues) this trip's single share link. Read-only
        only for this MVP - there's no permission column, every link
        grants read-only access. Overwriting share_token in place is what
        makes the previous link stop working: it's no longer stored
        anywhere, so a lookup by the old value simply finds no row."""
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        token = secrets.token_urlsafe(SHARE_TOKEN_BYTES)
        expires_at = _compute_share_expires_at(payload.expires_in)

        trip.share_token = token
        trip.share_expires_at = expires_at
        db.commit()
        db.refresh(trip)

        return ShareLinkResponse(
            share_url=f"{settings.frontend_base_url}/share/{token}",
            token=token,
            expires_at=expires_at,
        )

    def get_trip_by_share_token(self, *, db: Session, token: str) -> Trip:
        trip = db.query(Trip).filter(Trip.share_token == token).first()
        if trip is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="공유 링크를 찾을 수 없어요.")
        if _is_share_link_expired(trip.share_expires_at):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="링크가 만료됐어요.")
        return trip

    def update_trip_retrospective(
        self,
        *,
        db: Session,
        trip_id: int,
        payload: TripRetrospectiveUpdate,
    ) -> Trip:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)
        trip.satisfaction_rating = payload.satisfaction_rating
        trip.retrospective_note = payload.retrospective_note
        db.commit()
        db.refresh(trip)
        return trip

    def _expense_totals(self, *, db: Session, trip_id: int) -> tuple[int, int]:
        """(non-lodging total, lodging total) - see LODGING_EXPENSE_CATEGORY.
        Every budget comparison uses only the first number; the second is
        reported separately, never added back into it."""
        non_lodging_total = (
            db.query(func.coalesce(func.sum(Expense.amount_krw), 0))
            .filter(Expense.trip_id == trip_id, Expense.category != LODGING_EXPENSE_CATEGORY)
            .scalar()
            or 0
        )
        lodging_total = (
            db.query(func.coalesce(func.sum(Expense.amount_krw), 0))
            .filter(Expense.trip_id == trip_id, Expense.category == LODGING_EXPENSE_CATEGORY)
            .scalar()
            or 0
        )
        return non_lodging_total, lodging_total

    def create_expense(self, *, db: Session, trip_id: int, payload: ExpenseCreate) -> ExpenseCreateResponse:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        db_expense = Expense(
            trip_id=trip_id,
            category=payload.category,
            amount_krw=payload.amount,
            currency=payload.currency,
            note=payload.note,
            spent_at=payload.spent_at,
        )
        db.add(db_expense)
        db.commit()
        db.refresh(db_expense)

        total_spent, lodging_spent = self._expense_totals(db=db, trip_id=trip_id)
        remaining_budget = trip.budget - total_spent
        budget_usage_pct = round((total_spent / trip.budget) * 100, 1) if trip.budget else 0.0

        return ExpenseCreateResponse(
            expense_id=db_expense.id,
            category=db_expense.category,
            amount_krw=db_expense.amount_krw,
            remaining_budget=remaining_budget,
            budget_usage_pct=budget_usage_pct,
            lodging_spent=lodging_spent,
        )

    def list_expenses(self, *, db: Session, trip_id: int) -> ExpenseListData:
        self.get_trip_or_404(db=db, trip_id=trip_id)
        expenses = db.query(Expense).filter(Expense.trip_id == trip_id).order_by(Expense.id.desc()).all()
        return ExpenseListData(
            expenses=[
                ExpenseItem(expense_id=e.id, category=e.category, amount_krw=e.amount_krw, note=e.note)
                for e in expenses
            ]
        )

    def get_expense_summary(self, *, db: Session, trip_id: int) -> ExpenseSummaryData:
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)
        total_spent, lodging_spent = self._expense_totals(db=db, trip_id=trip_id)
        remaining = trip.budget - total_spent
        usage_pct = round((total_spent / trip.budget) * 100, 1) if trip.budget else 0.0

        return ExpenseSummaryData(
            total_budget=trip.budget,
            total_spent=total_spent,
            remaining=remaining,
            usage_pct=usage_pct,
            is_over_budget=total_spent > trip.budget,
            lodging_spent=lodging_spent,
        )

    def get_trip_report(self, *, db: Session, trip_id: int) -> TripReportResponse:
        """F14 retrospective report. Deliberately no LLM call - see
        _build_report_insights()."""
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        if trip.end_date >= date.today():
            return TripReportResponse(ready=False, message="여행이 아직 종료되지 않았어요.")

        expenses = db.query(Expense).filter(Expense.trip_id == trip_id).all()
        total_spent = sum(e.amount_krw for e in expenses if e.category != LODGING_EXPENSE_CATEGORY)
        lodging_spent = sum(e.amount_krw for e in expenses if e.category == LODGING_EXPENSE_CATEGORY)
        category_breakdown = _compute_category_breakdown(expenses)

        budget_diff_pct = round(((total_spent - trip.budget) / trip.budget) * 100, 1) if trip.budget else None

        # Item count, not a real "visited" check-in concept - see this
        # method's docstring on TripReportResponse.visited_count.
        itinerary_items = db.query(ItineraryItem).filter(ItineraryItem.trip_id == trip_id).all()
        visited_count = len(itinerary_items)

        distance_km, matched_place_count, total_place_count = _compute_trip_distance(
            itinerary_items, trip.destination
        )

        insights = _build_report_insights(
            budget=trip.budget,
            total_spent=total_spent,
            visited_count=visited_count,
            distance_km=distance_km,
            category_breakdown=category_breakdown,
        )

        return TripReportResponse(
            ready=True,
            total_spent=total_spent,
            lodging_spent=lodging_spent,
            budget=trip.budget,
            budget_diff_pct=budget_diff_pct,
            category_breakdown=category_breakdown,
            visited_count=visited_count,
            distance_km=distance_km,
            matched_place_count=matched_place_count,
            total_place_count=total_place_count,
            insights=insights,
            satisfaction_rating=trip.satisfaction_rating,
            retrospective_note=trip.retrospective_note,
        )

    def generate_trip_pdf(self, *, db: Session, trip_id: int) -> bytes:
        """A4 itinerary + budget PDF, built from whatever's actually saved
        right now - unlike get_trip_report(), this isn't gated on the trip
        having ended, since a printable plan is just as useful beforehand."""
        trip = self.get_trip_or_404(db=db, trip_id=trip_id)

        expenses = db.query(Expense).filter(Expense.trip_id == trip_id).all()
        total_spent = sum(e.amount_krw for e in expenses if e.category != LODGING_EXPENSE_CATEGORY)
        lodging_spent = sum(e.amount_krw for e in expenses if e.category == LODGING_EXPENSE_CATEGORY)
        category_breakdown = _compute_category_breakdown(expenses)

        itinerary_items = (
            db.query(ItineraryItem)
            .filter(ItineraryItem.trip_id == trip_id)
            .order_by(ItineraryItem.day_number.asc(), ItineraryItem.id.asc())
            .all()
        )

        return _build_trip_pdf_bytes(
            trip=trip,
            itinerary_items=itinerary_items,
            total_spent=total_spent,
            lodging_spent=lodging_spent,
            category_breakdown=category_breakdown,
        )


trip_service = TripService()
