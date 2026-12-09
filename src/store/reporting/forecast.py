"""Fit a weekday demand model to completed local-date sales."""
from datetime import timedelta
from decimal import Decimal
from statistics import mean

from django.db.models import Min, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from store.models import SaleItem

LOOKBACK_DAYS = 84
HOLDOUT_DAYS = 14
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


def _fit_weekdays(observations):
    """Fit one mean per weekday, equivalent to regression on weekday indicators."""
    buckets = [[] for _ in range(7)]
    for day, units in observations:
        buckets[day.weekday()].append(units)
    return [mean(values) for values in buckets]


def demand_forecast(product, today=None):
    """Predict today's units and score a fixed model on the prior 14 held-out days."""
    today = today or timezone.localdate()
    totals = dict(
        _completed_sale_items(today).filter(product=product)
        .values(day=TruncDate('sale__created_at'))
        .annotate(units=Sum('quantity')).values_list('day', 'units')
    )
    start = min(totals, default=today)
    days = (today - start).days
    if days < MIN_HISTORY_DAYS:
        return None

    observations = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        observations.append((day, totals.get(day, Decimal('0.00'))))
    training, holdout = observations[:-HOLDOUT_DAYS], observations[-HOLDOUT_DAYS:]
    model = _fit_weekdays(training)
    baseline = mean(units for _, units in training[-7:])
    evaluation = [
        {'day': day, 'actual': units, 'model': model[day.weekday()], 'baseline': baseline}
        for day, units in holdout
    ]
    refitted_model = _fit_weekdays(observations)
    return {
        'prediction': refitted_model[today.weekday()],
        'current_stock': product.quantity,
        'history_start': start,
        'history_end': observations[-1][0],
        'training_days': len(training),
        'holdout_start': holdout[0][0],
        'holdout_days': len(holdout),
        'model_mae': mean(abs(row['actual'] - row['model']) for row in evaluation),
        'baseline_mae': mean(abs(row['actual'] - row['baseline']) for row in evaluation),
        'evaluation': evaluation,
    }
