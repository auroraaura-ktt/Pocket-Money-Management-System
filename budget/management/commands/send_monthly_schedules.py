"""Django management command to trigger the monthly report schedules.

Run manually or from an external cron / Task Scheduler at 00:00 on the 1st,
14th, 15th, 28th, and last day of each month. The service only acts on the
relevant day, so this command is safe to run daily; use ``--force`` to run now.
"""

from django.core.management.base import BaseCommand

from budget.services.monthly_schedule_service import process_monthly_schedules


class Command(BaseCommand):
    help = "Run monthly reports (day 1: previous month; day 14/28: budget comparison; day 15/end: no-estimate)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Force applicable monthly reports immediately, ignoring the day of month.",
        )

    def handle(self, *args, **options):
        force = options["force"]
        results = process_monthly_schedules(force=force)

        for item in results["sent"]:
            self.stdout.write(self.style.SUCCESS(f"Sent: {item}"))
        failed = set(results.get("failed", []))
        for item in results["skipped"]:
            if item in failed:
                continue
            self.stdout.write(self.style.WARNING(f"Skipped: {item}"))
        for item in results.get("failed", []):
            self.stdout.write(self.style.ERROR(f"Failed: {item}"))

        if not results["sent"] and not results["skipped"] and not failed:
            self.stdout.write(self.style.WARNING("Nothing to do today."))
