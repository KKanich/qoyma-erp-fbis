import csv
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin

from store.models import Product, Sale
from store.reporting.excel import build_sales_workbook
from store.reporting.forecast import MIN_HISTORY_DAYS, default_forecast_product_id, demand_forecast
from store.reporting.sales import daily_sales_summary, period_sales_summary, sales_rows
from store.services.stock import restock_products
from store.views.decorators import role_required


MAX_PERIOD_DAYS = 366


def _report_day(request):
    """Day from ?day=YYYY-MM-DD; today if missing, wrong or in the future."""
    today = timezone.localdate()
    try:
        day = date.fromisoformat(request.GET.get('day', ''))
    except ValueError:
        return today
    return min(day, today)


def _report_period(request):
    """Return an ordered and bounded range for the custom-period views and exports."""
    today = timezone.localdate()

    def read(name, default):
        try:
            return min(date.fromisoformat(request.GET.get(name, '')), today)
        except ValueError:
            return default

    first = read('from', today.replace(day=1))
    last = read('to', today)
    if first > last:
        first, last = last, first
    earliest = date.fromordinal(max(1, last.toordinal() - MAX_PERIOD_DAYS + 1))
    return max(first, earliest), last


def payment_list(summary):
    labels = dict(Sale.PAYMENT_CHOICES)
    return [(labels.get(code, code), amount) for code, amount in summary['by_payment'].items()]


def period_context(request):
    """Build the period report content shared by desktop and mobile."""
    today = timezone.localdate()
    first, last = _report_period(request)
    summary = period_sales_summary(first, last)
    this_month = today.replace(day=1)
    last_month_end = this_month - timedelta(days=1)
    presets = [
        (_('This month'), this_month, today),
        (_('Last month'), last_month_end.replace(day=1), last_month_end),
        (_('Last 7 days'), today - timedelta(days=6), today),
        (_('Last 30 days'), today - timedelta(days=29), today),
    ]
    return {
        's': summary,
        'payments': payment_list(summary),
        'today': today,
        'presets': [
            {'label': label, 'first': start, 'last': end, 'on': (start, end) == (first, last)}
            for label, start, end in presets
        ],
        'query': f'from={first.isoformat()}&to={last.isoformat()}',
    }


@role_required('Manager', 'Admin')
def report_page(request):
    """Show sales for the selected period and the current low-stock list."""
    day = _report_day(request)
    days = {'7': 7, '30': 30}.get(request.GET.get('days'), 1)
    if days == 1:
        summary = daily_sales_summary(day)
        sales = Sale.objects.filter(created_at__date=day).select_related('cashier', 'online_order__customer').order_by('-created_at', '-pk')
        trend = []
    else:
        start = date.fromordinal(max(1, day.toordinal() - days + 1))
        summary = period_sales_summary(start, day)
        sales = []
        trend = summary['days']
    return render(request, 'store/report.html', {
        's': summary,
        'today': timezone.localdate(),
        'days': days,
        'trend': trend,
        'max_daily_total': max((point['total'] for point in trend), default=0),
        'payments': payment_list(summary),
        'sales': sales,
        'restock_count': restock_products().count(),
    })


@role_required('Manager', 'Admin')
def report_period_page(request):
    """Display the custom period report with links to daily reports."""
    return render(request, 'store/report_period.html', period_context(request))


@xframe_options_sameorigin
@role_required('Cashier', 'Manager', 'Admin')
def receipt_page(request, pk):
    """Show a printable receipt to its cashier or to a manager or admin."""
    sale = get_object_or_404(Sale.objects.select_related('cashier', 'online_order__customer'), pk=pk)
    if request.user.role == 'Cashier' and sale.cashier_id != request.user.pk:
        raise PermissionDenied
    return render(request, 'store/receipt.html', {
        'sale': sale,
        'items': sale.items.select_related('product').order_by('id'),
        'embed': request.GET.get('embed') == '1',
    })


@role_required('Manager', 'Admin')
def forecast_page(request):
    """Forecast recorded demand for one product from completed trading days."""
    today = timezone.localdate()
    products = list(Product.objects.order_by('name', 'pk'))
    selected = request.GET.get('product')
    if selected:
        product = next((item for item in products if str(item.pk) == selected), None)
        if product is None:
            raise Http404('Product not found')
    else:
        # Start on the highest-volume product so the model is useful on first visit.
        product_id = default_forecast_product_id(today)
        product = next((item for item in products if item.pk == product_id), None)
        if product is None and products:
            product = products[0]

    result = demand_forecast(product, today) if product else None
    return render(request, 'store/forecast.html', {
        'products': products, 'product': product, 'forecast': result, 'today': today,
        'minimum_days': MIN_HISTORY_DAYS,
    })


@role_required('Manager', 'Admin')
def report_csv(request):
    """Download the chosen day's sales as a CSV file (AC-D9, AC-D10)."""
    day = _report_day(request)
    return _sales_csv(f'sales_{day}.csv', sales_rows(day), 'time')


@role_required('Manager', 'Admin')
def report_period_csv(request):
    first, last = _report_period(request)
    return _sales_csv(f'sales_{first}_{last}.csv', sales_rows(period=(first, last)), 'date_time')


def _sales_csv(filename, rows, time_header):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')  # so Excel shows Kazakh/Russian letters correctly
    writer = csv.writer(response)
    writer.writerow(['sale_id', time_header, 'cashier', 'product', 'qty',
                     'unit_price', 'subtotal', 'payment', 'unit'])
    for item in rows:
        writer.writerow([
            item['sale_id'], item['time'], item['cashier'], item['product'],
            item['qty'], item['unit_price'], item['subtotal'], item['payment'], item['unit'],
        ])
    return response


@role_required('Manager', 'Admin')
def report_xlsx(request):
    """Download the chosen day's report as a formatted Excel file (fixes UAT defect D-01)."""
    day = _report_day(request)
    summary = daily_sales_summary(day)
    return _sales_xlsx(f'sales_{day}.xlsx', summary, sales_rows(day))


@role_required('Manager', 'Admin')
def report_period_xlsx(request):
    first, last = _report_period(request)
    summary = period_sales_summary(first, last)
    return _sales_xlsx(f'sales_{first}_{last}.xlsx', summary, sales_rows(period=(first, last)))


def _sales_xlsx(filename, summary, rows):
    workbook = build_sales_workbook(summary, rows, dict(Sale.PAYMENT_CHOICES))
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    workbook.save(response)
    return response
