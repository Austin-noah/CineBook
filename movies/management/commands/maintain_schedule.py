from django.core.management.base import BaseCommand

from movies.scheduling import ROLLING_DAYS_AHEAD, maintain_schedule


class Command(BaseCommand):
    help = (
        "Idempotently generate and maintain CineBook's centralized rolling "
        "showtime schedule (today + next 7 days in Asia/Kolkata IST) without "
        "modifying or deleting existing showtimes or bookings."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=ROLLING_DAYS_AHEAD,
            help=(
                "Number of days ahead of today (IST) to maintain "
                f"(default: {ROLLING_DAYS_AHEAD}, covering today + 7 days)."
            ),
        )
        parser.add_argument(
            "--city",
            type=str,
            default=None,
            help="Optionally restrict schedule maintenance to a single city.",
        )
        parser.add_argument(
            "--include-all-statuses",
            action="store_true",
            help=(
                "Include upcoming and catalogue movies in addition to "
                "'now_showing' movies."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report how many showtimes would be added without writing to DB.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        if days < 0:
            self.stderr.write(self.style.ERROR("--days must be 0 or greater."))
            return

        result = maintain_schedule(
            city=options["city"],
            days_ahead=days,
            include_all_statuses=options["include_all_statuses"],
            dry_run=options["dry_run"],
        )

        verb = "would be added" if result["dry_run"] else "added"
        self.stdout.write(
            self.style.SUCCESS(
                f"Schedule window {result['window_start']} to {result['window_end']} (IST): "
                f"{result['created']} showtimes {verb}, "
                f"{result['skipped_conflicts']} overlapping slots skipped across "
                f"{result['cities_checked']} city/cities and "
                f"{result['movies_eligible']} eligible movie(s)."
            )
        )

