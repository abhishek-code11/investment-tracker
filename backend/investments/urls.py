from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CategoryReportView,
    ChurnReportView,
    DashboardView,
    HistoryReportView,
    ImportView,
    MaturityReportView,
    InvestmentViewSet,
    IpoGmpView,
    MarketPriceView,
    NotificationView,
    PerformanceReportView,
    SecuritySearchView,
    UserReportView,
)

router = DefaultRouter()
router.register("investments", InvestmentViewSet, basename="investment")

urlpatterns = [
    path("", include(router.urls)),
    path("securities/", SecuritySearchView.as_view(), name="security-search"),
    path("market-prices/", MarketPriceView.as_view(), name="market-prices"),
    path("dashboard/", DashboardView.as_view(), name="dashboard"),
    path("ipos/gmp/", IpoGmpView.as_view(), name="ipo-gmp"),
    path("imports/", ImportView.as_view(), name="imports"),
    path("notifications/", NotificationView.as_view(), name="notifications"),
    path("reports/categories/", CategoryReportView.as_view(), name="report-categories"),
    path("reports/users/", UserReportView.as_view(), name="report-users"),
    path("reports/history/", HistoryReportView.as_view(), name="report-history"),
    path("reports/maturities/", MaturityReportView.as_view(), name="report-maturities"),
    path("reports/churn/", ChurnReportView.as_view(), name="report-churn"),
    path("reports/performance/", PerformanceReportView.as_view(), name="report-performance"),
]
