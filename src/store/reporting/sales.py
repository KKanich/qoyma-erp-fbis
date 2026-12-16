"""Daily sales totals and export rows."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.translation import get_language

from store.catalog_names import catalog_name
from store.models import Product, Sale, SaleItem
from store.services.stock import with_available_stock


def daily_sales_summary(day=None):
    """Return the numbers the manager sees on the daily sales report."""
    day = day or timezone.localdate()
    return _sales_summary(day, day)


def period_sales_summary(start, end):
    """Summarize sales dates inclusively, with a breakdown by day."""
    summary = _sales_summary(start, end)
    totals = {
        row['day']: (row['receipts'], row['total'])
        for row in (
            Sale.objects.filter(created_at__date__range=(start, end))
            .values(day=TruncDate('created_at'))
            .annotate(total=Sum('total_amount'), receipts=Count('id'))
        )
    }
    peak = max((total for _, total in totals.values()), default=Decimal('0.00'))
    days = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        receipts, total = totals.get(day, (0, Decimal('0.00')))
        days.append({
            'day': day,
            'receipts': receipts,
            'total': total,
            'pct': int(total * 100 / peak) if peak > 0 else 0,
        })

    active_days = [day for day in days if day['receipts']]
    summary.update({
        'first': start,
        'last': end,
        'days': days,
        'active_days': len(active_days),
        'best_day': max(active_days, key=lambda day: day['total'], default=None),
    })
    return summary


def _sales_summary(start, end):
    """Summarize sales and capture the current low-stock list."""
    sales = Sale.objects.filter(created_at__date__range=(start, end))
    items = SaleItem.objects.filter(sale__in=sales)
    totals = sales.aggregate(amount=Sum('total_amount'), receipts=Count('id'))
    total = totals['amount'] or Decimal('0.00')
    receipts = totals['receipts']
    average = (total / receipts).quantize(Decimal('0.01')) if receipts else Decimal('0.00')

    by_payment = {code: Decimal('0.00') for code, _ in Sale.POS_PAYMENT_CHOICES}
    for row in sales.values('payment_method').annotate(s=Sum('total_amount')):
        by_payment[row['payment_method']] = row['s']

    language = (get_language() or 'en')[:2]
    translated_field = f'name_{language}' if language in ('ru', 'kk') else None
    unit_totals = {
        row['product__unit']: row['qty'].quantize(Decimal('0.01'))
        for row in items.values('product__unit').annotate(qty=Sum('quantity')).order_by('product__unit')
    }
    product_fields = ['product_id', 'product__name', 'product__unit']
    stock_fields = ['name', 'unit', 'available_quantity', 'min_quantity']
    if translated_field:
        product_fields.append(f'product__{translated_field}')
        stock_fields.append(translated_field)

    top_products = list(
        items.values(*product_fields)
        .annotate(qty=Sum('quantity'), amount=Sum('subtotal'))
        .order_by('-amount' if len(unit_totals) > 1 else '-qty', 'product__name', 'product_id')[:5]
    )

    low_stock = list(
        with_available_stock(Product.objects.all()).filter(available_quantity__lte=F('min_quantity'))
        .order_by('available_quantity', 'name')
        .values(*stock_fields)
    )
    for row in low_stock:
        row['quantity'] = row.pop('available_quantity').quantize(Decimal('0.01'))
    if translated_field:
        for row in top_products:
            row['product__name'] = row.pop(f'product__{translated_field}') or catalog_name(row['product__name'], language)
        for row in low_stock:
            row['name'] = row.pop(translated_field) or catalog_name(row['name'], language)

    return {
        'day': end,
        'start': start,
        'total': total,
        'receipts': receipts,
        'average': average,
        'unit_totals': unit_totals,
        'units': next(iter(unit_totals.values()), Decimal('0.00')) if len(unit_totals) <= 1 else None,
        'by_payment': by_payment,
        'top_products': top_products,
        'low_stock': low_stock,
    }


def sales_rows(day=None, period=None):
    """Return the items sold on the chosen day or date range for export."""
    if period is None:
        items = SaleItem.objects.filter(sale__created_at__date=day or timezone.localdate())
        stamp = '%H:%M'
    else:
        items = SaleItem.objects.filter(sale__created_at__date__range=period)
        stamp = '%d.%m.%Y %H:%M'
    items = items.select_related('sale__cashier', 'sale__online_order__customer', 'product').order_by('sale__created_at', 'id')
    return [{
        'sale_id': item.sale.id,
        'time': timezone.localtime(item.sale.created_at).strftime(stamp),
        'cashier': item.sale.actor.username if item.sale.actor else '',
        'product': item.product.local_name,
        'qty': item.quantity,
        'unit': item.product.unit,
        'unit_price': item.unit_price,
        'subtotal': item.subtotal,
        'payment': item.sale.payment_method,
    } for item in items]
