"""Daily sales totals and export rows."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from store.models import Product, Sale, SaleItem


def daily_sales_summary(day=None):
    """Return the numbers the manager sees on the daily sales report."""
    day = day or timezone.localdate()
    return period_sales_summary(day, day)


def period_sales_summary(start, end):
    """Summarize sales dates inclusively with a current-stock snapshot."""
    sales = Sale.objects.filter(created_at__date__range=(start, end))
    items = SaleItem.objects.filter(sale__in=sales)
    totals = sales.aggregate(amount=Sum('total_amount'), receipts=Count('id'))
    total = totals['amount'] or Decimal('0.00')
    receipts = totals['receipts']
    average = (total / receipts).quantize(Decimal('0.01')) if receipts else Decimal('0.00')

    by_payment = {code: Decimal('0.00') for code, _ in Sale.PAYMENT_CHOICES}
    for row in sales.values('payment_method').annotate(s=Sum('total_amount')):
        by_payment[row['payment_method']] = row['s']

    top_products = list(
        items.values('product_id', 'product__name')
        .annotate(qty=Sum('quantity'), amount=Sum('subtotal'))
        .order_by('-qty', 'product__name', 'product_id')[:5]
    )

    low_stock = list(
        Product.objects.filter(quantity__lte=F('min_quantity'))
        .order_by('quantity', 'name')
        .values('name', 'quantity', 'min_quantity')
    )

    return {
        'day': end,
        'start': start,
        'total': total,
        'receipts': receipts,
        'average': average,
        'units': items.aggregate(units=Sum('quantity'))['units'] or Decimal('0.00'),
        'by_payment': by_payment,
        'top_products': top_products,
        'low_stock': low_stock,
    }


def daily_sales_trend(start, end):
    """Return one revenue point for each local date, including zero-sale days."""
    totals = dict(
        Sale.objects.filter(created_at__date__range=(start, end))
        .values(day=TruncDate('created_at'))
        .annotate(amount=Sum('total_amount'))
        .values_list('day', 'amount')
    )
    days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return [{'day': day, 'total': totals.get(day, Decimal('0.00'))} for day in days]


def sales_rows(day=None):
    """Every item sold on this day, ready for CSV / Excel export."""
    day = day or timezone.localdate()
    items = (SaleItem.objects.filter(sale__created_at__date=day)
             .select_related('sale', 'sale__cashier', 'product')
             .order_by('sale__created_at', 'id'))
    return [{
        'sale_id': item.sale.id,
        'time': timezone.localtime(item.sale.created_at).strftime('%H:%M'),
        'cashier': item.sale.cashier.username,
        'product': item.product.name,
        'qty': item.quantity,
        'unit_price': item.unit_price,
        'subtotal': item.subtotal,
        'payment': item.sale.payment_method,
    } for item in items]
