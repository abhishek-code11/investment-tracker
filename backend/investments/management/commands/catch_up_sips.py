"""Record SIP instalments that have fallen due.

The app already catches up when a SIP is created and whenever prices are
refreshed. Running this on a schedule keeps things current even if nobody opens
the app for a month:

    manage.py catch_up_sips
    manage.py catch_up_sips --dry-run
    manage.py catch_up_sips --owner alice

Idempotent - an instalment already recorded for a date is never added twice, so
running it hourly is as safe as running it monthly.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from investments import sip
from investments.models import Category, Investment, InvestmentMode, Status


class Command(BaseCommand):
    help = "Post any SIP instalments that are due but not yet recorded."

    def add_arguments(self, parser):
        parser.add_argument("--owner", help="Limit to one username.")
        parser.add_argument("--dry-run", action="store_true", help="Report without writing.")

    def handle(self, *args, **options):
        scheduled = (
            Investment.objects.filter(
                status=Status.ACTIVE,
                category=Category.MUTUAL_FUND,
                mutual_fund_detail__mode=InvestmentMode.SIP,
            )
            .select_related("owner", "mutual_fund_detail")
            .prefetch_related("transactions")
        )
        if options["owner"]:
            scheduled = scheduled.filter(owner__username=options["owner"])

        total, failures = 0, 0

        for investment in scheduled:
            label = f"{investment.owner.username}/{investment.name}"

            if options["dry_run"]:
                outstanding = sip.pending(investment)
                if outstanding:
                    self.stdout.write(f"  {label}: {len(outstanding)} due, first {outstanding[0]}")
                    total += len(outstanding)
                continue

            try:
                with transaction.atomic():
                    # Posted by the owner, since it is their money and their record.
                    added, problem = sip.catch_up(investment, investment.owner)
            except Exception as exc:  # one broken schedule must not stop the rest
                self.stderr.write(self.style.ERROR(f"  {label}: {exc}"))
                failures += 1
                continue

            if problem:
                self.stderr.write(self.style.WARNING(f"  {label}: {problem}"))
                failures += 1
            elif added:
                self.stdout.write(f"  {label}: {added} instalment(s) recorded")
                total += added

        verb = "would record" if options["dry_run"] else "recorded"
        message = f"SIP catch-up: {verb} {total} instalment(s)"
        if failures:
            self.stdout.write(self.style.WARNING(f"{message}; {failures} could not be processed."))
        else:
            self.stdout.write(self.style.SUCCESS(message + "."))
