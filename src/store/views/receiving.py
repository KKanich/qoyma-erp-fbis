import json
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _

from store.views.decorators import role_required
from ..models import Product, StockReceiptItem, Supplier
from store.services.receiving import receive_stock
from store.reporting.inventory import with_stock_expiry
from store.services.stock import with_available_stock


@role_required('Manager', 'Admin')
def stock_receipt_api(request):
    """Register goods arriving from a supplier. Manager/Admin only (cashier -> 403)."""
    if request.method != 'POST':
        return JsonResponse({'error': _('POST method required')}, status=405)
    try:
        data = json.loads(request.body)
        supplier = Supplier.objects.get(pk=data.get('supplier_id'))
        items = []
        for it in data.get('items', []):
            it = dict(it)
            it['expiry_date'] = date.fromisoformat(it['expiry_date']) if it.get('expiry_date') else None
            items.append(it)
    except (json.JSONDecodeError, Supplier.DoesNotExist, ValueError, KeyError, AttributeError, TypeError) as e:
        return JsonResponse({'error': _('Invalid request: %(error)s') % {'error': e}}, status=400)

    try:
        receipt = receive_stock(request.user, supplier, items)
    except ValidationError as e:
        return JsonResponse({'error': ' '.join(e.messages)}, status=400)

    return JsonResponse({'status': 'Success', 'receipt_id': receipt.id, 'total': str(receipt.total_amount)})


ROW_FIELDS = ('barcode', 'qty', 'price', 'expiry')


def delivery_rows(post):
    """Rows of one delivery: the entry fields plus every scanned/added row (same field names)."""
    columns = {k: post.getlist(k) for k in ROW_FIELDS}
    count = max(len(v) for v in columns.values())
    rows = []
    for i in range(count):
        row = {k: (columns[k][i].strip() if i < len(columns[k]) else '') for k in ROW_FIELDS}
        if row['barcode']:
            rows.append(row)
    return rows


def last_purchase_prices():
    """Latest purchase price per product, to prefill a scanned row."""
    prices = {}
    for barcode, price in (StockReceiptItem.objects.order_by('stock_receipt_id', 'id')
                           .values_list('product__barcode', 'purchase_price')):
        prices[barcode] = str(price)
    return prices


@role_required('Manager', 'Admin')
def receive_page(request):
    """Manager screen for receiving goods. Uses the same receive_stock() rules (AC-R1..AC-R4).

    One delivery may hold several products: scan them (phone or camera) or pick by name;
    everything is saved in one atomic receipt or nothing is saved.
    """
    ctx = {
        'suppliers': Supplier.objects.order_by('name'),
        'default_expiry': (timezone.localdate() + timedelta(days=10)).isoformat(),
        'form': {},
        'rows': [],
        'changed': [],
    }
    if request.method == 'POST':
        form = {'supplier': request.POST.get('supplier', '').strip()}
        rows = delivery_rows(request.POST)
        ctx['form'] = form
        try:
            supplier = Supplier.objects.get(pk=form['supplier'])
            items = [{'barcode': r['barcode'], 'qty': r['qty'], 'purchase_price': r['price'],
                      'expiry_date': date.fromisoformat(r['expiry']) if r['expiry'] else None} for r in rows]
            if not items:
                raise ValidationError(_('Add at least one product to the delivery.'))
            codes = [r['barcode'] for r in rows]
            before = dict(Product.objects.filter(barcode__in=codes).values_list('barcode', 'quantity'))
            receive_stock(request.user, supplier, items)
            after = {p.barcode: p for p in Product.objects.filter(barcode__in=codes)}
            if len(rows) == 1:
                product = after[codes[0]]
                ctx['success'] = _('Received %(qty)s × %(name)s. Stock: %(before)s → %(after)s') % {
                    'qty': rows[0]['qty'], 'name': product.local_name,
                    'before': before[codes[0]], 'after': product.quantity}
            else:
                lines = ', '.join(f'{after[c].local_name} {before[c]} → {after[c].quantity}' for c in dict.fromkeys(codes))
                ctx['success'] = _('Received %(count)s products in one delivery. Stock: %(lines)s') % {
                    'count': len(rows), 'lines': lines}
            ctx['changed'] = codes
            ctx['form'] = {}
        except (Supplier.DoesNotExist, ValueError):
            ctx['error'] = _('Check the supplier and the date.')
            ctx['rows'] = rows
        except ValidationError as e:
            ctx['error'] = ' '.join(e.messages)
            ctx['rows'] = rows
    products = with_stock_expiry(with_available_stock(Product.objects.order_by('name')))
    prices = last_purchase_prices()
    ctx['products'] = products
    ctx['catalog'] = {p.barcode: {'name': p.local_name, 'unit': p.unit, 'stock': f'{p.available_quantity:.2f}', 'last_price': prices.get(p.barcode, '')}
                      for p in products}
    return render(request, 'store/receive.html', ctx)
