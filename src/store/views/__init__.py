"""Public view callables used by the store URL configuration."""
from .pos import CheckoutError, alerts_page, dashboard_alerts, pos_checkout, pos_page
from .receiving import receive_page, stock_receipt_api
from .reports import (
    receipt_page, report_csv, report_page, report_period_csv, report_period_page, report_period_xlsx, report_xlsx,
)
