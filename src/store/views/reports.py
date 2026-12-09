import csv
from datetime import date

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from store.views.decorators import role_required
from store.reporting.excel import build_sales_workbook
from ..models import Product, Sale
from store.reporting.forecast import MIN_HISTORY_DAYS, default_forecast_product_id, demand_forecast
from store.reporting.sales import daily_sales_summary, daily_sales_trend, period_sales_summary, sales_rows


def _report_day(request):
    """Day from ?day=YYYY-MM-DD; today if missing, wrong or in the future."""
    today = timezone.localdate()
    try:
        day = date.fromisoformat(request.GET.get('day', ''))
    except ValueError:
        return today
    return min(day, today)


@role_required('Manager', 'Admin')
def report_page(request):
    """Show sales for the selected period and the current low-stock list."""
    day = _report_day(request)
    days = {'7': 7, '30': 30}.get(request.GET.get('days'), 1)
    start = date.fromordinal(max(1, day.toordinal() - days + 1))
    summary = period_sales_summary(start, day)
    trend = daily_sales_trend(start, day) if days > 1 else []
    return render(request, 'store/report.html', {
        's': summary,
        'today': timezone.localdate(),
        'days': days,
        'trend': trend,
        'max_daily_total': max((point['total'] for point in trend), default=0),
        'payments': [(label, summary['by_payment'][code]) for code, label in Sale.PAYMENT_CHOICES],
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
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="sales_{day}.csv"'
    response.write('\ufeff')  # so Excel shows Kazakh/Russian letters correctly
    writer = csv.writer(response)
    writer.writerow(['sale_id', 'time', 'cashier', 'product', 'qty',
                     'unit_price', 'subtotal', 'payment'])
    for item in sales_rows(day):
        writer.writerow([
            item['sale_id'], item['time'], item['cashier'], item['product'],
            item['qty'], item['unit_price'], item['subtotal'], item['payment'],
        ])
    return response


@role_required('Manager', 'Admin')
def report_xlsx(request):
    """Download the chosen day's report as a formatted Excel file (fixes UAT defect D-01)."""
    summary = daily_sales_summary(_report_day(request))
    workbook = build_sales_workbook(summary, sales_rows(summary['day']), dict(Sale.PAYMENT_CHOICES))
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="sales_{summary["day"]}.xlsx"'
    workbook.save(response)
    return response
