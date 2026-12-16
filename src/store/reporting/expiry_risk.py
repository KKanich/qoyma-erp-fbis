"""Estimate unreserved batch units left over on their expiry date."""
from collections import defaultdict, deque
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import F, Sum

from store.models import SaleItem
from store.services.stock import order_by_fefo
from store.stock_models import StockBalance

from .forecast import weekday_predictions

HORIZON_DAYS = 7
ZERO = Decimal('0.00')
UNIT_PRECISION = Decimal('0.01')


def expiry_risk(today):
    """Project expiry risk assuming timely transfers to the sales floor in FEFO order."""
    cutoff = today + timedelta(days=HORIZON_DAYS)
    balances_by_product = defaultdict(list)
    candidate_count = 0
    balances = order_by_fefo(StockBalance.objects.filter(
        lot__expiry_date__range=(today, cutoff), on_hand__gt=F('reserved'),
    ).select_related('lot__product', 'location'))
    for balance in balances:
        balances_by_product[balance.lot.product_id].append(balance)
        candidate_count += 1

    predictions = weekday_predictions(balances_by_product, today)
    sales_today = dict(
        SaleItem.objects.filter(product_id__in=predictions, sale__created_at__date=today)
        .values('product_id').annotate(units=Sum('quantity')).values_list('product_id', 'units')
    )
    rows = []
    without_history_count = 0
    for product_id, product_balances in balances_by_product.items():
        weekdays = predictions.get(product_id)
        if weekdays is None:
            without_history_count += len(product_balances)
            continue
        rows.extend(_project_batches(
            product_balances, weekdays, sales_today.get(product_id, ZERO), today, cutoff,
        ))

    rows.sort(key=lambda row: (row['balance'].lot.expiry_date, -row['at_risk'],
                               row['balance'].lot_id, row['balance'].pk))
    return {
        'cutoff': cutoff,
        'rows': rows,
        'candidate_count': candidate_count,
        'without_history_count': without_history_count,
    }


def _project_batches(balances, weekdays, sold_today, today, cutoff):
    pending = deque((balance, balance.movable) for balance in balances)
    for offset in range((cutoff - today).days + 1):
        if not pending:
            break
        day = today + timedelta(days=offset)
        demand = weekdays[day.weekday()]
        if day == today:
            demand = max(ZERO, demand - sold_today)

        while pending and demand > ZERO:
            balance, remaining = pending[0]
            if remaining > demand:
                pending[0] = (balance, remaining - demand)
                break
            pending.popleft()
            demand -= remaining

        # Stock is sellable on its expiry date. Any residual expires after that day's projected sales.
        while pending and pending[0][0].lot.expiry_date == day:
            balance, remaining = pending.popleft()
            at_risk = remaining.quantize(UNIT_PRECISION, rounding=ROUND_HALF_UP)
            if at_risk:
                yield {'balance': balance, 'available': balance.movable, 'at_risk': at_risk}
