"""Global search: one box, several data types (products, categories, suppliers, sales, staff).

Every type is a separate ORM query with icontains filters (SQL LIKE), limited to a few rows,
so the page stays fast. Staff results are shown only to an Admin.
"""
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.shortcuts import render

from store.models import Category, Product, Sale, Supplier, name_q
from store.services.stock import with_available_stock
from store.views.decorators import role_required

LIMIT = 20


def search_all(query, user):
    """Return {type: queryset} for the query; empty query -> no results."""
    if not query:
        return {}
    results = {
        'products': with_available_stock(Product.objects.select_related('category', 'supplier')).filter(
            name_q(query) | Q(barcode__icontains=query)
            | name_q(query, 'category__') | Q(supplier__name__icontains=query)
        ).order_by('name')[:LIMIT],
        'categories': Category.objects.filter(
            name_q(query) | Q(description__icontains=query)
        ).annotate(products=Count('product')).order_by('name')[:LIMIT],
        'suppliers': Supplier.objects.filter(
            Q(name__icontains=query) | Q(phone__icontains=query) | Q(email__icontains=query)
        ).annotate(products=Count('product')).order_by('name')[:LIMIT],
    }
    sales = Q(cashier__username__icontains=query) | Q(online_order__customer__username__icontains=query)
    sales |= Q(payment_method__icontains=query)
    number = query.lstrip('#')
    if number.isdecimal():
        sales |= Q(pk=int(number))
    results['sales'] = Sale.objects.select_related('cashier', 'online_order__customer').filter(sales).order_by('-created_at')[:LIMIT]
    if user.role == 'Admin':
        results['staff'] = get_user_model().objects.exclude(role='Customer').filter(
            Q(username__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)
        ).order_by('username')[:LIMIT]
    return results


@role_required('Manager', 'Admin')
def global_search(request):
    query = request.GET.get('q', '').strip()[:100]
    results = search_all(query, request.user)
    total = sum(len(r) for r in results.values())
    return render(request, 'store/search.html', {'query': query, 'results': results, 'total': total})
