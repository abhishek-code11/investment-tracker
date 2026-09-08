from django.contrib import admin

from .models import (
    FixedDepositDetail,
    GoldDetail,
    Investment,
    MutualFundDetail,
    Security,
    StockDetail,
    Transaction,
    Valuation,
)


class TransactionInline(admin.TabularInline):
    model = Transaction
    extra = 0
    readonly_fields = ["amount", "cost_basis", "realized_gain", "created_at"]


class ValuationInline(admin.TabularInline):
    model = Valuation
    extra = 0


@admin.register(Investment)
class InvestmentAdmin(admin.ModelAdmin):
    list_display = ["name", "owner", "category", "status", "opened_on"]
    list_filter = ["category", "status"]
    search_fields = ["name", "owner__username"]
    inlines = [TransactionInline, ValuationInline]


admin.site.register([StockDetail, MutualFundDetail, FixedDepositDetail, GoldDetail])


@admin.register(Security)
class SecurityAdmin(admin.ModelAdmin):
    list_display = ["symbol", "name", "kind", "exchange", "isin", "is_active"]
    list_filter = ["kind", "exchange", "is_active"]
    search_fields = ["symbol", "name", "isin"]
