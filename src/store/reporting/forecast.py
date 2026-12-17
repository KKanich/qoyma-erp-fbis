"""Forecast from completed local trading days. Inventory is always read live."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Min, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from store.models import SaleItem
from store.services.stock import quantity_available

from .demand_model import HORIZON, TREES, WINDOW, absolute_error, comparisons, predict_sales

LOOKBACK_DAYS = 84
HOLDOUT_DAYS = HORIZON
MIN_HISTORY_DAYS = 42


def _completed_sale_items(today):
    return SaleItem.objects.filter(
        sale__created_at__date__gte=today - timedelta(days=LOOKBACK_DAYS),
        sale__created_at__date__lt=today,
    )


def default_forecast_product_id(today):
    latest_eligible_start = today - timedelta(days=MIN_HISTORY_DAYS)
    return (
        _completed_sale_items(today).values('product_id')
        .annotate(units=Sum('quantity'), first_sale=Min(TruncDate('sale__created_at')))
        .filter(first_sale__lte=latest_eligible_start).order_by('-units', 'product_id')
        .values_list('product_id', flat=True).first()
    )


def _observations(totals, today):
    first = min(totals, default=today)
    days = (today - first).days
    if days < MIN_HISTORY_DAYS:
        return ()
    dates = (first + timedelta(days=offset) for offset in range(days))
    return tuple((day, totals.get(day, Decimal('0.00'))) for day in dates)


def histories(product_ids, today):
    """Fetch all requested sales series with one grouped query."""
    totals = {}
    rows = (
        _completed_sale_items(today).filter(product_id__in=tuple(product_ids))
        .values('product_id', day=TruncDate('sale__created_at'))
        .annotate(units=Sum('quantity'))
    )
    for row in rows:
        totals.setdefault(row['product_id'], {})[row['day']] = row['units']
    return {
        pk: series for pk, daily in totals.items()
        if (series := _observations(daily, today))
    }


def daily_predictions(product_ids, today):
    """Index zero is today, including when today is not Monday."""
    return {pk: predict_sales(series) for pk, series in histories(product_ids, today).items()}


def forecast_lead_time(lead_times, today):
    """Sum the lead-time forecast. Extend long horizons by repeating week two."""
    forecasts = {}
    for product_id, predictions in daily_predictions(lead_times, today).items():
        days = lead_times[product_id]
        weeks, extra = divmod(max(0, days - HORIZON), 7)
        last_week = predictions[-7:]
        forecasts[product_id] = (sum(predictions[:days]) + weeks * sum(last_week)
                                 + sum(last_week[:extra]))
    return forecasts


def demand_forecast(product, today=None):
    """Score a fixed 14-day forecast, then refit through yesterday for live use."""
    today = today or timezone.localdate()
    observations = histories([product.pk], today).get(product.pk)
    if not observations:
        return None

    training, holdout = observations[:-HOLDOUT_DAYS], observations[-HOLDOUT_DAYS:]
    methods = comparisons(training)
    actuals = [value for _, value in holdout]
    scores = {name + '_mae': absolute_error(actuals, values) for name, values in methods.items()}
    evaluation = [
        {'day': day, 'actual': value, **{name: values[i] for name, values in methods.items()}}
        for i, (day, value) in enumerate(holdout)
    ]
    outlook = predict_sales(observations)
    peak = max(outlook[:7]) or Decimal('1')
    return {
        **scores,
        'prediction': outlook[0],
        'week': [{'day': today + timedelta(days=i), 'units': units,
                  'height': round(100 * units / peak)} for i, units in enumerate(outlook[:7])],
        'week_total': sum(outlook[:7]),
        'trees': TREES,
        'current_stock': quantity_available(product, today=today),
        'history_start': observations[0][0],
        'history_end': observations[-1][0],
        'training_days': len(training),
        'training_rows': len(training) - WINDOW,
        'holdout_start': holdout[0][0],
        'holdout_days': len(holdout),
        'evaluation': evaluation,
        'yesterday': observations[-1][1],
        'last_week': sum(units for _, units in observations[-7:]),
        'prior_week': sum(units for _, units in observations[-14:-7]),
    }
