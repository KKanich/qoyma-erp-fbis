import json
from datetime import timedelta

from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from store.reporting.inventory import expiring_batches
from store.services.stock import restock_products, with_available_stock
from store.views.decorators import role_required
from store.services.checkout import CheckoutError, post_sale
from ..models import Product


@ensure_csrf_cookie
@role_required('Cashier', 'Manager', 'Admin')
def pos_page(request):
    """Simple POS screen: scan barcode, add quantity, checkout."""
    products = with_available_stock(Product.objects.select_related('category'), sales_floor_only=True).order_by('name')
    products_json = {
        p.barcode: {'name': p.local_name, 'unit': p.unit, 'price': str(p.sale_price), 'stock': f'{p.available_quantity:.2f}'}
        for p in products
    }
    return render(request, 'store/pos.html', {'products': products, 'products_json': products_json})


@role_required('Cashier', 'Manager', 'Admin')
def pos_checkout(request):
    if request.method != 'POST':
        return JsonResponse({'error': _('POST method required')}, status=405)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': _('Invalid JSON')}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': _('Checkout data must be an object')}, status=400)

    try:
        sale = post_sale(request.user, data.get('items', []), data.get('payment_method', 'Cash'))
    except CheckoutError as error:
        return JsonResponse({'error': str(error)}, status=400)

    created = timezone.localtime(sale.created_at)
    receipt = {
        'number': sale.pk,
        'date': created.strftime('%d.%m.%Y'),
        'time': created.strftime('%H:%M'),
        'cashier': request.user.get_full_name() or request.user.username,
        'payment': _(sale.get_payment_method_display()),
        'items': [
            {
                'name': line.product.local_name, 'unit': line.product.unit,
                'qty': format(line.quantity.normalize(), 'f'),
                'price': str(line.unit_price),
                'subtotal': str(line.subtotal),
            }
            for line in sale.items.select_related('product').order_by('pk')
        ],
        'total': str(sale.total_amount),
    }
    return JsonResponse({'status': 'Success', 'sale_id': sale.pk, 'total': receipt['total'], 'receipt': receipt})


def _stock_alerts(today, cutoff):
    low_stock = with_available_stock(Product.objects.all(), today=today).filter(
        available_quantity__lte=F('min_quantity'),
    ).order_by('available_quantity', 'pk')
    return {
        'expiry_alerts': expiring_batches(cutoff),
        'restock_alerts': [
            {'barcode': p.barcode, 'name': p.local_name, 'unit': p.unit, 'floor_qty': f'{p.floor_quantity:.2f}',
             'backroom_qty': f'{p.backroom_quantity:.2f}', 'min_qty': str(p.min_quantity),
             'next_expiry': p.next_expiry.isoformat()}
            for p in restock_products(today)
        ],
        'low_stock_alerts': [
            {'barcode': p.barcode, 'name': p.local_name, 'unit': p.unit, 'qty': f'{p.available_quantity:.2f}', 'min_qty': str(p.min_quantity)}
            for p in low_stock
        ],
    }


@role_required('Manager', 'Admin')
@require_GET
def alerts_page(request):
    today = timezone.localdate()
    cutoff = today + timedelta(days=7)
    alerts = _stock_alerts(today, cutoff)
    return render(request, 'store/alerts.html', {
        **alerts,
        'restock_count': len(alerts['restock_alerts']),
        'today_iso': today.isoformat(),
        'cutoff': cutoff,
    })


@role_required('Manager', 'Admin')
def dashboard_alerts(request):
    today = timezone.localdate()
    if request.GET.get('only') == 'restock_count':
        return JsonResponse({'restock_count': restock_products(today).count()})
    return JsonResponse(_stock_alerts(today, today + timedelta(days=7)))
