from decimal import Decimal, ROUND_CEILING

from .forecast import forecast_lead_time


def reorder_rows(products, today):
    """Keep the minimum stock as a reserve beyond the supplier's forecast lead-time demand."""
    products = list(products)
    lead_times = {p.pk: p.supplier.lead_time_days for p in products if p.supplier_id}
    forecasts = forecast_lead_time(lead_times, today)

    rows = []
    for product in products:
        demand = forecasts.get(product.pk)
        if demand is None:
            target = product.min_quantity + 1
        else:
            target = product.min_quantity + max(Decimal('1'), demand)
        suggested = max(Decimal('0'), target - product.available_quantity).quantize(
            Decimal(product.quantity_step), rounding=ROUND_CEILING,
        )
        rows.append({'product': product, 'demand': demand, 'suggested': suggested})
    return sorted(rows, key=lambda row: (-row['suggested'], row['product'].name, row['product'].pk))
