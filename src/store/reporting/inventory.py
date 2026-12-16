from django.db.models import Case, DateField, Exists, F, OuterRef, Subquery, Value, When

from store.models import Product
from store.stock_models import StockBalance


def with_stock_expiry(products):
    """Show the earliest dated batch still physically present, including reserved units."""
    balances = StockBalance.objects.filter(lot__product_id=OuterRef('pk'))
    dated = balances.filter(on_hand__gt=0, lot__expiry_date__isnull=False)
    first_expiry = dated.order_by('lot__expiry_date').values('lot__expiry_date')[:1]
    return products.annotate(stock_expiry=Case(
        When(Exists(balances), then=Subquery(first_expiry)),
        When(quantity__gt=0, then=F('expiry_date')),
        default=Value(None),
        output_field=DateField(),
    ))


def expiring_batches(cutoff):
    payload = []
    for balance in StockBalance.objects.filter(on_hand__gt=0, lot__expiry_date__lte=cutoff).select_related(
        'lot__product', 'location',
    ).order_by('lot__expiry_date', 'lot_id', 'location_id'):
        product = balance.lot.product
        payload.append({
            'barcode': product.barcode, 'name': product.local_name, 'unit': product.unit, 'expiry': balance.lot.expiry_date.isoformat(),
            'lot_id': balance.lot_id, 'location': str(balance.location), 'qty': f'{balance.on_hand:.2f}',
        })
    # Products added by legacy callers can still lack a recorded opening lot.
    recorded = StockBalance.objects.filter(lot__product_id=OuterRef('pk'))
    for product in Product.objects.filter(~Exists(recorded), quantity__gt=0, expiry_date__lte=cutoff):
        payload.append({
            'barcode': product.barcode, 'name': product.local_name, 'unit': product.unit, 'expiry': product.expiry_date.isoformat(),
            'lot_id': None, 'location': None, 'qty': f'{product.quantity:.2f}',
        })
    return sorted(payload, key=lambda row: (row['expiry'], row['barcode']))
