"""
Centralized, deterministic, idempotent rolling showtime scheduler for CineBook.

Generates and maintains persistent Showtime records for today and the next
7 days in Asia/Kolkata (IST) across active theatres and screens without
randomness, per-session drift, overlaps, or duplicate records.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import OperationalError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import CHANGEOVER_MINUTES, IST, Movie, Screen, Showtime, Theatre

logger = logging.getLogger(__name__)

ROLLING_DAYS_AHEAD = 7
ROLLING_KEY_PREFIX = "cinebook-roll-v1-"

# 225-minute gaps accommodate films up to 205 min + 20 min changeover.
SCREEN_TIME_PATTERNS: tuple[tuple[time, ...], ...] = (
    (time(9, 30), time(13, 15), time(17, 0), time(20, 45)),
    (time(10, 0), time(13, 45), time(17, 30), time(21, 15)),
    (time(10, 30), time(14, 15), time(18, 0), time(21, 45)),
    (time(11, 0), time(14, 45), time(18, 30), time(22, 15)),
)

# Matches seed_movies' 210-minute slot grid so single free gaps on pre-seeded
# screens can still be filled cleanly without overlaps.
FALLBACK_SLOTS: tuple[time, ...] = (
    time(10, 0),
    time(13, 30),
    time(17, 0),
    time(20, 30),
)

DEFAULT_TICKET_PRICE = Decimal("100.00")
DEFAULT_GROUND_PRICE = Decimal("100.00")
DEFAULT_MIDDLE_PRICE = Decimal("150.00")
DEFAULT_UPPER_PRICE = Decimal("250.00")

HEADROOM_SLOTS_PER_CITY_DAY = 4


def get_ist_now(now: datetime | None = None) -> datetime:
    """Return the current or provided timestamp localized to Asia/Kolkata."""
    current = now if now is not None else timezone.now()
    if timezone.is_naive(current):
        current = timezone.make_aware(current, IST)
    return current.astimezone(IST)


def get_schedule_window(
    now: datetime | None = None,
    days_ahead: int = ROLLING_DAYS_AHEAD,
) -> list:
    """Return [today_ist, ..., today_ist + days_ahead] inclusive."""
    today_ist = get_ist_now(now).date()
    return [today_ist + timedelta(days=offset) for offset in range(days_ahead + 1)]


def intervals_overlap(
    start_a: datetime,
    end_a: datetime,
    start_b: datetime,
    end_b: datetime,
) -> bool:
    return start_a < end_b and start_b < end_a


def _slots_for_screen_date(screen_index: int, target_date) -> tuple[time, ...]:
    pattern_idx = (screen_index + target_date.toordinal()) % len(SCREEN_TIME_PATTERNS)
    return SCREEN_TIME_PATTERNS[pattern_idx]


def _future_slots_for_screen_date(
    screen_index: int,
    target_date,
    now_ist: datetime,
) -> list[time]:
    slots = _slots_for_screen_date(screen_index, target_date)
    if target_date > now_ist.date():
        return list(slots)
    return [
        slot
        for slot in slots
        if datetime.combine(target_date, slot, tzinfo=IST) > now_ist
    ]


def _deterministic_offset(*parts: object, modulo: int) -> int:
    if modulo <= 0:
        return 0
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") % modulo


def _time_band(show_time: time) -> str:
    if show_time < time(12, 0):
        return "morning"
    if show_time < time(17, 0):
        return "afternoon"
    return "evening"


def _rolling_seed_key(screen_id: int, target_date, slot_time: time) -> str:
    return f"{ROLLING_KEY_PREFIX}{screen_id}-{target_date:%Y%m%d}-{slot_time:%H%M}"


def _default_format_for_screen(screen: Screen) -> str:
    if screen.screen_type == Screen.ScreenType.IMAX:
        return "IMAX"
    return "2D"


def _active_cities(city: str | None = None) -> list[str]:
    if city:
        return [city]
    return list(
        Theatre.objects.filter(is_active=True, screens__is_active=True)
        .order_by("city")
        .values_list("city", flat=True)
        .distinct()
    )


def _active_screens_for_city(city: str) -> list[Screen]:
    return list(
        Screen.objects.filter(
            is_active=True,
            theatre__is_active=True,
            theatre__city=city,
        )
        .select_related("theatre")
        .order_by("theatre__name", "name", "pk")
    )


def _eligible_movies(
    movies=None,
    include_all_statuses: bool = False,
) -> list[Movie]:
    if movies is not None:
        return sorted(movies, key=lambda m: m.pk)
    qs = Movie.objects.all() if include_all_statuses else Movie.objects.filter(
        status=Movie.Status.NOW_SHOWING
    )
    return list(qs.order_by("pk"))


def _coverage_query(city: str, movie_ids: list[int], window_dates: list):
    """Showtimes that count as covering a (movie, date) slot in a city.

    Includes:
    - active, open showtimes on active screens/theatres, AND
    - rolling showtimes on active screens/theatres even if deactivated by an
      admin, so intentionally hidden shows are not automatically recreated.
    """
    return Showtime.objects.filter(
        movie_id__in=movie_ids,
        show_date__range=(window_dates[0], window_dates[-1]),
        screen__is_active=True,
        screen__theatre__is_active=True,
        screen__theatre__city=city,
    ).filter(
        Q(is_active=True, booking_open=True)
        | Q(demo_seed_key__startswith=ROLLING_KEY_PREFIX)
    )


def needs_maintenance(
    city: str | None = None,
    now: datetime | None = None,
    days_ahead: int = ROLLING_DAYS_AHEAD,
) -> bool:
    """Fast read-only check for whether any active movie lacks rolling coverage."""
    now_ist = get_ist_now(now)
    movie_ids = list(
        Movie.objects.filter(status=Movie.Status.NOW_SHOWING)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if not movie_ids:
        return False

    window_dates = get_schedule_window(now_ist, days_ahead)
    cities = _active_cities(city)
    if not cities:
        return False

    for target_city in cities:
        screens = _active_screens_for_city(target_city)
        if not screens:
            continue

        eligible_dates = [
            target_date
            for target_date in window_dates
            if any(
                _future_slots_for_screen_date(idx, target_date, now_ist)
                for idx in range(len(screens))
            )
        ]
        if not eligible_dates:
            continue

        covered_pairs = set(
            _coverage_query(target_city, movie_ids, eligible_dates).values_list(
                "movie_id", "show_date"
            )
        )
        screen_ids = [s.pk for s in screens]
        existing_per_date = {}
        for show_date in (
            Showtime.objects.filter(
                screen_id__in=screen_ids,
                show_date__range=(eligible_dates[0], eligible_dates[-1]),
            ).values_list("show_date", flat=True)
        ):
            existing_per_date[show_date] = existing_per_date.get(show_date, 0) + 1

        for target_date in eligible_dates:
            date_slot_capacity = sum(
                len(_future_slots_for_screen_date(idx, target_date, now_ist))
                for idx in range(len(screens))
            )
            if existing_per_date.get(target_date, 0) >= date_slot_capacity:
                continue
            for movie_id in movie_ids:
                if (movie_id, target_date) not in covered_pairs:
                    return True

    return False


def _plan_city_showtimes(
    city: str,
    movies: list[Movie],
    screens: list[Screen],
    window_dates: list,
    now_ist: datetime,
) -> tuple[list[Showtime], int]:
    if not movies or not screens or not window_dates:
        return [], 0

    screen_ids = [s.pk for s in screens]
    range_start = window_dates[0] - timedelta(days=1)
    range_end = window_dates[-1] + timedelta(days=1)

    existing_shows = list(
        Showtime.objects.filter(
            screen_id__in=screen_ids,
            show_date__range=(range_start, range_end),
        ).select_related("movie", "screen")
    )

    occupied_by_screen: dict[int, list[tuple[datetime, datetime]]] = {
        s.pk: [] for s in screens
    }
    used_start_keys: set[tuple[int, object, time]] = set()
    used_seed_keys: set[str] = set()
    movie_date_count: dict[tuple[int, object], int] = {}
    movie_date_theatres: dict[tuple[int, object], set[int]] = {}
    movie_date_bands: dict[tuple[int, object], set[str]] = {}
    date_show_count: dict[object, int] = {d: 0 for d in window_dates}

    for show in existing_shows:
        start_naive = datetime.combine(show.show_date, show.show_time)
        end_naive = start_naive + timedelta(
            minutes=show.movie.duration + CHANGEOVER_MINUTES
        )
        occupied_by_screen.setdefault(show.screen_id, []).append(
            (start_naive, end_naive)
        )
        used_start_keys.add((show.screen_id, show.show_date, show.show_time))
        if show.demo_seed_key:
            used_seed_keys.add(show.demo_seed_key)

        if show.show_date in date_show_count:
            date_show_count[show.show_date] += 1
            counts_as_coverage = (
                (show.is_active and show.booking_open)
                or (
                    show.demo_seed_key is not None
                    and show.demo_seed_key.startswith(ROLLING_KEY_PREFIX)
                )
            )
            if counts_as_coverage:
                pair = (show.movie_id, show.show_date)
                movie_date_count[pair] = movie_date_count.get(pair, 0) + 1
                movie_date_theatres.setdefault(pair, set()).add(
                    show.screen.theatre_id
                )
                movie_date_bands.setdefault(pair, set()).add(
                    _time_band(show.show_time)
                )

    new_showtimes: list[Showtime] = []
    skipped_conflicts = 0
    num_screens = len(screens)
    active_theatre_count = len({s.theatre_id for s in screens})
    secondary_target = min(2, max(1, active_theatre_count))

    def try_schedule(
        movie: Movie,
        target_date,
        prefer_new_theatre: bool,
        prefer_new_band: bool,
    ) -> bool:
        nonlocal skipped_conflicts
        pair = (movie.pk, target_date)
        existing_theatres = movie_date_theatres.get(pair, set())
        existing_bands = movie_date_bands.get(pair, set())

        start_screen_idx = _deterministic_offset(
            city, target_date.isoformat(), movie.pk, "screen", modulo=num_screens
        )
        candidate_slots: list[tuple[int, int, Screen, time]] = []
        for offset in range(num_screens):
            s_idx = (start_screen_idx + offset) % num_screens
            screen = screens[s_idx]
            slots = _future_slots_for_screen_date(s_idx, target_date, now_ist)
            if not slots:
                continue
            start_slot_idx = _deterministic_offset(
                city, target_date.isoformat(), movie.pk, screen.pk, modulo=len(slots)
            )
            for slot_off in range(len(slots)):
                slot_time = slots[(start_slot_idx + slot_off) % len(slots)]
                if (screen.pk, target_date, slot_time) in used_start_keys:
                    continue
                seed_key = _rolling_seed_key(screen.pk, target_date, slot_time)
                if seed_key in used_seed_keys:
                    continue

                theatre_penalty = (
                    1
                    if prefer_new_theatre and screen.theatre_id in existing_theatres
                    else 0
                )
                band_penalty = (
                    1
                    if prefer_new_band and _time_band(slot_time) in existing_bands
                    else 0
                )
                # Prefer different theatre first, then different time-of-day band.
                priority = theatre_penalty * 2 + band_penalty
                candidate_slots.append((priority, len(candidate_slots), screen, slot_time))

            primary_set = set(slots)
            for fb_slot in FALLBACK_SLOTS:
                if fb_slot in primary_set:
                    continue
                if (
                    target_date == now_ist.date()
                    and datetime.combine(target_date, fb_slot, tzinfo=IST) <= now_ist
                ):
                    continue
                if (screen.pk, target_date, fb_slot) in used_start_keys:
                    continue
                seed_key = _rolling_seed_key(screen.pk, target_date, fb_slot)
                if seed_key in used_seed_keys:
                    continue
                theatre_penalty = (
                    1
                    if prefer_new_theatre and screen.theatre_id in existing_theatres
                    else 0
                )
                band_penalty = (
                    1
                    if prefer_new_band and _time_band(fb_slot) in existing_bands
                    else 0
                )
                priority = 4 + theatre_penalty * 2 + band_penalty
                candidate_slots.append((priority, len(candidate_slots), screen, fb_slot))

        candidate_slots.sort(key=lambda item: (item[0], item[1]))
        saw_overlap = False

        for _, _, screen, slot_time in candidate_slots:
            start_naive = datetime.combine(target_date, slot_time)
            end_naive = start_naive + timedelta(
                minutes=movie.duration + CHANGEOVER_MINUTES
            )
            occupied = occupied_by_screen[screen.pk]
            if any(
                intervals_overlap(start_naive, end_naive, occ_start, occ_end)
                for occ_start, occ_end in occupied
            ):
                saw_overlap = True
                continue

            seed_key = _rolling_seed_key(screen.pk, target_date, slot_time)
            occupied.append((start_naive, end_naive))
            used_start_keys.add((screen.pk, target_date, slot_time))
            used_seed_keys.add(seed_key)
            movie_date_count[pair] = movie_date_count.get(pair, 0) + 1
            movie_date_theatres.setdefault(pair, set()).add(screen.theatre_id)
            movie_date_bands.setdefault(pair, set()).add(_time_band(slot_time))
            date_show_count[target_date] += 1

            new_showtimes.append(
                Showtime(
                    movie=movie,
                    screen=screen,
                    show_date=target_date,
                    show_time=slot_time,
                    ticket_price=DEFAULT_TICKET_PRICE,
                    ground_ticket_price=DEFAULT_GROUND_PRICE,
                    middle_ticket_price=DEFAULT_MIDDLE_PRICE,
                    upper_ticket_price=DEFAULT_UPPER_PRICE,
                    language=movie.language,
                    format=_default_format_for_screen(screen),
                    demo_seed_key=seed_key,
                    is_active=True,
                    booking_open=True,
                )
            )
            return True

        if saw_overlap:
            skipped_conflicts += 1
        return False

    for target_date in window_dates:
        # Rotate movie order deterministically by date ordinal so tight-capacity
        # cities distribute slots fairly instead of starving higher-pk movies.
        day_shift = target_date.toordinal() % len(movies)
        ordered_movies = movies[day_shift:] + movies[:day_shift]

        # Pass 1: Guarantee at least one show per eligible movie on target_date.
        for movie in ordered_movies:
            pair = (movie.pk, target_date)
            if movie_date_count.get(pair, 0) >= 1:
                continue
            try_schedule(
                movie,
                target_date,
                prefer_new_theatre=True,
                prefer_new_band=True,
            )

        # Pass 2: Add a second daily showtime across theatres/time bands while
        # preserving headroom for newly added Admin movies.
        daily_capacity = sum(
            len(_future_slots_for_screen_date(idx, target_date, now_ist))
            for idx in range(num_screens)
        )
        reserve = min(HEADROOM_SLOTS_PER_CITY_DAY, max(0, daily_capacity // 5))
        soft_cap = max(0, daily_capacity - reserve)

        if secondary_target >= 2 and date_show_count[target_date] < soft_cap:
            for movie in ordered_movies:
                if date_show_count[target_date] >= soft_cap:
                    break
                pair = (movie.pk, target_date)
                if movie_date_count.get(pair, 0) >= secondary_target:
                    continue
                try_schedule(
                    movie,
                    target_date,
                    prefer_new_theatre=True,
                    prefer_new_band=True,
                )

    return new_showtimes, skipped_conflicts


def maintain_schedule(
    city: str | None = None,
    movies=None,
    now: datetime | None = None,
    days_ahead: int = ROLLING_DAYS_AHEAD,
    include_all_statuses: bool = False,
    dry_run: bool = False,
) -> dict:
    """Create missing deterministic rolling showtimes for today + days_ahead (IST).

    Never modifies or deletes existing movies, theatres, screens, showtimes, or
    bookings. Safe to call repeatedly.
    """
    now_ist = get_ist_now(now)
    window_dates = get_schedule_window(now_ist, days_ahead)
    eligible_movies = _eligible_movies(
        movies=movies,
        include_all_statuses=include_all_statuses,
    )
    cities = _active_cities(city)

    total_created = 0
    total_skipped = 0
    city_results: dict[str, int] = {}

    if eligible_movies and cities:
        for target_city in cities:
            screens = _active_screens_for_city(target_city)
            if not screens:
                city_results[target_city] = 0
                continue

            new_showtimes, skipped = _plan_city_showtimes(
                city=target_city,
                movies=eligible_movies,
                screens=screens,
                window_dates=window_dates,
                now_ist=now_ist,
            )
            total_skipped += skipped
            created_here = len(new_showtimes)

            if new_showtimes and not dry_run:
                with transaction.atomic():
                    Showtime.objects.bulk_create(
                        new_showtimes,
                        batch_size=500,
                        ignore_conflicts=True,
                    )
                created_here = Showtime.objects.filter(
                    demo_seed_key__in=[s.demo_seed_key for s in new_showtimes]
                ).count()

            city_results[target_city] = created_here
            total_created += created_here

    return {
        "today": now_ist.date(),
        "window_start": window_dates[0],
        "window_end": window_dates[-1],
        "cities_checked": len(cities),
        "movies_eligible": len(eligible_movies),
        "created": total_created,
        "skipped_conflicts": total_skipped,
        "by_city": city_results,
        "dry_run": dry_run,
    }


def ensure_rolling_schedule(
    city: str | None = None,
    now: datetime | None = None,
    days_ahead: int = ROLLING_DAYS_AHEAD,
) -> bool:
    """Safely trigger rolling schedule replenishment only when needed.

    Returns True if maintenance ran, False if the schedule was already current
    or a transient SQLite lock occurred during a concurrent request.
    """
    if not needs_maintenance(city=city, now=now, days_ahead=days_ahead):
        return False

    try:
        maintain_schedule(city=city, now=now, days_ahead=days_ahead)
        return True
    except OperationalError as exc:
        logger.warning(
            "Skipped automatic schedule maintenance due to transient DB lock: %s",
            exc,
        )
        return False
