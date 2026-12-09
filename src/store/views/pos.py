import json
from datetime import timedelta

from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie

from store.views.decorators import role_required
from store.services.checkout import CheckoutError, post_sale
from ..models import Product


@ensure_csrf_cookie
@role_required('Cashier', 'Manager', 'Admin')
def pos_page(request):
    """Simple POS screen: scan barcode, add quantity, checkout."""
    products = Product.objects.select_related('category').order_by('name')
    products_json = {p.barcode: {'name': p.name, 'price': str(p.sale_price)} for p in products}
    return render(request, 'store/pos.html', {'products': products, 'products_json': products_json})


@role_required('Cashier', 'Manager', 'Admin')
def pos_checkout(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST method required'}, status=405)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': 'Checkout data must be an object'}, status=400)

    try:
        sale = post_sale(request.user, data.get('items', []), data.get('payment_method', 'Cash'))
    except CheckoutError as error:
        return JsonResponse({'error': str(error)}, status=400)

    return JsonResponse({'status': 'Success', 'sale_id': sale.id, 'total': str(sale.total_amount)})


@role_required('Manager', 'Admin')
def dashboard_alerts(request):
    today = timezone.localdate()
    seven_days_later = today + timedelta(days=7)

    expiry_alerts = Product.objects.filter(expiry_date__lte=seven_days_later).order_by('expiry_date')
    low_stock_alerts = Product.objects.filter(quantity__lte=F('min_quantity')).order_by('quantity')

    return JsonResponse({
        'expiry_alerts': [
            {'barcode': p.barcode, 'name': p.name, 'expiry': str(p.expiry_date)}
            for p in expiry_alerts
        ],
        'low_stock_alerts': [
            {'barcode': p.barcode, 'name': p.name, 'qty': str(p.quantity), 'min_qty': str(p.min_quantity)}
            for p in low_stock_alerts
        ],
    })
