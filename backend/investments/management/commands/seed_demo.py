"""Create obviously-fake sample data for trying the app out.

This is a development convenience, never part of a production flow: every
record it creates is prefixed "DEMO" and it refuses to run unless DEBUG is on
(or --force is passed).
"""

from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Family, Role, User
from investments import metrics
from investments.models import (
    Category,
    FixedDepositDetail,
    GoldDetail,
    GoldForm,
    Investment,
    MutualFundDetail,
    PayoutFrequency,
    StockDetail,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)

TODAY = date.today()


def ago(days):
    return TODAY - timedelta(days=days)


class Command(BaseCommand):
    help = "Populate the database with clearly-marked DEMO investments."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Allow running with DEBUG off.")
        parser.add_argument("--password", default="demo-password-123")

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError("Refusing to seed demo data with DEBUG off. Pass --force if you mean it.")

        password = options["password"]

        # Two households plus a super admin above them, so the scoping rules are
        # actually visible: each family admin should see their own family only.
        sharmas = self._family("DEMO Sharma family")
        iyers = self._family("DEMO Iyer family")

        self._user("demo_root", "demo.root@example.test", "Demo Super Admin", Role.SUPER_ADMIN, password, None)

        admin = self._user("demo_admin", "demo.admin@example.test", "Demo Sharma Admin", Role.FAMILY_ADMIN, password, sharmas)
        alice = self._user("demo_alice", "demo.alice@example.test", "Demo Alice", Role.MEMBER, password, sharmas)
        bob = self._user("demo_bob", "demo.bob@example.test", "Demo Bob", Role.MEMBER, password, sharmas)

        iyer_admin = self._user("demo_iyer", "demo.iyer@example.test", "Demo Iyer Admin", Role.FAMILY_ADMIN, password, iyers)
        meera = self._user("demo_meera", "demo.meera@example.test", "Demo Meera", Role.MEMBER, password, iyers)
        ravi = self._user("demo_ravi", "demo.ravi@example.test", "Demo Ravi", Role.MEMBER, password, iyers)

        self._stock(alice, "DEMO Infosys", "INFY", ago(500), "10", "1420", "1580")
        self._stock(alice, "DEMO Reliance", "RELIANCE", ago(200), "15", "2850", "2610")
        self._mutual_fund(alice, "DEMO Parag Parikh Flexi Cap", ago(730), "412.55", "58.12", "79.40")
        self._fd(alice, "DEMO HDFC 5 year FD", "HDFC Bank", ago(400), 5, "7.10", "300000")
        self._gold(alice, "DEMO Sovereign gold", ago(900), "40", "5100", "7250")

        self._stock(bob, "DEMO TCS", "TCS", ago(120), "8", "3900", "4120")
        self._mutual_fund(bob, "DEMO Nifty 50 Index", ago(365), "180.20", "220.10", "251.80")
        self._fd(bob, "DEMO SBI 2 year FD", "State Bank of India", ago(300), 2, "6.80", "150000")

        sold = self._stock(admin, "DEMO HDFC Bank (exited)", "HDFCBANK", ago(800), "20", "1400", None)
        self._sell(sold, ago(90), Decimal("20"), Decimal("1710"), Decimal("120"), admin)

        self._stock(meera, "DEMO ITC", "ITC", ago(260), "60", "395", "441")
        self._mutual_fund(meera, "DEMO HDFC Balanced Advantage", ago(540), "820.40", "36.15", "44.90")
        self._gold(meera, "DEMO Gold ETF", ago(180), "25", "6180", "7250")

        self._stock(ravi, "DEMO Wipro", "WIPRO", ago(75), "40", "505", "462")
        self._fd(ravi, "DEMO ICICI 3 year FD", "ICICI Bank", ago(150), 3, "7.00", "225000")

        self._stock(iyer_admin, "DEMO Larsen & Toubro", "LT", ago(430), "12", "2980", "3540")

        self.stdout.write(
            self.style.SUCCESS(
                "Demo data ready. Password for every account: %s\n"
                "  demo_root   super admin   - sees every family\n"
                "  demo_admin  family admin  - DEMO Sharma family only\n"
                "  demo_iyer   family admin  - DEMO Iyer family only\n"
                "  demo_alice / demo_bob     - members of the Sharma family\n"
                "  demo_meera / demo_ravi    - members of the Iyer family"
                % password
            )
        )

    # --- helpers ----------------------------------------------------------

    def _family(self, name):
        family, _ = Family.objects.get_or_create(name=name)
        return family

    def _user(self, username, email, display_name, role, password, family):
        """Create the demo account, or bring an existing one back into line.

        Re-running the seeder has to converge, the way `import_securities` does:
        a demo account left over from an earlier run would otherwise keep a role
        and family this run never intended - which is exactly what happens to
        anyone who seeded before families existed.
        """
        user, created = User.objects.get_or_create(
            username=username,
            defaults={
                "email": email,
                "display_name": display_name,
                "role": role,
                "family": family,
            },
        )
        if created:
            user.set_password(password)
            user.save()
        elif user.role != role or user.family_id != (family.id if family else None):
            user.role = role
            user.family = family
            user.save(update_fields=["role", "family"])
            self.stdout.write("  re-pointed %s at %s (%s)" % (username, family, role))
        return user

    def _position(self, owner, category, name, opened_on, quantity, price, charges="0"):
        investment = Investment.objects.create(
            owner=owner, category=category, name=name, opened_on=opened_on
        )
        self._buy(investment, opened_on, Decimal(quantity), Decimal(price), Decimal(charges), owner)
        return investment

    def _buy(self, investment, on, quantity, price, charges, user):
        return Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.BUY,
            txn_date=on,
            quantity=quantity,
            price_per_unit=price,
            charges=charges,
            amount=metrics.money(quantity * price + charges),
            created_by=user,
        )

    def _sell(self, investment, on, quantity, price, charges, user):
        booked = metrics.realise(list(investment.transactions.all()), quantity, price, charges)
        Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.SELL,
            txn_date=on,
            quantity=quantity,
            price_per_unit=price,
            charges=charges,
            amount=booked["amount"],
            cost_basis=booked["cost_basis"],
            realized_gain=booked["realized_gain"],
            created_by=user,
        )
        if booked["units_remaining"] <= 0:
            investment.status = metrics.closing_status(investment.category)
            investment.closed_on = on
            investment.save()

    def _mark(self, investment, price, user):
        Valuation.objects.update_or_create(
            investment=investment,
            as_of=TODAY,
            defaults={
                "price_per_unit": Decimal(price),
                "source": ValuationSource.MANUAL,
                "created_by": user,
            },
        )

    def _stock(self, owner, name, symbol, opened_on, quantity, price, current):
        investment = self._position(owner, Category.STOCK, name, opened_on, quantity, price, "35")
        StockDetail.objects.create(investment=investment, symbol=symbol)
        if current:
            self._mark(investment, current, owner)
        return investment

    def _mutual_fund(self, owner, name, opened_on, units, nav, current_nav):
        investment = self._position(owner, Category.MUTUAL_FUND, name, opened_on, units, nav)
        MutualFundDetail.objects.create(
            investment=investment, amc="DEMO AMC", folio_number="DEMO-0001"
        )
        self._mark(investment, current_nav, owner)
        return investment

    def _fd(self, owner, name, institution, opened_on, years, rate, principal):
        investment = self._position(
            owner, Category.FIXED_DEPOSIT, name, opened_on, "1", principal
        )
        FixedDepositDetail.objects.create(
            investment=investment,
            institution=institution,
            interest_rate=Decimal(rate),
            start_date=opened_on,
            maturity_date=opened_on + timedelta(days=365 * years),
            payout_frequency=PayoutFrequency.CUMULATIVE,
        )
        return investment

    def _gold(self, owner, name, opened_on, grams, price, current):
        investment = self._position(owner, Category.GOLD, name, opened_on, grams, price)
        GoldDetail.objects.create(investment=investment, form=GoldForm.DIGITAL, purity="24K")
        self._mark(investment, current, owner)
        return investment
