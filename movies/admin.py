
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as DefaultUserAdmin
from django.db.models import Q

from .models import (
    Movie,
    MoviePerson,
    MovieReview,
    Screen,
    SeatBooking,
    SeatReservation,
    Showtime,
    Theatre,
)
from .scheduling import ensure_rolling_schedule, maintain_schedule

User = get_user_model()
try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass


@admin.register(User)
class CustomUserAdmin(DefaultUserAdmin):
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "is_active",
        "is_staff",
        "date_joined",
    )
    list_filter = ("is_active", "is_staff", "is_superuser", "date_joined")
    search_fields = ("username", "email", "first_name", "last_name")
    ordering = ("-date_joined",)


class MoviePersonInline(admin.TabularInline):
    model = MoviePerson
    extra = 0


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    inlines = (MoviePersonInline,)
    list_display = (
        "title",
        "genre",
        "language",
        "release_date",
        "catalogue_rating",
        "catalogue_rating_source",
        "status",
        "is_featured",
        "is_recommended",
        "ranking",
    )
    search_fields = ("title", "genre", "language", "catalogue_rating_source")
    list_filter = ("genre", "language", "status", "is_featured", "is_recommended")
    ordering = ("-is_featured", "-ranking", "title")
    actions = ("schedule_selected_movies",)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.status == Movie.Status.NOW_SHOWING:
            result = maintain_schedule(movies=[obj])
            if result["created"]:
                self.message_user(
                    request,
                    f"Scheduled {result['created']} rolling showtime(s) for "
                    f"'{obj.title}' ({result['window_start']} to {result['window_end']} IST).",
                    level=messages.INFO,
                )

    @admin.action(description="Maintain rolling schedule (today + 7 days IST)")
    def schedule_selected_movies(self, request, queryset):
        eligible = list(queryset.filter(status=Movie.Status.NOW_SHOWING))
        if not eligible:
            self.message_user(
                request,
                "No selected movies have status 'Now showing'.",
                level=messages.WARNING,
            )
            return
        result = maintain_schedule(movies=eligible)
        self.message_user(
            request,
            f"Rolling schedule updated ({result['window_start']} to {result['window_end']} IST): "
            f"{result['created']} showtime(s) added across {result['cities_checked']} city/cities.",
            level=messages.SUCCESS,
        )


@admin.register(MoviePerson)
class MoviePersonAdmin(admin.ModelAdmin):
    list_display = ("name", "role", "character_name", "movie", "display_order")
    list_filter = ("role", "movie__genre")
    search_fields = ("name", "character_name", "movie__title")


@admin.register(Theatre)
class TheatreAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "city",
        "cinema_type",
        "seat_layout_style",
        "is_active",
        "is_demo",
    )
    search_fields = ("name", "city", "address")
    list_filter = ("city", "cinema_type", "is_active", "is_demo")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.is_active:
            ensure_rolling_schedule(city=obj.city)


@admin.register(Screen)
class ScreenAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "theatre",
        "screen_type",
        "seat_capacity",
        "is_active",
    )
    search_fields = ("name", "theatre__name", "theatre__city")
    list_filter = ("screen_type", "is_active", "theatre__city", "theatre")
    readonly_fields = ("seat_capacity",)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.is_active and obj.theatre.is_active:
            ensure_rolling_schedule(city=obj.theatre.city)


@admin.register(Showtime)
class ShowtimeAdmin(admin.ModelAdmin):
    list_display = (
        "movie",
        "theatre_name",
        "screen_name",
        "city",
        "show_date",
        "show_time",
        "ticket_price",
        "ground_ticket_price",
        "middle_ticket_price",
        "upper_ticket_price",
        "format",
        "language",
        "subtitle_languages",
        "booking_open",
        "is_active",
    )
    list_filter = (
        "show_date",
        "screen__theatre__city",
        "screen__theatre",
        "movie",
        "format",
        "booking_open",
        "is_active",
    )
    search_fields = (
        "movie__title",
        "screen__name",
        "screen__theatre__name",
        "screen__theatre__city",
        "demo_seed_key",
    )
    date_hierarchy = "show_date"
    ordering = ("-show_date", "show_time", "screen__theatre__name", "screen__name")
    actions = (
        "activate_showtimes",
        "deactivate_showtimes",
        "open_booking",
        "close_booking",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "movie",
            "screen__theatre",
        )

    @admin.display(description="Theatre", ordering="screen__theatre__name")
    def theatre_name(self, obj):
        return obj.screen.theatre.name

    @admin.display(description="Screen", ordering="screen__name")
    def screen_name(self, obj):
        return obj.screen.name

    @admin.action(description="Activate selected showtimes")
    def activate_showtimes(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"Activated {updated} showtime(s).")

    @admin.action(description="Deactivate selected showtimes (preserves booking history)")
    def deactivate_showtimes(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {updated} showtime(s).")

    @admin.action(description="Open booking for selected showtimes")
    def open_booking(self, request, queryset):
        updated = queryset.update(booking_open=True)
        self.message_user(request, f"Opened booking for {updated} showtime(s).")

    @admin.action(description="Close booking for selected showtimes")
    def close_booking(self, request, queryset):
        updated = queryset.update(booking_open=False)
        self.message_user(request, f"Closed booking for {updated} showtime(s).")

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.bookings.exists():
            return False
        return super().has_delete_permission(request, obj=obj)


@admin.register(SeatBooking)
class SeatBookingAdmin(admin.ModelAdmin):
    list_display = (
        "booking_reference",
        "customer_name",
        "customer_email",
        "user_account",
        "movie_title",
        "theatre_name",
        "screen_name",
        "show_date",
        "show_time",
        "seats_display",
        "status",
        "total_paid",
        "booked_at",
    )
    list_filter = (
        "status",
        "booked_at",
        "showtime__show_date",
        "showtime__movie",
        "showtime__screen__theatre__city",
        "showtime__screen__theatre",
        "showtime__screen",
        "confirmation_email_sent",
    )
    search_fields = (
        "confirmation_token",
        "customer_name",
        "customer_email",
        "customer_phone",
        "user__username",
        "user__email",
        "showtime__movie__title",
        "showtime__screen__theatre__name",
        "showtime__screen__name",
    )
    date_hierarchy = "booked_at"
    ordering = ("-booked_at",)
    readonly_fields = (
        "booking_reference",
        "status",
        "user",
        "showtime",
        "movie_title",
        "theatre_name",
        "screen_name",
        "show_date",
        "show_time",
        "customer_name",
        "customer_email",
        "customer_phone",
        "selected_seats",
        "seats_display",
        "total_paid",
        "confirmation_token",
        "verification_token",
        "confirmation_email_sent",
        "booked_at",
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "user",
                "showtime__movie",
                "showtime__screen__theatre",
            )
        )

    def get_search_results(self, request, queryset, search_term):
        queryset, use_distinct = super().get_search_results(
            request, queryset, search_term
        )
        normalized = search_term.strip().upper()
        if normalized.startswith("CB-"):
            token_prefix = normalized.removeprefix("CB-").lower()
            if token_prefix:
                queryset |= self.get_queryset(request).filter(
                    Q(confirmation_token__istartswith=token_prefix)
                )
        return queryset, use_distinct

    @admin.display(description="User", ordering="user__username")
    def user_account(self, obj):
        return obj.user.username if obj.user else "Guest"

    @admin.display(description="Movie", ordering="showtime__movie__title")
    def movie_title(self, obj):
        return obj.showtime.movie.title

    @admin.display(description="Theatre", ordering="showtime__screen__theatre__name")
    def theatre_name(self, obj):
        return f"{obj.showtime.screen.theatre.name} ({obj.showtime.screen.theatre.city})"

    @admin.display(description="Screen", ordering="showtime__screen__name")
    def screen_name(self, obj):
        return obj.showtime.screen.name

    @admin.display(description="Show date", ordering="showtime__show_date")
    def show_date(self, obj):
        return obj.showtime.show_date

    @admin.display(description="Show time", ordering="showtime__show_time")
    def show_time(self, obj):
        return obj.showtime.show_time.strftime("%H:%M")

    @admin.display(description="Seats")
    def seats_display(self, obj):
        if isinstance(obj.selected_seats, list):
            return ", ".join(obj.selected_seats)
        return str(obj.selected_seats)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SeatReservation)
class SeatReservationAdmin(admin.ModelAdmin):
    list_display = (
        "seat_number",
        "showtime",
        "movie_title",
        "theatre_and_screen",
        "customer_name",
        "booking_ref",
        "booking_status",
        "booked_at",
    )
    list_filter = (
        "booking__status",
        "showtime__show_date",
        "showtime__screen__theatre__city",
        "showtime__screen__theatre",
        "showtime__screen",
        "showtime__movie",
    )
    search_fields = (
        "seat_number",
        "booking__customer_name",
        "booking__customer_email",
        "booking__confirmation_token",
        "showtime__movie__title",
        "showtime__screen__theatre__name",
    )
    ordering = ("-booking__booked_at", "seat_number")
    readonly_fields = ("booking", "showtime", "seat_number")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "booking",
                "showtime__movie",
                "showtime__screen__theatre",
            )
        )

    @admin.display(description="Movie", ordering="showtime__movie__title")
    def movie_title(self, obj):
        return obj.showtime.movie.title

    @admin.display(description="Venue & Screen", ordering="showtime__screen__theatre__name")
    def theatre_and_screen(self, obj):
        return f"{obj.showtime.screen.theatre.name} - {obj.showtime.screen.name}"

    @admin.display(description="Customer", ordering="booking__customer_name")
    def customer_name(self, obj):
        return obj.booking.customer_name

    @admin.display(description="Booking Ref")
    def booking_ref(self, obj):
        return obj.booking.booking_reference

    @admin.display(description="Status", ordering="booking__status")
    def booking_status(self, obj):
        return obj.booking.get_status_display()

    @admin.display(description="Booked at", ordering="booking__booked_at")
    def booked_at(self, obj):
        return obj.booking.booked_at

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MovieReview)
class MovieReviewAdmin(admin.ModelAdmin):
    list_display = ("movie", "reviewer_name", "rating", "created_at")
    list_filter = ("rating", "created_at")
    search_fields = ("movie__title", "reviewer_name")

