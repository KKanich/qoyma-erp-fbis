"""Public view callables used by the store URL configuration."""
from .pos import CheckoutError, dashboard_alerts, pos_checkout, pos_page
from .receiving import receive_page, stock_receipt_api
from .reports import report_csv, report_page, report_xlsx
